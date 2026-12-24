import json
from io import BytesIO

import pytest

from CCE.models import AuditEvent, InstalledRelease
from CCE.sbom import MAX_BYTES, preview

from .test_patches import people as people

URL = "/releases?asset_id=1"
CYCLONE = {
    "bomFormat": "CycloneDX",
    "specVersion": "1.6",
    "components": [
        {
            "name": "widget",
            "group": "Example",
            "version": "1.0",
            "components": [
                {"supplier": {"name": "Example"}, "name": "core", "version": "1.1"},
                {"name": "widget", "group": "example", "version": "1.0"},
            ],
        },
        {"name": "<script>private-note</script>", "version": "1.0"},
    ],
}
SPDX = {
    "spdxVersion": "SPDX-2.3",
    "packages": [
        {"name": "widget", "supplier": "Organization: Example", "versionInfo": "1.0"},
        {"name": "other", "supplier": "NOASSERTION", "versionInfo": "1.2"},
    ],
}


def upload(session, doc, path=URL):
    browser, csrf = session
    return browser.post(
        path,
        data={
            "csrf_token": csrf,
            "action": "preview",
            "sbom": (BytesIO(json.dumps(doc).encode()), "bom.json"),
        },
    )


def test_sbom_review_and_merge(app, people):
    session, _ = people
    owner, csrf = session("owner")
    for name in ("alice", "viewer"):
        assert upload(session(name), CYCLONE).status_code == 403
    assert (
        upload(session("owner"), CYCLONE, "/releases?cve_id=CVE-2099-00001").status_code
        == 403
    )
    response = upload(session("owner"), CYCLONE)
    assert response.status_code == 200
    assert "추가 예정 2건 · 기존 0건 · 중복 1건 · 변환 불가 1건" in response.text
    assert (
        "example/core@1.1\nexample/widget@1.0" in response.text
        and "private-note" not in response.text
    )
    with app.app_context():
        assert InstalledRelease.query.count() == 0
    data = {"csrf_token": csrf, "action": "merge", "products": "example/widget@1.0"}
    for _ in range(2):
        assert owner.post(URL, data=data).status_code == 302
    assert "기존 1건" in upload(session("owner"), SPDX).text
    assert (
        owner.post(URL, data={**data, "products": "new/app@1\ninvalid"}).status_code
        == 400
    )
    with app.app_context():
        assert InstalledRelease.query.one().product == "example/widget@1.0"
        assert AuditEvent.query.filter_by(action="releases", status=302).count() == 2


@pytest.mark.parametrize(
    "raw",
    [
        b"[]",
        b'{"spdxVersion":"SPDX-2.3","packages":[{"name":NaN}]}',
        b"{",
        b'{"components":[],"components":[]}',
        b"x" * (MAX_BYTES + 1),
        json.dumps({**SPDX, "packages": [{}] * 1001}).encode(),
        json.dumps({**CYCLONE, "components": ["bad"]}).encode(),
        json.dumps({**SPDX, "spdxVersion": "SPDX-3.0"}).encode(),
        json.dumps({**CYCLONE, "components": [{"components": "bad"}]}).encode(),
    ],
)
def test_invalid_documents(raw):
    with pytest.raises(ValueError):
        preview(raw)


def test_spdx_and_scope():
    assert preview(json.dumps(SPDX).encode()) == (
        "SPDX-2.3",
        ["example/widget@1.0"],
        1,
        0,
    )
