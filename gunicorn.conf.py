"""Run directly over TLS on loopback. No forwarding headers are trusted.

루프백 주소에서 TLS로 직접 실행하며 전달 헤더는 신뢰하지 않는다."""

import os
import ssl
from pathlib import Path

bind = "127.0.0.1:8443"
workers = 2
umask = 0o077
forwarded_allow_ips = ""
secure_scheme_headers = {}
accesslog = None
control_socket_disable = True
timeout = 30


def _tls_path(name):
    path = Path(os.environ[name])
    if not path.is_absolute() or not path.is_file():
        raise RuntimeError(f"{name}에는 TLS 파일의 절대 경로가 필요합니다.")
    return str(path)


certfile = _tls_path("CCE_TLS_CERT")
keyfile = _tls_path("CCE_TLS_KEY")


def ssl_context(conf, default_ssl_context_factory):
    context = default_ssl_context_factory()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context
