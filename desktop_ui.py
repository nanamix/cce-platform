"""Graphical setup and lifecycle for the loopback dashboard."""

import re
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from cryptography.fernet import Fernet
from PySide6.QtCore import QLockFile, QPointF, QRectF, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from waitress import create_server, wasyncore

from init_db import AdminSetupRequiredError
from scripts.desktop_release import VERSION, check_updates
from scripts.desktop_vault import uses_key

STYLE = """
QWidget { background: transparent; color: #edf4ff; font-size: 15px; }
QLabel#brand { color: #edf4ff; font-weight: 700; font-size: 16px; padding-left: 38px; }
QLabel#step { color: #88e6ff; font-size: 13px; font-weight: 600; }
QLabel#title { font-size: 26px; font-weight: 700; }
QLabel#hint { color: #c0cce5; padding-bottom: 8px; }
QLabel#error { color: #ffadba; font-size: 14px; }
QLineEdit { background: rgba(5,12,35,185); color: #f4f8ff; padding: 12px; border: 1px solid #596991; border-radius: 10px; selection-background-color: #364fc7; }
QLineEdit:focus { border: 2px solid #62d5ff; padding: 11px; }
QPushButton { border-radius: 10px; background: rgba(149,163,226,32); border: 1px solid #53628a; padding: 13px; font-weight: 600; }
QPushButton:hover { background: #324775; }
QPushButton#primary { color: #070f2b; border: 1px solid #8fe6ff; background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #71e2f8,stop:1 #90b5ff); }
QPushButton#primary:hover { background: #a9ecff; }
QPushButton#primary:disabled { background: #93a3c7; }
QPushButton:focus, QPushButton#primary:focus { border: 2px solid white; padding: 12px; }
QCheckBox { color: #c0cce5; spacing: 8px; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #9eadd4; border-radius: 4px; background: #101931; }
QCheckBox::indicator:checked { background: #71e2f8; border: 3px solid #324775; width: 11px; height: 11px; }
QMessageBox { background: #111b39; }
"""


def serve(server, stop, app):
    from CCE.models import db

    try:
        while not stop.is_set():
            wasyncore.loop(timeout=0.25, count=1, map=server._map)
    finally:
        server.task_dispatcher.shutdown()
        wasyncore.close_all(server._map)
        with app.app_context():
            db.engine.dispose()


