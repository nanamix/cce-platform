"""Role-scoped work queue, dashboard and reviewed remediation changes.

역할별 작업 목록과 대시보드, 검토를 거친 조치 변경을 처리한다."""

from datetime import datetime, timedelta

from flask import (
    Blueprint,
    Response,
    abort,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import case, func
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.exc import StaleDataError

from .auth import admin_required, lock_admin
from .database import write_lock
from .models import (
    CVE,
    AgentSchedule,
    AssetInfo,
    Checklist,
    CVEAlert,
    CVESync,
    Delivery,
    Finding,
    FindingEvent,
    MonthlyReport,
    PatchRequest,
    UploadFile,
    Users,
    db,
)
from .monthly import available_months, report_digest
from .protection import redact
from .remediation import (
    ACTIONS,
    DEFAULT_DAYS,
    KST,
    SEVERITIES,
    STATES,
    allowed_actions,
    kst,
    now_utc,
    policy,
    recheck,
    today,
    transition,
)
from .security import stage_audit
from .upload_processors import FORMATS

findings = Blueprint("findings", __name__)


def visible():
    query = Finding.query
    return query if g.review_all else query.filter_by(assignee=g.user.id)


def effective_state(day):
    return case(
        ((Finding.state == "exception") & (Finding.exception_until < day), "expired"),
        else_=Finding.state,
    )


def monthly_trend(day):
    # Use identical UTC boundaries on both databases. Group by KST event month.
    # 두 DB에 동일한 UTC 경계를 적용하고 이벤트 발생 월은 한국 시간으로 묶는다.
    starts = []
    for offset in range(-5, 2):
        year, month = divmod(day.year * 12 + day.month - 1 + offset, 12)
        starts.append(datetime(year, month + 1, 1) - KST.utcoffset(None))
    buckets = [
        {
            "month": (start + KST.utcoffset(None)).strftime("%Y-%m"),
            "detected": 0,
            "recurred": 0,
            "close": 0,
            "high": 0,
            "unknown": 0,
        }
        for start in starts[:-1]
    ]
    event = FindingEvent
    month = case(*[(event.created < end, i) for i, end in enumerate(starts[1:])]).label(
        "bucket"
    )
    rows = (
        db.session.query(month, event.action, event.severity, func.count())
        .filter(
            event.finding_id.in_(visible().with_entities(Finding.id).statement),
            event.created >= starts[0],
            event.created < starts[-1],
            event.action.in_(("detected", "recurred", "close", "assign")),
        )
        .group_by("bucket", event.action, event.severity)
    )
    for index, action, level, count in rows:
        bucket = buckets[index]
        if action != "assign":
            bucket[action] += count
        elif level in ("high", "critical"):
            bucket["high"] += count
        elif level is None:
            bucket["unknown"] += count
    return buckets


@findings.get("/schedules")
def schedules():
    if not g.review_all:
        abort(403)
    alert = request.args.get("alert")
    page = request.args.get("page", type=int) if "page" in request.args else 1
    if alert not in (None, "failed") or page is None or not 1 <= page <= 1000000:
        abort(400)
    alerts = CVEAlert.query
    rows = receipts = ()
    if alert:
        alerts = alerts.filter_by(state=alert)
    else:
        rows = (
            AgentSchedule.query.options(
                joinedload(AgentSchedule.asset), joinedload(AgentSchedule.checklist)
            )
            .order_by(AgentSchedule.id)
            .all()
        )
        receipts = (
            Delivery.query.order_by(Delivery.day.desc(), Delivery.channel)
            .limit(12)
            .all()
        )
    return render_template(
        "schedules.html",
        rows=rows,
        receipts=receipts,
        now=now_utc(),
        kst=kst,
        alert=alert,
        critical_alerts=alerts.order_by(
            CVEAlert.updated.desc(),
            CVEAlert.cve_id,
            CVEAlert.channel,
            CVEAlert.revision.desc(),
        ).paginate(page=page, per_page=20, error_out=False),
    )


SLA_LABELS = {
    "sla_late": "SLA 초과",
    "sla_today": "SLA 오늘 마감",
    "sla_week": "SLA 내일부터 7일 이내",
    "sla_unset": "SLA 미지정",
}


def sla_filters(day):
    return {
        "sla_late": Finding.sla_due < day,
        "sla_today": Finding.sla_due == day,
        "sla_week": Finding.sla_due.between(
            day + timedelta(days=1), day + timedelta(days=7)
        ),
        "sla_unset": Finding.sla_due.is_(None),
    }


@findings.post("/sla-policy")
@admin_required
def save_policy():
    days = [request.form.get(level, type=int) for level in DEFAULT_DAYS]
    if any(d is None or not 0 <= d <= 3650 for d in days) or days != sorted(days):
        return (
            "긴급부터 낮음 순으로 0~3650일 사이의 같거나 더 긴 기한을 입력하세요.",
            400,
        )
    lock_admin()
    row = policy()
    if request.form.get("version", type=int) != row.version:
        return "정책이 변경되었습니다. 대시보드를 다시 열어 주세요.", 409
    for level, value in zip(DEFAULT_DAYS, days, strict=True):
        setattr(row, level, value)
    row.version += 1
    db.session.add(row)
    stage_audit(302, f"{row.version}:" + ",".join(map(str, days)))
    db.session.commit()
    return redirect(url_for("findings.dashboard"))


def patch_counts(day):
    row = db.session.query(
        func.count(case((PatchRequest.awaiting(day), 1))).label("pending"),
        func.count(case((PatchRequest.state == "applied", 1))).label("applied"),
        func.count(case((PatchRequest.deferred_until < day, 1))).label("expired"),
    ).one()
    return dict(row._mapping)


def overview(day):
    reports = MonthlyReport.query.order_by(MonthlyReport.month.desc()).all()
    sync = db.session.get(CVESync, "nvd")
    return {
        "through": kst(sync.through) if sync else None,
        "critical": CVE.query.filter_by(severity="critical").count(),
        "patches": patch_counts(day),
        "failed": CVEAlert.query.filter_by(state="failed").count(),
        "months": available_months(day, {r.month for r in reports})
        if g.is_admin
        else [],
        "reports": [report_digest(row) for row in reports],
    }


def finding_summary(query, day):
    state = effective_state(day)
    rows = (
        query.with_entities(
            state,
            Finding.severity,
            func.count(),
            func.sum(Finding.recurrences),
            func.count(case((Finding.due < day, 1))),
            *(
                func.count(case((condition, 1)))
                for condition in sla_filters(day).values()
            ),
        )
        .group_by(state, Finding.severity)
        .all()
    )
    counts = dict.fromkeys(STATES, 0)
    risks = dict.fromkeys(SEVERITIES, 0)
    overdue = recurrences = 0
    sla = dict.fromkeys(SLA_LABELS, 0)
    for status, level, n, repeat, late, *totals in rows:
        counts[status] += n
        recurrences += repeat
        if status not in ("closed", "exception"):
            risks[level] += n
            overdue += late
            for key, value in zip(sla, totals, strict=True):
                sla[key] += value
    return {
        "counts": counts,
        "risks": risks,
        "active": sum(risks.values()),
        "overdue": overdue,
        "recurrences": recurrences,
        "sla": sla,
    }


def dashboard_data():
    day = today()
    coverage = None
    if g.review_all:
        coverage = (
            db.session.query(func.count(func.distinct(UploadFile.asset_id))).scalar(),
            AssetInfo.query.count(),
        )
    return {
        **finding_summary(visible(), day),
        "coverage": coverage,
        "xml_asset": bool(
            g.is_admin
            and coverage
            and not coverage[0]
            and coverage[1]
            and db.session.query(AssetInfo.id)
            .filter(AssetInfo.platform.in_(tuple(FORMATS)))
            .first()
        ),
        "matched_checklist": bool(
            g.is_admin
            and coverage
            and not coverage[0]
            and coverage[1]
            and db.session.query(Checklist.id)
            .join(AssetInfo, AssetInfo.platform == Checklist.platform)
            .first()
        ),
        "sla_labels": SLA_LABELS,
        "policy": policy(),
        "levels": DEFAULT_DAYS,
        "overview": overview(day) if g.review_all else None,
        "trend": monthly_trend(day),
        "states": STATES,
        "severities": SEVERITIES,
        "day": day,
    }


@findings.get("/dashboard")
def dashboard():
    return render_template("dashboard.html", **dashboard_data())


@findings.get("/findings")
def queue():
    status = request.args.get("state", "")
    severity = request.args.get("severity", "")
    page = request.args.get("page", 1, type=int)
    if (
        status
        and status not in (*STATES, *SLA_LABELS, "active", "overdue", "recurred")
        or severity
        and severity not in SEVERITIES
        or not 1 <= page <= 1000000
    ):
        abort(400)
    day = today()
    query = visible()
    state = effective_state(day)
    if status in ("active", "overdue", *SLA_LABELS):
        query = query.filter(state.notin_(["closed", "exception"]))
        if status == "overdue":
            query = query.filter(Finding.due < day)
        elif status in SLA_LABELS:
            query = query.filter(sla_filters(day)[status])
    elif status == "recurred":
        query = query.filter(Finding.recurrences > 0)
    elif status:
        query = query.filter(state == status)
    if severity:
        query = query.filter_by(severity=severity)
    pagination = (
        query.options(joinedload(Finding.asset), joinedload(Finding.checklist))
        .order_by(Finding.due.is_(None), Finding.due.asc(), Finding.id.desc())
        .paginate(page=page, per_page=20, error_out=False)
    )
    return render_template(
        "findings.html",
        pagination=pagination,
        status=status,
        sla_labels=SLA_LABELS,
        severity=severity,
        states=STATES,
        severities=SEVERITIES,
        day=day,
    )


@findings.route("/findings/<int:finding_id>", methods=["GET", "POST"])
def finding_detail(finding_id):
    if not 0 < finding_id < 2**63:
        abort(404)
    g.audit_target = str(finding_id)
    if request.method == "POST":
        # Serialize evidence selection and approval with uploads and retention.
        # 증적 선택과 승인을 업로드 및 보존 처리와 순차적으로 수행한다.
        if g.is_admin:
            lock_admin()
        else:
            write_lock()
    finding = visible().filter_by(id=finding_id).first_or_404()
    day = today()
    state = (
        "expired"
        if finding.state == "exception" and finding.exception_until < day
        else finding.state
    )
    actions = [] if g.read_only else allowed_actions(state, g.is_admin)
    if request.method == "POST":
        action = request.form.get("action")
        if request.form.get("version", type=int) != finding.version:
            return "다른 변경이 반영되었습니다. 목록에서 항목을 다시 열어 주세요.", 409
        if action not in actions:
            abort(403)
        note = request.form.get("note", "").strip()
        if (
            len(note) > 1000
            or (not note and action in ("request", "except", "return", "close"))
            or redact(note) != note
        ):
            return (
                "조치 근거를 확인하세요. 민감정보 없이 1,000자 이내로 입력하세요.",
                400,
            )
        evidence = None
        attachment = request.files.get("evidence")
        if attachment and attachment.filename:
            if action != "request" or not attachment.filename.lower().endswith(".txt"):
                abort(400)
            data = attachment.stream.read(65537)
            try:
                evidence = data.decode("utf-8")
            except UnicodeDecodeError:
                abort(400)
            if (
                len(data) > 65536
                or not evidence.strip()
                or "\x00" in evidence
                or redact(evidence) != evidence
            ):
                return (
                    "민감정보를 제외한 64 KiB 이하의 UTF-8 텍스트 증적을 선택하세요.",
                    400,
                )
        try:
            transition(finding, action, request.form, g.user.id, note, evidence)
            stage_audit(302, f"{finding.id}:{action}")
            db.session.commit()
        except ValueError:
            db.session.rollback()
            return "담당자·날짜·위험도 또는 최신 재점검 근거를 확인하세요.", 400
        except StaleDataError:
            db.session.rollback()
            abort(409)
        return redirect(url_for("findings.finding_detail", finding_id=finding.id))
    candidate = recheck(finding) if "close" in actions else None
    events = (
        FindingEvent.query.add_columns(FindingEvent.evidence.is_not(None))
        .filter_by(finding_id=finding_id)
        .order_by(FindingEvent.id.desc())
        .all()
    )
    owners = (
        db.session.query(Users.id).filter(Users.lv != 7).order_by(Users.id).all()
        if "assign" in actions
        else []
    )
    return render_template(
        "finding_detail.html",
        f=finding,
        actions=actions,
        labels=ACTIONS,
        owners=owners,
        policy=policy() if "assign" in actions else None,
        levels=DEFAULT_DAYS,
        events=events,
        candidate=candidate,
        states=STATES,
        severities=SEVERITIES,
        day=day,
        kst=kst,
    )


@findings.get("/findings/evidence/<int:event_id>")
@admin_required
def evidence_file(event_id):
    if not 0 < event_id < 2**63:
        abort(404)
    g.audit_target = str(event_id)
    event = db.get_or_404(FindingEvent, event_id)
    if not event.evidence:
        abort(404)
    return Response(
        event.evidence,
        mimetype="text/plain",
        headers={
            "Content-Disposition": f'attachment; filename="evidence-{event.id}.txt"'
        },
    )
