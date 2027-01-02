"""Local CCE Platform launcher."""

import argparse
import os
import secrets
import sys
import tempfile
from pathlib import Path

from app import create_app
from init_db import initialize
from scripts.desktop_vault import unlock


def data_directory():
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "CCE Platform"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/CCE Platform"
    return (
        Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        / "cce-platform"
    )


def local_app(root, phrase, admin=None, **options):
    for name in list(os.environ):
        if name.startswith("CCE_"):
            del os.environ[name]
    os.environ["CCE_DATA_DIR"] = str(root)
    report, audit, mfa = unlock(root, phrase, **options)
    app = create_app(
        {
            "DESKTOP_MODE": True,
            "DOWNLOAD_DIR": str(Path(root).parent / "CCE Collectors"),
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
    from desktop_ui import Launcher, QApplication, acquire_instance_lock
    from scripts import security_key

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    gui = QApplication([])
    if not callable(security_key.authenticate_key):
        raise RuntimeError("FIDO2 support unavailable")
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "data"
        root.mkdir()
        lock = acquire_instance_lock(root)
        if lock is None or acquire_instance_lock(root) is not None:
            raise RuntimeError("Desktop instance lock failed")
        window = Launcher(root, local_app)
        window.show()
        gui.processEvents()
        if window.state != "new":
            raise RuntimeError("Unexpected setup screen")
        window.close()
        lock.unlock()
        lock = acquire_instance_lock(root)
        if lock is None:
            raise RuntimeError("Desktop instance lock not released")
        lock.unlock()
        phrase = secrets.token_urlsafe(32)
        app = local_app(root, phrase, secrets.token_urlsafe(32))
        with app.app_context():
            db.session.remove()
            db.engine.dispose()
        app = local_app(root, phrase)
        with app.test_request_context(base_url="http://127.0.0.1"):
            from CCE.downloads import RELEASES, read_archive

            if Path(app.config["DOWNLOAD_DIR"]) != root.parent / "CCE Collectors":
                raise RuntimeError("Unexpected collector directory")
            if any(read_archive(name)[0] != "미설치" for name in RELEASES):
                raise RuntimeError("Unexpected collector in clean install")
            page = app.view_functions["download_content"]()
            if "미설치" not in page or "배포 보류" not in page:
                raise RuntimeError("Collector status missing")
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
