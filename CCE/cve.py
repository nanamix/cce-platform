"""Public NVD metadata. Fetch outside the write transaction, publish atomically.

공개 NVD 메타데이터를 쓰기 트랜잭션 밖에서 조회한 뒤 한 번에 반영한다."""

import json
import os
import re
import ssl
import time
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException, HTTPSConnection
from tempfile import TemporaryFile
from urllib.parse import urlencode

import click
from flask import Blueprint, abort, render_template, request
from flask.cli import with_appcontext
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from .cve_alerts import queue_changes
from .database import check_ready, write_lock
from .models import CVE, CVESync, PatchRequest, db
from .remediation import kst, now_utc
from .security import audit_event

catalog = Blueprint("catalog", __name__)
IDENTIFIER = re.compile(r"CVE-[0-9]{4}-[0-9]{4,27}")
LEVELS = {
    "critical": "긴급",
    "high": "높음",
    "medium": "중간",
    "low": "낮음",
    "none": "없음",
    "unknown": "미평가",
    "rejected": "철회",
}
LIMIT = 64 * 1024 * 1024
PAGE_SIZE = 500


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    return stamp.astimezone(UTC).replace(tzinfo=None) if stamp.tzinfo else stamp


def score_fields(metrics):
    for suffix in ("V40", "V31", "V30", "V2"):
        scores = metrics.get("cvssMetric" + suffix, [])
        if not scores:
            continue
        primary = next((s for s in scores if s.get("type") == "Primary"), scores[0])
        data = primary["cvssData"]
        version = data["version"]
        score = data["baseScore"]
        if (
            version not in ("4.0", "3.1", "3.0", "2.0")
            or type(score) not in (int, float)
            or not 0 <= score <= 10
        ):
            raise ValueError
        level = data.get("baseSeverity") or primary.get("baseSeverity") or "unknown"
        level = level.lower()
        if level not in LEVELS or level == "rejected":
            raise ValueError
        return version, round(score * 10), level
    return None, None, "unknown"


def normalize(item):
    value = item["cve"]
    name = value["id"]
    status = value["vulnStatus"]
    if not IDENTIFIER.fullmatch(name) or not re.fullmatch(r"[a-zA-Z -]{1,48}", status):
        raise ValueError
    cvss, score, severity = None, None, "rejected"
    kev = None
    if status.lower() != "rejected":
        cvss, score, severity = score_fields(value.get("metrics", {}))
        if value.get("cisaExploitAdd"):
            kev = date.fromisoformat(value["cisaExploitAdd"])
    return {
        "id": name,
        "status": status,
        "published": timestamp(value["published"]),
        "modified": timestamp(value["lastModified"]),
        "cvss": cvss,
        "score": score,
        "severity": severity,
        "kev": kev,
    }


