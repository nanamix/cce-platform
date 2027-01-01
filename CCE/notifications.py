"""Daily aggregate notifications. Destinations exist only in the sending process.

일일 집계 알림의 전송 대상은 발송 프로세스에서만 관리한다."""

import json
import os
import re
import smtplib
import ssl
from datetime import datetime, time, timedelta
from email.message import EmailMessage
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit

import click
from flask.cli import with_appcontext
from sqlalchemy import case, func

from .database import write_lock
from .models import (
    CVE,
    AgentSchedule,
    Delivery,
    Finding,
    FindingEvent,
    PatchIssue,
    PatchRequest,
    db,
)
from .remediation import KST, now_utc, today
from .security import audit_event

CHANNELS = ("slack", "discord", "teams", "email")


def jira_summary():
    rows = (
        db.session.query(PatchIssue.state, func.count(PatchRequest.id))
        .select_from(PatchRequest)
        .join(CVE, CVE.id == PatchRequest.cve_id)
        .outerjoin(
            PatchIssue,
            (PatchIssue.request_id == PatchRequest.id)
            & (PatchIssue.provider == "jira"),
        )
        .filter(
            PatchRequest.active.is_(True),
            PatchRequest.state == "approved",
            CVE.severity != "rejected",
            CVE.modified == PatchRequest.reviewed_revision,
        )
        .group_by(PatchIssue.state)
        .all()
    )
    counts = dict(rows)
    pending = counts.get(None, 0)
    failed = counts.get("failed", 0)
    uncertain = counts.get("unknown", 0) + counts.get("sending", 0)
    if pending + failed + uncertain:
        return f"Jira 승인 패치 · 미연결 {pending}건 · 요청 거절 {failed}건 · 전송 확인 {uncertain}건"
    return None


def digest(day):
    active = Finding.query.filter(
        Finding.state != "closed",
        (Finding.state != "exception") | (Finding.exception_until < day),
    )
    due, late, sla_today, sla_late = active.with_entities(
        func.count(case((Finding.due == day, 1))),
        func.count(case((Finding.due < day, 1))),
        func.count(case((Finding.sla_due == day, 1))),
        func.count(case((Finding.sla_due < day, 1))),
    ).one()
    start = datetime.combine(day, time.min) - KST.utcoffset(None)
    repeated = FindingEvent.query.filter(
        FindingEvent.action == "recurred",
        FindingEvent.created >= start - timedelta(days=1),
        FindingEvent.created < start,
    ).count()
    now = now_utc()
    overdue = expired = 0
    for row in AgentSchedule.query.yield_per(200):
        overdue += int(row.due <= now)
        expired += int(row.expires <= now)
    patch_expired = PatchRequest.query.filter(PatchRequest.deferred_until < day).count()
    if not any(
        (due, late, sla_today, sla_late, repeated, overdue, expired, patch_expired)
    ):
        return None
    return (
        f"CCE · {day} KST\n오늘 기한 {due}건 · 기한 초과 {late}건 · 전일 재발 {repeated}건\n"
        f"SLA 오늘 마감 {sla_today}건 · SLA 초과 {sla_late}건\n"
        f"패치 예외 만료 {patch_expired}건\n"
        f"점검 지연 {overdue}건 · 에이전트 키 만료 {expired}건"
    )


