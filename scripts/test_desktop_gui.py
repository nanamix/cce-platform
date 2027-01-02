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
        patch("desktop_ui.QMessageBox.information") as info,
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
        assert w.copy_address.isHidden() and w.check_now.isHidden()
        assert w.hangul_notice.isHidden()
        w.primary.click()
        assert "15자 더" in w.error.text()
        w.entry.setText("한" * 12)
        assert "3자 더" in w.label.text() and not w.error.text()
        w.entry.setText("한" * 15)
        assert "더 입력" not in w.label.text()
        w.confirm.setText("한" * 14)
        w.primary.click()
        assert "1자 더" in w.confirm_label.text() and "1자 더" in w.error.text()
        w.confirm.clear()
        for sample in ("한글", "ㄱ", "한"):
            w.entry.setText(sample)
            assert w.hangul_notice.isVisible() and w.entry.text() == sample
        w.entry.setText(phrase)
        assert w.hangul_notice.isHidden()
        w.confirm.setText("한글")
        assert w.hangul_notice.isVisible()
        w.confirm.setText(admin)
        w.primary.click()
        assert w.error.text() and not list(root.iterdir())
        w.confirm.setText(phrase)
        w.primary.click()
        assert w.state == "admin"
        w.entry.setText("a" * 14)
        assert "1자 더" in w.label.text()
        w.entry.setText("a" * 258)
        w.primary.click()
        assert "2자 초과" in w.label.text() and "2자 초과" in w.error.text()
        w.entry.setText("a" * 256)
        assert "초과" not in w.label.text()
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
        with patch("desktop_ui.QApplication.clipboard") as clipboard:
            w.copy_address.click()
            clipboard.return_value.setText.assert_called_once_with(w.url)
        w.check_now.click()
        assert not w.check_now.isEnabled()
        w.update_job.result(timeout=3)
        w.update_result()
        info.assert_called_once()
        assert w.check_now.isEnabled() and not w.updates.isChecked()
        settings.return_value.setValue.assert_not_called()
        updates.reset_mock()
        w.updates.click()
        w.update_job.result(timeout=3)
        w.update_result()
        updates.assert_called_once()
        info.assert_called_once()
        assert w.daily.isActive() and w.auto_download.isEnabled()
        from scripts.desktop_release import Update

        candidate = Update("9.0.0", "test.deb", 8, "0" * 64, "1" * 64)
        updates.return_value = candidate
        with patch(
            "desktop_ui.download_update", return_value=root / "test.deb"
        ) as download:
            w.auto_download.click()
            w.update_job.result(timeout=3)
            w.update_result()
            w.update_job.result(timeout=3)
            w.update_result()
            download.assert_called_once()
            assert w.install_button.isVisible() and w.install_path is None
            with patch("desktop_ui.QMessageBox.question", return_value=QMessageBox.No):
                w.install_button.click()
                assert w.install_path is None and not w.stop.is_set()
            w.install_button.click()
            assert w.install_path is None and not w.stop.is_set()
            assert "파일이 변경" in w.error.text()
            w.check_now.click()
            w.update_job.result(timeout=3)
            w.update_result()
            w.update_job.result(timeout=3)
            w.update_result()
        updates.return_value = None
        w.updates.click()
        assert not w.daily.isActive() and not w.auto_download.isChecked()
        with patch("desktop_ui.verified", return_value=True):
            w.install_button.click()
        assert w.install_path == root / "test.deb"
        assert w.stop.is_set()
        w = Launcher(root, local_app)
        w.show()
        assert w.state == "unlock"
        w.entry.setText("한글")
        assert w.hangul_notice.isVisible()
        w.entry.setText(admin)
        w.primary.click()
        finish(w)
        assert w.state == "unlock" and w.error.text()
        w.entry.setText(phrase)
        w.primary.click()
        finish(w)
        assert w.state == "ready", w.error.text()
        w.close()
        from cryptography.fernet import Fernet

        from scripts.desktop_vault import uses_key

        backup = Fernet.generate_key().decode()
        with (
            patch(
                "scripts.security_key.authenticate_key",
                return_value=(secrets.token_bytes(48), secrets.token_bytes(32)),
            ),
            patch("desktop_ui.Fernet.generate_key", return_value=backup.encode()),
            patch("desktop_ui.QInputDialog.exec", return_value=True),
            patch("desktop_ui.QInputDialog.getText", return_value=(backup, True)),
        ):
            for stage in ("enroll", "touch", "recover"):
                w = Launcher(root, local_app)
                w.show()
                assert w.protected == (stage != "enroll")
                w.entry.setText(phrase)
                if stage != "touch":
                    w.key_option.click()
                if stage == "recover":
                    w.key_input.setText(backup)
                w.primary.click()
                finish(w)
                assert w.state == "ready", w.error.text()
                assert uses_key(root) == (stage != "recover")
                w.close()
        print("GUI onboarding, HTTP, shutdown, unlock and security key recovery OK")


if __name__ == "__main__":
    main()
