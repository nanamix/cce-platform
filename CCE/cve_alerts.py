"""Transactional critical CVE queue, consumed separately from NVD synchronization.

긴급 CVE 대기열을 트랜잭션으로 관리하고 NVD 동기화와 분리해 처리한다."""

import time
from datetime import timedelta
from http.client import HTTPException

import click
from flask.cli import with_appcontext
from sqlalchemy import and_, or_, update
from sqlalchemy.exc import SQLAlchemyError

from . import notifications
from .database import write_lock
from .models import CVE, CVEAlert, db
from .remediation import now_utc
from .security import audit_event

BATCH = 20


def queue_changes(raised, lowered):
    # Caller holds the synchronization write lock; all changes commit together.
    # 호출자가 동기화 쓰기 잠금을 유지하며 모든 변경을 함께 커밋한다.
    if lowered:
        db.session.execute(
            update(CVEAlert)
            .where(
                CVEAlert.cve_id.in_(lowered),
                CVEAlert.state.in_(("pending", "failed", "sending")),
            )
            .values(state="withdrawn", updated=now_utc())
        )
    if not raised:
        return
    existing = set(
        db.session.query(CVEAlert.cve_id, CVEAlert.revision)
        .filter(CVEAlert.cve_id.in_([name for name, _ in raised]))
        .distinct()
        .all()
    )
    for name, revision in raised:
        if (name, revision) in existing:
            continue
        for channel in notifications.CHANNELS:
            db.session.add(
                CVEAlert(
                    cve_id=name,
                    channel=channel,
                    revision=revision,
                    state="pending",
                    attempts=0,
                    updated=now_utc(),
                )
            )


def next_batch(channel, send):
    if send:
        write_lock()
    now = now_utc()
    rows = (
        CVEAlert.query.join(CVE, CVE.id == CVEAlert.cve_id)
        .filter(
            CVEAlert.channel == channel,
            CVE.severity == "critical",
            CVEAlert.attempts < 3,
            or_(
                CVEAlert.state == "pending",
                and_(
                    CVEAlert.state.in_(("failed", "sending")),
                    CVEAlert.updated <= now - timedelta(minutes=10),
                ),
            ),
        )
        .order_by(CVEAlert.revision, CVEAlert.cve_id)
        .limit(BATCH)
        .all()
    )
    batch = [(r.cve_id, r.revision, r.attempts + 1) for r in rows]
    if send:
        for row in rows:
            row.state = "sending"
            row.updated = now
            row.attempts += 1
        db.session.commit()
    else:
        db.session.rollback()
    return batch


def deliver(channel, send):
    batch = next_batch(channel, send)
    if not batch:
        click.echo(f"{channel} skipped")
        return True
    message = f"CCE · 신규 긴급 CVE {len(batch)}건\n" + "\n".join(
        name for name, _, _ in batch
    )
    if not send:
        click.echo(f"{channel} preview\n{message}")
        return True
    try:
        if channel == "email":
            notifications.email_digest(message, subject="CCE 신규 긴급 CVE 알림")
        else:
            notifications.webhook(channel, message)
        sent = True
    except (KeyError, ValueError, OSError, RuntimeError, HTTPException):
        sent = False
    write_lock()
    state = "sent" if sent else "failed"
    for name, revision, attempt in batch:
        db.session.execute(
            update(CVEAlert)
            .where(
                CVEAlert.cve_id == name,
                CVEAlert.channel == channel,
                CVEAlert.revision == revision,
                CVEAlert.state == "sending",
                CVEAlert.attempts == attempt,
            )
            .values(state=state, updated=now_utc())
        )
    db.session.add(
        audit_event("cve_notify", 200 if sent else 502, f"{channel}:{len(batch)}")
    )
    db.session.commit()
    click.echo(f"{channel} {state} count={len(batch)}")
    return sent


@click.command("cve-notify")
@click.option("--channel", multiple=True, type=click.Choice(notifications.CHANNELS))
@click.option(
    "--send", is_flag=True, help="선택한 채널에 발송합니다. 기본은 미리보기입니다."
)
@click.option(
    "--every-minutes",
    type=click.IntRange(1, 1440),
    help="발송 대기열을 반복 확인합니다.",
)
@with_appcontext
def notify_critical(channel, send, every_minutes):
    if send and not channel:
        raise click.UsageError("발송할 --channel을 선택하세요.")
    if every_minutes and not send:
        raise click.UsageError("반복 발송에는 --send와 --channel이 필요합니다.")
    while True:
        failed = False
        try:
            for name in dict.fromkeys(channel or notifications.CHANNELS):
                if not deliver(name, send):
                    failed = True
        except SQLAlchemyError:
            raise click.ClickException("DB와 발송 상태를 확인하세요.") from None
        finally:
            db.session.remove()
        if not every_minutes:
            if failed:
                raise click.ClickException(
                    "일부 채널 발송 실패. 설정을 확인하고 10분 후 재시도하세요."
                )
            return
        time.sleep(every_minutes * 60)
