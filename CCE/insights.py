"""Role-scoped lookups and aggregate-only monitoring."""

import hmac
from datetime import UTC

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    g,
    render_template,
    request,
    url_for,
)
from sqlalchemy import or_, select

from . import findings, patches
from .models import (
    CVE,
    AssetInfo,
    CVESync,
    Finding,
    FindingEvent,
    InstalledRelease,
    PatchEvent,
    PatchRequest,
    UploadFile,
    db,
)
from .remediation import today
from .reports import visible_files

insights = Blueprint("insights", __name__)
LIMIT = 10


def matches(q, *columns):
    return or_(*(column.icontains(q, autoescape=True) for column in columns))


def results(q):
    if g.asset_writer:
        assets = AssetInfo.query.filter(
            matches(q, AssetInfo.hostname, AssetInfo.ip_address, AssetInfo.platform)
        )
        yield (
            "자산",
            [
                (
                    f"#{a.id} · {a.hostname or a.ip_address} · {a.platform}",
                    url_for("reviews.releases", asset_id=a.id),
                )
                for a in assets.order_by(AssetInfo.id.desc()).limit(LIMIT)
            ],
        )
        products = InstalledRelease.query.filter(matches(q, InstalledRelease.product))
        yield (
            "설치 제품 · SBOM",
            [
                (
                    f"#{r.asset_id} · {r.product}",
                    url_for("reviews.releases", asset_id=r.asset_id),
                )
                for r in products.order_by(
                    InstalledRelease.product, InstalledRelease.asset_id
                ).limit(LIMIT)
            ],
        )
    files = visible_files().filter(matches(q, UploadFile.hostname, UploadFile.systems))
    yield (
        "점검 보고서",
        [
            (
                f"#{r.id} · {r.hostname or r.systems or '점검'}",
                url_for("reports.file_detail", file_id=r.id),
            )
            for r in files.order_by(UploadFile.id.desc()).limit(LIMIT)
        ],
    )
    cves = CVE.query.filter(matches(q, CVE.id))
    yield (
        "CVE",
        [
            (f"{c.id} · {c.severity}", url_for("catalog.list_cves", id=c.id))
            for c in cves.order_by(CVE.id.desc()).limit(LIMIT)
        ],
    )
    events = select(FindingEvent.finding_id).where(matches(q, FindingEvent.action))
    rows = findings.visible().filter(
        or_(
            matches(q, Finding.item_id, Finding.assignee, Finding.state),
            Finding.id.in_(events),
        )
    )
    yield (
        "조치 이력",
        [
            (
                f"#{r.id} · {r.item_id} · {r.state}",
                url_for("findings.finding_detail", finding_id=r.id),
            )
            for r in rows.order_by(Finding.id.desc()).limit(LIMIT)
        ],
    )
    if g.review_all or g.asset_writer:
        changes = select(PatchEvent.request_id).where(matches(q, PatchEvent.action))
        requests = patches.visible().filter(
            or_(
                matches(q, PatchRequest.cve_id, PatchRequest.state),
                PatchRequest.id.in_(changes),
            )
        )
        yield (
            "보안 패치",
            [
                (
                    f"#{r.id} · {r.cve_id} · {patches.STATES[r.display_state(today())]}",
                    url_for("patches.patch_detail", request_id=r.id),
                )
                for r in requests.order_by(PatchRequest.id.desc()).limit(LIMIT)
            ],
        )


@insights.get("/search")
def unified_search():
    q = request.args.get("q", "").strip()
    if len(q) > 100 or any(ord(c) < 32 for c in q):
        abort(400)
    return render_template(
        "search.html", q=q, groups=results(q) if q else (), limit=LIMIT
    )


def gauges():
    day = today()
    active = Finding.query.filter(
        findings.effective_state(day).notin_(("closed", "exception"))
    )
    yield "assets", "Registered assets", AssetInfo.query.count()
    yield (
        "findings_active",
        "Open findings including expired exceptions",
        active.count(),
    )
    yield (
        "findings_overdue",
        "Open findings past their due date",
        active.filter(Finding.due < day).count(),
    )
    yield (
        "patches_pending",
        "Patch requests awaiting approval",
        PatchRequest.query.filter(PatchRequest.awaiting(day)).count(),
    )
    yield (
        "cves_critical",
        "Critical entries in the local CVE catalog",
        CVE.query.filter_by(severity="critical").count(),
    )
    sync = db.session.get(CVESync, "nvd")
    yield (
        "nvd_through_timestamp_seconds",
        "End of the last NVD sync window or zero before first sync",
        int(sync.through.replace(tzinfo=UTC).timestamp()) if sync else 0,
    )


@insights.get("/metrics")
def metrics():
    credential = current_app.config.get("METRICS_TOKEN")
    if not credential:
        abort(404)
    if not request.is_secure:
        abort(400)
    scheme, _, supplied = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        supplied.encode(), credential.encode()
    ):
        return Response(status=401, headers={"WWW-Authenticate": "Bearer"})
    body = "".join(
        f"# HELP cce_{name} {help_text}\n# TYPE cce_{name} gauge\ncce_{name} {value}\n"
        for name, help_text, value in gauges()
    )
    return Response(body, content_type="text/plain; version=0.0.4; charset=utf-8")
