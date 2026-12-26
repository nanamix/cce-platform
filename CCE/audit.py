"""Authenticate individual audit events including DB-assigned IDs.

DB에서 부여한 ID까지 포함해 각 감사 이벤트의 진위를 검증한다."""

import csv
import hmac
import io
import json
import re
from collections import Counter

import click
from flask import Blueprint, Response, abort, current_app, render_template, request
from flask.cli import with_appcontext
from sqlalchemy import event
from sqlalchemy.orm.attributes import set_committed_value

from .auth import admin_required, lock_admin
from .models import AuditEvent, db
from .remediation import kst
from .reports import csv_cell
from .security import stage_audit

audit = Blueprint("audit", __name__)
LIMIT = 5000
LABELS = {
    "valid": "일치",
    "invalid": "불일치",
    "unsigned": "미서명",
    "unknown": "키 미설정",
}


def digest(row, key):
    fields = [
        "cce-audit-v1",
        current_app.config.get("TENANT_ID"),
        row.id,
        row.created.replace(tzinfo=None).isoformat(timespec="microseconds"),
        row.action,
        row.status,
        row.actor,
        row.source,
        row.target,
    ]
    data = json.dumps(fields, separators=(",", ":")).encode()
    return hmac.digest(key.encode(), data, "sha256").hex()


@event.listens_for(AuditEvent, "after_insert")
def sign_event(mapper, connection, row):
    key = current_app.config.get("AUDIT_KEY")
    if key:
        mac = digest(row, key)
        connection.execute(
            AuditEvent.__table__.update().where(AuditEvent.id == row.id).values(mac=mac)
        )
        set_committed_value(row, "mac", mac)


def verdict(row):
    if row.mac is None:
        return "unsigned"
    key = current_app.config.get("AUDIT_KEY")
    if not key:
        return "unknown"
    return (
        "valid"
        if hmac.compare_digest(row.mac.encode(), digest(row, key).encode())
        else "invalid"
    )


@click.command("audit-verify")
@with_appcontext
def verify_audit():
    counts = Counter(verdict(row) for row in AuditEvent.query.yield_per(500))
    click.echo(" ".join(f"{name}={counts[name]}" for name in LABELS))
    if (
        not current_app.config.get("AUDIT_KEY")
        or sum(counts.values()) != counts["valid"]
    ):
        raise click.ClickException("감사 키와 불일치 또는 미서명 기록을 확인하세요.")


def filtered():
    action = request.args.get("action", "").strip()
    status = request.args.get("status", "").strip()
    query = AuditEvent.query.order_by(AuditEvent.id.desc())
    if action:
        if not re.fullmatch("[a-zA-Z0-9_]{1,48}", action):
            abort(400)
        query = query.filter_by(action=action)
    if status:
        if not re.fullmatch("[1-5][0-9]{2}", status):
            abort(400)
        query = query.filter_by(status=int(status))
    return query, action, status


@audit.get("/audit")
@admin_required
def audit_log():
    query, action, status = filtered()
    page = query.paginate(per_page=25, max_per_page=25)
    return render_template(
        "audit.html",
        page=page,
        action=action,
        status=status,
        kst=kst,
        verdict=verdict,
        labels=LABELS,
        limit=LIMIT,
        signing=bool(current_app.config.get("AUDIT_KEY")),
    )


@audit.post("/audit/export")
@admin_required
def audit_export():
    query, _, _ = filtered()
    lock_admin()
    rows = query.limit(LIMIT + 1).all()
    if len(rows) > LIMIT:
        abort(413)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "id",
            "created_kst",
            "action",
            "status",
            "actor",
            "source",
            "target",
            "integrity",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.id,
                kst(row.created),
                csv_cell(row.action),
                row.status,
                csv_cell(row.actor),
                csv_cell(row.source),
                csv_cell(row.target),
                verdict(row),
            ]
        )
    stage_audit(200, f"rows={len(rows)}")
    db.session.commit()
    return Response(
        buffer.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=cce-audit.csv"},
    )
