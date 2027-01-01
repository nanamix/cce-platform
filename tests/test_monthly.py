from datetime import date, datetime, timedelta
from io import BytesIO
from unittest.mock import patch

import openpyxl
import pytest
from pypdf import PdfReader

from CCE.models import (
    CVE,
    AuditEvent,
    Checklist,
    Finding,
    FindingEvent,
    MonthlyReport,
    PatchEvent,
    PatchRequest,
    Users,
    db,
)
from CCE.monthly import period, previous_month

from .support import HASH, login


@pytest.fixture
def activity(app):
    with app.app_context():
        start, end = period("2024-02")
        assert start == datetime(2024, 1, 31, 15)
        assert end == datetime(2024, 2, 29, 15)
        db.session.add_all(
            [
                Users(id="review", passwd=HASH, lv=7),
                Checklist(platform="linux", name="Test", version="1"),
                CVE(
                    id="CVE-2024-0001",
                    published=start,
                    modified=start,
                    status="Analyzed",
                    severity="critical",
                ),
            ]
        )
        db.session.flush()
        finding = Finding(asset_id=1, checklist_id=1, item_id="U-01", last_weak=start)
        request = PatchRequest(
            asset_id=1,
            cve_id="CVE-2024-0001",
            requester="alice",
            state="pending",
            reviewed_revision=start,
            updated=start,
        )
        db.session.add_all([finding, request])
        db.session.flush()
        day = date(2024, 2, 1)
        midnight = datetime(2024, 2, 1, 15)
        for created, due, checked in (
            (start - timedelta(seconds=1), None, None),
            (start, None, None),
            (midnight, day, midnight - timedelta(microseconds=1)),
            (midnight, day, midnight),
            (end - timedelta(microseconds=1), day, None),
            (end, day, midnight),
        ):
            db.session.add(
                FindingEvent(
                    finding=finding,
                    actor="alice",
                    action="close",
                    severity="high",
                    created=created,
                    sla_due=due,
                    checked_at=checked,
                    note="sensitive",
                )
            )
        db.session.add(
            PatchEvent(
                request_id=request.id,
                actor="alice",
                action="request",
                created=start,
                revision=start,
                note="sensitive",
            )
        )
        db.session.commit()


def test_generate_download_and_access(app, client, activity):
    admin = login(client, "admin")
    form = {"csrf_token": admin, "month": "2024-02"}
    assert client.post("/monthly", data={"month": "2024-02"}).status_code == 400
    assert client.post("/monthly", data=form).status_code == 302
    assert client.post("/monthly", data=form).status_code == 409
    assert client.get("/monthly/2024-02.csv").status_code == 404
    assert client.get("/monthly/2024-01.pdf").status_code == 404
    for name, allowed in (("alice", False), ("review", True)):
        other = app.test_client()
        csrf = login(other, name)
        panel = other.get("/dashboard").text
        assert ("월간 보안 보고서" in panel) == allowed
        assert ("패치 승인 대기<b>1건" in panel) == allowed
        assert ("긴급 CVE 목록<b>1건" in panel) == allowed
        assert "정책 저장" not in panel and "보고서 생성" not in panel
        assert (
            other.post("/monthly", data={**form, "csrf_token": csrf}).status_code == 403
        )
        pdf = other.get("/monthly/2024-02.pdf")
        xlsx = other.get("/monthly/2024-02.xlsx")
        assert pdf.status_code == xlsx.status_code == 403
        assert ("SLA 준수율 50.0%" in panel) == allowed
        assert "/monthly/2024-02.pdf" not in panel
    pdf = client.get("/monthly/2024-02.pdf")
    xlsx = client.get("/monthly/2024-02.xlsx")
    assert pdf.status_code == xlsx.status_code == 200
    assert "attachment" in pdf.headers["Content-Disposition"]
    assert xlsx.headers["Cache-Control"] == "no-store"
    text = PdfReader(BytesIO(pdf.data)).pages[0].extract_text()
    assert "월간 보안 보고서" in text and "50.0%" in text
    book = openpyxl.load_workbook(BytesIO(xlsx.data))
    rows = list(book.active.values)
    assert rows[4] == ("건수", 0, 0, 4, 0)
    assert rows[6] == ("건수", 1, 0, 0, 0)
    assert rows[8][-1] == "—"
    assert rows[13] == ("전체", 1, 1, 2, "50.0%")
    with app.app_context():
        saved = MonthlyReport.query.one().summary
        assert "sensitive" not in saved and "alice" not in saved
        assert (
            AuditEvent.query.filter_by(action="monthly_download", status=200).count()
            == 2
        )


