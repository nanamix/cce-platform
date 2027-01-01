"""Local providers only. Keys and signed responses are generated per test run.

로컬 공급자만 사용하며 실행마다 키와 서명 응답을 새로 생성한다."""

import base64
import hashlib
import json
import re
import secrets
import time
from datetime import timedelta
from html import unescape
from urllib.parse import parse_qs, urlsplit

import jwt
import pyotp
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa

from CCE.models import AuditEvent, SSOIdentity, SSOTicket, Users, db
from CCE.providers import LABELS, configure
from CCE.remediation import now_utc

from .support import SAMPLE, token

BASE = "https://localhost"
TENANT = "11111111-2222-3333-4444-555555555555"
COGNITO = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Example"
ORIGIN = {"base_url": BASE, "headers": {"Referer": BASE + "/"}}


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def enabled(app, monkeypatch):
    monkeypatch.setenv("CCE_SECRET_KEY", app.secret_key)
    monkeypatch.setenv("CCE_SSO_PROVIDERS", ",".join(LABELS))
    monkeypatch.setenv("CCE_SSO_ORIGIN", BASE)
    for name in LABELS:
        monkeypatch.setenv(f"CCE_SSO_{name.upper()}_CLIENT_ID", "app-" + name)
        monkeypatch.setenv(
            f"CCE_SSO_{name.upper()}_CLIENT_SECRET", secrets.token_urlsafe(32)
        )
    monkeypatch.setenv("CCE_SSO_MICROSOFT_TENANT_ID", TENANT)
    monkeypatch.setenv("CCE_SSO_COGNITO_ISSUER", COGNITO)
    monkeypatch.setenv("CCE_SSO_OIDC_ISSUER", "https://id.example.invalid")
    configure(app)
    return app.extensions["sso"]


@pytest.fixture
def provider_flow(enabled, client, signing_key, monkeypatch):
    def begin(name="google", *, link=False, overrides=None, signer=None):
        provider = enabled[name]
        query = {}

        def remote(url, *, form=None, auth=None):
            if url.endswith("/.well-known/openid-configuration"):
                assert url == provider.issuer + "/.well-known/openid-configuration"
                return {
                    "issuer": provider.issuer,
                    "authorization_endpoint": "https://auth.example.invalid/start",
                    "token_endpoint": "https://auth.example.invalid/token",
                    "jwks_uri": "https://auth.example.invalid/keys",
                    "response_types_supported": ["code"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "token_endpoint_auth_methods_supported": ["client_secret_post"]
                    if name == "microsoft"
                    else ["client_secret_basic"],
                }
            if url.endswith("/keys"):
                key = json.loads(
                    jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key())
                )
                return {"keys": [{**key, "kid": "test", "use": "sig", "alg": "RS256"}]}
            if url == "https://api.github.com/user":
                assert auth == "Bearer mock"
                return {
                    "id": 42,
                    "login": "ignored",
                    "email": "alice@example.invalid",
                    **(overrides or {}),
                }
            assert form["redirect_uri"] == BASE + f"/sso/{name}/callback"
            assert form["code"] == "demo"
            expected = (
                base64.urlsafe_b64encode(
                    hashlib.sha256(form["code_verifier"].encode()).digest()
                )
                .decode()
                .rstrip("=")
            )
            assert query["code_challenge"] == [expected]
            if name in ("microsoft", "github", "linkedin"):
                assert (
                    form["client_secret"] == provider.secret
                    and form["client_id"] == provider.client
                )
            else:
                assert auth.startswith("Basic ") and "client_secret" not in form
            if name == "github":
                assert url == "https://github.com/login/oauth/access_token"
                return {"access_token": "mock", "token_type": "bearer"}
            now = int(time.time())
            claims = {
                "iss": provider.issuer,
                "aud": provider.client,
                "sub": "external-id",
                "tid": TENANT,
                "nonce": query["nonce"][0],
                "iat": now,
                "exp": now + 300,
                "token_use": "id",
                "email": "alice@example.invalid",
                "role": "admin",
                **(overrides or {}),
            }
            return {
                "id_token": jwt.encode(
                    claims,
                    signer or signing_key,
                    algorithm="RS256",
                    headers={"kid": "test"},
                )
            }

        monkeypatch.setattr("CCE.providers.request_json", remote)
        page = client.get("/sso/accounts" if link else "/login", **ORIGIN)
        response = client.post(
            f"/sso/{name}/" + ("connect" if link else "start"),
            data={"csrf_token": token(page)},
            **ORIGIN,
        )
        assert response.status_code == 200 and provider.secret not in response.text
        url = unescape(re.search('href="([^"]+)"', response.text)[1])
        query.update(parse_qs(urlsplit(url).query))
        assert query["code_challenge_method"] == ["S256"]
        assert query["redirect_uri"] == [provider.callback]
        assert query["response_type"] == ["code"]
        assert ("nonce" in query) == (name != "github")
        return f"/sso/{name}/callback?code=demo&state=" + query["state"][0]

    return begin


