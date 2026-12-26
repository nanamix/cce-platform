"""Track human decisions and evidence. These endpoints never execute a patch.

담당자의 판단과 증적만 추적하며 이 엔드포인트에서 패치를 실행하지 않는다."""

from datetime import date, timedelta

from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.exc import StaleDataError

from .cve import IDENTIFIER
from .database import write_lock
from .issues import STATES as ISSUE_STATES
from .issues import issue_url
from .models import CVE, AssetInfo, PatchEvent, PatchIssue, PatchRequest, db
from .protection import redact
from .remediation import kst, now_utc, today
from .security import stage_audit

patches = Blueprint("patches", __name__)
STATES = {
    "pending": "승인 대기",
    "deferred": "기한부 예외",
    "expired": "예외 만료",
    "approved": "승인",
    "returned": "반려",
    "applied": "검증 대기",
    "verified": "완료",
    "cancelled": "취소",
}
ACTIONS = {
    "request": ("승인 요청", "pending"),
    "resubmit": ("다시 요청", "pending"),
    "preapprove": ("1차 승인", "pending"),
    "approve": ("승인", "approved"),
    "defer": ("기한부 예외 승인", "pending"),
    "resume": ("예외 해제", "pending"),
    "return": ("반려", "returned"),
    "apply": ("적용 결과 등록", "applied"),
    "verify": ("검증 완료", "verified"),
    "cancel": ("요청 취소", "cancelled"),
}


DEFERRAL_DAYS = {"P2": 7, "P3": 30, "P4": 90}


def authorize():
    if not (g.asset_writer or g.review_all):
        abort(403)
    if request.method == "POST":
        if not g.asset_writer:
            abort(403)
        version = g.user.access_version
        write_lock()
        db.session.refresh(g.user)
        if g.user.access_version != version or g.user.lv not in (5, 9):
            abort(403)


def visible():
    query = PatchRequest.query.options(
        joinedload(PatchRequest.asset), joinedload(PatchRequest.cve)
    )
    return query if g.review_all else query.filter_by(requester=g.user.id)


def allowed(row, day):
    if g.read_only or not row.active:
        return []
    owner = row.requester == g.user.id
    current = (
        row.reviewed_revision == row.cve.modified and row.cve.severity != "rejected"
    )
    actions = []
    if owner and row.state == "returned" and row.cve.severity != "rejected":
        actions.append("resubmit")
    if owner and row.state == "approved" and current:
        actions.append("apply")
    if not owner and g.is_admin:
        if row.state == "pending" and current:
            if row.deferred_until and row.deferred_until >= day:
                actions.append("resume")
            elif row.cve.priority == "P1":
                if not row.first_approver:
                    actions.append("preapprove")
                elif row.first_approver != g.user.id:
                    actions.append("approve")
            else:
                actions.append("approve")
                if not row.deferred_until and row.cve.priority in DEFERRAL_DAYS:
                    actions.append("defer")
        if row.state == "applied" and current:
            actions.append("verify")
        if row.state in ("pending", "approved", "applied"):
            actions.append("return")
    if (owner or g.is_admin) and row.state in ("pending", "returned", "approved"):
        actions.append("cancel")
    return actions


def field(name):
    value = request.form.get(name, "").strip()
    if not value or len(value) > 1000 or "\x00" in value or redact(value) != value:
        abort(400)
    return value


def record(row, action, day):
    note = field("note")
    if action == "defer":
        try:
            until = date.fromisoformat(request.form.get("until", ""))
        except ValueError:
            abort(400)
        if not day <= until < day + timedelta(days=DEFERRAL_DAYS[row.cve.priority]):
            abort(400)
        row.deferred_until = until
        note = f"{until} KST까지 · {note}"
    elif action == "preapprove":
        row.first_approver = g.user.id
    else:
        row.deferred_until = None
        if action in ("resubmit", "return", "cancel"):
            row.first_approver = None
    if action in ("request", "resubmit"):
        if request.form.get("revision") != row.cve.modified.isoformat():
            return (
                "CVE 정보가 변경되었습니다. 최신 영향 범위를 검토한 후 다시 요청하세요.",
                409,
            )
        note += "\n복구 계획 · " + field("rollback")
        row.reviewed_revision = row.cve.modified
    row.state = ACTIONS[action][1]
    row.updated = now_utc()
    row.active = None if row.state in ("verified", "cancelled") else True
    try:
        db.session.add(row)
        db.session.flush()
        db.session.add(
            PatchEvent(
                request_id=row.id,
                actor=g.user.id,
                action=action,
                created=row.updated,
                revision=row.cve.modified,
                note=note,
            )
        )
        stage_audit(302, f"{row.id}:{action}")
        db.session.commit()
    except (IntegrityError, StaleDataError):
        db.session.rollback()
        return "요청이 변경되었거나 진행 중인 요청이 있습니다. 다시 조회하세요.", 409
    return redirect(url_for("patches.patch_detail", request_id=row.id))


