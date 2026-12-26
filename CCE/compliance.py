"""User-defined crosswalks. A mapped result is not a compliance certification.

사용자가 정의한 통제 항목 매핑이며 결과 자체가 준수 인증을 의미하지 않는다."""

import re
from collections import defaultdict

from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from .auth import admin_required
from .database import write_lock
from .models import Checklist, ControlMapping, db
from .remediation import now_utc
from .security import stage_audit
from .upload_processors import FORMATS

compliance = Blueprint("compliance", __name__)
FRAMEWORKS = ("KISA", "ISMS-P", "ISO 27001", "CIS", "CUSTOM")
VERDICTS = {"weak": "취약", "good": "양호", "review": "확인 필요"}


def mapping_rows(checklist_id):
    return (
        ControlMapping.query.filter_by(checklist_id=checklist_id)
        .order_by(
            ControlMapping.framework,
            ControlMapping.edition,
            ControlMapping.code,
            ControlMapping.item_id,
        )
        .all()
    )


def evaluate(report, records):
    if not report.controls_applied:
        return []
    results = defaultdict(list)
    for row in records:
        results[row.item_id].append(row.result.lower())
    groups = defaultdict(list)
    for row in mapping_rows(report.checklist_id):
        groups[(row.framework, row.edition, row.code, row.title)].append(row.item_id)
    output = []
    for (framework, edition, code, title), items in groups.items():
        if any("weak" in results[item] for item in items):
            verdict = "weak"
        elif all(results[item] == ["good"] for item in items):
            verdict = "good"
        else:
            verdict = "review"
        output.append(
            {
                "framework": framework,
                "edition": edition,
                "code": code,
                "title": title,
                "items": items,
                "verdict": verdict,
            }
        )
    return output


def add_mapping(checklist, rows):
    fields = {
        name: request.form.get(name, "").strip()
        for name in ("framework", "edition", "code", "title", "item_id")
    }
    prefixes = [FORMATS[checklist.platform][2]]
    if checklist.platform == "k8s":
        prefixes.append("KW")
    if (
        fields["framework"] not in FRAMEWORKS
        or any(
            not value.isprintable()
            or not 1 <= len(value) <= ControlMapping.__table__.columns[key].type.length
            for key, value in fields.items()
        )
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", fields["code"])
        or not re.fullmatch(
            r"(" + "|".join(prefixes) + r")-[0-9]{2}", fields["item_id"]
        )
    ):
        abort(400)
    for row in rows:
        if (
            all(getattr(row, k) == fields[k] for k in ("framework", "edition", "code"))
            and row.title != fields["title"]
        ):
            abort(409)
    db.session.add(ControlMapping(checklist_id=checklist.id, **fields))


@compliance.route("/checklists/<int:checklist_id>/controls", methods=["GET", "POST"])
@admin_required
def manage_controls(checklist_id):
    if not 0 < checklist_id < 2**31:
        abort(404)
    if request.method == "POST":
        write_lock()
    checklist = db.get_or_404(Checklist, checklist_id)
    rows = mapping_rows(checklist_id)
    g.audit_target = str(checklist_id)
    if request.method == "GET":
        return render_template(
            "controls.html",
            checklist=checklist,
            rows=rows,
            frameworks=FRAMEWORKS,
            prefix=FORMATS[checklist.platform][2],
        )
    if checklist.published_at:
        return "확정된 연결은 변경할 수 없습니다. 새 기준 버전을 등록하세요.", 409
    action = request.form.get("action")
    if action == "add":
        add_mapping(checklist, rows)
    elif action == "remove":
        row_id = request.form.get("mapping_id", type=int)
        row = next((r for r in rows if r.id == row_id), None)
        if row is None:
            abort(404)
        db.session.delete(row)
    elif action == "publish":
        if not rows:
            abort(400)
        checklist.published_at = now_utc()
    else:
        abort(400)
    try:
        stage_audit(302, f"{checklist_id}:{action}")
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return "이미 연결된 항목입니다.", 409
    return redirect(url_for("compliance.manage_controls", checklist_id=checklist_id))
