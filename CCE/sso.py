"""Interactive SSO. Only an existing account can authorize a new binding.

기존 계정으로 인증한 사용자만 새 SSO 연결을 승인할 수 있다."""

import json
import secrets
from datetime import timedelta
from http.client import HTTPException

import click
import jwt
from cryptography.fernet import InvalidToken
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.cli import with_appcontext
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from .auth import ROLES, authenticate, complete_login, session_version
from .database import write_lock
from .mfa import mandatory, verify_login
from .models import LoginAttempt, SSOIdentity, SSOTicket, Users, db
from .providers import LABELS, authorize, identify
from .remediation import now_utc
from .security import audit_event, fingerprint, reserve_login, stage_audit

sso = Blueprint("sso", __name__, url_prefix="/sso")
REMOTE_ERRORS = (
    OSError,
    HTTPException,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    OverflowError,
    RecursionError,
    jwt.PyJWTError,
)


def configured(name):
    provider = current_app.extensions["sso"].get(name)
    if not provider:
        abort(404)
    if not request.is_secure or request.host_url.rstrip("/") != provider.origin:
        abort(400)
    g.audit_target = name
    return provider


def issue(provider, phase, **values):
    handle = secrets.token_urlsafe(32)
    now = now_utc()
    payload = json.dumps(dict(context=provider.context, phase=phase, **values)).encode()
    db.session.execute(delete(SSOTicket).where(SSOTicket.expires <= now))
    db.session.add(
        SSOTicket(
            id=fingerprint("sso", handle),
            expires=now + timedelta(minutes=5),
            payload=current_app.extensions["report_primary"].encrypt(payload),
        )
    )
    db.session.commit()
    session["sso_ticket"] = handle


def ticket(provider, phase, *, consume=True):
    handle = session.pop("sso_ticket", None) if consume else session.get("sso_ticket")
    if not handle:
        abort(400)
    if consume:
        write_lock()
    row = db.session.get(SSOTicket, fingerprint("sso", handle))
    if not row or row.expires <= now_utc():
        abort(400)
    try:
        flow = json.loads(current_app.extensions["reports"].decrypt(row.payload))
    except InvalidToken:
        abort(400)
    if flow["context"] != provider.context or flow["phase"] != phase:
        abort(400)
    if consume:
        db.session.delete(row)
        db.session.commit()
    return flow


def throttle(username):
    seconds = reserve_login(username)
    if seconds:
        abort(429, retry_after=seconds)


def launch(name, link):
    provider = configured(name)
    # Limit anonymous outbound requests by source without sharing an account bucket.
    # 계정별 한도와 별도로 요청 출처에 따라 익명 외부 요청을 제한한다.
    throttle(secrets.token_urlsafe(32))
    owner = session.get("username") if link else None
    version = session.get("version") if link else None
    db.session.rollback()
    try:
        target, flow = authorize(provider, link=link)
    except REMOTE_ERRORS:
        abort(502)
    issue(
        provider, "callback", owner=owner, version=version, attempt=g.attempt_id, **flow
    )
    # End the same-origin POST before navigating to a different origin.
    # 다른 출처로 이동하기 전에 동일 출처 POST 요청을 종료한다.
    return render_template("sso_redirect.html", target=target, label=LABELS[name])


@sso.post("/<name>/start")
def start(name):
    if session.get("username"):
        abort(409)
    return launch(name, False)


@sso.post("/<name>/connect")
def connect(name):
    return launch(name, True)


def owner_for(flow):
    username = flow["owner"]
    user = db.session.get(Users, username)
    if not user or user.lv not in ROLES or flow["version"] != session_version(user):
        abort(403)
    if flow["link"] and (
        session.get("username") != username or session.get("version") != flow["version"]
    ):
        abort(403)
    return user


