"""Enrollment is restricted to a local operator. Never send a seed to the browser.

로컬 운영자만 인증기를 등록할 수 있으며 시드 값을 브라우저에 보내지 않는다."""

import os
import re
import time

import click
import pyotp
from cryptography.fernet import InvalidToken
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import or_, update

from .models import Users, db
from .security import audit_event, fingerprint


def mandatory(user):
    return current_app.config["REQUIRE_MFA"] and user.lv in (5, 7, 9)


def verified_step(seed, code):
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    step = int(time.time()) // 30
    if pyotp.TOTP(seed).verify(code, for_time=step * 30):
        return step
    return None


def verify_login(user, code):
    if user.otp_token is None:
        return not mandatory(user)
    cipher = current_app.extensions.get("mfa")
    if not cipher:
        return False
    try:
        seed = cipher.decrypt(user.otp_token).decode("ascii")
    except (InvalidToken, UnicodeError):
        return False
    step = verified_step(seed, code)
    if step is None:
        return False
    # Consume a time step once, even across concurrent workers.
    # 여러 작업자가 동시에 처리해도 같은 시간 구간의 인증 코드는 한 번만 사용한다.
    result = db.session.execute(
        update(Users)
        .where(
            Users.id == user.id,
            Users.access_version == user.access_version,
            or_(Users.otp_step.is_(None), Users.otp_step < step),
        )
        .values(otp_step=step)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


@click.command("enroll-mfa")
@click.argument("username")
@click.option("--replace", is_flag=True, help="기존 인증기 교체 및 세션 만료")
@with_appcontext
def enroll_mfa(username, replace):
    cipher = current_app.extensions.get("mfa")
    seed = os.environ.get("CCE_MFA_ENROLL_SECRET", "").strip().upper()
    if not cipher or not re.fullmatch("[A-Z2-7]{32}", seed):
        raise click.ClickException(
            "독립된 CCE_MFA_KEY와 계정별 32자리 Base32 등록 키가 필요합니다."
        )
    user = db.session.get(Users, username)
    if not user:
        raise click.ClickException("존재하지 않는 사용자입니다.")
    if user.otp_token is not None and not replace:
        raise click.ClickException(
            "이미 등록되었습니다. 인증기 교체에는 --replace가 필요합니다."
        )
    code = click.prompt(
        "인증기에서 현재 6자리 코드를 입력하세요", hide_input=True, type=str
    )
    step = verified_step(seed, code)
    if step is None:
        raise click.ClickException("인증 코드 또는 서버 시각을 확인하세요.")
    result = db.session.execute(
        update(Users)
        .where(Users.id == username, Users.access_version == user.access_version)
        .values(
            otp_token=cipher.encrypt(seed.encode("ascii")),
            otp_step=step,
            access_version=Users.access_version + 1,
        )
    )
    if result.rowcount != 1:
        raise click.ClickException(
            "등록 중 계정 정보가 변경되었습니다. 계정 상태를 확인한 후 MFA 등록을 다시 실행하세요."
        )
    db.session.add(
        audit_event(
            "mfa_replace" if replace else "mfa_enroll",
            200,
            fingerprint("user", username),
        )
    )
    db.session.commit()
    click.echo("등록 완료. 다음 인증 코드부터 로그인할 수 있습니다.")
