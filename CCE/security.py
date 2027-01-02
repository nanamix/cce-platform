"""Shared database login budget and privacy-preserving audit events.

DB에서 로그인 시도 한도를 공유하며 감사 이벤트에 개인정보 노출을 최소화한다."""

import hmac
import time
from uuid import uuid4

from flask import current_app, g, has_request_context, request, session
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from .database import mysql_lock
from .models import AuditEvent, LoginAttempt, db


def fingerprint(scope, value):
    if not value:
        return None
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return hmac.digest(key, f"{scope}:{value}".encode(), "sha256").hex()


def reserve_login(username):
    """Count requests before password verification across local WSGI workers.

    로컬 WSGI 작업자 전체의 요청 횟수를 비밀번호 검증 전에 집계한다."""
    now = int(time.time())
    config = current_app.config
    window = config["LOGIN_WINDOW"]
    source = fingerprint("ip", request.remote_addr or "unknown")
    account = fingerprint("user", username or "unknown")
    table = LoginAttempt.__table__
    # The first write serializes the count and insert under SQLite.
    # SQLite의 첫 쓰기에서 집계와 삽입을 순차 처리한다.
    with db.engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(442106,2)"))
        elif conn.dialect.name == "mysql":
            mysql_lock(conn)
        conn.execute(delete(table).where(table.c.timestamp <= now - window))
        retry = 0
        for column, key, limit in (
            (table.c.source, source, config["LOGIN_IP_LIMIT"]),
            (table.c.account, account, config["LOGIN_ACCOUNT_LIMIT"]),
        ):
            count, oldest = conn.execute(
                select(func.count(), func.min(table.c.timestamp)).where(column == key)
            ).one()
            if count >= limit:
                retry = max(retry, oldest + window - now)
        if not retry:
            g.attempt_id = uuid4().hex
            conn.execute(
                table.insert().values(
                    id=g.attempt_id, source=source, account=account, timestamp=now
                )
            )
    return retry


def audit_event(action, status, target=None):
    event = AuditEvent(action=action, status=status, target=target)
    if has_request_context():
        event.actor = fingerprint(
            "user", g.get("audit_actor") or session.get("username")
        )
        event.source = fingerprint("ip", request.remote_addr)
    return event


def request_action():
    name = (request.endpoint or "").split(".")[-1]
    if request.path.startswith("/api/") and name:
        if name == "login" and request.method in {"GET", "HEAD"}:
            return "api_csrf"
        return "api_" + name
    return name


def stage_audit(status, target=None):
    """Write changes and their audit evidence in the same transaction.

    변경 내역과 감사 증적을 같은 트랜잭션에 기록한다."""
    if has_request_context():
        db.session.add(audit_event(request_action(), status, target))
        g.audit_status = status


def audit_response(response):
    action = request_action()
    if request.endpoint in ("health", "insights.metrics"):
        return response
    status = response.status_code
    if not action or action == "static" or status == g.get("audit_status"):
        return response
    if (
        request.method != "POST"
        and status < 400
        and not request.path.startswith("/api/")
        and action
        not in {
            "audit_log",
            "unified_search",
            "monthly_download",
            "candidates",
            "releases",
            "patch_detail",
            "patch_queue",
            "manage_roles",
            "accounts",
            "callback",
            "manage_controls",
            "schedules",
            "file_detail",
            "finding_detail",
            "evidence_file",
            "queue",
            "dashboard",
            "download_static",
            "download_content",
            "records_content",
            "asset_info",
            "asset_edit",
        }
    ):
        return response
    try:
        event = audit_event(action, status, g.get("audit_target"))
        # Never commit pending application changes while logging a failed request.
        # 실패 요청을 기록할 때 보류 중인 애플리케이션 변경을 커밋하지 않는다.
        db.session.rollback()
        db.session.add(event)
        if action == "download_content" and status == 200:
            for name, snapshot in g.get("collector_checks", {}).items():
                previous = db.session.scalar(
                    select(AuditEvent.target)
                    .where(
                        AuditEvent.action == "collector_state",
                        AuditEvent.target.startswith(name + ":", autoescape=True),
                    )
                    .order_by(AuditEvent.id.desc())
                    .limit(1)
                )
                if previous != snapshot:
                    db.session.add(audit_event("collector_state", 200, snapshot))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.error("Audit unavailable: %s %s", action, status)
    return response
