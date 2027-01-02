import os
import re
from ipaddress import ip_address
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFError, CSRFProtect, generate_csrf
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from CCE.agents import agents, ingest, register_agent, revoke_agent
from CCE.api import api
from CCE.audit import audit, verify_audit
from CCE.aurora import check_aurora
from CCE.auth import (
    ROLES,
    admin_required,
    asset_required,
    authenticate,
    complete_login,
    hash_password,
    require_user,
)
from CCE.aws_inventory import sync_ec2
from CCE.backup import backup, restore, verify_backup
from CCE.candidates import reviews
from CCE.compliance import compliance
from CCE.cve import catalog, sync_cves
from CCE.cve_alerts import notify_critical
from CCE.database import check_ready, write_lock
from CCE.db_config import guard_writer
from CCE.downloads import (
    ARCHIVE_HELP,
    HELD,
    HELD_LABELS,
    RELEASES,
    catalog_history,
    download,
    read_archive,
)
from CCE.evidence import evidence
from CCE.findings import dashboard_data, findings
from CCE.insights import insights, ops_snapshot
from CCE.inventory import normalize_host
from CCE.issues import patch_issue
from CCE.mfa import enroll_mfa, verify_login
from CCE.models import (
    AgentSchedule,
    AssetInfo,
    Finding,
    InstalledRelease,
    PatchRequest,
    UploadFile,
    Users,
    db,
)
from CCE.monthly import monthly, monthly_report
from CCE.notifications import notify
from CCE.patches import patches
from CCE.platforms import ASSET_PLATFORMS, PLATFORM_GROUPS
from CCE.protection import protect_app
from CCE.providers import configure
from CCE.report_storage import configure_storage
from CCE.reports import reports
from CCE.retention import retention
from CCE.roles import roles
from CCE.rotation import rotate_reports
from CCE.schema import check_binding
from CCE.security import audit_response, fingerprint, reserve_login, stage_audit
from CCE.sso import sso, unlink_identity
from CCE.tenants import configure_scope
from CCE.transfer import copy_database
from CCE.upload_processors import FORMATS


def asset_fields(form):
    fields = {
        name: form.get(name, "").strip()
        for name in (
            "asset_type",
            "ip_address",
            "platform",
            "purpose",
            "manager_main",
            "manager_sub",
            "memo",
        )
    }
    if fields["asset_type"] not in {"server", "cloud"}:
        abort(400)
    if fields["platform"] == "__custom__":
        custom = form.get("custom_platform", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9가-힣][A-Za-z0-9가-힣 ._+-]{0,19}", custom):
            abort(400)
        aliases = {label.casefold(): code for code, label in ASSET_PLATFORMS.items()}
        fields["platform"] = aliases.get(custom.casefold(), custom.lower())
    elif fields["platform"] not in ASSET_PLATFORMS:
        abort(400)
    if "%" in fields["ip_address"]:
        abort(400)
    for name, value in fields.items():
        if len(value) > (AssetInfo.__table__.columns[name].type.length or 4096):
            abort(400)
    try:
        fields["ip_address"] = str(ip_address(fields["ip_address"]))
    except ValueError:
        abort(400)
    try:
        fields["hostname"] = normalize_host(form.get("hostname", ""))
    except ValueError:
        abort(400)
    return fields


