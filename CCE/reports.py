import csv
from io import StringIO

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from .auth import admin_required
from .compliance import VERDICTS, evaluate
from .database import write_lock
from .exports import XLSX, excel_report, pdf_report
from .models import (
    AssetInfo,
    Checklist,
    Finding,
    FindingEvent,
    UploadFile,
    UploadRecord,
    db,
)
from .remediation import check_time, detect, kst
from .report_tables import template
from .security import stage_audit
from .upload_processors import (
    FORMATS,
    PLATFORM_NAMES,
    InvalidReportError,
    prepare_upload,
    save_report,
)

reports = Blueprint("reports", __name__)


def visible_files():
    query = UploadFile.query
    return query if g.review_all else query.filter_by(reg_name=g.user.id)


@reports.get("/xml_upload_content")
def xml_upload_content():
    if g.read_only:
        abort(403)
    return render_template(
        "xml_upload_content.html",
        systems=FORMATS,
        names=PLATFORM_NAMES,
        checklists=checklist_options(),
    )


@reports.get("/reports/template/<kind>")
def report_template(kind):
    if g.read_only:
        abort(403)
    if kind not in {"csv", "xlsx"}:
        abort(404)
    return Response(
        template(kind),
        mimetype=XLSX if kind == "xlsx" else "text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="cce-report-template.{kind}"'
        },
    )


@reports.post("/upload_ajax")
def upload_ajax():
    return upload_response()


def upload_response(*, as_json=False):
    checklist_id = None
    if request.form.get("checklist_id"):
        checklist_id = request.form.get("checklist_id", type=int)
        if not checklist_id or not 0 < checklist_id < 2**31:
            abort(400)
        checklist = db.get_or_404(Checklist, checklist_id)
        if checklist.platform != request.form.get("system"):
            abort(400)
    try:
        measured = check_time(request.form.get("checked_at", ""))
    except (ValueError, OverflowError):
        return (
            "실제 점검 일시를 한국 시간으로 확인하세요. 미래 시각은 사용할 수 없습니다.",
            400,
        )
    try:
        files = request.files.getlist("report_file") + request.files.getlist("xml_file")
        if len(files) != 1:
            raise InvalidReportError("한 번에 보고서 파일 하나를 선택하세요.")
        upload = files[0]
        if not as_json and request.form.get("operation") == "preview":
            g.audit_target = "report-preview"
            _, (addresses, rows, _, schema) = prepare_upload(
                upload, request.form.get("system")
            )
            duplicates = len(rows) - len({row.item_id for row in rows})
            return (
                f"형식 확인 완료 · {schema} · IP {len(addresses)}개 · "
                f"점검 {len(rows)}건 · 중복 {duplicates}건 · 아직 등록되지 않았습니다."
            )
        report, addresses, records = save_report(
            upload,
            request.form.get("system"),
            g.user.id,
            current_app.config["UPLOAD_FOLDER"],
            checklist_id,
            measured,
            response_status=201 if as_json else 200,
        )
    except InvalidReportError as error:
        return str(error), 400
    except OSError as error:
        current_app.logger.error("Upload storage failure: %s", type(error).__name__)
        return "파일을 저장할 수 없습니다.", 500
    if as_json:
        return (
            {"id": report.id, "controls_applied": report.controls_applied},
            201,
            {"Location": url_for("api.report_detail", report_id=report.id)},
        )
    return render_results(report, records, addresses)


@reports.get("/records_content")
def records_content():
    page = request.args.get("page", 1, type=int)
    keyword = request.args.get("keyword", "").strip()
    if len(keyword) > 128 or not 1 <= page <= 1000000:
        abort(400)
    asset_id = request.args.get("asset_id", type=int)
    query = visible_files().options(selectinload(UploadFile.ip_addresses))
    if asset_id is not None:
        if not g.review_all or not 0 < asset_id < 2**63:
            abort(403)
        query = query.filter_by(asset_id=asset_id)
    if keyword:
        pattern = f"%{keyword}%"
        filters = [
            UploadFile.reg_name.ilike(pattern),
            UploadFile.systems.ilike(pattern),
        ]
        if not g.mask_assets:
            needle = keyword.casefold()
            ids = [
                row.id
                for row in query.yield_per(128)
                if needle in (row.hostname or "").casefold()
                or any(needle in addr.ip.casefold() for addr in row.ip_addresses)
            ]
            filters.append(UploadFile.id.in_(ids))
        query = query.filter(or_(*filters))
    pagination = query.order_by(
        UploadFile.upload_time.desc(), UploadFile.id.desc()
    ).paginate(page=page, per_page=20, error_out=False)
    return render_template(
        "records_content.html",
        asset_id=asset_id,
        files=pagination.items,
        pagination=pagination,
        keyword=keyword,
    )


