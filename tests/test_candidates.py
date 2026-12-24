from datetime import timedelta

import pytest

from CCE.models import CVE, AdvisoryRelease, AuditEvent, InstalledRelease, db
from CCE.remediation import now_utc

from .test_patches import NAME
from .test_patches import people as people

PRODUCT = "example/widget@1.0B"
ASSET = "/releases?asset_id=1"
ADVISORY = "/releases?cve_id=" + NAME


def submit(client, path, products=PRODUCT, action="add", revision=""):
    browser, csrf = client
    return browser.post(
        path,
        data={
            "csrf_token": csrf,
            "action": action,
            "revision": revision,
            "products": products,
        },
    )


def test_release_workflow(app, people):
    session, send = people
    owner = session("owner")
    admin = session("admin")
    reviewer = session("viewer")
    with app.app_context():
        rev = db.session.get(CVE, NAME).modified
    for path in (ASSET, ADVISORY, "/candidates"):
        assert session("alice")[0].get(path).status_code == 403
    assert reviewer[0].get(ASSET).status_code == 403
    assert submit(reviewer, ADVISORY).status_code == 403
    assert submit(owner, ADVISORY).status_code == 403
    assert submit(admin, ADVISORY, revision="stale").status_code == 409
    assert admin[0].post(ADVISORY).status_code == 400
    assert submit(admin, ADVISORY, revision=rev.isoformat()).status_code == 302
    assert submit(owner, ASSET, products=PRODUCT.lower()).status_code == 302
    assert NAME not in owner[0].get("/candidates").text
    assert (
        submit(owner, ASSET, products="Example/Widget@1.0B\n" + PRODUCT).status_code
        == 302
    )
    assert submit(owner, ASSET).status_code == 302
    assert PRODUCT in owner[0].get(ASSET).text
    assert PRODUCT in reviewer[0].get(ADVISORY).text
    assert NAME in reviewer[0].get("/candidates?priority=P2").text
    assert "패치 요청 검토" not in reviewer[0].get("/candidates").text
    assert "패치 요청 검토" in owner[0].get("/candidates").text
    assert NAME not in admin[0].get("/candidates?priority=P1").text
    assert (
        'value="1" selected' in owner[0].get("/patches?asset_id=1&cve_id=" + NAME).text
    )
    assert (
        admin[0].post("/asset_info/delete/1", data={"csrf_token": admin[1]}).status_code
        == 409
    )
    assert (
        admin[0]
        .post(
            "/asset_info/edit/1",
            data={
                "csrf_token": admin[1],
                "ip_address": "192.0.2.8",
                "asset_type": "server",
                "platform": "linux",
            },
        )
        .status_code
        == 409
    )
    assert send("owner").status_code == 302
    assert "진행 중" in owner[0].get("/candidates").text
    with app.app_context():
        assert InstalledRelease.query.count() == 2
        assert AdvisoryRelease.query.count() == 1
        assert AuditEvent.query.filter_by(action="releases", status=302).count() == 4
        row = db.session.get(CVE, NAME)
        row.modified = rev + timedelta(seconds=1)
        row.kev = rev.date()
        db.session.commit()
    assert NAME not in owner[0].get("/candidates").text
    assert NAME in owner[0].get("/candidates?state=stale&priority=P1").text
    assert (
        submit(
            admin, ADVISORY, revision=(rev + timedelta(seconds=1)).isoformat()
        ).status_code
        == 302
    )
    assert NAME in owner[0].get("/candidates?priority=P1").text
    with app.app_context():
        db.session.get(CVE, NAME).severity = "rejected"
        db.session.commit()
    assert NAME not in owner[0].get("/candidates").text
    assert submit(owner, ASSET, action="remove").status_code == 302
    assert PRODUCT not in owner[0].get(ASSET).text


def test_priority_order_and_pages(app, people):
    session, _ = people
    now = now_utc()
    with app.app_context():
        db.session.add(InstalledRelease(asset_id=1, product=PRODUCT))
        for i, severity in enumerate(
            ["low", "medium", "unknown", "critical", "high"] + ["low"] * 21
        ):
            identifier = f"CVE-2099-{i + 10:05d}"
            db.session.add(
                CVE(
                    id=identifier,
                    status="Analyzed",
                    published=now,
                    modified=now,
                    severity=severity,
                    kev=now.date() if i == 0 else None,
                )
            )
            db.session.flush()
            db.session.add(
                AdvisoryRelease(cve_id=identifier, product=PRODUCT, revision=now)
            )
        db.session.commit()
    admin, _ = session("admin")
    text = admin.get("/candidates").text
    assert (
        text.index("P1</b>")
        < text.index("P2</b>")
        < text.index("P3</b>")
        < text.index("P4</b>")
    )
    assert text.index("CVE-2099-00010") < text.index("CVE-2099-00013")
    assert "다음" in text and "CVE-2099-00035" in admin.get("/candidates?page=2").text
    for query in ("priority=P9", "state=invalid", "page=0"):
        assert admin.get("/candidates?" + query).status_code == 400


@pytest.mark.parametrize(
    "bad",
    ["bad", "x/y@*", "x/y@>=1.0", "a/b@<img>", "x/y@1\n" * 101, "a/b@1\nmalformed"],
)
def test_atomic_inventory_validation(app, people, bad):
    session, _ = people
    assert submit(session("owner"), ASSET, products=bad).status_code == 400
    with app.app_context():
        assert InstalledRelease.query.count() == 0
