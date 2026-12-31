"""Initialize a local database or explicitly reset one account.

로컬 DB를 초기화하거나 지정한 계정 하나의 설정을 재설정한다."""

import argparse
from getpass import getpass

from app import create_app
from CCE.auth import hash_password
from CCE.models import Users, db
from CCE.schema import upgrade_database
from CCE.security import audit_event, fingerprint


class AdminSetupRequiredError(Exception):
    """The graphical launcher needs to request an initial password."""


def initialize(reset_user=None, *, interactive=True, initial_password=None):
    upgrade_database()
    username = "admin" if reset_user is None else reset_user
    user = db.session.get(Users, username)
    if reset_user is not None and not user:
        raise ValueError("존재하지 않는 사용자입니다.")
    if user and reset_user is None:
        if not interactive:
            return
        print(
            "기존 관리자 계정을 유지합니다. 변경하려면 --reset-password admin 을 사용하세요."
        )
        return
    if interactive:
        value = getpass("새 비밀번호 (15~256자): ")
        if value != getpass("비밀번호 확인: "):
            raise ValueError("비밀번호가 일치하지 않습니다.")
    elif initial_password is None:
        raise AdminSetupRequiredError
    else:
        value = initial_password
    if user is None:
        user = Users(id=username, lv=9)
    user.passwd = hash_password(value)
    db.session.add(user)
    action = "reset_password" if reset_user else "create_admin"
    db.session.add(audit_event(action, 200, fingerprint("user", username)))
    db.session.commit()
    if interactive:
        print("계정 설정을 완료했습니다.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset-password", metavar="USER")
    args = parser.parse_args()
    with create_app(bootstrap=True).app_context():
        try:
            initialize(args.reset_password)
        except ValueError as error:
            parser.error(str(error))


if __name__ == "__main__":
    main()
