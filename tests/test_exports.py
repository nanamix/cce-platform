from io import BytesIO

import openpyxl
import pytest
from pypdf import PdfReader

from CCE.models import AuditEvent, UploadFile, UploadRecord, db

from .support import login


@pytest.fixture()
def rows(app):
    with app.app_context():
        upload = db.session.get(UploadFile, 1)
        upload.reg_name = "alice"
        upload.hostname = "sample.invalid"
        for num in range(21):
            db.session.add(
                UploadRecord(
                    upload_file_id=1,
                    item_id=f"U-{num:02}",
                    result="Weak" if num == 0 else "Good",
                    ip="",
                    comment="=1+1" if num == 0 else "한글 설명",
                    data="https://example.invalid" if num == 0 else "상세",
                )
            )
        db.session.add(
            UploadRecord(
                upload_file_id=1,
                item_id="U-22",
                result="Info",
                ip="",
                comment="검토",
                data="긴" * 32770,
            )
        )
        db.session.commit()


def test_literal_excel_and_paged_pdf(rows, app, client):
    csrf = login(client)

    def export(kind):
        response = client.post("/reports/1/export/" + kind, data={"csrf_token": csrf})
        assert response.status_code == 200
        assert "attachment;" in response.headers["Content-Disposition"]
        assert response.headers["Cache-Control"] == "no-store"
        return BytesIO(response.data)

    book = openpyxl.load_workbook(export("xlsx"))
    summary = book["점검 요약"]
    assert summary["B6"].value == 22 and summary["B7"].value == 1
    detail = book["점검 항목"]
    assert detail["C2"].data_type == "s" and detail["C2"].value == "=1+1"
    assert detail["D2"].hyperlink is None
    assert "".join(detail.cell(n, 4).value for n in (23, 24, 25)) == "긴" * 32770
    book.close()
    pdf = PdfReader(export("pdf"))
    assert len(pdf.pages) == 2
    first = pdf.pages[0].extract_text()
    assert "U-00" in first and "한글 설명" in first
    assert "U-22" in pdf.pages[1].extract_text()
    with app.app_context():
        assert {
            e.target
            for e in AuditEvent.query.filter_by(action="export_report", status=200)
        } == {"1:xlsx", "1:pdf"}


@pytest.mark.parametrize("kind", ["pdf", "xlsx"])
def test_export_uses_report_scope_and_csrf(client, kind):
    csrf = login(client)
    path = f"/reports/1/export/{kind}"
    assert client.get(path).status_code == 405
    assert client.post(path).status_code == 400
    assert client.post(path, data={"csrf_token": csrf}).status_code == 404
    csrf = login(client, "admin")
    assert client.post(path, data={"csrf_token": csrf}).status_code == 200
    assert (
        client.post("/reports/1/export/other", data={"csrf_token": csrf}).status_code
        == 404
    )