@reports.get("/file_detail")
def file_detail():
    file_id = request.args.get("file_id", type=int)
    if not file_id or not 0 < file_id < 2**63:
        abort(400)
    g.audit_target = str(file_id)
    report = visible_files().filter_by(id=file_id).first_or_404()
    records = (
        UploadRecord.query.filter_by(upload_file_id=report.id)
        .order_by(UploadRecord.item_id)
        .all()
    )
    return render_results(report, records, [row.ip for row in report.ip_addresses])


def render_results(report, records, addresses):
    assets = []
    related = {}
    if g.is_admin:
        if report.asset_id and report.checklist_id:
            related = {
                f.item_id: f.id
                for f in Finding.query.filter_by(
                    asset_id=report.asset_id, checklist_id=report.checklist_id
                )
            }
        assets = (
            AssetInfo.query.filter_by(platform=report.systems)
            .order_by(AssetInfo.id)
            .all()
        )
    return render_template(
        "results_content.html",
        report=report,
        results=records,
        ip_addresses=addresses,
        assets=assets,
        related=related,
        controls=evaluate(report, records),
        verdicts=VERDICTS,
        kst=kst,
    )


@reports.post("/reports/<int:report_id>/asset")
@admin_required
def link_asset(report_id):
    if not 0 < report_id < 2**63:
        abort(404)
    write_lock()
    report = db.get_or_404(UploadFile, report_id)
    if report.match_status == "agent":
        abort(409)
    asset_id = request.form.get("asset_id", type=int)
    if asset_id is None or not 0 <= asset_id < 2**63:
        abort(400)
    if asset_id:
        asset = db.get_or_404(AssetInfo, asset_id)
        if asset.platform != report.systems:
            abort(400)
    previous = report.asset_id
    if (
        previous != (asset_id or None)
        and FindingEvent.query.filter_by(report_id=report_id).first()
    ):
        return "조치 근거로 사용 중인 보고서의 자산은 변경할 수 없습니다.", 409
    report.asset_id = asset_id or None
    report.match_status = "manual" if asset_id else "pending"
    detect(report, g.user.id)
    stage_audit(302, f"{report_id}:{previous or 0}->{asset_id}")
    db.session.commit()
    return redirect(url_for("reports.file_detail", file_id=report.id))


def csv_cell(value):
    text = value or ""
    if text.lstrip().startswith(
        ("=", "+", "-", "@", "＝", "＋", "－", "＠")
    ) or text.startswith(("\r", "\n", "\t")):
        return "'" + text
    return text


@reports.post("/reports/<int:report_id>/export/<kind>")
def export_report(report_id, kind):
    if kind not in ("xlsx", "pdf") or not 0 < report_id < 2**63:
        abort(404)
    g.audit_target = f"{report_id}:{kind}"
    report = visible_files().filter_by(id=report_id).first_or_404()
    records = (
        UploadRecord.query.filter_by(upload_file_id=report_id)
        .order_by(UploadRecord.item_id, UploadRecord.id)
        .all()
    )
    content = (
        excel_report(report, records) if kind == "xlsx" else pdf_report(report, records)
    )
    stage_audit(200, g.audit_target)
    db.session.commit()
    return Response(
        content,
        mimetype=XLSX if kind == "xlsx" else "application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="cce_{report.id}.{kind}"'
        },
    )


@reports.post("/reports/<int:report_id>/csv")
def export_csv(report_id):
    if not 0 < report_id < 2**63:
        abort(404)
    g.audit_target = str(report_id)
    report = visible_files().filter_by(id=report_id).first_or_404()
    buf = StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(["항목 ID", "결과", "설명", "상세 데이터"])
    for row in UploadRecord.query.filter_by(upload_file_id=report.id).order_by(
        UploadRecord.item_id
    ):
        writer.writerow(
            [
                csv_cell(value)
                for value in (row.item_id, row.result, row.comment, row.data)
            ]
        )
    stage_audit(200, str(report.id))
    db.session.commit()
    return Response(
        "\ufeff" + buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="cce_{report.id}.csv"'},
    )


@reports.route("/checklists", methods=["GET", "POST"])
@admin_required
def checklists():
    if request.method == "POST":
        platform = request.form.get("platform")
        name = request.form.get("name", "").strip()
        version = request.form.get("version", "").strip()
        if (
            platform not in FORMATS
            or not 1 <= len(name) <= 80
            or not 1 <= len(version) <= 32
        ):
            abort(400)
        row = Checklist(platform=platform, name=name, version=version)
        db.session.add(row)
        try:
            db.session.flush()
            stage_audit(302, str(row.id))
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return "이미 등록된 점검 기준 버전입니다.", 409
        return redirect(url_for("reports.checklists"))
    return render_template(
        "checklists.html",
        systems=FORMATS,
        names=PLATFORM_NAMES,
        checklists=checklist_options(),
    )


def checklist_options():
    return Checklist.query.order_by(
        Checklist.platform, Checklist.name, Checklist.id.desc()
    ).all()
