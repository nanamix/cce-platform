"""Read single-asset spreadsheets and produce the existing report interchange format."""

import csv
import hashlib
import re
from io import BytesIO, StringIO
from ipaddress import ip_address
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZipFile

import xlsxwriter
from openpyxl import load_workbook

from .inventory import normalize_host

HEADINGS = ("IP 주소", "항목 ID", "결과", "호스트명", "설명", "상세 데이터")
ALIASES = {
    "ip": "IP 주소",
    "ipaddress": "IP 주소",
    "itemid": "항목 ID",
    "code": "항목 ID",
    "점검코드": "항목 ID",
    "항목코드": "항목 ID",
    "result": "결과",
    "판정": "결과",
    "hostname": "호스트명",
    "comment": "설명",
    "data": "상세 데이터",
}
RESULTS = {
    "good": "Good",
    "양호": "Good",
    "weak": "Weak",
    "취약": "Weak",
    "review": "Review",
    "확인필요": "Review",
    "n/a": "N/A",
    "해당없음": "N/A",
}
MAX_ROWS = 500
MAX_COLUMNS = 16


class TableError(ValueError):
    pass


def template(kind):
    if kind == "csv":
        return (",".join(HEADINGS) + "\r\n").encode("utf-8-sig")
    out = BytesIO()
    with xlsxwriter.Workbook(out, {"in_memory": True}) as book:
        sheet = book.add_worksheet("점검 결과")
        sheet.freeze_panes(1, 0)
        title = book.add_format(
            {
                "bold": True,
                "bg_color": "#195349",
                "font_color": "white",
                "valign": "vcenter",
            }
        )
        text = book.add_format({"num_format": "@"})
        sheet.set_row(0, 28)
        for col, width in enumerate((36, 16, 18, 28, 42, 55)):
            sheet.set_column(col, col, width, text)
            sheet.write_string(0, col, HEADINGS[col], title)
        sheet.data_validation(
            1,
            2,
            MAX_ROWS,
            2,
            {"validate": "list", "source": ["양호", "취약", "확인 필요", "해당 없음"]},
        )
    return out.getvalue()