def create_app(config=None, *, tenant_id=None, bootstrap=False):
    app = Flask(__name__)
    app.config.from_pyfile("config.py")
    if config:
        app.config.update(config)
    configure_scope(app, tenant_id or os.environ.get("CCE_TENANT_ID"))
    if len(app.secret_key) < 32:
        raise ValueError("CCE_SECRET_KEY는 최소 32자가 필요합니다.")
    protect_app(app)
    configure(app)
    configure_storage(app)
    upload_dir = Path(app.config["UPLOAD_FOLDER"])
    upload_dir.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    upload_dir.mkdir(mode=0o700, exist_ok=True)
    db.init_app(app)
    with app.app_context():
        guard_writer(db.engine, app.config.get("ENV_PREFIX", "CCE_"))
        if db.engine.dialect.name == "sqlite":

            @event.listens_for(db.engine, "connect")
            def enable_constraints(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")

        if not bootstrap and (
            app.config.get("TENANT_ID")
            or app.config.get("CHECK_BINDING")
            or (
                config is None
                and (
                    db.engine.dialect.name != "sqlite"
                    or Path(db.engine.url.database or "").is_file()
                )
            )
        ):
            try:
                with db.engine.connect() as conn:
                    check_binding(conn)
            finally:
                db.engine.dispose()

    app.register_blueprint(audit)
    app.register_blueprint(insights)
    app.cli.add_command(ops_snapshot)
    app.cli.add_command(verify_audit)
    app.jinja_env.globals.update(
        roles=ROLES,
        platform_groups=PLATFORM_GROUPS,
        platform_names=ASSET_PLATFORMS,
        xml_platforms=FORMATS,
    )
    app.register_blueprint(sso)
    app.cli.add_command(unlink_identity)
    app.register_blueprint(api)
    app.register_blueprint(agents)
    app.cli.add_command(register_agent)
    app.cli.add_command(notify)
    app.cli.add_command(revoke_agent)
    app.register_blueprint(compliance)
    app.register_blueprint(evidence)
    app.register_blueprint(roles)
    app.cli.add_command(enroll_mfa)
    app.register_blueprint(reports)
    app.register_blueprint(findings)
    app.register_blueprint(monthly)
    app.cli.add_command(monthly_report)
    app.cli.add_command(retention)
    app.cli.add_command(copy_database)
    app.cli.add_command(check_aurora)
    app.register_blueprint(catalog)
    app.register_blueprint(patches)
    app.register_blueprint(reviews)
    app.cli.add_command(sync_cves)
    app.cli.add_command(sync_ec2)
    app.cli.add_command(patch_issue)
    app.cli.add_command(notify_critical)
    app.cli.add_command(backup)
    app.cli.add_command(verify_backup)
    app.cli.add_command(restore)
    app.cli.add_command(rotate_reports)

    @app.before_request
    def enforce_https():
        if (
            app.config.get("REQUIRE_HTTPS") or app.extensions["sso"]
        ) and not request.is_secure:
            abort(400)

    app.before_request(require_user)
    csrf = CSRFProtect(app)
    csrf.exempt(
        ingest
    )  # HTTPS bearer only, never accepts session credentials. / HTTPS Bearer 인증만 허용하며 세션 자격증명을 받지 않는다.
    app.after_request(audit_response)

    @app.after_request
    def security_headers(response):
        if (
            request.path.startswith("/api/")
            and response.status_code >= 400
            and not response.is_json
        ):
            response.set_data(
                app.json.dumps(
                    {
                        "error": response.status_code,
                        "message": response.status.split(" ", 1)[-1],
                    }
                )
            )
            response.mimetype = "application/json"
        if app.config.get("REQUIRE_HTTPS") and request.is_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = (
            "no-referrer" if request.endpoint == "sso.callback" else "same-origin"
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        return "요청이 만료되었습니다. 페이지를 새로고침하세요.", 400

    @app.errorhandler(400)
    def bad_request(error):
        return "입력값과 형식을 확인하세요.", 400

    @app.errorhandler(403)
    def forbidden(error):
        if request.endpoint == "download_static":
            return "배포가 보류된 점검 파일입니다.", 403
        return "이 작업을 수행할 권한이 없습니다.", 403

    @app.errorhandler(404)
    def not_found(error):
        return "요청한 정보를 찾을 수 없습니다.", 404

    @app.errorhandler(413)
    def too_large(error):
        return "요청 크기 또는 필드 수가 제한을 초과했습니다.", 413

    @app.errorhandler(SQLAlchemyError)
    def database_error(error):
        db.session.rollback()
        app.logger.error("Database failure: %s", type(error).__name__)
        return "데이터를 처리할 수 없습니다.", 500

    @app.route("/api/v1/session", methods=["GET", "POST"])
    @app.route("/login", methods=["GET", "POST"])
    def login():
        as_json = request.path == "/api/v1/session"
        if as_json and request.method == "GET":
            return {"csrf_token": generate_csrf()}
        if request.method == "POST":
            data = request.get_json() if as_json else request.form
            if not isinstance(data, dict) or any(
                not isinstance(data.get(field, ""), str)
                or "\x00" in data.get(field, "")
                for field in ("username", "password", "otp")
            ):
                abort(400)
            username = data.get("username", "").strip()
            g.audit_actor = username
            retry = reserve_login(username)
            if retry:
                if as_json:
                    return {"error": "rate_limited"}, 429, {"Retry-After": str(retry)}
                return (
                    render_template("login.html", retry=retry),
                    429,
                    {"Retry-After": str(retry)},
                )
            user = authenticate(username, data.get("password"))
            if user and user.lv in ROLES and verify_login(user, data.get("otp", "")):
                complete_login(user, 200 if as_json else 302)
                if as_json:
                    g.pop("csrf_token", None)
                    return {
                        "username": user.id,
                        "role": ROLES[user.lv],
                        "csrf_token": generate_csrf(),
                    }
                return redirect(url_for("index"))
            if as_json:
                abort(401)
            flash("아이디, 비밀번호 또는 인증 코드를 확인하세요.")
        return render_template("login.html")

    @app.delete("/api/v1/session")
    @app.post("/logout")
    def logout():
        g.audit_actor = g.user.id
        session.clear()
        if request.method == "DELETE":
            return "", 204
        return redirect(url_for("login"))

    @app.get("/healthz")
    def health():
        try:
            if check_ready():
                return {"status": "ok"}
        except SQLAlchemyError:
            db.session.rollback()
        return {"status": "unavailable"}, 503

    @app.get("/")
    def index():
        return render_template("index.html", **dashboard_data())

    @app.get("/download_content")
    def download_content():
        statuses = {name: read_archive(name)[0] for name in RELEASES}
        g.collector_checks = {
            name: f"{name}:{status}:{RELEASES[name][1]}"
            for name, status in statuses.items()
        }
        return render_template(
            "download_content.html",
            releases=RELEASES,
            history=catalog_history,
            statuses=statuses,
            archive_help=ARCHIVE_HELP,
            ready=sum(status == "다운로드 가능" for status in statuses.values()),
            missing=sum(status == "미설치" for status in statuses.values()),
            held=HELD,
            labels=HELD_LABELS,
            directory=app.config["DOWNLOAD_DIR"]
            if app.config.get("DESKTOP_MODE")
            else None,
        )

    @app.get("/download/<filename>")
    def download_static(filename):
        return download(filename)

    @app.route("/asset_info", methods=["GET", "POST"])
    @asset_required
    def asset_info():
        if request.method == "POST":
            write_lock()
            asset = AssetInfo(**asset_fields(request.form))
            db.session.add(asset)
            db.session.flush()
            stage_audit(302, str(asset.id))
            db.session.commit()
            flash("자산정보가 등록되었습니다.")
            return redirect(url_for("asset_info"))
        assets = AssetInfo.query.order_by(AssetInfo.id.desc()).all()
        return render_template("asset_info.html", assets=assets, asset=None)

    @app.post("/asset_info/delete/<int:asset_id>")
    @admin_required
    def asset_delete(asset_id):
        if asset_id >= 2**63:
            abort(404)
        write_lock()
        if InstalledRelease.query.filter_by(asset_id=asset_id).first():
            return "먼저 자산의 설치 제품을 해제하세요.", 409
        if AgentSchedule.query.filter_by(asset_id=asset_id).first():
            return "등록된 점검 일정을 먼저 해제하세요.", 409
        if PatchRequest.query.filter_by(asset_id=asset_id).first():
            return "패치 이력이 있는 자산은 삭제할 수 없습니다.", 409
        if Finding.query.filter_by(asset_id=asset_id).first():
            return "조치 이력이 있는 자산은 삭제할 수 없습니다.", 409
        if UploadFile.query.filter_by(asset_id=asset_id).first():
            return "연결된 점검 이력을 먼저 해제하세요.", 409
        db.session.delete(db.get_or_404(AssetInfo, asset_id))
        stage_audit(302, str(asset_id))
        db.session.commit()
        flash("자산정보가 삭제되었습니다.")
        return redirect(url_for("asset_info"))

    @app.route("/asset_info/edit/<int:asset_id>", methods=["GET", "POST"])
    @asset_required
    def asset_edit(asset_id):
        if asset_id >= 2**63:
            abort(404)
        g.audit_target = str(asset_id)
        if request.method == "POST":
            write_lock()
        asset = db.get_or_404(AssetInfo, asset_id)
        if request.method == "POST":
            fields = asset_fields(request.form)
            if any(
                fields[k] != getattr(asset, k)
                for k in ("platform", "ip_address", "hostname")
            ) and (
                UploadFile.query.filter_by(asset_id=asset_id).first()
                or AgentSchedule.query.filter_by(asset_id=asset_id).first()
                or Finding.query.filter_by(asset_id=asset_id).first()
                or PatchRequest.query.filter_by(asset_id=asset_id).first()
                or InstalledRelease.query.filter_by(asset_id=asset_id).first()
            ):
                return (
                    "설치 제품, 점검 또는 조치 이력이 있는 자산의 식별 정보는 변경할 수 없습니다.",
                    409,
                )
            for name, value in fields.items():
                setattr(asset, name, value)
            stage_audit(302, str(asset_id))
            db.session.commit()
            flash("자산정보가 수정되었습니다.")
            return redirect(url_for("asset_info"))
        return render_template("asset_edit.html", asset=asset)

    @app.route("/user_regi", methods=["GET", "POST"])
    @admin_required
    def user_regi():
        if request.method == "GET":
            return render_template("user_regi.html")
        username = request.form.get("id", "").strip()
        level = request.form.get("lv", type=int)
        dept = {
            key: request.form.get(key, "").strip()
            for key in ("dept", "dept_name", "up_dept")
        }
        if (
            not username
            or len(username) > 128
            or level not in ROLES
            or any(len(v) > 128 for v in dept.values())
        ):
            return render_template(
                "user_regi.html", error="아이디, 레벨, 부서를 확인하세요."
            ), 400
        try:
            hashed = hash_password(request.form.get("passwd", ""))
        except ValueError as error:
            return render_template("user_regi.html", error=str(error)), 400
        db.session.add(Users(id=username, lv=level, passwd=hashed, **dept))
        stage_audit(200, fingerprint("user", username))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return render_template(
                "user_regi.html", error="이미 존재하는 사용자 ID입니다."
            ), 409
        return render_template(
            "user_regi.html", success="사용자 등록이 완료되었습니다."
        )

    return app
