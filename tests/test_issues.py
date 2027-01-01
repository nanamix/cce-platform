import json
import secrets
from datetime import timedelta
from unittest.mock import patch

import pytest

from CCE.models import CVE, AuditEvent, PatchIssue, db

from .test_patches import NAME
from .test_patches import people as people


@pytest.fixture
def approved(people):
    session, send = people
    assert send("owner").status_code == 302
    assert send("admin", "approve", 1).status_code == 302
    return session


def invoke(app, *args, provider="github", destination="example/queue"):
    return app.test_cli_runner().invoke(
        args=[
            "patch-issue",
            "--request-id",
            "1",
            "--provider",
            provider,
            "--destination",
            destination,
            *args,
        ]
    )


@pytest.mark.parametrize(
    "provider,destination,host,path,response,ref",
    [
        (
            "github",
            "example/queue",
            "api.github.com",
            "/repos/example/queue/issues",
            {"number": 23},
            "23",
        ),
        (
            "jira",
            "example.atlassian.net/SEC",
            "example.atlassian.net",
            "/rest/api/3/issue",
            {"key": "SEC-12"},
            "SEC-12",
        ),
    ],
)
def test_issue_creation(
    app, approved, monkeypatch, provider, destination, host, path, response, ref
):
    key = secrets.token_urlsafe(24)
    monkeypatch.setenv("CCE_GITHUB_ISSUES_TOKEN", key)
    monkeypatch.setenv("CCE_JIRA_EMAIL", "operator@example.invalid")
    monkeypatch.setenv("CCE_JIRA_API_TOKEN", key)
    monkeypatch.setenv("CCE_JIRA_ISSUE_TYPE_ID", "10002")

    def run(*args):
        return invoke(app, *args, provider=provider, destination=destination)

    with patch("CCE.issues.HTTPSConnection") as http:
        conn = http.return_value
        conn.getresponse.return_value.status = 201
        conn.getresponse.return_value.read.return_value = json.dumps(response).encode()
        preview = run()
        assert (
            preview.exit_code == 0
            and "미리보기" in preview.output
            and key not in preview.output
        )
        http.assert_not_called()
        with app.app_context():
            assert PatchIssue.query.count() == 0
        result = run("--send")
        assert (
            result.exit_code == 0 and ref in result.output and key not in result.output
        )
        assert run("--send").exit_code == 1
        assert http.call_args.args[0] == host
        assert conn.request.call_count == 1 and conn.request.call_args.args == (
            "POST",
            path,
        )
        payload = json.loads(conn.request.call_args.kwargs["body"])
        title = f"[CCE-1] P2 {NAME} patch"
        assert payload == (
            {"title": title}
            if provider == "github"
            else {
                "fields": {
                    "project": {"key": "SEC"},
                    "issuetype": {"id": "10002"},
                    "summary": title,
                }
            }
        )
        conn.close.assert_called_once()
    with app.app_context():
        assert PatchIssue.query.one().reference == ref
        assert AuditEvent.query.filter_by(action="patch_issue", status=201).count() == 1
    assert result.output.strip() in approved("owner")[0].get("/patches/1").text
    assert approved("other")[0].get("/patches/1").status_code == 404


def test_ambiguous_response_requires_reconciliation(app, approved, monkeypatch):
    monkeypatch.setenv("CCE_GITHUB_ISSUES_TOKEN", secrets.token_urlsafe())
    with patch("CCE.issues.HTTPSConnection") as http:
        conn = http.return_value
        conn.getresponse.side_effect = TimeoutError("sensitive upstream")
        result = invoke(app, "--send")
        assert result.exit_code == 1 and "sensitive" not in result.output
        assert invoke(app, "--send").exit_code == 1
        assert invoke(app, "--link", "31", destination="other/queue").exit_code == 1
        assert invoke(app, "--link", "../31").exit_code == 1
        assert invoke(app, "--link", "31").exit_code == 0
        assert invoke(app, "--send").exit_code == 1
        assert conn.request.call_count == 1


def test_rejection_and_redirect(app, approved, monkeypatch):
    monkeypatch.setenv("CCE_GITHUB_ISSUES_TOKEN", secrets.token_urlsafe())
    with patch("CCE.issues.HTTPSConnection") as http:
        conn = http.return_value
        conn.getresponse.return_value.status = 403
        assert invoke(app, "--send").exit_code == 1
        conn.getresponse.return_value.status = 307
        assert invoke(app, "--send").exit_code == 1
        assert invoke(app, "--send").exit_code == 1
        assert conn.request.call_count == 2
    with app.app_context():
        assert PatchIssue.query.one().state == "unknown"


def test_issue_approval_and_target_validation(app, people, monkeypatch):
    _, send = people
    assert send("owner").status_code == 302
    with patch("CCE.issues.HTTPSConnection") as http:
        assert invoke(app, "--send").exit_code == 1
        assert send("admin", "approve", 1).status_code == 302
        for provider, destination in (
            ("github", "example/.."),
            ("github", "https://invalid/queue"),
            ("jira", "valid.atlassian.net.example.org/ABC"),
            ("jira", "bad@valid.atlassian.net/ABC"),
        ):
            assert (
                invoke(
                    app, "--send", provider=provider, destination=destination
                ).exit_code
                == 2
            )
        monkeypatch.delenv("CCE_GITHUB_ISSUES_TOKEN", raising=False)
        assert invoke(app, "--send").exit_code == 1
        monkeypatch.setenv("CCE_GITHUB_ISSUES_TOKEN", secrets.token_urlsafe())
        with app.app_context():
            row = db.session.get(CVE, NAME)
            row.modified += timedelta(days=1)
            db.session.commit()
        assert invoke(app, "--send").exit_code == 1
        http.assert_not_called()
    with app.app_context():
        assert PatchIssue.query.count() == 0


def test_jira_digest_is_aggregate_only(app, approved):
    runner = app.test_cli_runner()
    args = ["notify", "--include-jira", "--channel", "slack"]
    with patch("CCE.notifications.webhook") as webhook:
        preview = runner.invoke(args=args)
        assert preview.exit_code == 0 and "미연결 1건" in preview.output
        assert NAME not in preview.output
        webhook.assert_not_called()
        assert runner.invoke(args=[*args, "--send"]).exit_code == 0
        webhook.assert_called_once()
        assert "미연결 1건" in webhook.call_args.args[1]
