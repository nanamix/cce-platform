"""Exercise graphical onboarding without a display or user data."""

import os
import secrets
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen


def main():
    from desktop import local_app
    from desktop_ui import Launcher, QApplication, QMessageBox

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication([])
    app.setStyle("Fusion")

    def finish(window):
        deadline = time.monotonic() + 30
        while window.job is not None:
            app.processEvents()
            if time.monotonic() > deadline:
                raise TimeoutError
            time.sleep(0.02)

    with (
        tempfile.TemporaryDirectory() as folder,
        patch("desktop_ui.QSettings") as settings,
        patch("desktop_ui.check_updates", return_value=None) as updates,
        patch("desktop_ui.QDesktopServices.openUrl", return_value=True) as opened,
        patch("desktop_ui.QMessageBox.question", return_value=QMessageBox.Yes),
    ):
        settings.return_value.value.return_value = False
        root = Path(folder)
        phrase = secrets.token_urlsafe(24)
        admin = secrets.token_urlsafe(24)
        w = Launcher(root, local_app)
        w.show()
        app.processEvents()
        assert w.state == "new"
        w.entry.setText(phrase)
        w.confirm.setText(admin)
        w.primary.click()
        assert w.error.text() and not list(root.iterdir())
        w.confirm.setText(phrase)
        w.primary.click()
        assert w.state == "admin"
        for value in (phrase, admin):
            w.entry.setText(value)
            w.confirm.setText(value)
            w.primary.click()
            if value == phrase:
                assert w.error.text() and not list(root.iterdir())
        finish(w)
        assert w.state == "ready", w.error.text()
        with urlopen(w.url + "login", timeout=5) as reply:
            assert "대시보드 로그인" in reply.read().decode()
        import re
        from http.cookiejar import CookieJar
        from urllib.parse import urlencode
        from urllib.request import HTTPCookieProcessor, build_opener

        browser = build_opener(HTTPCookieProcessor(CookieJar()))
        with browser.open(w.url + "login", timeout=5) as response:
            token = re.search(
                r'name="csrf_token" value="([^"]+)"', response.read().decode()
            )[1]
        data = urlencode(
            {"username": "admin", "password": admin, "csrf_token": token}
        ).encode()
        with browser.open(w.url + "login", data, timeout=5) as response:
            assert response.url == w.url
        with browser.open(w.url + "dashboard", timeout=5) as response:
            assert "첫 보고서를 등록해 보세요" in response.read().decode()
        w.primary.click()
        assert opened.call_count == 2
        updates.assert_not_called()
        w.updates.click()
        w.update_job.result(timeout=3)
        w.update_result()
        updates.assert_called_once()
        w.updates.click()
        w.close()
        assert w.stop.is_set()
        w = Launcher(root, local_app)
        w.show()
        assert w.state == "unlock"
        w.entry.setText(admin)
        w.primary.click()
        finish(w)
        assert w.state == "unlock" and w.error.text()
        w.entry.setText(phrase)
        w.primary.click()
        finish(w)
        assert w.state == "ready", w.error.text()
        w.close()
        print("GUI onboarding, HTTP, shutdown and unlock OK")


if __name__ == "__main__":
    main()
