"""Production factory. Start with the supplied Gunicorn configuration."""

import os
from pathlib import Path

from app import create_app
from CCE.db_config import external_db
from CCE.tenants import TenantRouter, registry


def production_app():
    if hosts := registry():
        return TenantRouter(
            {host: create_app(tenant_id=scope) for scope, host in hosts.items()}
        )
    if not os.environ.get("CCE_SECRET_KEY"):
        raise RuntimeError("운영 환경에는 CCE_SECRET_KEY가 필요합니다.")
    if not os.environ.get("CCE_MFA_KEY"):
        raise RuntimeError("운영 환경에는 CCE_MFA_KEY가 필요합니다.")
    host = os.environ.get("CCE_HOST", "").strip()
    if (
        not host
        or host.startswith(".")
        or any(item in host for item in ("*", "/", ":", " "))
    ):
        raise RuntimeError("CCE_HOST에 포트가 없는 단일 호스트 이름을 지정하세요.")
    data = Path(os.environ.get("CCE_DATA_DIR", ""))
    if (
        not data.is_absolute()
        or not data.is_dir()
        or (not external_db() and not (data / "uploads.db").is_file())
    ):
        raise RuntimeError("CCE_DATA_DIR 절대 경로와 초기화된 DB가 필요합니다.")
    if data.stat().st_mode & 0o077:
        raise RuntimeError("CCE_DATA_DIR는 소유자만 접근할 수 있어야 합니다.")
    return create_app(
        {
            "DEBUG": False,
            "CHECK_BINDING": True,
            "SESSION_COOKIE_SECURE": True,
            "REQUIRE_HTTPS": True,
            "REQUIRE_MFA": True,
            "TRUSTED_HOSTS": [host],
        }
    )
