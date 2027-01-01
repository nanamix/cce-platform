"""Confidential OAuth clients. All endpoints originate in operator configuration.

기밀 OAuth 클라이언트의 엔드포인트는 모두 운영자 설정에서 가져온다."""

import base64
import hashlib
import json
import os
import re
import secrets
import ssl
from dataclasses import dataclass, field
from http.client import HTTPSConnection
from urllib.parse import quote_plus, urlencode, urlsplit
from uuid import UUID

import jwt

LABELS = {
    "google": "Google",
    "microsoft": "Microsoft Entra ID",
    "github": "GitHub",
    "linkedin": "LinkedIn",
    "cognito": "AWS Cognito",
    "oidc": "OpenID Connect",
}
ISSUERS = {
    "google": "https://accounts.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com/oauth",
}


def https_url(value):
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.fragment
        or url.query
        or url.port == 0
        or "\\" in value
        or not value.isascii()
        or not value.isprintable()
        or " " in value
    ):
        raise ValueError("HTTPS URL을 확인하세요.")
    return url


@dataclass(frozen=True)
class Provider:
    name: str
    issuer: str
    client: str
    secret: str = field(repr=False)
    origin: str
    allowed_roles: frozenset[int] | None = None

    group_roles: tuple[tuple[str, int], ...] = field(default=(), repr=False)

    def mapped_role(self, claims):
        if not self.group_roles:
            return None
        key = "cognito:groups" if self.name == "cognito" else "groups"
        groups = claims.get(key)
        if not isinstance(groups, list) or any(not isinstance(g, str) for g in groups):
            raise ValueError
        roles = {role for group, role in self.group_roles if group in groups}
        if len(roles) != 1:
            raise ValueError
        return roles.pop()

    def permits(self, level):
        return self.allowed_roles is None or level in self.allowed_roles

    @property
    def source(self):
        return hashlib.sha256(json.dumps(self.context).encode()).hexdigest()

    @property
    def callback(self):
        return f"{self.origin}/sso/{self.name}/callback"

    @property
    def context(self):
        policy = hashlib.sha256(json.dumps(self.group_roles).encode()).hexdigest()
        return [self.name, self.issuer, self.client, self.origin, policy]


def configure(app):
    base = app.config.get("ENV_PREFIX", "CCE_")
    enabled = os.environ.get(base + "SSO_PROVIDERS", "").strip()
    providers = {}
    app.extensions["sso"] = providers
    app.jinja_env.globals["sso_labels"] = {}
    if not enabled:
        return
    origin = os.environ.get(base + "SSO_ORIGIN", "").rstrip("/")
    url = https_url(origin)
    if (
        url.path
        or not os.environ.get(base + "SECRET_KEY")
        or (
            app.config.get("TRUSTED_HOSTS")
            and url.hostname not in app.config["TRUSTED_HOSTS"]
        )
    ):
        raise ValueError("CCE_SSO_ORIGIN과 고정 세션 키를 확인하세요.")
    app.config["SESSION_COOKIE_SECURE"] = True
    for part in enabled.split(","):
        name = part.strip()
        prefix = f"{base}SSO_{name.upper()}_"
        client = os.environ.get(prefix + "CLIENT_ID", "")
        secret = os.environ.get(prefix + "CLIENT_SECRET", "")
        if (
            name not in LABELS
            or not client.strip()
            or not secret.strip()
            or name in providers
        ):
            raise ValueError("SSO 공급자와 앱 등록 설정을 확인하세요.")
        if name == "microsoft":
            tenant = UUID(os.environ.get(prefix + "TENANT_ID", ""))
            issuer = f"https://login.microsoftonline.com/{tenant}/v2.0"
        elif name in ISSUERS:
            issuer = ISSUERS[name]
        else:
            issuer = os.environ.get(prefix + "ISSUER", "")
            https_url(issuer)
            if name == "cognito" and not re.fullmatch(
                r"https://(?:issuer-)?cognito-idp\.([a-z0-9-]+)\.amazonaws\.com/\1_[A-Za-z0-9]+",
                issuer,
            ):
                raise ValueError("Cognito 사용자 풀 발급자를 확인하세요.")
        allowed = None
        configured = os.environ.get(prefix + "ALLOWED_ROLES")
        if configured is not None:
            from .auth import ROLES

            roles = {item.strip() for item in configured.split(",")}
            if not roles.issubset({str(role) for role in ROLES}):
                raise ValueError("SSO ALLOWED_ROLES에 유효한 역할 번호를 지정하세요.")
            allowed = frozenset(map(int, roles))
        mapping = os.environ.get(prefix + "GROUP_ROLES")
        group_roles = ()
        if mapping is not None:
            if name not in ("microsoft", "cognito", "oidc"):
                raise ValueError("GROUP_ROLES 공급자를 확인하세요.")
            pairs = json.loads(mapping, object_pairs_hook=tuple)
            if (
                not isinstance(pairs, tuple)
                or not pairs
                or any(
                    not group.strip()
                    or type(role) is not int
                    or role not in (1, 3, 5, 7)
                    for group, role in pairs
                )
                or len(dict(pairs)) != len(pairs)
            ):
                raise ValueError("GROUP_ROLES 그룹과 역할을 확인하세요.")
            group_roles = tuple(sorted(pairs))
        providers[name] = Provider(
            name, issuer, client, secret, origin, allowed, group_roles
        )
        app.jinja_env.globals["sso_labels"][name] = LABELS[name]


