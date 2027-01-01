import hmac
from datetime import UTC, datetime
from functools import wraps

from flask import abort, current_app, g, redirect, request, session, url_for
from sqlalchemy import delete
from werkzeug.security import check_password_hash, generate_password_hash

from .database import write_lock
from .mfa import mandatory
from .models import LoginAttempt, Users, db
from .security import stage_audit

ROLES = {1: "일반", 3: "부서장", 5: "자산 담당자", 7: "검토자", 9: "관리자"}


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
        # 로그인 시 이전 형식의 값을 허용하거나 자동 변환하지 않는다.
        return None


def session_version(user):
    # Invalidate old sessions on password, enrollment or role changes.
    # 비밀번호, 인증기 등록 상태 또는 역할이 바뀌면 기존 세션을 무효화한다.
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    payload = f"{user.passwd}:{user.access_version}:{mandatory(user)}"
    return hmac.digest(key, payload.encode(), "sha256").hex()


def complete_login(user, status=302, target=None, *, provider=None):
    g.audit_actor = user.id
    if g.get("attempt_id"):
        db.session.execute(delete(LoginAttempt).where(LoginAttempt.id == g.attempt_id))
    stage_audit(status, target)
    user.lastlogin = datetime.now(UTC)
    db.session.commit()
    session.clear()
    session.permanent = True
    session.update(username=user.id, version=session_version(user))
    if provider:
        session["sso_source"] = provider.source


def require_user():
    if request.endpoint in (
        None,
        "login",
        "static",
        "health",
        "insights.metrics",
        "agents.schedule",
        "agents.ingest",
        "sso.start",
        "sso.callback",
        "sso.confirm",
    ):
        return None
    username = session.get("username")
    g.user = db.session.get(Users, username) if username else None
    if (
        not g.user
        or (
            "sso_source" in session
            and not any(
                provider.source == session["sso_source"] and provider.permits(g.user.lv)
                for provider in current_app.extensions["sso"].values()
            )
        )
        or g.user.lv not in ROLES
        or session.get("version") != session_version(g.user)
    ):
        session.clear()
        if request.path.startswith("/api/"):
            abort(401)
        return redirect(url_for("login"))
    g.is_admin = g.user.lv == 9
    g.read_only = g.user.lv == 7
    g.review_all = g.read_only or g.is_admin
    g.asset_writer = g.user.lv == 5 or g.is_admin
    g.mask_assets = current_app.config.get("MASK_ASSET_DETAILS") and not g.asset_writer
    if g.mask_assets and request.endpoint in {
        "reports.export_report",
        "reports.export_csv",
    }:
        abort(403)
    if (
        g.read_only
        and request.method not in ("GET", "HEAD", "OPTIONS")
        and request.endpoint not in ("logout", "sso.connect", "sso.disconnect")
    ):
        abort(403)
    return None


def asset_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.asset_writer:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def lock_admin():
    version = g.user.access_version
    write_lock()
    db.session.refresh(g.user)
    if g.user.lv != 9 or g.user.access_version != version:
        abort(403)


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapped
