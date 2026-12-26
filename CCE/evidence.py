"""Generate a report-scoped archive with no raw XML or free-form finding notes.

원본 XML과 자유 형식의 조치 메모를 제외하고 개별 보고서의 압축 파일을 생성한다."""

import json
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import xlsxwriter
from flask import Blueprint, Response, abort

from .auth import admin_required, lock_admin
from .compliance import VERDICTS, evaluate
from .models import UploadFile, UploadRecord, db
from .remediation import kst, now_utc
from .security import stage_audit

evidence = Blueprint("evidence", __name__)


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True).encode(
        "utf-8"
    )


def workbook(controls):
    buf = BytesIO()
    with xlsxwriter.Workbook(
        buf, {"in_memory": True, "strings_to_urls": False, "strings_to_formulas": False}
    ) as book:
        sheet = book.add_worksheet("통제별 증적")
        sheet.freeze_panes(1, 0)
        sheet.set_column("A:C", 20)
        sheet.set_column("D:D", 48)
        sheet.set_column("E:G", 24)
        header = book.add_format(
            {"bold": True, "font_color": "white", "bg_color": "#174364"}
        )
        sheet.write_row(
            0,
            0,
            [
                "체계",
                "버전",
                "통제 번호",
                "통제명",
                "판정",
                "점검 항목 수",
                "근거 파일",
            ],
            header,
        )
        for i, c in enumerate(controls, 1):
            sheet.write_row(
                i,
                0,
                [
                    c["framework"],
                    c["edition"],
                    c["code"],
                    c["title"],
                    VERDICTS[c["verdict"]],
                    len(c["items"]),
                    c["path"],
                ],
            )
        sheet.autofilter(0, 0, len(controls), 6)
    return buf.getvalue()


def archive(report, records, controls):
    counts = defaultdict(Counter)
    for record in records:
        result = record.result.lower()
        counts[record.item_id][result if result in ("weak", "good") else "other"] += 1
    checksums = {}
    manifest = {
        "report_id": report.id,
        "asset_id": report.asset_id,
        "checklist_id": report.checklist_id,
        "checklist_version": report.checklist.version,
        "mapping_published_kst": kst(report.checklist.published_at),
        "checked_kst": kst(report.checked_at) if report.checked_at else None,
        "uploaded_kst": kst(report.upload_time),
        "generated_kst": kst(now_utc()),
        "control_count": len(controls),
        "scope": "해당 보고서와 등록된 통제 연결만 집계합니다. 인증 또는 준수 여부를 판정하지 않습니다.",
        "rules": "Weak가 하나라도 있으면 취약, 모든 항목에 Good이 각각 한 건이면 양호, 그 외는 확인 필요입니다.",
        "sha256": checksums,
    }
    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as package:

        def put(name, content):
            package.writestr(name, content)
            checksums[name] = sha256(content).hexdigest()

        for index, control in enumerate(controls, 1):
            control["path"] = f"controls/{index:04d}.json"
            items = [
                {
                    "id": item,
                    "weak": counts[item]["weak"],
                    "good": counts[item]["good"],
                    "other": counts[item]["other"],
                    "missing": not counts[item],
                }
                for item in control["items"]
            ]
            put(
                control["path"],
                json_bytes({**control, "items": items, "report_id": report.id}),
            )
        put("index.xlsx", workbook(controls))
        package.writestr("manifest.json", json_bytes(manifest))
    return buf.getvalue()


@evidence.post("/reports/<int:report_id>/evidence")
@admin_required
def evidence_package(report_id):
    if not 0 < report_id < 2**31:
        abort(404)
    lock_admin()
    report = db.get_or_404(UploadFile, report_id)
    if (
        not report.controls_applied
        or not report.checklist
        or not report.checklist.published_at
    ):
        abort(409)
    records = (
        UploadRecord.query.with_entities(UploadRecord.item_id, UploadRecord.result)
        .filter_by(upload_file_id=report_id)
        .all()
    )
    controls = [
        c
        for c in evaluate(report, records)
        if c["framework"] in ("ISMS-P", "ISO 27001")
    ]
    if not controls:
        return "이 보고서에 적용된 ISMS-P 또는 ISO 27001 통제가 없습니다.", 409
    if len(controls) > 1000:
        abort(413)
    data = archive(report, records, controls)
    stage_audit(200, f"{report_id}:{len(controls)}")
    db.session.commit()
    return Response(
        data,
        mimetype="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="cce-evidence-{report_id}.zip"'
        },
    )
