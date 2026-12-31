"""Local CCE Platform launcher."""

import argparse
import base64
import os
import secrets
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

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


def local_app(root, phrase, admin=None):
    for name in list(os.environ):
        if name.startswith("CCE_"):
            del os.environ[name]
    os.environ["CCE_DATA_DIR"] = str(root)
    report, audit, mfa = unlock(root, phrase)
    app = create_app(
        {
            "DESKTOP_MODE": True,
            "REPORT_KEY": report,
            "AUDIT_KEY": audit,
            "MFA_KEY": mfa,
            "TRUSTED_HOSTS": ["127.0.0.1"],
        },
        bootstrap=True,
    )
    with app.app_context():
        from CCE.models import db

        try:
            initialize(interactive=False, initial_password=admin)
        except Exception:
            db.session.remove()
            db.engine.dispose()
            raise
    return app


def smoke_test():
    from CCE.models import db
    from desktop_ui import Launcher, QApplication

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    gui = QApplication([])
    with tempfile.TemporaryDirectory() as temp:
        window = Launcher(Path(temp), local_app)
        window.show()
        gui.processEvents()
        if window.state != "new":
            raise RuntimeError("Unexpected setup screen")
        window.close()
        phrase = secrets.token_urlsafe(32)
        app = local_app(Path(temp), phrase, secrets.token_urlsafe(32))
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke-test", action="store_true")
    if parser.parse_args().smoke_test:
        smoke_test()
        return
    from desktop_ui import launch

    sys.exit(launch(data_directory(), local_app))


if __name__ == "__main__":
    main()