@pytest.mark.parametrize(
    "month", ["9999-12", "2001-1", "2000-13", "1999-12", "2024-W01", ""]
)
def test_invalid_month(client, month):
    csrf = login(client, "admin")
    assert (
        client.post("/monthly", data={"csrf_token": csrf, "month": month}).status_code
        == 400
    )


def test_cli_month_rollover_and_idempotence(app, activity):
    with app.app_context():
        events = FindingEvent.query.order_by(FindingEvent.id).limit(2).all()
        events[0].created = datetime(2024, 12, 1)
        events[1].created = datetime(2025, 1, 1)
        db.session.commit()
    runner = app.test_cli_runner()
    assert previous_month(date(2025, 1, 1)) == "2024-12"
    with patch("CCE.monthly.today", return_value=date(2025, 1, 1)) as day:
        assert (
            runner.invoke(args=["monthly-report", "--month", "2025-01"]).exit_code == 2
        )
        assert (
            runner.invoke(
                args=["monthly-report", "--watch", "--month", "2024-12"]
            ).exit_code
            == 2
        )
        assert runner.invoke(args=["monthly-report"]).exit_code == 0

        def advance(seconds):
            assert seconds == 3600
            if day.return_value.month == 2:
                raise KeyboardInterrupt
            day.return_value = date(2025, 2, 1)

        with patch("CCE.monthly.time.sleep", side_effect=advance):
            result = runner.invoke(args=["monthly-report", "--watch"])
        assert (
            "기존 보고서 유지" in result.output
            and "2025-01 KST · 생성 완료" in result.output
        )
    with app.app_context():
        assert sorted(row.month for row in MonthlyReport.query.all()) == [
            "2024-12",
            "2025-01",
        ]
        assert AuditEvent.query.filter_by(action="monthly_report").count() == 2


def test_empty_month_not_saved(app, client):
    app.config["DESKTOP_MODE"] = True
    csrf = login(client, "admin")
    panel = client.get("/dashboard").text
    assert "아직 집계할 이력이 없습니다" in panel and "monthly-create" not in panel
    assert "샘플 데이터로 체험하기" in panel and "현재 2 / 3단계" in panel
    assert (
        client.post(
            "/monthly", data={"csrf_token": csrf, "month": "2024-02"}
        ).status_code
        == 422
    )
    result = app.test_cli_runner().invoke(args=["monthly-report", "--month", "2024-02"])
    assert result.exit_code == 0 and "집계할 이력 없음" in result.output
    with app.app_context():
        assert MonthlyReport.query.count() == 0
        assert FindingEvent.query.count() == PatchEvent.query.count() == 0


def test_only_unpublished_completed_months(app, client, activity):
    csrf = login(client, "admin")
    with patch("CCE.findings.today", return_value=date(2024, 3, 1)):
        panel = client.get("/dashboard").text
        assert "2024년 02월 · 이력 5건" in panel
        assert "2024년 01월 · 이력 1건" in panel
        assert "2024년 03월" not in panel
        assert (
            client.post(
                "/monthly", data={"csrf_token": csrf, "month": "2024-02"}
            ).status_code
            == 302
        )
        assert "2024년 02월 · 이력" not in client.get("/dashboard").text
