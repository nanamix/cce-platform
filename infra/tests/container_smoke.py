"""Run via stdin inside an isolated CCE image with tmpfs and no network.

네트워크가 차단된 격리 이미지에서 tmpfs와 표준 입력을 사용해 실행한다."""

import http.client
import os
import secrets
import ssl
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, "/opt/cce")
from app import create_app  # noqa: E402
from CCE.schema import upgrade_database  # noqa: E402


def configure():
    host = "cce.example.org"
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, host)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=15))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    os.environ.update(
        CCE_HOST=host,
        CCE_ALB_HEALTH="1",
        CCE_TLS_CERT="/run/cce/tls.crt",
        CCE_TLS_KEY="/run/cce/tls.key",
        CCE_PG_CA="/run/cce/pg-ca.pem",
        CCE_TLS_CERT_PEM=cert.public_bytes(pem).decode(),
        CCE_PG_CA_PEM=cert.public_bytes(pem).decode(),
        CCE_TLS_KEY_PEM=key.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
        CCE_SECRET_KEY=secrets.token_hex(32),
        CCE_REPORT_KEY=Fernet.generate_key().decode(),
        CCE_MFA_KEY=Fernet.generate_key().decode(),
        CCE_AUDIT_KEY=secrets.token_hex(32),
        CCE_DATA_DIR="/var/lib/cce/data",
        TMPDIR="/run/cce",
    )


def main():
    assert os.getuid() == 10001
    configure()
    if os.environ.get("CCE_REPORT_STORAGE") == "s3":
        import boto3

        assert boto3.__version__
        os.environ.update(
            CCE_REPORT_BUCKET="cce-test-private-reports",
            CCE_REPORT_BUCKET_OWNER="123456789012",
            CCE_REPORT_REGION="ap-northeast-2",
            CCE_DATA_DIR="/run/cce/data",
        )
    with create_app(bootstrap=True).app_context():
        upgrade_database()
    server = subprocess.Popen(["python", "start_aws.py"])
    try:
        for _ in range(30):
            if server.poll() is not None:
                raise RuntimeError("Gunicorn exited")
            time.sleep(0.5)
            probe = subprocess.run(["python", "healthcheck.py"], stderr=subprocess.PIPE)
            if probe.returncode == 0:
                break
        else:
            raise RuntimeError("TLS readiness failed")
        for name in ("CCE_TLS_CERT", "CCE_TLS_KEY", "CCE_PG_CA"):
            assert Path(os.environ[name]).stat().st_mode & 0o777 == 0o600
        assert Path(os.environ["CCE_DATA_DIR"]).stat().st_mode & 0o777 == 0o700
        context = ssl.create_default_context(cafile=os.environ["CCE_TLS_CERT"])
        context.check_hostname = False  # local IP, pinned synthetic certificate / 로컬 IP 및 고정된 테스트 인증서
        for path, expected in [("/healthz", 200), ("/login", 400)]:
            conn = http.client.HTTPSConnection(
                "127.0.0.1", 8443, context=context, timeout=5
            )
            conn.request("GET", path, headers={"Host": "192.0.2.11:8443"})
            with conn.getresponse() as response:
                assert response.status == expected, response.status
            conn.close()
        print("TLS health, ALB Host isolation and file permissions OK")
    finally:
        server.terminate()
        server.wait(timeout=15)


if __name__ == "__main__":
    main()
