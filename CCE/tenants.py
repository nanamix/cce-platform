"""Isolate organization/department deployments without mutating process settings.

프로세스 설정을 변경하지 않고 조직과 부서별 배포를 격리한다."""

import base64
import json
import os
import re
from pathlib import Path

from werkzeug.exceptions import NotFound

from .db_config import external_db, settings

SCOPE = re.compile(r"[a-z][a-z0-9]{0,20}\.[a-z][a-z0-9]{0,20}")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
KEYS = ("SECRET_KEY", "MFA_KEY", "REPORT_KEY", "AUDIT_KEY")
OPTIONAL = ("PREVIOUS_REPORT_KEY", "METRICS_TOKEN")


def prefix(scope):
    return "CCE_T_" + scope.upper().replace(".", "_") + "_"


def registry():
    raw = os.environ.get("CCE_TENANTS")
    if raw is None:
        return {}
    try:
        pairs = json.loads(raw, object_pairs_hook=tuple)
    except ValueError:
        raise ValueError("CCE_TENANTS JSON 형식을 확인하세요.") from None
    if not isinstance(pairs, tuple) or not pairs:
        raise ValueError("CCE_TENANTS에 조직과 부서별 호스트를 지정하세요.")
    hosts = {}
    used = set()
    for scope, host in pairs:
        if (
            not SCOPE.fullmatch(scope)
            or scope in hosts
            or not isinstance(host, str)
            or host in hosts.values()
            or len(host) > 253
            or not all(LABEL.fullmatch(label) for label in host.split("."))
        ):
            raise ValueError("조직·부서 ID와 고유 호스트 이름을 확인하세요.")
        hosts[scope] = host
        for name in KEYS + OPTIONAL:
            value = os.environ.get(prefix(scope) + name)
            if not value and name in OPTIONAL:
                continue
            if not value or len(value) < 32 or value.rstrip("=") in used:
                raise ValueError("테넌트마다 독립적인 키와 토큰이 필요합니다.")
            if name in ("MFA_KEY", "REPORT_KEY", "PREVIOUS_REPORT_KEY"):
                try:
                    raw_key = base64.b64decode(value, altchars=b"-_", validate=True)
                except ValueError:
                    raise ValueError("테넌트 Fernet 키 형식을 확인하세요.") from None
                if (
                    len(raw_key) != 32
                    or base64.urlsafe_b64encode(raw_key).decode() != value
                ):
                    raise ValueError("테넌트 Fernet 키 형식을 확인하세요.")
            used.add(value.rstrip("="))
    return hosts


def configure_scope(app, scope):
    hosts = registry()
    if not hosts and scope is None:
        return
    if scope not in hosts:
        raise ValueError("등록된 CCE_TENANT_ID를 지정하세요.")
    base = prefix(scope)
    root = Path(os.environ.get("CCE_DATA_DIR", ""))
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("CCE_DATA_DIR 절대 경로를 확인하세요.")
    folder = root / scope
    for path in (root, folder, folder / "uploads"):
        if path.is_symlink():
            raise ValueError("테넌트 경로에 심볼릭 링크를 사용할 수 없습니다.")
        path.mkdir(mode=0o700, exist_ok=True)
        if path.stat().st_mode & 0o077:
            raise ValueError("테넌트 데이터 경로는 소유자만 접근할 수 있어야 합니다.")
    sqlite = folder / "uploads.db"
    if sqlite.is_symlink():
        raise ValueError("테넌트 DB 경로를 확인하세요.")
    uri, options = settings(base, sqlite_path=None if external_db(base) else sqlite)
    app.config.update(
        TENANT_ID=scope,
        ENV_PREFIX=base,
        TRUSTED_HOSTS=[hosts[scope]],
        SESSION_COOKIE_NAME="__Host-cce-" + scope,
        SESSION_COOKIE_SECURE=True,
        REQUIRE_HTTPS=True,
        REQUIRE_MFA=True,
        DEBUG=False,
        UPLOAD_FOLDER=str(folder / "uploads"),
        SQLALCHEMY_DATABASE_URI=uri,
        SQLALCHEMY_ENGINE_OPTIONS=options,
        **{key: os.environ.get(base + key) for key in KEYS + OPTIONAL},
    )


class TenantRouter:
    def __init__(self, apps):
        self.apps = apps

    def __call__(self, environ, start_response):
        host, sep, port = environ.get("HTTP_HOST", "").lower().partition(":")
        app = self.apps.get(host)
        if not app or (
            sep
            and (not re.fullmatch("[0-9]{1,5}", port) or not 1 <= int(port) <= 65535)
        ):
            return NotFound()(environ, start_response)
        return app(environ, start_response)