def request_json(endpoint, *, form=None, auth=None):
    """No redirects, proxy credentials or token-bearing URLs.

    리디렉션, 프록시 자격증명 및 토큰이 포함된 URL을 허용하지 않는다."""
    url = https_url(endpoint)
    headers = {"Accept": "application/json", "User-Agent": "CCE-Platform"}
    body = None
    if auth:
        headers["Authorization"] = auth
    if form:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        body = urlencode(form).encode()
    conn = HTTPSConnection(
        url.hostname, url.port, timeout=6, context=ssl.create_default_context()
    )
    try:
        conn.request(
            "POST" if body else "GET", url.path or "/", body=body, headers=headers
        )
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError
            raw = response.read(524289)
    finally:
        conn.close()
    if len(raw) > 524288:
        raise ValueError
    data = json.loads(raw)
    if not isinstance(data, dict) or "error" in data:
        raise ValueError
    return data


def metadata(provider):
    if provider.name == "github":
        return {
            "authorization_endpoint": "https://github.com/login/oauth/authorize",
            "token_endpoint": "https://github.com/login/oauth/access_token",
            "method": "client_secret_post",
        }
    data = request_json(
        provider.issuer.rstrip("/") + "/.well-known/openid-configuration"
    )
    if (
        data["issuer"] != provider.issuer
        or "RS256" not in data["id_token_signing_alg_values_supported"]
        or "code" not in data["response_types_supported"]
    ):
        raise ValueError
    endpoints = {}
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        https_url(data[key])
        endpoints[key] = data[key]
    methods = data.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
    if provider.name == "linkedin":
        endpoints["method"] = "client_secret_post"
    elif "client_secret_basic" in methods:
        endpoints["method"] = "client_secret_basic"
    elif "client_secret_post" in methods:
        endpoints["method"] = "client_secret_post"
    else:
        raise ValueError
    return endpoints


def authorize(provider, *, link=False):
    endpoints = metadata(provider)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    params = {
        "response_type": "code",
        "client_id": provider.client,
        "redirect_uri": provider.callback,
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    if link and provider.name in ("google", "microsoft"):
        params["prompt"] = "select_account"
    if provider.name != "github":
        params.update(scope="openid", nonce=nonce)
    else:
        params.update(scope="", allow_signup="false")
    return endpoints["authorization_endpoint"] + "?" + urlencode(params), {
        "endpoints": endpoints,
        "state": state,
        "verifier": verifier,
        "nonce": nonce,
    }


def verify_id(provider, flow, encoded):
    header = jwt.get_unverified_header(encoded)
    key_id = header.get("kid")
    if header["alg"] != "RS256" or not isinstance(key_id, str) or not key_id:
        raise ValueError
    keys = request_json(flow["endpoints"]["jwks_uri"])["keys"]
    matches = [
        key
        for key in keys
        if key.get("kid") == key_id
        and key.get("kty") == "RSA"
        and key.get("use", "sig") == "sig"
        and key.get("alg", "RS256") == "RS256"
    ]
    if len(matches) != 1:
        raise ValueError
    key = jwt.PyJWK.from_dict(matches[0], algorithm="RS256")
    claims = jwt.decode(
        encoded,
        key,
        algorithms=["RS256"],
        issuer=provider.issuer,
        audience=provider.client,
        options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
    )
    audience = claims["aud"]
    if (
        claims["nonce"] != flow["nonce"]
        or claims.get("azp", provider.client) != provider.client
        or (isinstance(audience, list) and len(audience) > 1 and "azp" not in claims)
        or (provider.name == "cognito" and claims.get("token_use") != "id")
        or (
            provider.name == "microsoft"
            and claims.get("tid") != provider.issuer.split("/")[-2]
        )
    ):
        raise ValueError
    return claims["sub"], provider.mapped_role(claims)


def identify(provider, flow, code):
    endpoints = flow["endpoints"]
    data = {
        "code": code,
        "redirect_uri": provider.callback,
        "grant_type": "authorization_code",
        "code_verifier": flow["verifier"],
    }
    auth = None
    if endpoints["method"] == "client_secret_basic":
        pair = f"{quote_plus(provider.client)}:{quote_plus(provider.secret)}"
        auth = "Basic " + base64.b64encode(pair.encode()).decode()
    else:
        data.update(client_id=provider.client, client_secret=provider.secret)
    tokens = request_json(endpoints["token_endpoint"], form=data, auth=auth)
    if provider.name == "github":
        access = tokens["access_token"]
        if (
            tokens["token_type"].lower() != "bearer"
            or not isinstance(access, str)
            or not access
        ):
            raise ValueError
        user = request_json("https://api.github.com/user", auth="Bearer " + access)
        if type(user["id"]) is not int or user["id"] <= 0:
            raise ValueError
        subject = str(user["id"])
        role = None
    else:
        subject, role = verify_id(provider, flow, tokens["id_token"])
    if (
        not isinstance(subject, str)
        or not subject.strip()
        or len(subject) > 255
        or not subject.isprintable()
    ):
        raise ValueError
    identity = hashlib.sha256(
        json.dumps([provider.issuer, subject]).encode()
    ).hexdigest()
    return identity, "…" + subject[-6:], role
