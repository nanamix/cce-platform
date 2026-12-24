"""Protect report content independently from the Flask session key."""

import re

from cryptography.fernet import Fernet
from flask import current_app
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

SENSITIVE = re.compile(
    r"(?i)\b(?:passw(?:or)?d|passwd|pwd|(?:access[_-]?)?token|secret|api[_-]?key|"
    r"authorization|authentication_string|cookie|private[_-]?key)\b[\x22\x27]?\s*[:=]|"
    r"\bBearer\s+\S+|-----BEGIN [^\n]*PRIVATE KEY-----|://[^/\s:]+:[^/\s]+@"
)


def protect_app(app):
    key = app.config.get("REPORT_KEY")
    if not key or key == app.secret_key:
        raise ValueError("CCE_REPORT_KEY에 세션 키와 다른 Fernet 키를 지정하세요.")
    app.extensions["reports"] = Fernet(key)


def redact(text):
    return "[민감정보 포함 항목 비공개]" if SENSITIVE.search(text) else text


class EncryptedText(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return current_app.extensions["reports"].encrypt(value.encode()).decode("ascii")

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return current_app.extensions["reports"].decrypt(value.encode("ascii")).decode()