@sso.get("/<name>/callback")
def callback(name):
    if request.method != "GET":
        abort(405)
    provider = configured(name)
    flow = ticket(provider, "callback")
    args = request.args
    if (
        args.getlist("state") != [flow["state"]]
        or "error" in args
        or ("iss" in args and args.getlist("iss") != [provider.issuer])
        or len(args.getlist("code")) != 1
        or not 0 < len(args["code"]) <= 8192
    ):
        abort(400)
    try:
        identity, hint, mapped_role = identify(provider, flow, args["code"])
    except REMOTE_ERRORS:
        abort(403)
    g.attempt_id = flow["attempt"]
    write_lock()
    binding = db.session.get(SSOIdentity, (name, identity))
    link = flow["owner"] is not None
    if link:
        flow["link"] = True
        user = owner_for(flow)
        if mapped_role not in (None, user.lv) or not provider.permits(user.lv):
            abort(403)
        if (
            binding
            or SSOIdentity.query.filter_by(provider=name, user_id=user.id).first()
        ):
            abort(409)
    else:
        if not binding or session.get("username"):
            return render_template("sso_error.html", unlinked=True), 403
        user = db.session.get(Users, binding.user_id)
        if not user or user.lv not in ROLES:
            abort(403)
        if mapped_role not in (None, user.lv) or not provider.permits(user.lv):
            abort(403)
        if user.otp_token is None and not mandatory(user):
            complete_login(user, target=name, provider=provider)
            return redirect(url_for("index"))
    db.session.execute(delete(LoginAttempt).where(LoginAttempt.id == g.attempt_id))
    issue(
        provider,
        "confirm",
        identity=identity,
        mapped_role=mapped_role,
        hint=hint if link else None,
        owner=user.id,
        version=session_version(user),
        link=link,
        confirmation=secrets.token_urlsafe(24),
    )
    return redirect(url_for("sso.confirm", name=name))


@sso.route("/<name>/confirm", methods=["GET", "POST"])
def confirm(name):
    provider = configured(name)
    flow = ticket(provider, "confirm", consume=request.method == "POST")
    if request.method != "POST":
        user = owner_for(flow)
        return render_template(
            "sso_confirm.html",
            label=LABELS[name],
            link=flow["link"],
            confirmation=flow["confirmation"],
            hint=flow["hint"],
            otp=bool(user.otp_token) or mandatory(user),
        )
    if request.form.get("confirmation") != flow["confirmation"]:
        abort(400)
    g.audit_actor = flow["owner"]
    throttle(flow["owner"])
    write_lock()
    user = owner_for(flow)
    if flow["mapped_role"] not in (None, user.lv) or not provider.permits(user.lv):
        abort(403)
    binding = db.session.get(SSOIdentity, (name, flow["identity"]))
    if flow["link"]:
        if binding or not authenticate(user.id, request.form.get("password", "")):
            abort(403)
    elif not binding or binding.user_id != user.id or session.get("username"):
        abort(403)
    if not verify_login(user, request.form.get("otp", "")):
        abort(403)
    if flow["link"]:
        db.session.add(
            SSOIdentity(provider=name, identity=flow["identity"], user_id=user.id)
        )
        user.access_version += 1
        db.session.add(audit_event("sso_link", 200, name))
    try:
        complete_login(user, target=name, provider=None if flow["link"] else provider)
    except IntegrityError:
        db.session.rollback()
        abort(409)
    return redirect(url_for("sso.accounts" if flow["link"] else "index"))


@sso.get("/accounts")
def accounts():
    linked = {item.provider for item in SSOIdentity.query.filter_by(user_id=g.user.id)}
    return render_template(
        "sso_accounts.html",
        linked=linked,
        labels=LABELS,
        otp=bool(g.user.otp_token) or mandatory(g.user),
    )


def detach(user, name):
    binding = SSOIdentity.query.filter_by(user_id=user.id, provider=name).first()
    if not binding:
        return False
    db.session.delete(binding)
    user.access_version += 1
    db.session.add(
        audit_event("sso_unlink", 200, f"{name}:{fingerprint('user', user.id)}")
    )
    return True


@sso.post("/<name>/disconnect")
def disconnect(name):
    if name not in LABELS:
        abort(404)
    throttle(g.user.id)
    write_lock()
    db.session.refresh(g.user)
    if (
        session.get("version") != session_version(g.user)
        or not authenticate(g.user.id, request.form.get("password", ""))
        or not verify_login(g.user, request.form.get("otp", ""))
    ):
        abort(403)
    if not detach(g.user, name):
        abort(404)
    db.session.execute(delete(LoginAttempt).where(LoginAttempt.id == g.attempt_id))
    stage_audit(302, name)
    db.session.commit()
    session.clear()
    flash("SSO 연결을 해제했습니다. 다시 로그인하세요.")
    return redirect(url_for("login"))


@click.command("sso-unlink")
@click.argument("username")
@click.argument("provider", type=click.Choice(list(LABELS)))
@with_appcontext
def unlink_identity(username, provider):
    write_lock()
    user = db.session.get(Users, username)
    if not user or not detach(user, provider):
        raise click.ClickException("해당 연결이 없습니다.")
    db.session.commit()
    click.echo("연결을 해제하고 기존 세션을 만료했습니다.")


@sso.errorhandler(403)
@sso.errorhandler(409)
@sso.errorhandler(502)
@sso.errorhandler(400)
def failed(error):
    return render_template("sso_error.html", unlinked=False), error.code