def local(client, user="alice"):
    csrf = token(client.get("/login", **ORIGIN))
    response = client.post(
        "/login",
        data={"username": user, "password": SAMPLE, "csrf_token": csrf},
        **ORIGIN,
    )
    assert response.location == "/"


def submit_confirm(client, location, **fields):
    page = client.get(location, **ORIGIN)
    assert page.status_code == 200
    confirm = re.search('name="confirmation" value="([^"]+)"', page.text)[1]
    return client.post(
        location,
        data={"csrf_token": token(page), "confirmation": confirm, **fields},
        **ORIGIN,
    )


def bind(client, provider_flow, name="google"):
    local(client)
    callback = provider_flow(name, link=True)
    response = client.get(callback, **ORIGIN)
    assert response.location == f"/sso/{name}/confirm"
    assert (
        submit_confirm(client, response.location, password=SAMPLE).location
        == "/sso/accounts"
    )
    csrf = token(client.get("/", **ORIGIN))
    assert (
        client.post("/logout", data={"csrf_token": csrf}, **ORIGIN).status_code == 302
    )


@pytest.mark.parametrize("name", LABELS)
def test_link_login_and_disconnect(app, client, provider_flow, name):
    bind(client, provider_flow, name)
    response = client.get(provider_flow(name), **ORIGIN)
    assert (
        response.location == "/"
        and response.headers["Referrer-Policy"] == "no-referrer"
    )
    assert "alice · 일반" in client.get("/", **ORIGIN).text
    assert client.get("/roles", **ORIGIN).status_code == 403
    with app.app_context():
        item = SSOIdentity.query.one()
        assert item.provider == name and item.user_id == "alice"
        assert len(item.identity) == 64 and SSOTicket.query.count() == 0
        assert AuditEvent.query.filter_by(action="sso_link").count() == 1
    csrf = token(client.get("/sso/accounts", **ORIGIN))
    result = client.post(
        f"/sso/{name}/disconnect",
        data={"csrf_token": csrf, "password": SAMPLE},
        **ORIGIN,
    )
    assert result.location == "/login"
    with app.app_context():
        assert SSOIdentity.query.count() == 0
    assert client.get(provider_flow(name), **ORIGIN).status_code == 403


def test_no_implicit_email_link_or_cookie_replay(app, client, provider_flow):
    callback = provider_flow()
    old = client.get_cookie("session")
    assert client.get(callback, **ORIGIN).status_code == 403
    client.set_cookie("session", old.value)
    assert client.get(callback, **ORIGIN).status_code == 400
    assert client.get("/", **ORIGIN).location == "/login"
    with app.app_context():
        assert Users.query.count() == 2 and not SSOIdentity.query.count()


def test_context_expiration_and_csrf(app, client, provider_flow):
    assert client.post("/sso/google/start", **ORIGIN).status_code == 400
    assert client.get("/login").status_code == 400
    assert client.get(provider_flow() + "&state=other", **ORIGIN).status_code == 400
    assert (
        client.get(provider_flow().replace("google", "github"), **ORIGIN).status_code
        == 400
    )
    assert client.get(provider_flow() + "&iss=wrong", **ORIGIN).status_code == 400
    path = provider_flow()
    assert app.test_client().get(path, **ORIGIN).status_code == 400
    with app.app_context():
        SSOTicket.query.update({"expires": now_utc() - timedelta(seconds=1)})
        db.session.commit()
    assert client.get(path, **ORIGIN).status_code == 400


@pytest.mark.parametrize(
    ("name", "claims"),
    [
        ("google", {"aud": "another"}),
        ("google", {"nonce": "wrong"}),
        ("google", {"exp": 100}),
        ("google", {"iss": "https://other.invalid"}),
        ("google", {"azp": "wrong"}),
        ("google", {"sub": ""}),
        ("cognito", {"token_use": "access"}),
        ("microsoft", {"tid": "wrong"}),
        ("github", {"id": None}),
    ],
)
def test_invalid_identity_is_rejected(client, provider_flow, name, claims):
    bind(client, provider_flow, name)
    assert (
        client.get(provider_flow(name, overrides=claims), **ORIGIN).status_code == 403
    )
    assert client.get("/", **ORIGIN).location == "/login"


def test_second_factor_and_revocation(app, client, provider_flow, monkeypatch):
    now = time.time()
    monkeypatch.setattr("CCE.mfa.time.time", lambda: now)
    bind(client, provider_flow)
    otp = pyotp.TOTP(pyotp.random_base32())
    cipher = Fernet(Fernet.generate_key())
    app.extensions["mfa"] = cipher
    with app.app_context():
        user = db.session.get(Users, "alice")
        user.otp_token = cipher.encrypt(otp.secret.encode())
        db.session.commit()
    response = client.get(provider_flow(), **ORIGIN)
    assert response.location == "/sso/google/confirm"
    assert client.get("/", **ORIGIN).location == "/login"
    response = client.get(provider_flow(), **ORIGIN)
    assert submit_confirm(client, response.location, otp="bad").status_code == 403
    response = client.get(provider_flow(), **ORIGIN)
    assert submit_confirm(client, response.location, otp=otp.now()).location == "/"
    result = app.test_cli_runner().invoke(args=["sso-unlink", "alice", "google"])
    assert result.exit_code == 0
    assert client.get("/", **ORIGIN).location == "/login"


