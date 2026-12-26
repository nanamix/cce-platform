"""Session-authenticated JSON views. Never serialize ORM objects wholesale.

세션 인증을 사용하는 JSON 응답에서는 ORM 객체 전체를 직렬화하지 않는다."""

from flask import Blueprint, abort, g, request
from sqlalchemy import select

from .compliance import evaluate, mapping_rows
from .findings import visible
from .models import AssetInfo, Checklist, Finding, UploadFile, UploadRecord, db
from .remediation import today
from .reports import upload_response, visible_files

api = Blueprint("api", __name__, url_prefix="/api/v1")


def page_of(query, serialize):
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("per_page", "20"))
    except ValueError:
        abort(400)
    if not 1 <= page <= 1000000 or not 1 <= size <= 100:
        abort(400)
    result = query.paginate(page=page, per_page=size, error_out=False)
    return {
        "items": [serialize(row) for row in result.items],
        "page": page,
        "per_page": size,
        "total": result.total,
    }


def valid_id(value):
    if not 0 < value < 2**31:
        abort(404)


def checklist_summary(row):
    return {
        "id": row.id,
        "name": row.name,
        "platform": row.platform,
        "version": row.version,
        "published": row.published_at is not None,
    }


@api.get("/checklists")
def checklist_list():
    return page_of(Checklist.query.order_by(Checklist.id), checklist_summary)


@api.get("/checklists/<int:checklist_id>")
def checklist_detail(checklist_id):
    valid_id(checklist_id)
    checklist = db.get_or_404(Checklist, checklist_id)
    mappings = mapping_rows(checklist_id) if checklist.published_at else []
    return {
        **checklist_summary(checklist),
        "controls": [
            {
                "framework": row.framework,
                "edition": row.edition,
                "code": row.code,
                "title": row.title,
                "item_id": row.item_id,
            }
            for row in mappings
        ],
    }


def report_summary(report):
    result = {
        "id": report.id,
        "platform": report.systems,
        "checklist_id": report.checklist_id,
        "controls_applied": report.controls_applied,
        "checked_at": report.checked_at.isoformat() + "Z"
        if report.checked_at
        else None,
        "uploaded_at": report.upload_time.isoformat() + "Z"
        if report.upload_time
        else None,
    }
    if g.review_all:
        result.update(asset_id=report.asset_id, match_status=report.match_status)
    return result


@api.get("/reports")
def report_list():
    return page_of(visible_files().order_by(UploadFile.id.desc()), report_summary)


@api.post("/reports")
def submit_report():
    if request.mimetype != "multipart/form-data":
        abort(415)
    return upload_response(as_json=True)


@api.get("/reports/<int:report_id>")
def report_detail(report_id):
    valid_id(report_id)
    g.audit_target = str(report_id)
    report = visible_files().filter_by(id=report_id).first_or_404()
    results = db.session.execute(
        select(UploadRecord.item_id, UploadRecord.result)
        .where(UploadRecord.upload_file_id == report_id)
        .order_by(UploadRecord.id)
    ).all()
    return {
        **report_summary(report),
        "results": [{"item_id": r.item_id, "result": r.result} for r in results],
        "controls": evaluate(report, results),
    }


def finding_summary(row):
    state = row.state
    if state == "exception" and row.exception_until < today():
        state = "expired"
    return {
        "id": row.id,
        "asset_id": row.asset_id,
        "checklist_id": row.checklist_id,
        "item_id": row.item_id,
        "state": state,
        "severity": row.severity,
        "due": row.due.isoformat() if row.due else None,
        "sla_due": row.sla_due.isoformat() if row.sla_due else None,
        "recurrences": row.recurrences,
    }


@api.get("/findings")
def finding_list():
    return page_of(visible().order_by(Finding.id.desc()), finding_summary)


@api.get("/findings/<int:finding_id>")
def finding_item(finding_id):
    valid_id(finding_id)
    g.audit_target = str(finding_id)
    return finding_summary(visible().filter_by(id=finding_id).first_or_404())


@api.get("/assets")
def asset_list():
    if not g.asset_writer:
        abort(403)
    return page_of(
        AssetInfo.query.order_by(AssetInfo.id),
        lambda a: {
            "id": a.id,
            "platform": a.platform,
            "hostname": a.hostname,
            "ip_address": a.ip_address,
        },
    )