def webhook(channel, message):
    url = urlsplit(os.environ.get(f"CCE_{channel.upper()}_WEBHOOK", ""))
    host = url.hostname or ""
    if (
        url.scheme != "https"
        or url.username is not None
        or url.fragment
        or url.port not in (None, 443)
    ):
        raise ValueError
    if (
        channel == "slack"
        and host == "hooks.slack.com"
        and url.path.startswith("/services/")
    ):
        payload = {"text": message}
    elif (
        channel == "discord"
        and host == "discord.com"
        and url.path.startswith("/api/webhooks/")
    ):
        payload = {"content": message, "allowed_mentions": {"parse": []}}
    elif (
        channel == "teams"
        and re.fullmatch(r"[a-z0-9.-]+\.environment\.api\.powerplatform\.com", host)
        and "/workflows/" in url.path
    ):
        payload = {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {
                        "type": "AdaptiveCard",
                        "version": "1.2",
                        "body": [{"type": "TextBlock", "text": message, "wrap": True}],
                    },
                }
            ],
        }
    else:
        raise ValueError
    conn = HTTPSConnection(host, timeout=10, context=ssl.create_default_context())
    try:
        target = url.path + ("?" + url.query if url.query else "")
        conn.request(
            "POST",
            target,
            body=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with conn.getresponse() as response:
            if not 200 <= response.status < 300:
                raise HTTPException
    finally:
        conn.close()


def email_digest(message, *, subject="CCE 일일 점검 및 조치 현황"):
    mail = EmailMessage()
    for header, name in [("From", "CCE_MAIL_FROM"), ("To", "CCE_MAIL_TO")]:
        address = os.environ[name]
        if not re.fullmatch(r"[A-Za-z0-9_.+%-]+@[A-Za-z0-9.-]+", address):
            raise ValueError
        mail[header] = address
    mail["Subject"] = subject
    mail.set_content(message)
    host = os.environ["CCE_SMTP_HOST"]
    mode = os.environ.get("CCE_SMTP_MODE", "tls")
    if mode not in ("tls", "starttls"):
        raise ValueError
    port = int(os.environ.get("CCE_SMTP_PORT", "465" if mode == "tls" else "587"))
    user = os.environ["CCE_SMTP_USER"]
    value = os.environ["CCE_SMTP_PASSWORD"]
    if (
        not re.fullmatch("[a-zA-Z0-9.-]+", host)
        or not user
        or not value
        or not 1 <= port <= 65535
    ):
        raise ValueError
    context = ssl.create_default_context()
    transport = (
        smtplib.SMTP_SSL(host, port, timeout=10, context=context)
        if mode == "tls"
        else smtplib.SMTP(host, port, timeout=10)
    )
    with transport as smtp:
        if mode == "starttls":
            smtp.starttls(context=context)
        smtp.login(user, value)
        smtp.send_message(mail)


def claim(day, channel):
    write_lock()
    now = now_utc()
    row = db.session.get(Delivery, (day, channel), populate_existing=True)
    if not row:
        row = Delivery(day=day, channel=channel, attempts=0)
        db.session.add(row)
    elif (
        row.state == "sent"
        or row.attempts >= 3
        or row.updated > now - timedelta(minutes=10)
    ):
        db.session.rollback()
        return None
    row.attempts += 1
    row.state = "sending"
    row.updated = now
    attempt = row.attempts
    db.session.commit()
    return attempt


def deliver(day, channel, message):
    attempt = claim(day, channel)
    if not attempt:
        return "skipped"
    try:
        if channel == "email":
            email_digest(message)
        else:
            webhook(channel, message)
        state = "sent"
    except (KeyError, ValueError, HTTPException, OSError, RuntimeError):
        state = "failed"
    # Guard a late response from an earlier attempt. No DB lock during network I/O.
    # 이전 시도의 지연 응답을 차단하며 통신 중에는 DB 잠금을 유지하지 않는다.
    write_lock()
    row = db.session.get(Delivery, (day, channel), populate_existing=True)
    if row.attempts == attempt:
        row.state = state
        row.updated = now_utc()
    db.session.add(
        audit_event(
            "daily_notify",
            200 if state == "sent" else 502,
            f"{day}:{channel}:{attempt}",
        )
    )
    db.session.commit()
    return state


@click.command("notify")
@click.option(
    "--include-jira", is_flag=True, help="승인 패치의 Jira 연결 현황을 건수로 포함"
)
@click.option("--channel", type=click.Choice(CHANNELS), multiple=True)
@click.option(
    "--send", is_flag=True, help="명시한 채널로 전송합니다. 기본은 미리보기입니다."
)
@with_appcontext
def notify(channel, send, include_jira):
    if send and not channel:
        raise click.UsageError("전송할 --channel을 선택하세요.")
    day = today()
    message = digest(day)
    if include_jira and (summary := jira_summary()):
        message = "\n".join(filter(None, [message, summary]))
    db.session.rollback()
    if not message or not send:
        click.echo(message or "알림 대상이 없습니다.")
        return
    failed = False
    for name in dict.fromkeys(channel):
        state = deliver(day, name, message)
        click.echo(f"{name} {state}")
        failed |= state == "failed"
    if failed:
        raise click.ClickException(
            "발송 실패. 채널 설정을 확인하고 10분 후 재시도하세요."
        )
