"""In-memory exports. User-supplied fields are always literal text.

메모리에서 내보내며 사용자 입력 필드는 항상 일반 텍스트로 처리한다."""

from collections import Counter
from io import BytesIO

import xlsxwriter
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from .compliance import VERDICTS, evaluate
from .remediation import kst

FONT = "HYSMyeongJo-Medium"
pdfmetrics.registerFont(UnicodeCIDFont(FONT))
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def summary(report, records):
    counts = Counter(r.result.lower() for r in records)
    checklist = report.checklist
    return [
        ("보고서", f"CCE #{report.id}"),
        ("대상", f"{report.systems} / {report.hostname or '호스트 미기재'}"),
        ("기준", f"{checklist.name} {checklist.version}" if checklist else "미지정"),
        (
            "점검 일시",
            kst(report.checked_at) + " KST" if report.checked_at else "미기재",
        ),
        ("업로드 일시", kst(report.upload_time) + " KST"),
        ("전체", len(records)),
        ("취약", counts["weak"]),
        ("양호", counts["good"]),
        ("기타", len(records) - counts["weak"] - counts["good"]),
    ]


def excel_report(report, records):
    out = BytesIO()
    with xlsxwriter.Workbook(
        out, {"in_memory": True, "strings_to_urls": False, "strings_to_formulas": False}
    ) as book:
        title = book.add_format(
            {
                "bg_color": "#183650",
                "font_color": "white",
                "bold": True,
                "valign": "vcenter",
            }
        )
        wrap = book.add_format({"text_wrap": True, "valign": "top"})
        meta = book.add_worksheet("점검 요약")
        meta.set_column("A:A", 20)
        meta.set_column("B:B", 62)
        for index, (label, value) in enumerate(summary(report, records)):
            meta.set_row(index, 28)
            meta.write_string(index, 0, label, title)
            if isinstance(value, int):
                meta.write_number(index, 1, value)
            else:
                meta.write_string(index, 1, value, wrap)
        sheet = book.add_worksheet("점검 항목")
        sheet.freeze_panes(1, 2)
        sheet.set_row(0, 25)
        for col, (heading, width) in enumerate(
            [
                ("항목 ID", 14),
                ("결과", 16),
                ("설명", 44),
                ("상세 데이터", 72),
                ("분할 순서", 14),
            ]
        ):
            sheet.set_column(col, col, width)
            sheet.write_string(0, col, heading, title)
        row = 1
        # Keep each cell below Excel's UTF-16 limit, including supplementary characters.
        # 보조 문자도 포함해 각 셀이 Excel의 UTF-16 길이 제한을 넘지 않도록 한다.
        size = 16000
        for record in records:
            comment = record.comment or ""
            data = record.data or ""
            for part, start in enumerate(
                range(0, max(1, len(comment), len(data)), size), 1
            ):
                sheet.set_row(row, 48)
                for col, field in enumerate(
                    (
                        record.item_id,
                        record.result,
                        comment[start : start + size],
                        data[start : start + size],
                    )
                ):
                    sheet.write_string(row, col, field, wrap)
                sheet.write_number(row, 4, part)
                row += 1
        controls = evaluate(report, records)
        if controls:
            view = book.add_worksheet("통제별 결과")
            view.freeze_panes(1, 0)
            for col, heading in enumerate(
                ("체계", "버전", "통제 번호", "통제명", "점검 코드", "참고 결과")
            ):
                view.set_column(col, col, 36 if col in (3, 4) else 16)
                view.write_string(0, col, heading, title)
            for pos, control in enumerate(controls, 1):
                fields = (
                    control["framework"],
                    control["edition"],
                    control["code"],
                    control["title"],
                    ", ".join(control["items"]),
                    VERDICTS[control["verdict"]],
                )
                for col, value in enumerate(fields):
                    view.write_string(pos, col, value, wrap)
        if row > 1:
            sheet.autofilter(0, 0, row - 1, 4)
    return out.getvalue()


def fit(value, width, size):
    text = " ".join(value[:512].split())
    if len(value) <= 512 and pdfmetrics.stringWidth(text, FONT, size) <= width:
        return text
    while text and pdfmetrics.stringWidth(text + "...", FONT, size) > width:
        text = text[: max(0, len(text) - 4)]
    return text + "..."


def pdf_report(report, records):
    out = BytesIO()
    page = Canvas(out, pagesize=A4)
    page.setTitle(f"CCE #{report.id}")
    width, height = A4
    meta = summary(report, records)

    def label(x, y, value, limit, size=10, color="#183650"):
        page.setFillColor(HexColor(color))
        page.setFont(FONT, size)
        page.drawString(x, y, fit(value, limit, size))

    for offset in range(0, max(len(records), 1), 20):
        page.setFillColor(HexColor("#FFFFFF"))
        page.rect(0, 0, width, height, stroke=0, fill=1)
        page.setFillColor(HexColor("#183650"))
        page.rect(0, height - 86, width, 86, stroke=0, fill=1)
        label(36, height - 49, "CCE  /  보안 점검 보고서", 410, 19, "#FFFFFF")
        label(width - 110, height - 49, f"#{report.id}", 78, 13, "#FFFFFF")
        for i, (key, value) in enumerate(meta[1:5]):
            y = height - 112 - i * 17
            label(36, y, key, 76, 10, "#466581")
            label(116, y, value, width - 152)
        for i, (key, value) in enumerate(meta[5:]):
            label(
                36 + 132 * i,
                height - 199,
                f"{key}   {value}",
                118,
                13,
                "#AA3929" if i == 1 else "#155F69",
            )
        page.setFillColor(HexColor("#E1ECF4"))
        page.rect(34, height - 240, width - 68, 25, stroke=0, fill=1)
        for x, heading in [(43, "항목 ID"), (126, "결과"), (211, "설명 요약")]:
            label(x, height - 232, heading, 115)
        for i, record in enumerate(records[offset : offset + 20]):
            y = height - 259 - i * 25
            label(43, y, record.item_id, 78)
            label(
                126,
                y,
                record.result,
                76,
                10,
                "#AA3929" if record.result.lower() == "weak" else "#183650",
            )
            label(211, y, record.comment or "-", width - 255)
            page.setStrokeColor(HexColor("#DCE6EC"))
            page.line(34, y - 8, width - 34, y - 8)
        label(
            36,
            43,
            "긴 설명은 줄여 표시합니다. 전체 설명과 상세 데이터는 Excel에서 확인하세요.",
            465,
            9,
            "#466581",
        )
        label(
            width - 82,
            43,
            f"{page.getPageNumber()} / {max(1, (len(records) + 19) // 20)}",
            55,
            9,
        )
        page.showPage()
    page.save()
    return out.getvalue()
