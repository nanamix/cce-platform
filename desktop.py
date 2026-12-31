"""Local CCE Platform launcher."""

import argparse
import base64
import getpass
import os
import secrets
import sys
import tempfile
import webbrowser
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from waitress import create_server

from app import create_app
from init_db import initialize


def data_directory():
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "CCE Platform"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/CCE Platform"
    return (
        Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        / "cce-platform"
    )


def unlock(root, phrase):
    vault = root / "keys.enc"
    existing = vault.exists()
    if not existing and any(root.iterdir()):
        raise ValueError("keys.enc가 없습니다. 백업을 복구하세요.")
    blob = vault.read_bytes() if existing else secrets.token_bytes(16)
    key = Scrypt(salt=blob[:16], length=32, n=2**16, r=8, p=1).derive(phrase.encode())
    cipher = Fernet(base64.urlsafe_b64encode(key))
    if existing:
        try:
            return cipher.decrypt(blob[16:]).decode().split()
        except InvalidToken:
            raise ValueError(
                "잠금 암호가 틀리거나 keys.enc가 손상되었습니다."
            ) from None
    keys = b" ".join(Fernet.generate_key() for _ in range(3))
    with vault.open("xb") as stream:
        stream.write(blob + cipher.encrypt(keys))
    return keys.decode().split()


def local_app(root, phrase):
    for name in list(os.environ):
        if name.startswith("CCE_"):
            del os.environ[name]
    os.environ["CCE_DATA_DIR"] = str(root)
    report, audit, mfa = unlock(root, phrase)
    app = create_app(
        {
            "REPORT_KEY": report,
            "AUDIT_KEY": audit,
            "MFA_KEY": mfa,
            "TRUSTED_HOSTS": ["127.0.0.1"],
        },
        bootstrap=True,
    )
    with app.app_context():
        initialize()
    return app


def smoke_test():
    from unittest.mock import patch

    from CCE.models import db

    with tempfile.TemporaryDirectory() as temp:
        phrase = secrets.token_urlsafe(32)
        with patch("init_db.getpass", return_value=secrets.token_urlsafe(32)):
            app = local_app(Path(temp), phrase)
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
        app = local_app(Path(temp), phrase)
        client = app.test_client()
        for path in ("/healthz", "/login", "/static/js/main.js"):
            with client.get(path, base_url="http://127.0.0.1") as response:
                if response.status_code != 200:
                    raise RuntimeError((path, response.status_code))
        with app.app_context():
            db.session.remove()
            db.engine.dispose()


def main():
    # Redirected Windows consoles may use a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke-test", action="store_true")
    if parser.parse_args().smoke_test:
        smoke_test()
        return
    root = data_directory()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (root / "keys.enc").exists():
        print("처음 실행합니다. 잠금 암호를 잊으면 보고서를 복구할 수 없습니다.")
        phrase = getpass.getpass("새 잠금 암호 (15자 이상): ")
        if len(phrase) < 15 or phrase != getpass.getpass("잠금 암호 확인: "):
            raise ValueError("잠금 암호 길이와 일치 여부를 확인하세요.")
        print("다음은 웹 로그인용 admin 계정 설정입니다.")
    else:
        phrase = getpass.getpass("잠금 암호: ")
    app = local_app(root, phrase)
    server = create_server(app, host="127.0.0.1", port=0)
    url = f"http://127.0.0.1:{server.effective_port}/"
    print(f"CCE Platform  {url}  (종료 Ctrl+C)", flush=True)
    webbrowser.open(url)
    server.run()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit(str(error))
