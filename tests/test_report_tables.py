from io import BytesIO

import pytest
from openpyxl import load_workbook

from CCE.models import UploadFile, UploadRecord
from CCE.report_tables import template

from .support import login


def send(client, csrf, raw, kind, operation="save", system="linux"):
    return client.post(
        "/upload_ajax",
        data={
            "csrf_token": csrf,
            "system": system,
            "operation": operation,
            "report_file": (BytesIO(raw), "report." + kind),
        },
    )


def workbook(raw, result="취약", extra=False):
    book = load_workbook(BytesIO(raw))
    book.active.append(["2001:db8::1", "U-01", result, "web01", "설명", "<example>"])
    if extra:
        book.create_sheet()
    out = BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_table_upload(client, app, tmp_path, kind):
    path = "/reports/template/" + kind
    assert client.get(path).location == "/login"
    csrf = login(client)
    assert path in client.get("/xml_upload_content").text
    raw = client.get(path).data
    raw = (
        workbook(raw)
        if kind == "xlsx"
        else raw + "2001:db8::1,U-01,취약,web01,설명,<example>".encode()
    )
    preview = send(client, csrf, raw, kind, "preview")
    assert "점검 1건" in preview.text
    with app.app_context():
        assert not UploadFile.query.filter_by(reg_name="alice").count()
    response = send(client, csrf, raw, kind)
    assert response.status_code == 200 and "&lt;example&gt;" in response.text
    with app.app_context():
        saved = UploadFile.query.filter_by(reg_name="alice").one()
        payload = (tmp_path / saved.filename).read_bytes()
        body = app.extensions["reports"].decrypt(payload)
        assert f'source="{kind}"'.encode() in body and b"<Result>Weak</Result>" in body
        assert b"2001:db8::1" in body and b"web01" in body
        assert UploadRecord.query.one().reg_name == "alice"


@pytest.mark.parametrize(
    "system,prefix",
    [
        ("linux", "U"),
        ("windows", "PC"),
        ("nginx", "WM"),
        ("apache", "AP"),
        ("db", "DY"),
        ("docker", "DK"),
        ("k8s", "KM"),
        ("k8s", "KW"),
    ],
)
def test_csv_system(client, system, prefix):
    raw = f"ip,item_id,result\n192.0.2.1,{prefix}-01,확인 필요".encode("cp949")
    assert "점검 1건" in send(client, login(client), raw, "csv", "preview", system).text


def test_invalid_tables(client, app):
    csrf = login(client)
    header = template("csv")
    sheet = template("xlsx")
    for kind, raw, message in [
        ("csv", b"ip,result", "첫 행"),
        ("csv", b"ip,item_id,result,ip", "중복"),
        ("csv", header + b"300.1.1.1,U-01,Good", "2행"),
        ("csv", header + b"192.0.2.1,U-01,Good\n192.0.2.2,U-02,Good", "3행"),
        ("csv", header + b"192.0.2.1,PC-01,Good", "항목 ID"),
        ("csv", header + b"192.0.2.1,U-01,unknown", "결과"),
        ("csv", header + b"192.0.2.1,U-01,Good\n" * 501, "500"),
        ("xlsx", workbook(sheet, "=1+1"), "수식"),
        ("xlsx", workbook(sheet, extra=True), "시트"),
        ("xlsx", b"invalid", "손상"),
        ("xls", sheet, ".xlsx"),
    ]:
        response = send(client, csrf, raw, kind)
        assert response.status_code == 400 and message in response.text, response.text[
            :200
        ]
    with app.app_context():
        assert not UploadFile.query.filter_by(reg_name="alice").count()