def test_configuration_and_binding_reauth(app, client, provider_flow, monkeypatch):
    local(client)
    result = client.get(provider_flow(link=True), **ORIGIN)
    assert submit_confirm(client, result.location, password="bad").status_code == 403
    with app.app_context():
        assert not SSOIdentity.query.count()
    monkeypatch.setenv("CCE_SSO_ORIGIN", "http://localhost")
    with pytest.raises(ValueError):
        configure(app)


def test_disabled_provider_invalidates_sso_user(app, client, provider_flow):
    bind(client, provider_flow)
    assert client.get(provider_flow(), **ORIGIN).location == "/"
    app.extensions["sso"].clear()
    assert client.get("/", **ORIGIN).location == "/login"


def test_unknown_signer_and_subject_are_rejected(client, provider_flow):
    bind(client, provider_flow)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert client.get(provider_flow(signer=other), **ORIGIN).status_code == 403
    assert (
        client.get(provider_flow(overrides={"sub": "different"}), **ORIGIN).status_code
        == 403
    )
    assert client.get("/", **ORIGIN).location == "/login"


def test_unenrolled_privileged_account_and_pending_role_change(
    app, client, provider_flow
):
    bind(client, provider_flow)
    app.config["REQUIRE_MFA"] = True
    with app.app_context():
        user = db.session.get(Users, "alice")
        user.lv = 9
        user.access_version += 1
        db.session.commit()
    callback = client.get(provider_flow(), **ORIGIN)
    assert submit_confirm(client, callback.location).status_code == 403
    callback = client.get(provider_flow(), **ORIGIN)
    with app.app_context():
        user = db.session.get(Users, "alice")
        user.lv = 1
        user.access_version += 1
        db.session.commit()
    assert client.get(callback.location, **ORIGIN).status_code == 403
    assert client.get("/", **ORIGIN).location == "/login"


def test_sso_off_by_default(client):
    assert "sso-grid" not in client.get("/login").text.split("<body>")[1]
    csrf = token(client.get("/login"))
    assert (
        client.post("/sso/github/start", data={"csrf_token": csrf}).status_code == 404
    )


def test_discovery_failure_and_ip_budget(app, enabled, client, monkeypatch):
    app.config["LOGIN_IP_LIMIT"] = 1
    monkeypatch.setattr(
        "CCE.providers.request_json", lambda *args: {"issuer": "https://wrong.invalid"}
    )
    data = {"csrf_token": token(client.get("/login", **ORIGIN))}
    assert client.post("/sso/oidc/start", data=data, **ORIGIN).status_code == 502
    result = client.post("/sso/oidc/start", data=data, **ORIGIN)
    assert result.status_code == 429 and int(result.headers["Retry-After"]) > 0


def test_provider_role_restriction(app, client, provider_flow, monkeypatch):
    bind(client, provider_flow)
    assert client.get(provider_flow(), **ORIGIN).location == "/"
    monkeypatch.setenv("CCE_SSO_GOOGLE_ALLOWED_ROLES", "5,9")
    configure(app)
    assert client.get("/", **ORIGIN).location == "/login"
    assert client.get(provider_flow(), **ORIGIN).status_code == 403
    monkeypatch.setenv("CCE_SSO_GOOGLE_ALLOWED_ROLES", "99")
    with pytest.raises(ValueError, match="ALLOWED_ROLES"):
        configure(app)


def test_signed_groups_require_one_approved_role(
    app, client, provider_flow, enabled, monkeypatch
):
    bind(client, provider_flow, "oidc")
    monkeypatch.setenv("CCE_SSO_OIDC_GROUP_ROLES", '{"staff":1,"owners":5}')
    configure(app)
    enabled.update(app.extensions["sso"])
    for groups in (None, "staff", [], ["owners"], ["staff", "owners"]):
        url = provider_flow("oidc", overrides={"groups": groups})
        assert client.get(url, **ORIGIN).status_code == 403
    url = provider_flow("oidc", overrides={"groups": ["staff"]})
    assert client.get(url, **ORIGIN).location == "/"
    assert client.get("/", **ORIGIN).status_code == 200
    monkeypatch.setenv("CCE_SSO_OIDC_GROUP_ROLES", '{"other":1}')
    configure(app)
    assert client.get("/", **ORIGIN).location == "/login"
    for invalid in ('{"staff":9}', '{"staff":1,"staff":3}', "{}", '{"staff":true}'):
        monkeypatch.setenv("CCE_SSO_OIDC_GROUP_ROLES", invalid)
        with pytest.raises(ValueError):
            configure(app)
