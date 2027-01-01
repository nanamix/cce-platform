"""Role-scoped lookups and aggregate-only monitoring.

역할별 조회와 집계 지표 기반 모니터링."""

import hmac
from datetime import UTC, datetime
from itertools import islice

import click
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
from flask.cli import with_appcontext
from sqlalchemy import or_, select

from . import findings, patches, securityhub
from .auth import admin_required, lock_admin
from .database import check_ready
from .models import (
    CVE,
    AssetInfo,
    CVEAlert,
    CVESync,
    Finding,
    FindingEvent,
    InstalledRelease,
    PatchEvent,
    PatchRequest,
    UploadFile,
    db,
)
from .remediation import KST, today
from .reports import visible_files
from .security import fingerprint, stage_audit

insights = Blueprint("insights", __name__)
LIMIT = 10


def matches(q, *columns):
    return or_(*(column.icontains(q, autoescape=True) for column in columns))


def contains(q, *values):
    return any(q.casefold() in (value or "").casefold() for value in values)


def results(q):
    if g.asset_writer:
        assets = (
            a
            for a in AssetInfo.query.order_by(AssetInfo.id.desc()).yield_per(128)
            if contains(q, a.hostname, a.ip_address, a.platform)
        )
        yield (
            "자산",
            [
                (
                    f"#{a.id} · {a.hostname or a.ip_address} · {a.platform}",
                    url_for("reviews.releases", asset_id=a.id),
                )
                for a in islice(assets, LIMIT)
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
    files = visible_files().order_by(UploadFile.id.desc())
    if g.mask_assets:
        files = files.filter(matches(q, UploadFile.systems)).limit(LIMIT)
    else:
        files = islice(
            (r for r in files.yield_per(128) if contains(q, r.systems, r.hostname)),
            LIMIT,
        )
    yield (
        "점검 보고서",
        [
            (
                f"#{r.id} · {(not g.mask_assets and r.hostname) or r.systems or '점검'}",
                url_for("reports.file_detail", file_id=r.id),
            )
            for r in files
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


def gauges(day):
    summary = findings.finding_summary(Finding.query, day)
    sla = summary["sla"]
    patch = findings.patch_counts(day)
    yield "assets", "Registered assets", AssetInfo.query.count()
    yield (
        "findings_active",
        "Open findings including expired exceptions",
        summary["active"],
    )
    yield (
        "findings_overdue",
        "Open findings past their planned date",
        summary["overdue"],
    )
    yield "findings_critical", "Open critical findings", summary["risks"]["critical"]
    yield "findings_expired", "Expired finding exceptions", summary["counts"]["expired"]
    yield "findings_sla_overdue", "Open findings past SLA", sla["sla_late"]
    yield "findings_sla_today", "Open findings with SLA due today", sla["sla_today"]
    yield (
        "findings_sla_week",
        "Open findings with SLA due in one to seven days",
        sla["sla_week"],
    )
    yield "findings_sla_unset", "Open findings without SLA", sla["sla_unset"]
    yield (
        "patches_pending",
        "Patch requests awaiting approval including expired deferrals",
        patch["pending"],
    )
    yield "patches_expired", "Expired patch deferrals", patch["expired"]
    yield "patches_applied", "Applied patches awaiting verification", patch["applied"]
    yield (
        "alerts_failed",
        "Failed critical CVE deliveries",
        CVEAlert.query.filter_by(state="failed").count(),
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


def snapshot(*, include_security_hub=False):
    scope_id = current_app.config.get("TENANT_ID") or "default"
    version = 1
    extra = []
    if include_security_hub:
        aws_scope, extra = securityhub.collect(
            current_app.config.get("ENV_PREFIX", "CCE_")
        )
        scope_id = f"{scope_id}:securityhub:{aws_scope}"
        version = 2
    captured = datetime.now(KST)
    scope = fingerprint("ops-scope", scope_id)[:32]
    return f"# CCE-OPS/{version} {int(captured.timestamp())} {scope}\n" + "".join(
        f"# HELP cce_{name} {help_text}\n# TYPE cce_{name} gauge\ncce_{name} {value}\n"
        for name, help_text, value in (*gauges(captured.date()), *extra)
    )


@click.command("ops-snapshot")
@click.option(
    "--security-hub",
    is_flag=True,
    help="지정한 AWS 계정과 리전의 Security Hub 심각도별 집계를 포함합니다.",
)
@with_appcontext
def ops_snapshot(security_hub):
    """Export operational aggregates for the current department in Prometheus format.

    현재 부서의 운영 집계를 Prometheus 형식으로 출력합니다."""
    if not check_ready():
        raise click.ClickException(
            "운영 지표를 생성하려면 DB 스키마를 최신 버전으로 업그레이드하세요."
        )
    click.echo(snapshot(include_security_hub=security_hub), nl=False)


@insights.post("/dashboard/ops.prom")
@admin_required
def ops_export():
    lock_admin()
    if not check_ready():
        abort(503)
    body = snapshot()
    stage_audit(200, "cce-ops-v1")
    db.session.commit()
    return Response(
        body,
        mimetype="text/plain",
        headers={"Content-Disposition": "attachment; filename=cce-ops.prom"},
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
    if not check_ready():
        abort(503)
    return Response(snapshot(), content_type="text/plain; version=0.0.4; charset=utf-8")
