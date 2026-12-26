"""Compare operator-entered releases with reviewed vendor notices locally.

운영자가 입력한 릴리스와 검토한 공급사 공지를 로컬에서 대조한다."""

from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from sqlalchemy import and_

from .cve import IDENTIFIER, LEVELS
from .models import CVE, AdvisoryRelease, AssetInfo, InstalledRelease, PatchRequest, db
from .patches import authorize
from .remediation import kst
from .sbom import MAX_BYTES, MAX_COMPONENTS, normalize_product, preview
from .security import stage_audit

reviews = Blueprint("reviews", __name__)


def releases_from(text, limit=100):
    lines = text.strip().splitlines()
    if not 1 <= len(lines) <= limit:
        raise ValueError
    return {normalize_product(line.strip()) for line in lines}


@reviews.route("/releases", methods=["GET", "POST"])
def releases():
    authorize()
    cve_id = request.args.get("cve_id", "")
    asset_id = request.args.get("asset_id", "")
    if bool(cve_id) == bool(asset_id):
        abort(400)
    asset = cve = None
    if cve_id:
        if not IDENTIFIER.fullmatch(cve_id):
            abort(400)
        cve = db.get_or_404(CVE, cve_id)
        model, key = AdvisoryRelease, {"cve_id": cve.id}
    else:
        if not g.asset_writer:
            abort(403)
        if (
            not asset_id.isascii()
            or not asset_id.isdecimal()
            or len(asset_id) > 10
            or not 0 < int(asset_id) < 2**31
        ):
            abort(400)
        asset = db.get_or_404(AssetInfo, int(asset_id))
        model, key = InstalledRelease, {"asset_id": asset.id}
    query = model.query.filter_by(**key)
    if request.method == "POST":
        if cve and not g.is_admin:
            abort(403)
        action = request.form.get("action")
        if asset and action == "preview":
            upload = request.files.get("sbom")
            if not upload:
                abort(400)
            try:
                label, products, skipped, duplicates = preview(
                    upload.read(MAX_BYTES + 1)
                )
            except (ValueError, RecursionError):
                return (
                    "지원하는 SBOM JSON인지 확인하세요. 최대 2 MiB, 구성 요소 1,000개까지 허용합니다.",
                    400,
                )
            existing = set(
                db.session.scalars(
                    db.select(InstalledRelease.product).filter_by(asset_id=asset.id)
                )
            )
            additions = [p for p in products if p not in existing]
            stage_audit(200, f"{asset.id}:preview:{label}:{len(additions)}")
            db.session.commit()
            return render_template(
                "sbom_preview.html",
                asset=asset,
                label=label,
                products=additions,
                skipped=skipped,
                duplicates=duplicates,
                existing=len(products) - len(additions),
            )
        if action not in ("add", "remove") and not (asset and action == "merge"):
            abort(400)
        if cve and (
            request.form.get("revision") != cve.modified.isoformat()
            or (action == "add" and cve.severity == "rejected")
        ):
            return "CVE가 변경되었거나 철회되었습니다. 다시 조회하세요.", 409
        limit = MAX_COMPONENTS if action == "merge" else 100
        try:
            products = releases_from(request.form.get("products", ""), limit)
        except ValueError:
            return (
                f"공급사/제품@버전 형식으로 한 줄에 하나씩 최대 {limit}개를 입력하세요.",
                400,
            )
        if action == "merge":
            existing = {r.product: r for r in query}
        else:
            existing = {r.product: r for r in query.filter(model.product.in_(products))}
        for product in products:
            row = existing.get(product)
            if action == "remove":
                if row:
                    db.session.delete(row)
            else:
                if not row:
                    row = model(product=product, **key)
                    db.session.add(row)
                if cve:
                    row.revision = cve.modified
        count = len(products - existing.keys()) if action == "merge" else len(products)
        stage_audit(302, f"{cve_id or asset.id}:{action}:{count}")
        db.session.commit()
        return redirect(url_for("reviews.releases", **key))
    return render_template(
        "releases.html",
        asset=asset,
        cve=cve,
        rows=query.order_by(model.product).all(),
        key=key,
        kst=kst,
    )


def matched():
    return (
        db.session.query(InstalledRelease, CVE, AdvisoryRelease.revision)
        .select_from(InstalledRelease)
        .join(AdvisoryRelease, InstalledRelease.product == AdvisoryRelease.product)
        .join(CVE, AdvisoryRelease.cve_id == CVE.id)
        .filter(CVE.severity != "rejected")
    )


@reviews.get("/candidates")
def candidates():
    authorize()
    level = request.args.get("priority", "")
    state = request.args.get("state", "current")
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        abort(400)
    if (
        level not in ("", "P1", "P2", "P3", "P4")
        or state not in ("current", "stale")
        or not 1 <= page <= 1000000
    ):
        abort(400)
    query = matched().filter(
        AdvisoryRelease.revision == CVE.modified
        if state == "current"
        else AdvisoryRelease.revision != CVE.modified
    )
    if level:
        query = query.filter(CVE.priority == level)
    query = query.outerjoin(
        PatchRequest,
        and_(
            PatchRequest.asset_id == InstalledRelease.asset_id,
            PatchRequest.cve_id == CVE.id,
            PatchRequest.active.is_(True),
        ),
    ).add_columns(PatchRequest.id)
    rows = (
        query.order_by(
            CVE.priority,
            CVE.kev.is_(None),
            CVE.score.is_(None),
            CVE.score.desc(),
            CVE.id,
            InstalledRelease.asset_id,
            InstalledRelease.product,
        )
        .limit(26)
        .offset((page - 1) * 25)
        .all()
    )
    return render_template(
        "candidates.html",
        rows=rows[:25],
        more=len(rows) > 25,
        page=page,
        priority=level,
        state=state,
        levels=LEVELS,
    )
