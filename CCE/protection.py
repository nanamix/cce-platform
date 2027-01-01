"""Protect report content independently from the Flask session key.

Flask 세션 키와 별도 키로 보고서 내용을 보호한다."""

import base64
import re

from cryptography.fernet import Fernet, MultiFernet
from flask import current_app
from sqlalchemy.types import TypeDecorator

from .db_types import LONG_TEXT

SENSITIVE = re.compile(
    r"(?i)\b(?:passw(?:or)?d|passwd|pwd|(?:access[_-]?)?token|secret|api[_-]?key|"
    r"authorization|authentication_string|cookie|private[_-]?key)\b[\x22\x27]?\s*[:=]|"
    r"\bBearer\s+\S+|-----BEGIN [^\n]*PRIVATE KEY-----|://[^/\s:]+:[^/\s]+@"
)


def protect_app(app):
    if not app.config.get("REPORT_KEY"):
        raise ValueError("CCE_REPORT_KEY에 세션 키와 다른 Fernet 키를 지정하세요.")
    used = {
        app.secret_key.encode() if isinstance(app.secret_key, str) else app.secret_key
    }
    for name in ("AUDIT_KEY", "METRICS_TOKEN"):
        value = app.config.get(name)
        if value:
            if (
                not re.fullmatch(r"[A-Za-z0-9_-]{32,128}={0,2}", value)
                or value.encode() in used
            ):
                raise ValueError("독립적인 감사 키와 지표 토큰을 지정하세요.")
            used.add(value.encode())
    ciphers = {}
    for name in ("REPORT_KEY", "PREVIOUS_REPORT_KEY", "MFA_KEY"):
        value = app.config.get(name)
        if not value:
            continue
        raw = base64.b64decode(value, altchars=b"-_", validate=True)
        if raw in used or base64.urlsafe_b64encode(raw) in used:
            raise ValueError(
                "CCE_REPORT_KEY와 이전 키, MFA 키, 세션 키를 서로 다르게 지정하세요."
            )
        used.add(raw)
        ciphers[name] = Fernet(value)
    app.extensions["report_primary"] = ciphers["REPORT_KEY"]
    app.extensions["mfa"] = ciphers.pop("MFA_KEY", None)
    app.extensions["reports"] = MultiFernet(list(ciphers.values()))


def redact(text):
    return "[민감정보 포함 항목 비공개]" if SENSITIVE.search(text) else text


class EncryptedText(TypeDecorator):
    impl = LONG_TEXT
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return current_app.extensions["reports"].encrypt(value.encode()).decode("ascii")

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return current_app.extensions["reports"].decrypt(value.encode("ascii")).decode()


class EncryptedIdentifier(EncryptedText):
    """Preserve existing SQLite VARCHAR declarations without rebuilding foreign keys."""

    cache_ok = True

    def __init__(self, length=None):
        super().__init__()
        self.length = length

    def load_dialect_impl(self, dialect):
        from sqlalchemy import String

        if dialect.name == "sqlite":
            return dialect.type_descriptor(String(self.length))
        return dialect.type_descriptor(LONG_TEXT)
