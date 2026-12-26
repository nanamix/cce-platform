"""Explicit, one-way export of an approved patch to an operator-selected project.

승인된 패치를 운영자가 선택한 프로젝트로 명시적으로 단방향 전송한다."""

import base64
import json
import os
import re
import ssl
from datetime import timedelta
from http.client import HTTPException, HTTPSConnection

import click
from flask.cli import with_appcontext
from sqlalchemy.exc import SQLAlchemyError

from .database import check_ready, write_lock
from .models import PatchIssue, PatchRequest, db
from .remediation import now_utc
from .security import audit_event

GITHUB = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
JIRA = re.compile(
    r"([a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.atlassian\.net)/([A-Z][A-Z0-9]{1,15})"
)
STATES = {
    "sending": "전송 중",
    "unknown": "결과 확인 필요",
    "failed": "요청 거절",
    "linked": "연결됨",
}


def valid_destination(provider, destination):
    if provider == "github":
        return GITHUB.fullmatch(destination) and destination.split("/")[1] not in (
            ".",
            "..",
        )
    return provider == "jira" and JIRA.fullmatch(destination)


def issue_url(provider, destination, reference):
    if not reference or not valid_destination(provider, destination):
        return None
    if provider == "github" and re.fullmatch(r"[1-9][0-9]{0,18}", reference):
        return f"https://github.com/{destination}/issues/{reference}"
    if provider == "jira":
        host, project = destination.split("/")
        if re.fullmatch(project + r"-[1-9][0-9]{0,17}", reference):
            return f"https://{host}/browse/{reference}"
    return None


def connection_settings(provider, destination, title):
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "CCE-Platform/1.0",
    }
    if provider == "github":
        host = "api.github.com"
        path = f"/repos/{destination}/issues"
        payload = {"title": title}
        token = os.environ.get("CCE_GITHUB_ISSUES_TOKEN", "")
        headers["Authorization"] = "Bearer " + token
    else:
        host, project = destination.split("/")
        path = "/rest/api/3/issue"
        email = os.environ.get("CCE_JIRA_EMAIL", "")
        issue_type = os.environ.get("CCE_JIRA_ISSUE_TYPE_ID", "")
        if not re.fullmatch(r"[^\s@:]+@[^\s@:]+", email) or not re.fullmatch(
            r"[1-9][0-9]{0,17}", issue_type
        ):
            raise click.ClickException("Jira 이메일과 이슈 유형 ID를 확인하세요.")
        token = os.environ.get("CCE_JIRA_API_TOKEN", "")
        basic = base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
        headers["Authorization"] = "Basic " + basic
        payload = {
            "fields": {
                "project": {"key": project},
                "issuetype": {"id": issue_type},
                "summary": title,
            }
        }
    if not re.fullmatch(r"[!-~]{1,4096}", token):
        raise click.ClickException("전송 전용 API 토큰을 확인하세요.")
    return host, path, headers, json.dumps(payload).encode()


def publish(provider, destination, settings):
    host, path, headers, body = settings
    conn = HTTPSConnection(host, timeout=15, context=ssl.create_default_context())
    try:
        conn.request("POST", path, body=body, headers=headers)
        response = conn.getresponse()
        if response.status in (400, 401, 403, 404, 410, 422, 429):
            return "failed", None
        if response.status == 201:
            raw = response.read(65537)
            if len(raw) <= 65536:
                data = json.loads(raw)
                ref = (
                    data.get("number" if provider == "github" else "key")
                    if isinstance(data, dict)
                    else None
                )
                if issue_url(provider, destination, str(ref)):
                    return "linked", str(ref)
    except (HTTPException, OSError, ValueError, RecursionError):
        pass
    finally:
        conn.close()
    return "unknown", None


def record(row, state, reference=None):
    row.updated = now_utc()
    row.reference = reference
    row.state = state
    db.session.add(row)
    status = {"sending": 202, "linked": 201, "failed": 400, "unknown": 502}[state]
    db.session.add(
        audit_event("patch_issue", status, f"{row.request_id}:{row.provider}:{state}")
    )
    db.session.commit()


def export(request_id, provider, destination, send, link):
    if not valid_destination(provider, destination):
        raise click.UsageError(
            "대상은 GitHub 소유자/저장소 또는 Jira 사이트.atlassian.net/프로젝트키 형식입니다."
        )
    if send and link is not None:
        raise click.UsageError("--send와 --link 중 하나만 사용하세요.")
    if send or link is not None:
        write_lock()
    if not check_ready():
        raise click.ClickException("DB 업그레이드가 필요합니다.")
    request = db.session.get(PatchRequest, request_id)
    if not request:
        raise click.ClickException("패치 요청을 찾을 수 없습니다.")
    row = db.session.get(PatchIssue, (request_id, provider))
    if row and (row.destination != destination or row.state == "linked"):
        raise click.ClickException("이미 연결되었거나 기존 대상이 다릅니다.")
    if link is not None:
        if (
            not row
            or not issue_url(provider, destination, link)
            or (
                row.state == "sending"
                and row.updated > now_utc() - timedelta(minutes=10)
            )
        ):
            raise click.ClickException(
                "기존 전송 기록, 이슈 번호와 전송 시각을 확인하세요."
            )
        record(row, "linked", link)
        click.echo("기존 이슈 연결 완료")
        return
    if row and row.state != "failed":
        raise click.ClickException(
            "이전 전송 결과를 확인하고 생성된 이슈를 --link로 연결하세요."
        )
    cve = request.cve
    if (
        request.state != "approved"
        or not request.active
        or cve.severity == "rejected"
        or cve.modified != request.reviewed_revision
    ):
        raise click.ClickException(
            "최신 CVE 기준으로 승인된 패치만 전송할 수 있습니다."
        )
    title = f"[CCE-{request.id}] {cve.priority} {cve.id} patch"
    if not send:
        click.echo(f"미리보기 · {provider} {destination} · {title}")
        return
    settings = connection_settings(provider, destination, title)
    # Commit the unique reservation before network I/O.
    # 네트워크 요청 전에 고유 예약을 커밋한다.
    # A lost response must not trigger a duplicate issue.
    # 응답이 유실돼도 다른 작업자가 같은 이슈를 생성하지 않도록 한다.
    row = row or PatchIssue(
        request_id=request_id, provider=provider, destination=destination
    )
    record(row, "sending")
    db.session.remove()
    state, reference = publish(provider, destination, settings)
    write_lock()
    row = db.session.get(PatchIssue, (request_id, provider))
    if not row or row.state != "sending" or row.destination != destination:
        raise click.ClickException(
            "이슈 전송 상태가 변경되었습니다. 재전송 전에 대상 이슈와 연결 이력을 대조하세요."
        )
    record(row, state, reference)
    if state != "linked":
        raise click.ClickException(STATES[state] + " · 전송 대상을 확인하세요.")
    click.echo(issue_url(provider, destination, reference))


@click.command("patch-issue")
@click.option("--request-id", required=True, type=click.IntRange(1, 2**31 - 1))
@click.option("--provider", required=True, type=click.Choice(["jira", "github"]))
@click.option(
    "--destination", required=True, help="owner/repo 또는 site.atlassian.net/KEY"
)
@click.option("--send", is_flag=True, help="외부 이슈 생성. 기본 동작은 미리보기")
@click.option("--link", help="결과 확인 후 기존 이슈 번호 또는 키만 연결")
@with_appcontext
def patch_issue(request_id, provider, destination, send, link):
    try:
        export(request_id, provider, destination, send, link)
    except SQLAlchemyError:
        raise click.ClickException(
            "DB 기록 실패. 재시도 전 외부 이슈 생성 여부를 확인하세요."
        ) from None
    finally:
        db.session.remove()