def fetch(start, end, offset):
    params = urlencode(
        {
            "lastModStartDate": start.isoformat(timespec="milliseconds") + "Z",
            "lastModEndDate": end.isoformat(timespec="milliseconds") + "Z",
            "startIndex": offset,
            "resultsPerPage": PAGE_SIZE,
        }
    )
    headers = {"Accept": "application/json", "User-Agent": "CCE-Platform/1.0"}
    if key := os.environ.get("CCE_NVD_API_KEY"):
        headers["apiKey"] = key
    conn = HTTPSConnection(
        "services.nvd.nist.gov", timeout=45, context=ssl.create_default_context()
    )
    try:
        conn.request("GET", "/rest/json/cves/2.0?" + params, headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise click.ClickException(
                f"NVD HTTP {response.status}. 마지막 성공 시점은 유지됩니다."
            )
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError
        return json.loads(data)
    finally:
        conn.close()


def changes(start, end):
    first = True
    while start < end:
        stop = min(end, start + timedelta(days=119))
        total = None
        offset = 0
        seen = set()
        while total is None or offset < total:
            if not first:
                time.sleep(6 if os.environ.get("CCE_NVD_API_KEY") else 13)
            first = False
            result = fetch(start, stop, offset)
            items = result["vulnerabilities"]
            count = result["totalResults"]
            if (
                type(count) is not int
                or count < 0
                or type(result["startIndex"]) is not int
                or result["startIndex"] != offset
                or not isinstance(items, list)
                or len(items) > PAGE_SIZE
                or offset + len(items) > count
                or (not items and count)
                or (total is not None and total != count)
            ):
                raise ValueError
            total = count
            for item in items:
                row = normalize(item)
                if row["id"] in seen or not start <= row["modified"] <= stop:
                    raise ValueError
                seen.add(row["id"])
                yield row
            offset += len(items)
        start = stop


def checkpoint():
    state = db.session.get(CVESync, "nvd")
    return (state.since, state.through) if state else None


def apply_batch(rows, before):
    raised, lowered, revised = [], [], []
    current = {
        item.id: item
        for item in db.session.scalars(select(CVE).where(CVE.id.in_(list(rows))))
    }
    added = updated = 0
    for name, values in rows.items():
        previous = current.get(name)
        if previous and values["modified"] < previous.modified:
            continue
        critical = values["severity"] == "critical"
        if previous and previous.severity == "critical" and not critical:
            lowered.append(name)
        if (
            before
            and critical
            and (not previous or previous.severity != "critical")
            and values["modified"] >= before[1] - timedelta(hours=2)
        ):
            raised.append((name, values["modified"]))
        if previous is None:
            db.session.add(CVE(**values))
            added += 1
        elif any(getattr(previous, k) != v for k, v in values.items()):
            revised.append(name)
            for key, value in values.items():
                setattr(previous, key, value)
            updated += 1
    db.session.flush()
    if revised:
        # Do not carry exceptions or a partial decision across risk changes.
        # 위험도가 바뀌면 이전 예외나 미완료 결정을 승계하지 않는다.
        db.session.execute(
            update(PatchRequest)
            .where(
                PatchRequest.cve_id.in_(revised),
                PatchRequest.state == "pending",
                PatchRequest.first_approver.is_not(None)
                | PatchRequest.deferred_until.is_not(None),
            )
            .values(
                first_approver=None,
                deferred_until=None,
                version=PatchRequest.version + 1,
                updated=now_utc(),
            )
        )
    queue_changes(raised, lowered)
    return added, updated


def synchronize(since):
    if not check_ready():
        raise click.ClickException("스키마를 먼저 업그레이드하세요.")
    before = checkpoint()
    db.session.rollback()
    end = now_utc().replace(microsecond=0)
    start = before[1] - timedelta(hours=2) if before else end - timedelta(days=30)
    if since is not None:
        if not datetime(1999, 1, 1) <= since < end:
            raise click.UsageError(
                "수집 시작일은 1999년 이후의 과거 UTC 날짜로 지정하세요."
            )
        start = min(start, since) if before else since
    if before and end <= before[1]:
        raise click.ClickException("동기화 기준 시각을 확인하세요.")
    added = updated = 0
    with TemporaryFile(mode="w+t", encoding="utf-8") as staging:
        for row in changes(start, end):
            staging.write(json.dumps(row, default=str) + "\n")
        staging.seek(0)
        write_lock()
        if checkpoint() != before:
            raise click.ClickException("다른 동기화가 완료되어 중단했습니다.")
        rows = {}
        for line in staging:
            row = json.loads(line)
            for column in ("published", "modified"):
                row[column] = timestamp(row[column])
            if row["kev"]:
                row["kev"] = date.fromisoformat(row["kev"])
            rows[row["id"]] = row
            if len(rows) >= 250:
                new, changed = apply_batch(rows, before)
                added += new
                updated += changed
                rows.clear()
        if rows:
            new, changed = apply_batch(rows, before)
            added += new
            updated += changed
        earliest = min(before[0], start) if before else start
        db.session.merge(
            CVESync(id="nvd", since=earliest, through=end, completed=now_utc())
        )
        db.session.add(audit_event("cve_sync", 200, f"added={added} updated={updated}"))
        db.session.commit()
    click.echo(f"added={added} updated={updated} through={end.isoformat()}Z")


@click.command("cve-sync")
@click.option(
    "--since",
    type=click.DateTime(formats=["%Y-%m-%d"]),
    help="최초 수집 또는 과거 보충 시작일(UTC)",
)
@click.option(
    "--every-hours", type=click.IntRange(2, 8760), help="최초 동기화 완료 후 반복 간격"
)
@with_appcontext
def sync_cves(since, every_hours):
    while True:
        try:
            synchronize(since)
        except (
            OSError,
            HTTPException,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            SQLAlchemyError,
            RecursionError,
            OverflowError,
        ) as exc:
            raise click.ClickException(
                f"NVD 응답과 DB 상태를 확인하세요. ({type(exc).__name__})"
            ) from None
        finally:
            db.session.remove()
        if not every_hours:
            return
        since = None
        time.sleep(every_hours * 3600)


@catalog.get("/cves")
def list_cves():
    name = request.args.get("id", "").strip().upper()
    level = request.args.get("severity", "")
    kev = request.args.get("kev", "")
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        abort(400)
    if (
        (name and not IDENTIFIER.fullmatch(name))
        or (level and level not in LEVELS)
        or kev not in ("", "1")
        or not 1 <= page <= 1000000
    ):
        abort(400)
    query = CVE.query
    if name:
        query = query.filter_by(id=name)
    if level:
        query = query.filter_by(severity=level)
    if kev:
        query = query.filter(CVE.kev.is_not(None))
    pagination = query.order_by(CVE.modified.desc(), CVE.id).paginate(
        page=page, per_page=30, error_out=False
    )
    state = db.session.get(CVESync, "nvd")
    return render_template(
        "cves.html",
        pagination=pagination,
        levels=LEVELS,
        level=level,
        name=name,
        kev=kev,
        kst=kst,
        state=state,
        stale=state and state.through < now_utc() - timedelta(hours=24),
    )