@patches.route("/patches", methods=["GET", "POST"])
def patch_queue():
    authorize()
    day = today()
    values = request.form if request.method == "POST" else request.args
    identifier = values.get("cve_id", "")
    if identifier and not IDENTIFIER.fullmatch(identifier):
        abort(400)
    cve = db.get_or_404(CVE, identifier) if identifier else None
    if request.method == "POST":
        asset_id = values.get("asset_id", type=int)
        if not cve or not asset_id or not 0 < asset_id < 2**31:
            abort(400)
        if cve.severity == "rejected":
            return "철회된 CVE입니다.", 409
        asset = db.get_or_404(AssetInfo, asset_id)
        if PatchRequest.query.filter_by(
            asset_id=asset.id, cve_id=cve.id, active=True
        ).first():
            return "같은 자산과 CVE의 요청이 진행 중입니다.", 409
        return record(
            PatchRequest(cve=cve, asset=asset, requester=g.user.id), "request", day
        )
    state = values.get("state", "")
    if state and state not in STATES:
        abort(400)
    query = visible()
    if cve:
        query = query.filter_by(cve_id=cve.id)
    if state == "pending":
        query = query.filter(PatchRequest.awaiting(day))
    elif state == "deferred":
        query = query.filter(PatchRequest.deferred_until >= day)
    elif state == "expired":
        query = query.filter(PatchRequest.deferred_until < day)
    elif state:
        query = query.filter_by(state=state)
    assets = (
        AssetInfo.query.order_by(AssetInfo.id).all()
        if cve and g.asset_writer and cve.severity != "rejected"
        else []
    )
    page = (
        query.join(CVE, PatchRequest.cve_id == CVE.id)
        .order_by(
            PatchRequest.active.is_(None),
            CVE.priority.is_(None),
            CVE.priority,
            PatchRequest.updated.desc(),
            PatchRequest.id.desc(),
        )
        .paginate(per_page=25, error_out=False)
    )
    return render_template(
        "patches.html",
        cve=cve,
        assets=assets,
        selected=request.args.get("asset_id", type=int),
        page=page,
        states=STATES,
        state=state,
        day=day,
        kst=kst,
    )


@patches.route("/patches/<int:request_id>", methods=["GET", "POST"])
def patch_detail(request_id):
    authorize()
    if not 0 < request_id < 2**31:
        abort(404)
    row = visible().filter_by(id=request_id).first_or_404()
    day = today()
    actions = allowed(row, day)
    if request.method == "POST":
        if request.form.get("version", type=int) != row.version:
            return "요청 상태가 변경되었습니다. 다시 조회하세요.", 409
        action = request.form.get("action")
        if action not in actions:
            abort(403)
        return record(row, action, day)
    events = (
        PatchEvent.query.filter_by(request_id=row.id)
        .order_by(PatchEvent.id.desc())
        .all()
    )
    return render_template(
        "patch_detail.html",
        row=row,
        day=day,
        latest=day + timedelta(days=DEFERRAL_DAYS[row.cve.priority] - 1)
        if "defer" in actions
        else None,
        cve=row.cve,
        events=events,
        issue_states=ISSUE_STATES,
        issue_url=issue_url,
        issues=PatchIssue.query.filter_by(request_id=row.id)
        .order_by(PatchIssue.provider)
        .all(),
        actions=actions,
        labels=ACTIONS,
        states=STATES,
        kst=kst,
    )
