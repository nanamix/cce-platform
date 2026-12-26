"""Finding identity is stable across uploads and raw report retention.

업로드와 원본 보고서 보존 기간에 관계없이 동일한 조치 식별자를 유지한다."""

from datetime import UTC, date, datetime, timedelta, timezone

from sqlalchemy import func

from .models import (
    Finding,
    FindingEvent,
    SLAPolicy,
    UploadFile,
    UploadRecord,
    Users,
    db,
)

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


DEFAULT_DAYS = {"critical": 1, "high": 7, "medium": 30, "low": 90}


def policy():
    return db.session.get(SLAPolicy, "default") or SLAPolicy(
        name="default", version=0, **DEFAULT_DAYS
    )


def deadlines(finding, severity, planned, day):
    due = date.fromisoformat(planned) if planned else None
    if severity == "unrated":
        if due is None:
            raise ValueError
        target = due
    else:
        target = day + timedelta(days=getattr(policy(), severity))
    if finding.sla_due:
        target = min(finding.sla_due, target)
    if due and due < day:
        raise ValueError
    return due or max(target, day), target


def now_utc():
    # SQLite returns naive UTC datetimes. Convert only at form and display boundaries.
    # SQLite가 반환하는 시간대 없는 UTC 일시는 입력과 표시 단계에서만 변환한다.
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
            sla_due=finding.sla_due,
            note=note,
            evidence=evidence,
            report_id=report.id if report else None,
            checked_at=report.checked_at if report else None,
        )
    )


def detect(report, actor):
    """Run in the upload/link transaction. Ignore repeated and out-of-order evidence.

    업로드 또는 연결 트랜잭션에서 실행하며 중복되거나 순서가 뒤바뀐 증적은 무시한다."""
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
            # 날짜가 없는 XML을 다시 제출하는 것만으로 재발을 입증할 수 없다.
            continue
        if observed <= (finding.resolved_at or finding.last_weak):
            continue
        finding.last_weak = observed
        if finding.state == "closed":
            finding.state = "new"
            finding.recurrences += 1
            finding.sla_due = finding.due = None
            finding.assignee = finding.resolved_at = None
            log_event(finding, actor, "recurred", report=report)
        elif finding.state == "review" and observed > finding.review_at:
            finding.state = "working"
            finding.review_at = None
            log_event(finding, actor, "failed", report=report)


def recheck(finding):
    """Require one unambiguous, dated Good after the request and latest Weak.

    요청과 마지막 Weak 판정 이후에 날짜가 명확한 단일 Good 판정이 필요하다."""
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
    # 동일 시각의 보고서 두 건, 중복 행 또는 누락 항목은 검토가 필요하다.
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
    """Caller validates permission, version and allowed action before transitioning.

    호출자는 상태 변경 전에 권한, 버전 및 허용된 작업을 확인한다."""
    report = None
    if action == "assign":
        owner = form.get("assignee", "").strip()
        severity = form.get("severity")
        account = db.session.get(Users, owner)
        if not account or account.lv == 7 or severity not in SEVERITIES:
            raise ValueError
        due, finding.sla_due = deadlines(finding, severity, form.get("due"), today())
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
