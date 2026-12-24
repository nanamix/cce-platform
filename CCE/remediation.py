"""Finding identity is stable across uploads and raw report retention."""

from datetime import UTC, date, datetime, timedelta, timezone

from sqlalchemy import func

from .models import Finding, FindingEvent, UploadFile, UploadRecord, Users, db

KST = timezone(timedelta(hours=9))
STATES = {
    "new": "신규 발견",
    "planned": "조치 예정",
    "working": "조치 중",
    "review": "재점검 대기",
    "closed": "조치 완료",
    "exception": "예외 승인",
    "expired": "예외 만료",
}
SEVERITIES = {
    "unrated": "미분류",
    "critical": "긴급",
    "high": "높음",
    "medium": "보통",
    "low": "낮음",
}
ACTIONS = {
    "detected": "취약 발견",
    "recurred": "재발",
    "failed": "재점검 취약",
    "assign": "담당·기한 지정",
    "start": "조치 시작",
    "request": "재점검 요청",
    "close": "완료 승인",
    "except": "예외 승인",
    "return": "보완 요청",
}


def now_utc():
    # SQLite returns naive UTC datetimes. Convert only at form and display boundaries.
    return datetime.now(UTC).replace(tzinfo=None)


def kst(value):
    return value.replace(tzinfo=UTC).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")


def today():
    return datetime.now(KST).date()


def check_time(raw):
    if not raw:
        return None
    local = datetime.fromisoformat(raw)
    if "T" not in raw or local.tzinfo is not None:
        raise ValueError
    measured = local.replace(tzinfo=KST).astimezone(UTC).replace(tzinfo=None)
    if measured > now_utc():
        raise ValueError
    return measured


def log_event(finding, actor, action, note=None, report=None, evidence=None):
    db.session.add(
        FindingEvent(
            finding=finding,
            actor=actor,
            action=action,
            severity=finding.severity or "unrated",
            note=note,
            evidence=evidence,
            report_id=report.id if report else None,
            checked_at=report.checked_at if report else None,
        )
    )


def detect(report, actor):
    """Run in the upload/link transaction. Ignore repeated and out-of-order evidence."""
    if not report.asset_id or not report.checklist_id:
        return
    items = {
        item
        for (item,) in db.session.query(UploadRecord.item_id).filter(
            UploadRecord.upload_file_id == report.id,
            func.lower(UploadRecord.result) == "weak",
        )
    }
    if not items:
        return
    existing = {
        f.item_id: f
        for f in Finding.query.filter_by(
            asset_id=report.asset_id, checklist_id=report.checklist_id
        ).filter(Finding.item_id.in_(items))
    }
    observed = report.checked_at or report.upload_time.replace(tzinfo=None)
    for item in sorted(items):
        finding = existing.get(item)
        if not finding:
            finding = Finding(
                asset_id=report.asset_id,
                checklist_id=report.checklist_id,
                item_id=item,
                last_weak=observed,
            )
            db.session.add(finding)
            log_event(finding, actor, "detected", report=report)
            continue
        if finding.state == "closed" and not report.checked_at:
            # Replaying an undated XML cannot prove a recurrence.
            continue
        if observed <= (finding.resolved_at or finding.last_weak):
            continue
        finding.last_weak = observed
        if finding.state == "closed":
            finding.state = "new"
            finding.recurrences += 1
            finding.due = finding.assignee = finding.resolved_at = None
            log_event(finding, actor, "recurred", report=report)
        elif finding.state == "review" and observed > finding.review_at:
            finding.state = "working"
            finding.review_at = None
            log_event(finding, actor, "failed", report=report)


def recheck(finding):
    """Require one unambiguous, dated Good after the request and latest Weak."""
    if finding.state != "review":
        return None
    reports = UploadFile.query.filter(
        UploadFile.asset_id == finding.asset_id,
        UploadFile.checklist_id == finding.checklist_id,
        UploadFile.checked_at > max(finding.review_at, finding.last_weak),
        UploadFile.checked_at <= now_utc(),
    )
    latest = reports.with_entities(func.max(UploadFile.checked_at)).scalar()
    if latest is None:
        return None
    # Two reports at the same time, duplicate rows or missing items require review.
    candidates = reports.filter_by(checked_at=latest).limit(2).all()
    if len(candidates) != 1:
        return None
    report = candidates[0]
    results = (
        db.session.query(UploadRecord.result)
        .filter_by(upload_file_id=report.id, item_id=finding.item_id)
        .limit(2)
        .all()
    )
    if len(results) == 1 and results[0].result.lower() == "good":
        return report
    return None


def allowed_actions(state, admin):
    actions = []
    if state == "planned":
        actions.append("start")
    if state == "working":
        actions.append("request")
    if admin:
        if state == "review":
            actions.extend(["return", "close"])
        if state in ("new", "planned", "working", "expired", "exception"):
            actions.append("assign")
        if state in ("new", "planned", "working", "expired"):
            actions.append("except")
    return actions


def transition(finding, action, form, actor, note, evidence=None):
    """Caller validates permission, version and allowed action before transitioning."""
    report = None
    if action == "assign":
        owner = form.get("assignee", "").strip()
        due = date.fromisoformat(form.get("due", ""))
        severity = form.get("severity")
        account = db.session.get(Users, owner)
        if (
            not account
            or account.lv == 7
            or severity not in SEVERITIES
            or due < today()
        ):
            raise ValueError
        finding.assignee = owner
        finding.severity = severity
        finding.due = due
        finding.exception_until = None
        if finding.state != "working":
            finding.state = "planned"
        note = f"{owner} · {due} · {SEVERITIES[severity]}\n{note}"
    elif action == "except":
        until = date.fromisoformat(form.get("until", ""))
        if until < today():
            raise ValueError
        finding.exception_until = until
        finding.state = "exception"
        note = f"{until}까지 · {note}"
    elif action == "start":
        finding.state = "working"
    elif action == "request":
        finding.state = "review"
        finding.review_at = now_utc()
    elif action == "return":
        finding.state = "working"
        finding.review_at = None
    elif action == "close":
        report = recheck(finding)
        if not report or report.id != form.get("report_id", type=int):
            raise ValueError
        finding.state = "closed"
        finding.resolved_at = report.checked_at
        finding.review_at = None
    else:
        raise ValueError
    finding.version += 1
    log_event(finding, actor, action, note, report, evidence)
