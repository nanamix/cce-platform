import pytest

from CCE.models import AssetInfo, db
from CCE.platforms import ASSET_PLATFORMS
from CCE.upload_processors import FORMATS

from .support import ASSET, login


@pytest.mark.parametrize(
    "address",
    [
        "192.0.2",
        "192.0.2.256",
        "192.0.02.1",
        "192.0.2.1:443",
        "192.0.2.1/24",
        "2001:db8:::1",
        "fe80::1%en0",
        "[2001:db8::1]",
        "host.example",
    ],
)
def test_invalid_asset_address(client, app, address):
    csrf = login(client, "admin")
    for path in ("/asset_info", "/asset_info/edit/1"):
        assert (
            client.post(
                path, data={**ASSET, "csrf_token": csrf, "ip_address": address}
            ).status_code
            == 400
        )
    with app.app_context():
        assert AssetInfo.query.one().ip_address == ASSET["ip_address"]


def test_asset_platform_and_normalization(client, app):
    csrf = login(client, "admin")
    data = {
        **ASSET,
        "csrf_token": csrf,
        "platform": "postgresql",
        "ip_address": " 2001:0DB8:0000::1 ",
    }
    assert client.post("/asset_info", data=data).status_code == 302
    with app.app_context():
        asset = AssetInfo.query.filter_by(platform="postgresql").one()
        assert asset.ip_address == "2001:db8::1"
        path = f"/asset_info/edit/{asset.id}"
    assert "PostgreSQL" in client.get("/asset_info").text
    assert set(FORMATS) <= set(ASSET_PLATFORMS)
    assert 'value="postgresql"' not in client.get("/xml_upload_content").text
    for name in ("", "<bad>", "x" * 21):
        assert (
            client.post(
                path, data={**data, "platform": "__custom__", "custom_platform": name}
            ).status_code
            == 400
        )
    assert (
        client.post(
            path,
            data={**data, "platform": "__custom__", "custom_platform": "사내장비 1"},
        ).status_code
        == 302
    )
    assert 'value="사내장비 1"' in client.get(path).text
    assert (
        client.post(
            path, data={**data, "platform": "__custom__", "custom_platform": "MariaDB"}
        ).status_code
        == 302
    )
    with app.app_context():
        assert db.session.get(AssetInfo, asset.id).platform == "db"