def csv_rows(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp949")
        except UnicodeDecodeError as exc:
            raise TableError("CSV를 UTF-8 또는 CP949로 저장하세요.") from exc
    try:
        yield from csv.reader(StringIO(text, newline=""), strict=True)
    except csv.Error as exc:
        raise TableError("CSV의 쉼표, 따옴표와 셀 길이를 확인하세요.") from exc


def excel_rows(raw):
    try:
        with ZipFile(BytesIO(raw)) as archive:
            parts = archive.infolist()
            if (
                len(parts) > 128
                or sum(p.file_size for p in parts) > 16 * 1024 * 1024
                or any(
                    p.flag_bits & 1 or p.filename.lower().endswith("vbaproject.bin")
                    for p in parts
                )
            ):
                raise TableError("암호화·매크로 또는 압축 해제 크기 제한을 확인하세요.")
        book = load_workbook(
            BytesIO(raw), read_only=True, data_only=False, keep_links=False
        )
        try:
            if len(book.sheetnames) != 1 or len(book.worksheets) != 1:
                raise TableError("점검 결과 시트 하나만 남겨 주세요.")
            sheet = book.worksheets[0]
            sheet.reset_dimensions()
            for number, row in enumerate(sheet.iter_rows(), 1):
                if number > MAX_ROWS + 1 or len(row) > MAX_COLUMNS:
                    raise TableError(
                        "Excel은 제목을 제외하고 500행, 16열까지 지원합니다."
                    )
                if any(cell.data_type in {"f", "e"} for cell in row):
                    raise TableError(
                        f"{number}행 · 수식이나 오류 셀을 값으로 바꿔 주세요."
                    )
                yield ["" if c.value is None else str(c.value) for c in row]
        finally:
            book.close()
    except TableError:
        raise
    except Exception as exc:
        # Invalid workbooks raise several parser-specific exceptions.
        raise TableError(
            "Excel 파일이 손상되었거나 읽을 수 없습니다. .xlsx로 다시 저장하세요."
        ) from exc


def column_name(value):
    key = re.sub(r"[\s_-]", "", value).lower()
    for name in HEADINGS:
        if key == name.replace(" ", "").lower():
            return name
    return ALIASES.get(key)


def to_xml(raw, kind, system, fmt, limit):
    rows = csv_rows(raw) if kind == "csv" else excel_rows(raw)
    try:
        return convert(rows, system, fmt, limit, kind, hashlib.sha256(raw).hexdigest())
    finally:
        rows.close()


def convert(rows, system, fmt, limit, kind, digest):
    headings = next(rows, [])
    if len(headings) > MAX_COLUMNS:
        raise TableError("최대 16열까지 지원합니다.")
    while headings and not headings[-1].strip():
        headings.pop()
    names = [column_name(h) for h in headings]
    if not set(HEADINGS[:3]).issubset(names):
        raise TableError(
            "첫 행에 IP 주소, 항목 ID, 결과 열이 필요합니다. 양식을 확인하세요."
        )
    if None in names or len(names) != len(set(names)):
        raise TableError(
            "지원하지 않거나 중복된 열이 있습니다. 양식의 열 이름을 확인하세요."
        )
    tag, attr, prefix = fmt
    root = Element("report", source=kind, sha256=digest)
    address = host = None
    count = 0
    remaining = limit
    for number, row in enumerate(rows, 2):
        remaining -= sum(map(len, row))
        if remaining < 0 or len(row) > MAX_COLUMNS:
            raise TableError(
                f"{number}행 · 데이터 크기 또는 열 개수 제한을 초과했습니다."
            )
        if not any(v.strip() for v in row):
            continue
        count += 1
        if count > MAX_ROWS:
            raise TableError("한 파일에 점검 항목을 500건까지 등록할 수 있습니다.")
        if any(v.strip() for v in row[len(names) :]) or any(
            re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", v) for v in row
        ):
            raise TableError(f"{number}행 · 열 개수와 특수 문자를 확인하세요.")
        values = dict(zip(names, (v.strip() for v in row), strict=False))
        try:
            ip = str(ip_address(values.get("IP 주소", "")))
            if "%" in ip:
                raise ValueError
        except ValueError as exc:
            raise TableError(
                f"{number}행 · 올바른 IPv4 또는 IPv6 주소를 입력하세요."
            ) from exc
        try:
            hostname = normalize_host(values.get("호스트명", ""))
        except ValueError as exc:
            raise TableError(f"{number}행 · 호스트명 형식을 확인하세요.") from exc
        if address and (ip != address or (host and hostname and host != hostname)):
            raise TableError(
                f"{number}행 · 자산별로 파일을 분리하세요. IP 주소와 호스트명이 달라졌습니다."
            )
        host = host or hostname
        item = values.get("항목 ID", "").upper()
        if not address:
            address = ip
            if system == "k8s":
                prefix = "KW" if item.startswith("KW-") else "KM"
                SubElement(root, "index").text = (
                    "K8S-WORKER" if prefix == "KW" else "K8S-MASTER"
                )
            if system in {"linux", "nginx", "apache"}:
                SubElement(root, "ipAddress").text = (
                    "inet6 " if ":" in ip else "inet "
                ) + ip
            else:
                SubElement(root, "IPAddress").text = ip
        if not re.fullmatch(rf"{prefix}-[0-9]{{2}}", item):
            raise TableError(
                f"{number}행 · 선택한 시스템의 항목 ID를 확인하세요. 예시 {prefix}-01"
            )
        result = RESULTS.get(values.get("결과", "").replace(" ", "").lower())
        if not result:
            raise TableError(
                f"{number}행 · 결과는 양호, 취약, 확인 필요, 해당 없음 중 하나로 입력하세요."
            )
        node = SubElement(root, tag, {attr: item})
        SubElement(node, "Result").text = result
        SubElement(node, "Comment").text = values.get("설명", "")
        SubElement(node, "DATA").text = values.get("상세 데이터", "")
    if not count:
        raise TableError("제목 아래에 점검 결과를 한 행 이상 입력하세요.")
    if host:
        SubElement(root, "HostName").text = host
    body = tostring(root, encoding="utf-8")
    if len(body) > limit:
        raise TableError("변환 결과가 너무 큽니다. 파일을 나눠 주세요.")
    return body
