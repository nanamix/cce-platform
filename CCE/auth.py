import hmac
from functools import wraps

from flask import abort, current_app, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .models import Users, db


def hash_password(value):
    if not 15 <= len(value) <= 256 or not value.strip():
        raise ValueError("비밀번호는 15~256자로 입력하세요.")
    return generate_password_hash(value)


def authenticate(username, password):
    if not username or len(username) > 128 or not password or len(password) > 256:
        return None
    user = db.session.get(Users, username)
    if not user or not user.passwd.startswith("scrypt:"):
        return None
    try:
        return user if check_password_hash(user.passwd, password) else None
    except (ValueError, TypeError, OverflowError):
        # A legacy value is never accepted or silently converted on login.
        return None


def session_version(user):
    # Invalidate existing sessions when a password is reset, without an extra column.
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return hmac.digest(key, user.passwd.encode(), "sha256").hex()


def require_user():
    if request.endpoint in (None, "login", "static"):
        return None
    username = session.get("username")
    g.user = db.session.get(Users, username) if username else None
    if not g.user or session.get("version") != session_version(g.user):
        session.clear()
        return redirect(url_for("login"))
    g.is_admin = g.user.lv == 9
    return None


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapped
