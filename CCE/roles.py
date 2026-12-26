"""Access is derived from the current account on every request.

요청마다 현재 계정을 기준으로 접근 권한을 결정한다."""

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from .auth import ROLES, admin_required
from .database import write_lock
from .models import Finding, Users, db
from .security import fingerprint, stage_audit

roles = Blueprint("roles", __name__)


@roles.route("/roles", methods=["GET", "POST"])
@admin_required
def manage_roles():
    if request.method == "POST":
        name = request.form.get("username", "")
        level = request.form.get("lv", type=int)
        if not name or level not in ROLES:
            abort(400)
        if name == g.user.id:
            abort(403)
        write_lock()
        # A second administrator may have revoked this session while the lock waited.
        # 잠금 대기 중 다른 관리자가 세션을 취소했을 수 있다.
        version = g.user.access_version
        db.session.refresh(g.user)
        if g.user.lv != 9 or g.user.access_version != version:
            abort(403)
        target = db.get_or_404(Users, name)
        if target.access_version != request.form.get("version", type=int):
            return "계정이 변경되었습니다. 다시 조회하세요.", 409
        if (
            level == 7
            and Finding.query.filter(
                Finding.assignee == name, Finding.state != "closed"
            ).first()
        ):
            return "미완료 항목의 담당자를 먼저 변경하세요.", 409
        previous = target.lv
        target.lv = level
        target.access_version += 1
        stage_audit(302, f"{fingerprint('user', name)}:{previous}->{level}")
        db.session.commit()
        return redirect(url_for("roles.manage_roles"))
    accounts = (
        db.session.query(
            Users.id,
            Users.lv,
            Users.access_version,
            Users.otp_token.is_not(None).label("enrolled"),
        )
        .order_by(Users.id)
        .all()
    )
    return render_template("roles.html", accounts=accounts)
