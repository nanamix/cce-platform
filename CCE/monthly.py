"""Immutable, organization-wide monthly totals. Only completed KST months.

한국 시간으로 종료된 월의 조직 전체 합계를 변경 불가능한 상태로 기록한다."""

import json
import time
from datetime import date, datetime, timedelta
from io import BytesIO

import click
import xlsxwriter
from flask import Blueprint, Response, abort, g, redirect, request, url_for
from flask.cli import with_appcontext
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import func, text

from .auth import admin_required, lock_admin
from .database import check_ready, write_lock
from .exports import FONT, XLSX
from .models import FindingEvent, MonthlyReport, PatchEvent, db
from .remediation import KST, SEVERITIES, kst, now_utc, today
from .security import audit_event, stage_audit

monthly = Blueprint("monthly", __name__)
REPORT_ACTIONS = {
    FindingEvent: ("detected", "recurred", "close", "except"),
    PatchEvent: ("request", "approve", "apply", "verify"),
}


def previous_month(day):
    return (day.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def period(month):
    first = date.fromisoformat(month + "-01")
    if (
        first.year < 2000
        or first.strftime("%Y-%m") != month
        or first >= today().replace(day=1)
    ):
        raise ValueError
    end = (first + timedelta(days=31)).replace(day=1)
    return tuple(
        datetime.combine(d, datetime.min.time()) - KST.utcoffset(None)
        for d in (first, end)
    )


def action_counts(model, start, end):
    return dict(
        db.session.query(model.action, func.count())
        .filter(
            model.created >= start,
            model.created < end,
            model.action.in_(REPORT_ACTIONS[model]),
        )
        .group_by(model.action)
        .all()
    )


def summarize(start, end):
    event = FindingEvent
    sla = {level: [0, 0, 0] for level in SEVERITIES}
    closures = db.session.query(event.severity, event.sla_due, event.checked_at).filter(
        event.created >= start, event.created < end, event.action == "close"
    )
    for severity, due, checked in closures.yield_per(500):
        outcome = (
            2
            if due is None or checked is None
            else int((checked + KST.utcoffset(None)).date() > due)
        )
        sla[severity or "unrated"][outcome] += 1
    return {
        "findings": action_counts(FindingEvent, start, end),
        "patches": action_counts(PatchEvent, start, end),
        "sla": sla,
    }


def available_months(day, published):
    """Group timestamps in KST without loading individual events."""
    dialect = db.engine.dialect.name
    end = datetime.combine(day.replace(day=1), datetime.min.time()) - KST.utcoffset(
        None
    )
    totals = {}
    for model in (FindingEvent, PatchEvent):
        stamp = model.created
        if dialect == "sqlite":
            # Avoid rounding 14:59:59.999999 UTC into the next KST month.
            month = func.strftime("%Y-%m", func.substr(stamp, 1, 19), "+9 hours")
        elif dialect == "mysql":
            month = func.date_format(
                func.date_add(stamp, text("INTERVAL 9 HOUR")), "%Y-%m"
            )
        else:
            month = func.to_char(stamp + text("INTERVAL '9 hours'"), "YYYY-MM")
        rows = (
            db.session.query(month, func.count())
            .filter(stamp < end, model.action.in_(REPORT_ACTIONS[model]))
            .group_by(month)
        )
        for key, count in rows:
            if key and key >= "2000-01" and key not in published:
                totals[key] = totals.get(key, 0) + count
    return sorted(totals.items(), reverse=True)


def generate(month):
    start, end = period(month)
    if db.session.get(MonthlyReport, month):
        return False
    summary = summarize(start, end)
    if not summary["findings"] and not summary["patches"]:
        return None
    db.session.add(
        MonthlyReport(month=month, created=now_utc(), summary=json.dumps(summary))
    )
    return True


@click.command("monthly-report")
@click.option("--month", help="종료된 한국 시간 기준 월 (YYYY-MM), 기본값은 지난달")
@click.option("--watch", is_flag=True, help="매시간 지난달 보고서 생성 여부 확인")
@with_appcontext
def monthly_report(month, watch):
    if watch and month is not None:
        raise click.UsageError("--watch와 --month는 함께 사용할 수 없습니다.")
    while True:
        try:
            write_lock()
            if not check_ready():
                raise click.ClickException("먼저 DB 스키마를 업그레이드하세요.")
            key = previous_month(today()) if month is None else month
            try:
                created = generate(key)
            except ValueError as exc:
                raise click.BadParameter("종료된 월을 YYYY-MM으로 입력하세요.") from exc
            if created:
                db.session.add(audit_event("monthly_report", 200, key))
            db.session.commit()
            status = {
                True: "생성 완료",
                False: "기존 보고서 유지",
                None: "집계할 이력 없음",
            }
            click.echo(f"{key} KST · {status[created]}")
        finally:
            db.session.remove()
        if not watch:
            return
        time.sleep(3600)


@monthly.post("/monthly")
@admin_required
def create_monthly():
    lock_admin()
    key = request.form.get("month", "")
    try:
        created = generate(key)
    except ValueError:
        abort(400)
    if created is None:
        return "선택한 달에 집계할 조치·패치 이력이 없습니다.", 422
    if not created:
        return "이미 생성한 월입니다. 기존 보고서를 유지합니다.", 409
    stage_audit(302, key)
    db.session.commit()
    return redirect(url_for("findings.dashboard"))


def compliance(values):
    met, late, unknown = values
    return f"{100 * met / (met + late):.1f}%" if met + late else "—"


def sla_totals(sla):
    return [sum(column) for column in zip(*sla.values(), strict=True)]


def report_digest(report):
    data = json.loads(report.summary)
    totals = sla_totals(data["sla"])
    return {
        "month": report.month,
        "closed": sum(totals),
        "unknown": totals[2],
        "rate": compliance(totals),
    }


def report_rows(report):
    data = json.loads(report.summary)
    events, patches, sla = data["findings"], data["patches"], data["sla"]
    yield ("조치 이력", "신규 발견", "재발", "완료 승인", "예외 승인")
    yield (
        "건수",
        *(events.get(key, 0) for key in REPORT_ACTIONS[FindingEvent]),
    )
    yield ("패치 이력", "신규 요청", "승인", "적용 등록", "검증 완료")
    yield (
        "건수",
        *(patches.get(key, 0) for key in REPORT_ACTIONS[PatchEvent]),
    )
    yield ("완료 SLA", "준수", "초과", "판정 불가", "준수율")
    for level, label in SEVERITIES.items():
        yield (label, *sla[level], compliance(sla[level]))
    totals = sla_totals(sla)
    yield ("전체", *totals, compliance(totals))


NOTES = (
    "한국 시간 기준으로 해당 월에 발생한 이력을 집계합니다. 같은 항목의 재발과 재승인은 각각 셉니다.",
    "완료 승인 월을 기준으로 Good 재점검일이 당시 SLA 기한 이내이면 준수로 판정합니다.",
    "기한 또는 재점검 시각이 없는 건은 준수율에서 제외합니다. 판정 가능한 건이 없으면 — 로 표시합니다.",
)


def render_report(report, kind):
    buf = BytesIO()
    title = f"CCE   /   {report.month}   월간 보안 보고서"
    subtitle = f"전체 자산   ·   생성 {kst(report.created)} KST"
    if kind == "xlsx":
        with xlsxwriter.Workbook(
            buf, {"in_memory": True, "strings_to_formulas": False}
        ) as book:
            sheet = book.add_worksheet("월간 보안 보고서")
            sheet.set_column("A:E", 21)
            sheet.hide_gridlines(2)
            sheet.fit_to_pages(1, 1)
            header = book.add_format(
                {"bold": True, "bg_color": "#174364", "font_color": "white"}
            )
            total = book.add_format({"bold": True, "bg_color": "#DFF3EC"})
            sheet.merge_range("A1:E1", title, header)
            sheet.merge_range("A2:E2", subtitle)
            for i, row in enumerate(report_rows(report)):
                sheet.write_row(
                    i + 3,
                    0,
                    row,
                    header if i in (0, 2, 4) else total if i == 10 else None,
                )
            for i, note in enumerate(NOTES, 16):
                sheet.merge_range(i, 0, i, 4, note)
    else:
        pdf = Canvas(buf, pagesize=A4)
        pdf.setTitle(title)
        pdf.setFillColor(HexColor("#174364"))
        pdf.setFont(FONT, 20)
        pdf.drawString(44, 770, title)
        pdf.setFont(FONT, 11)
        pdf.drawString(44, 738, subtitle)
        for i, row in enumerate(report_rows(report)):
            y = 674 - i * 43
            header = i in (0, 2, 4)
            bg = "#174364" if header else "#DFF3EC" if i == 10 else "#F2F6F9"
            pdf.setFillColor(HexColor(bg))
            pdf.rect(44, y - 13, 507, 42, fill=1, stroke=0)
            pdf.setFillColor(HexColor("#FFFFFF" if header else "#142F45"))
            for j, value in enumerate(row):
                pdf.drawCentredString(95 + j * 101, y, str(value))
        pdf.setFont(FONT, 9)
        for i, note in enumerate(NOTES):
            pdf.drawString(44, 185 - i * 19, note)
        pdf.save()
    return buf.getvalue()


@monthly.get("/monthly/<month>.<kind>")
@admin_required
def monthly_download(month, kind):
    if kind not in ("pdf", "xlsx"):
        abort(404)
    try:
        period(month)
    except ValueError:
        abort(404)
    report = db.get_or_404(MonthlyReport, month)
    g.audit_target = f"{month}.{kind}"
    return Response(
        render_report(report, kind),
        mimetype="application/pdf" if kind == "pdf" else XLSX,
        headers={"Content-Disposition": f'attachment; filename="cce-{month}.{kind}"'},
    )