class Launcher(QWidget):
    def __init__(self, root, factory):
        super().__init__()
        self.root = root
        self.factory = factory
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.stop = Event()
        self.phrase = None
        self.job = None
        self.setWindowTitle("CCE Platform")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(48, 44, 48, 48)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(QLabel("CCE Platform", objectName="brand"))
        self.step = QLabel(objectName="step")
        header.addStretch()
        header.addWidget(self.step)
        layout.addLayout(header)
        layout.addSpacing(20)
        self.title = QLabel(objectName="title")
        self.hint = QLabel(objectName="hint", wordWrap=True)
        self.label = QLabel()
        self.entry = QLineEdit()
        self.label.setBuddy(self.entry)
        self.confirm_label = QLabel("다시 입력")
        self.confirm = QLineEdit()
        self.confirm_label.setBuddy(self.confirm)
        self.show_text = QCheckBox("입력한 문자 보기")
        self.show_text.toggled.connect(self.reveal)
        self.hangul_notice = QLabel(
            "잠금 암호에 한글이 포함되어 있습니다. 한/영 전환 상태를 확인하세요. 한글도 사용할 수 있습니다.",
            wordWrap=True,
        )
        self.hangul_notice.setStyleSheet("color: #ffda91;")
        self.entry.textChanged.connect(self.check_hangul)
        self.confirm.textChanged.connect(self.check_hangul)
        self.key_option = QCheckBox()
        self.key_option.toggled.connect(self.key_fields)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.Password)
        self.key_hint = QLabel(wordWrap=True)
        self.error = QLabel(objectName="error", wordWrap=True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.entry.textChanged.connect(self.update_length)
        self.confirm.textChanged.connect(self.update_length)
        self.primary = QPushButton(objectName="primary")
        self.primary.clicked.connect(self.submit)
        self.secondary = QPushButton()
        self.secondary.clicked.connect(self.back)
        for widget in (
            self.title,
            self.hint,
            self.label,
            self.entry,
            self.confirm_label,
            self.confirm,
            self.show_text,
            self.hangul_notice,
            self.key_option,
            self.key_hint,
            self.key_input,
            self.error,
            self.primary,
            self.secondary,
        ):
            layout.addWidget(widget)
        actions = QHBoxLayout()
        self.copy_address = QPushButton("주소 복사")
        self.copy_address.clicked.connect(self.copy_url)
        self.check_now = QPushButton("새 버전 확인")
        self.check_now.clicked.connect(lambda: self.start_check(manual=True))
        actions.addWidget(self.copy_address)
        actions.addWidget(self.check_now)
        layout.addLayout(actions)
        self.updates = QCheckBox("앱 시작 시 GitHub에서 새 버전 확인")
        self.updates.setToolTip(
            "공개 릴리스 목록만 조회합니다. 설치 파일을 자동 실행하지 않습니다."
        )
        self.settings = QSettings("nanamix", "CCE Platform")
        self.updates.setChecked(self.settings.value("updates", False, type=bool))
        self.updates.toggled.connect(self.toggle_updates)
        layout.addWidget(self.updates)
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.update_result)
        self.entry.returnPressed.connect(self.advance)
        self.confirm.returnPressed.connect(self.submit)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.page("unlock" if (root / "keys.enc").exists() else "new")

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#070f2b"))
        for x, y, color in [
            (0, 0, "#294c89"),
            (self.width(), self.height(), "#48348c"),
        ]:
            glow = QRadialGradient(x, y, self.width() * 0.82)
            glow.setColorAt(0, QColor(color))
            glow.setColorAt(1, QColor(7, 15, 43, 0))
            painter.fillRect(self.rect(), glow)
        painter.setPen(QColor(176, 207, 255, 20))
        for x in range(0, self.width(), 28):
            painter.drawLine(x, 0, x, self.height())
        for y in range(0, self.height(), 28):
            painter.drawLine(0, y, self.width(), y)
        panel = QLinearGradient(0, 0, self.width(), self.height())
        panel.setColorAt(0, QColor(39, 61, 111, 208))
        panel.setColorAt(1, QColor(13, 21, 54, 223))
        painter.setBrush(panel)
        painter.setPen(QPen(QColor(195, 220, 255, 78), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(16, 16, -16, -16), 22, 22)
        painter.setPen(QColor(196, 218, 255, 45))
        painter.drawLine(48, 82, self.width() - 48, 82)
        painter.setPen(Qt.NoPen)
        for y, color in [(60, "#7677ff"), (54, "#4b70f5"), (48, "#67e4ff")]:
            painter.setBrush(QColor(color))
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(48, y),
                        QPointF(61, y - 6),
                        QPointF(74, y),
                        QPointF(61, y + 6),
                    ]
                )
            )
        painter.end()

    def reveal(self, visible):
        self.show_text.setText("입력한 문자 숨기기" if visible else "입력한 문자 보기")
        for field in (self.entry, self.confirm):
            field.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)

    def length_issue(self, value):
        if value and not value.strip():
            return "공백만 사용할 수 없습니다."
        if len(value) < 15:
            return f"{15 - len(value)}자 더 입력하세요."
        if self.state == "admin" and len(value) > 256:
            return f"{len(value) - 256}자 초과했습니다."
        return ""

    def update_length(self):
        if self.state not in ("new", "admin"):
            return
        self.error.clear()
        value = self.entry.text()
        title = (
            "잠금 암호 · 15자 이상"
            if self.state == "new"
            else "admin 비밀번호 · 15~256자"
        )
        issue = self.length_issue(value)
        self.label.setText(f"{title} · {issue}" if value and issue else title)
        remaining = len(value) - len(self.confirm.text())
        self.confirm_label.setText(
            f"다시 입력 · {remaining}자 더 입력하세요."
            if not issue and self.confirm.text() and remaining > 0
            else "다시 입력"
        )

    def check_hangul(self):
        fields = (self.entry, self.confirm) if self.state == "new" else (self.entry,)
        self.hangul_notice.setVisible(
            self.state in ("new", "unlock")
            and any(
                re.search(r"[가-힣ㄱ-ㆎᄀ-ᇿꥠ-꥿ힰ-퟿ﾠ-ￜ]", field.text()) for field in fields
            )
        )

    def key_fields(self):
        checked = self.key_option.isChecked()
        visible = self.state in ("unlock", "admin") and (self.protected or checked)
        self.key_input.clear()
        self.key_input.setVisible(visible)
        self.key_hint.setVisible(visible)
        recovery = self.protected and checked
        self.key_input.setPlaceholderText(
            "복구 코드" if recovery else "보안키 PIN · 지문 인증은 비워 두세요"
        )
        self.key_hint.setText(
            "잠금 암호와 복구 코드를 입력하면 보안키 연결이 해제됩니다."
            if recovery
            else "TrustKey 등 FIDO2 키 한 개를 연결하세요. 요청 시 터치하세요. 등록 중에는 두 번 이상 요청될 수 있습니다."
        )

    def key_options(self):
        if self.state not in ("unlock", "admin"):
            return {}
        value = self.key_input.text()
        if self.protected:
            if self.key_option.isChecked():
                return {"recovery": value.strip()}
            return {"pin": value}
        if not self.key_option.isChecked():
            return {}
        code = Fernet.generate_key().decode()
        dialog = QInputDialog(self)
        dialog.setWindowTitle("보안키 복구 코드 보관")
        dialog.setLabelText(
            "아래 코드를 별도 암호 관리 도구에 저장하세요. 키 분실 시 잠금 암호와 이 코드가 모두 필요합니다."
        )
        dialog.setTextValue(code)
        dialog.findChild(QLineEdit).setReadOnly(True)
        dialog.setOkButtonText("저장 완료")
        if not dialog.exec():
            return None
        confirmation, ok = QInputDialog.getText(
            self,
            "복구 코드 확인",
            "저장한 복구 코드를 다시 입력하세요.",
            QLineEdit.Password,
        )
        if not ok or confirmation.strip() != code:
            self.error.setText("복구 코드가 확인되지 않아 등록을 취소했습니다.")
            return None
        return {"pin": value, "enroll": code}

    def page(self, state):
        self.state = state
        self.protected = state in ("unlock", "admin") and uses_key(self.root)
        self.key_option.setChecked(False)
        self.key_option.setVisible(state in ("unlock", "admin"))
        self.key_option.setText(
            "복구 코드로 보안키 해제"
            if self.protected
            else "TrustKey · FIDO2 보안키 등록 (선택)"
        )
        self.key_fields()
        self.error.clear()
        self.entry.clear()
        self.confirm.clear()
        self.check_hangul()
        self.show_text.setChecked(False)
        self.reveal(False)
        setup = state in ("new", "admin")
        for widget in (self.label, self.entry, self.show_text):
            widget.setVisible(state != "ready")
        self.confirm.setVisible(setup)
        self.confirm_label.setVisible(setup)
        self.updates.setVisible(state == "ready")
        self.copy_address.setVisible(state == "ready")
        self.check_now.setVisible(state == "ready")
        self.secondary.setVisible(state in ("admin", "ready"))
        self.secondary.setText("이전 단계" if state == "admin" else "앱 종료")
        if state == "new":
            self.step.setText("처음 설정   1 / 2")
            self.title.setText("내 보고서 보호하기")
            self.hint.setText(
                "앱을 열 때 사용할 암호를 정하세요. 잊으면 보고서를 복구할 수 없으니 안전한 곳에 보관하세요."
            )
            self.update_length()
            self.primary.setText("다음  →  관리자 설정")
        elif state == "admin":
            self.step.setText("처음 설정   2 / 2")
            self.title.setText("관리자 계정 만들기")
            self.hint.setText(
                "브라우저에서 admin으로 로그인할 때 사용합니다. 잠금 암호와 다른 비밀번호를 정하세요."
            )
            self.update_length()
            self.primary.setText("설정 완료하고 대시보드 열기")
        elif state == "unlock":
            self.step.setText("이 컴퓨터")
            self.title.setText("잠금 해제")
            self.hint.setText(
                "처음 설정한 잠금 암호를 입력하세요. 관리자 비밀번호는 다음 로그인 화면에서 사용합니다."
            )
            self.label.setText("잠금 암호")
            self.primary.setText("잠금 해제하고 열기")
        else:
            self.step.setText(f"●  실행 중   v{VERSION}")
            self.title.setText("대시보드가 준비됐습니다")
            self.hint.setText(
                "브라우저에서 로그인하세요. 처음 만든 계정의 아이디는 admin입니다.\n\n브라우저를 닫아도 앱은 계속 실행됩니다. 작업을 마치면 이 창에서 앱을 종료하세요.\n\n"
                + self.url
            )
            self.hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.primary.setText("브라우저에서 다시 열기")
        self.entry.setFocus()
        QTimer.singleShot(0, self.adjustSize)

    def advance(self):
        if self.state == "unlock":
            self.submit()
        else:
            self.confirm.setFocus()

    def back(self):
        if self.state == "ready":
            self.close()
        else:
            self.phrase = None
            self.page("unlock" if (self.root / "keys.enc").exists() else "new")

    def submit(self):
        if self.state == "ready":
            if not QDesktopServices.openUrl(QUrl(self.url)):
                self.error.setText("위 주소를 복사해 브라우저에 붙여넣으세요.")
            return
        value = self.entry.text()
        if self.state != "unlock":
            if issue := self.length_issue(value):
                self.error.setText(issue)
                self.entry.setFocus()
                return
            if len(self.confirm.text()) < len(value):
                self.error.setText(
                    f"다시 입력란에 {len(value) - len(self.confirm.text())}자 더 입력하세요."
                )
                self.confirm.setFocus()
                return
            if value != self.confirm.text():
                self.error.setText("두 입력이 다릅니다. 다시 입력해 주세요.")
                self.confirm.selectAll()
                self.confirm.setFocus()
                return
            if self.state == "new":
                self.phrase = value
                self.page("admin")
                return
            if value == self.phrase:
                self.error.setText("잠금 암호와 다른 비밀번호를 사용하세요.")
                return
        else:
            self.phrase = value
        options = self.key_options()
        if options is None:
            return
        self.key_input.clear()
        self.show_text.setChecked(False)
        self.setEnabled(False)
        self.error.clear()
        self.primary.setText(
            "보안키를 터치하세요…" if "pin" in options else "데이터 준비 중…"
        )
        self.job = self.pool.submit(
            self.factory,
            self.root,
            self.phrase,
            value if self.state == "admin" else None,
            **options,
        )
        self.entry.clear()
        self.confirm.clear()
        self.timer.start(80)

    def poll(self):
        if not self.job.done():
            return
        self.timer.stop()
        self.setEnabled(True)
        try:
            app = self.job.result()

        except AdminSetupRequiredError:
            self.page("admin")
            return
        except Exception as exc:
            self.phrase = None
            self.back()
            self.error.setText(
                str(exc)
                if type(exc) is ValueError
                else "데이터를 열 수 없습니다. 저장 공간과 폴더 권한을 확인하세요."
            )
            return
        finally:
            self.job = None
        self.phrase = None
        try:
            server = create_server(app, host="127.0.0.1", port=0)
        except OSError:
            self.back()
            self.error.setText(
                "로컬 서버를 열 수 없습니다. 이 앱의 로컬 연결 권한을 확인하세요."
            )
            return
        self.url = f"http://127.0.0.1:{server.effective_port}/"
        self.server_pool = ThreadPoolExecutor(max_workers=1)
        self.server_pool.submit(serve, server, self.stop, app)
        self.page("ready")
        self.submit()
        if self.updates.isChecked():
            self.start_check()

    def copy_url(self):
        QApplication.clipboard().setText(self.url)
        self.copy_address.setText("복사 완료")
        QTimer.singleShot(2000, self.reset_copy_label)

    def reset_copy_label(self):
        self.copy_address.setText("주소 복사")

    def toggle_updates(self, enabled):
        self.settings.setValue("updates", enabled)
        if enabled:
            self.start_check()
        else:
            self.error.clear()

    def start_check(self, manual=False):
        if not self.update_timer.isActive():
            self.manual_check = manual
            self.check_now.setEnabled(False)
            self.check_now.setText("확인 중…")
            self.update_job = self.pool.submit(check_updates)
            self.update_timer.start(200)

    def update_result(self):
        if not self.update_job.done():
            return
        self.update_timer.stop()
        self.check_now.setEnabled(True)
        self.check_now.setText("새 버전 확인")
        if not self.manual_check and not self.updates.isChecked():
            return
        try:
            result = self.update_job.result()
        except Exception:
            self.error.setText("새 버전을 확인할 수 없습니다. 네트워크를 확인하세요.")
            return
        self.error.clear()
        if not result and self.manual_check:
            QMessageBox.information(
                self,
                "업데이트",
                f"현재 v{VERSION}입니다. 이 PC에 맞는 새 설치 파일이 없습니다.",
            )
        if result:
            version, url = result
            if QMessageBox.question(
                self,
                "업데이트",
                f"v{version} 다운로드 페이지를 열까요? 설치 전 데이터 폴더를 백업하세요.",
            ) == QMessageBox.Yes and not QDesktopServices.openUrl(QUrl(url)):
                self.error.setText(f"브라우저에서 다음 주소를 열어 주세요. {url}")

    def closeEvent(self, event):  # noqa: N802
        if self.job is not None:
            event.ignore()
            return
        if (
            self.state == "ready"
            and QMessageBox.question(
                self,
                "앱 종료",
                "대시보드 연결이 끊깁니다. 작업을 저장하고 종료하시겠어요?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            event.ignore()
            return
        self.update_timer.stop()
        self.stop.set()
        if self.state == "ready":
            self.server_pool.shutdown()
        self.pool.shutdown(wait=False)
        event.accept()


def acquire_instance_lock(root):
    lock = QLockFile(str(root.parent / (root.name + ".lock")))
    return lock if lock.tryLock(0) else None


def launch(root, factory):
    app = QApplication([])
    app.setApplicationName("CCE Platform")
    app.setStyle("Fusion")
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        QMessageBox.critical(
            None,
            "CCE Platform",
            "데이터 폴더를 만들 수 없습니다. 쓰기 권한을 확인하세요.",
        )
        return 1
    lock = acquire_instance_lock(root)
    if lock is None:
        QMessageBox.warning(
            None,
            "CCE Platform",
            "이미 실행 중인 CCE Platform 창을 확인하세요. 창이 없다면 폴더 권한을 확인하세요.",
        )
        return 1
    window = Launcher(root, factory)
    app.aboutToQuit.connect(window.stop.set)
    window.show()
    return app.exec()
