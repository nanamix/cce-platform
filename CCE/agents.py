"""One credential grants append-only access to one asset and checklist.

자격증명 하나로 단일 자산과 점검 기준에 새 결과만 추가할 수 있다."""

import hashlib
import os
import re
from datetime import datetime, timedelta
from io import BytesIO

import click
from flask import Blueprint, abort, current_app, g, request
from flask.cli import with_appcontext
from sqlalchemy.exc import IntegrityError

from .database import write_lock
from .inventory import match_asset
from .models import AgentSchedule, AssetInfo, Checklist, db
from .remediation import now_utc
from .security import audit_event, fingerprint
from .upload_processors import FORMATS, InvalidReportError, parse_report, persist_report

agents = Blueprint("agents", __name__, url_prefix="/api/v1/agent")
FORMAT = "%Y%m%dT%H%M%SZ"
CREDENTIAL = re.compile(r"[a-zA-Z0-9_-]{43,128}")


@click.command("agent-register")
@click.argument("asset_id", type=click.IntRange(1, 2**31 - 1))
@click.argument("checklist_id", type=click.IntRange(1, 2**31 - 1))
@click.option(
    "--hours", type=click.IntRange(1, 24 * 365), default=24, show_default=True
)
@click.option("--days", type=click.IntRange(1, 365), default=90, show_default=True)
@click.option(
    "--replace", is_flag=True, help="같은 자산과 기준의 기존 키를 교체합니다."
)
@with_appcontext
def register_agent(asset_id, checklist_id, hours, days, replace):
    raw = os.environ.get("CCE_AGENT_TOKEN", "")
    if not os.environ.get(
        current_app.config.get("ENV_PREFIX", "CCE_") + "SECRET_KEY"
    ) or not CREDENTIAL.fullmatch(raw):
        raise click.ClickException(
            "고정 세션 키와 43~128자 URL-safe 임의 에이전트 키가 필요합니다."
        )
    if hours > days * 24:
        raise click.ClickException("키의 유효 기간보다 긴 주기는 지정할 수 없습니다.")
    write_lock()
    asset = db.session.get(AssetInfo, asset_id)
    checklist = db.session.get(Checklist, checklist_id)
    if (
        not asset
        or not checklist
        or asset.platform not in FORMATS
        or asset.platform != checklist.platform
    ):
        raise click.ClickException("자산과 점검 기준의 플랫폼을 확인하세요.")
    row = AgentSchedule.query.filter_by(
        asset_id=asset_id, checklist_id=checklist_id
    ).first()
    now = now_utc().replace(microsecond=0)
    digest = fingerprint("agent", raw)
    if replace:
        if not row or row.credential == digest:
            raise click.ClickException("기존 일정과 새 키를 확인하세요.")
    elif row:
        raise click.ClickException(
            "이미 등록된 일정입니다. 키 교체에는 --replace가 필요합니다."
        )
    else:
        row = AgentSchedule(asset_id=asset_id, checklist_id=checklist_id, started=now)
        db.session.add(row)
    row.hours = hours
    row.expires = now + timedelta(days=days)
    row.credential = digest
    try:
        db.session.flush()
        db.session.add(
            audit_event(
                "agent_replace" if replace else "agent_register",
                200,
                f"{row.id}:{asset_id}:{checklist_id}",
            )
        )
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise click.ClickException("일정마다 독립된 키를 사용하세요.") from exc
    click.echo(f"일정 #{row.id} 등록 완료 · {hours}시간 주기")


@click.command("agent-revoke")
@click.argument("asset_id", type=click.IntRange(1, 2**31 - 1))
@click.argument("checklist_id", type=click.IntRange(1, 2**31 - 1))
@with_appcontext
def revoke_agent(asset_id, checklist_id):
    write_lock()
    row = AgentSchedule.query.filter_by(
        asset_id=asset_id, checklist_id=checklist_id
    ).first()
    if not row:
        raise click.ClickException("등록된 일정이 없습니다.")
    db.session.add(
        audit_event("agent_revoke", 200, f"{row.id}:{asset_id}:{checklist_id}")
    )
    db.session.delete(row)
    db.session.commit()
    click.echo("일정 해제 및 키 폐기 완료")


def authenticated_schedule():
    if not request.is_secure:
        abort(400)
    scheme, _, raw = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not CREDENTIAL.fullmatch(raw):
        abort(401)
    row = (
        AgentSchedule.query.populate_existing()
        .filter_by(credential=fingerprint("agent", raw))
        .first()
    )
    if not row or row.expires <= now_utc():
        abort(401)
    g.audit_actor = f"agent:{row.id}"
    g.audit_target = str(row.id)
    return row


@agents.get("/schedule")
def schedule():
    row = authenticated_schedule()
    return {
        "started": row.started.strftime(FORMAT),
        "last_checked": row.last_checked.strftime(FORMAT) if row.last_checked else None,
        "hours": row.hours,
        "due": row.due.strftime(FORMAT),
    }


@agents.post("/reports")
def ingest():
    row = authenticated_schedule()
    if request.mimetype != "application/xml":
        abort(415)
    raw = request.headers.get("X-Checked-At", "")
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", raw):
        abort(400)
    try:
        checked = datetime.strptime(raw, FORMAT)
    except ValueError:
        abort(400)
    system = row.checklist.platform
    scope = (row.id, row.asset_id, row.checklist_id)
    body = request.get_data(cache=False)
    try:
        parsed = parse_report(BytesIO(body), system)
    except InvalidReportError:
        abort(400)
    write_lock()
    # A key can be revoked or replaced while the request body is arriving.
    # 요청 본문을 받는 동안 키가 폐기되거나 교체될 수 있다.
    row = authenticated_schedule()
    if scope != (row.id, row.asset_id, row.checklist_id):
        abort(401)
    addresses, _, host, _ = parsed
    if match_asset(system, addresses, host) != (row.asset_id, "auto"):
        abort(409)
    if checked > now_utc() or checked < row.started:
        abort(400)
    digest = hashlib.sha256(body).hexdigest()
    if row.last_checked and checked <= row.last_checked:
        if checked == row.last_checked and row.last_digest == digest:
            return {"status": "duplicate"}
        abort(409)
    row.last_checked = checked
    row.last_digest = digest
    try:
        persist_report(
            body,
            parsed,
            system,
            None,
            current_app.config["UPLOAD_FOLDER"],
            row.checklist_id,
            checked,
            201,
            agent=row,
        )
    except OSError:
        abort(503)
    return {"status": "accepted"}, 201
