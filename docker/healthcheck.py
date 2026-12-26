"""Verify the local TLS endpoint using the configured certificate and host.

지정한 인증서와 호스트로 로컬 TLS 엔드포인트를 검증한다."""

import os
import socket
import ssl
from http.client import HTTPResponse

host = os.environ["CCE_HOST"]
context = ssl.create_default_context(cafile=os.environ["CCE_TLS_CERT"])
context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
with (
    socket.create_connection(("127.0.0.1", 8443), timeout=4) as sock,
    context.wrap_socket(sock, server_hostname=host) as conn,
):
    conn.sendall(
        f"GET /healthz HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode(
            "ascii"
        )
    )
    with HTTPResponse(conn) as response:
        response.begin()
        if response.status != 200:
            raise SystemExit(1)
