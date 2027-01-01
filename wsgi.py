"""Production factory. Start with the supplied Gunicorn configuration.

운영용 앱 팩토리이며 제공된 Gunicorn 설정으로 시작한다."""

import os
from ipaddress import IPv4Address
from pathlib import Path

from app import create_app
from CCE.db_config import external_db
from CCE.tenants import TenantRouter, prefix, registry


def alb_health(app, host):
    """ALB sends the target IPv4:port as Host only for its health probe.

    ALB의 상태 확인 요청에만 대상 IPv4 주소와 포트가 Host로 전달된다."""

    def wrapped(environ, start_response):
        address, _, port = environ.get("HTTP_HOST", "").partition(":")
        if (
            environ.get("PATH_INFO") == "/healthz"
            and environ.get("REQUEST_METHOD") == "GET"
            and environ.get("wsgi.url_scheme") == "https"
            and port == "8443"
        ):
            try:
                IPv4Address(address)
            except ValueError:
                pass
            else:
                environ = {**environ, "HTTP_HOST": host}
        return app(environ, start_response)

    return wrapped


def check_server_storage(scope=None):
    """Reject Desktop vaults before opening any server database."""
    data = Path(os.environ.get("CCE_DATA_DIR", ""))
    base = prefix(scope) if scope else "CCE_"
    folder = data / scope if scope else data
    vault = folder / "keys.enc"
    if vault.exists() or vault.is_symlink():
        raise RuntimeError("Desktop 데이터 폴더는 서버에서 사용할 수 없습니다.")
    profile = os.getenv("CCE_SERVER_PROFILE", "standard")
    if profile == "standard":
        return
    if profile != "managed":
        raise RuntimeError("CCE_SERVER_PROFILE은 standard 또는 managed여야 합니다.")
    if not os.getenv(base + "AUDIT_KEY") or not os.getenv(base + "REPORT_KEY"):
        raise RuntimeError("managed 서버에는 감사 키와 보고서 키가 필요합니다.")
    families = [
        name for name in ("PG", "MYSQL", "AURORA") if os.getenv(base + name + "_HOST")
    ]
    if len(families) != 1:
        raise RuntimeError("managed 서버에는 외부 DB 한 개가 필요합니다.")
    if os.getenv(base + families[0] + "_SSLMODE", "verify-full") != "verify-full":
        raise RuntimeError("managed 서버 DB에는 verify-full이 필요합니다.")


def production_app():
    hosts = registry()
    for scope in hosts or [None]:
        check_server_storage(scope)
    if hosts:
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
    app = create_app(
        {
            "DEBUG": False,
            "CHECK_BINDING": True,
            "SESSION_COOKIE_SECURE": True,
            "REQUIRE_HTTPS": True,
            "REQUIRE_MFA": True,
            "TRUSTED_HOSTS": [host],
        }
    )
    if os.getenv("CCE_ALB_HEALTH") == "1":
        app.wsgi_app = alb_health(app.wsgi_app, host)
    return app
