from datetime import UTC, datetime, timedelta

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import column_property, deferred

from .db_types import LONG_TEXT, STRING, TIMESTAMP
from .protection import EncryptedIdentifier, EncryptedText

db = SQLAlchemy(session_options={"expire_on_commit": False})


class Users(db.Model):
    __tablename__ = "user"
    id = db.Column(STRING, primary_key=True)
    lv = db.Column(db.Integer)
    passwd = db.Column(STRING, nullable=False)
    otp_token = db.Column(db.LargeBinary)
    otp_step = db.Column(db.BigInteger)
    access_version = db.Column(db.Integer, nullable=False, server_default="0")
    lastlogin = db.Column(TIMESTAMP)
    dept = db.Column(STRING, nullable=True)
    dept_name = db.Column(STRING, nullable=True)
    up_dept = db.Column(STRING, nullable=True)


class Depts(db.Model):
    __tablename__ = "dept"
    dept = db.Column(STRING, primary_key=True)
    dept_name = db.Column(STRING, nullable=False)
    up_dept = db.Column(STRING, nullable=False)


class UploadFile(db.Model):
    __tablename__ = "upload_file"
    controls_applied = db.Column(
        db.Boolean, nullable=False, server_default=db.false(), default=False
    )
    checklist_id = db.Column(db.Integer, db.ForeignKey("checklist.id"))
    checklist = db.relationship("Checklist")
    id = db.Column(db.Integer, primary_key=True)
    __table_args__ = (db.Index("ix_upload_owner_time", "reg_name", "upload_time"),)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset_info.id"), index=True)
    hostname = db.Column(EncryptedIdentifier(253))
    match_status = db.Column(
        db.String(16), nullable=False, default="pending", server_default="pending"
    )
    profile = db.Column(db.String(32))
    filename = db.Column(STRING, unique=True)
    checked_at = db.Column(TIMESTAMP)
    upload_time = db.Column(TIMESTAMP, default=lambda: datetime.now(UTC))
    systems = db.Column(STRING, nullable=True)
    ip_addresses = db.relationship(
        "IPAddress", backref="upload_file", cascade="all, delete-orphan"
    )
    reg_name = db.Column(STRING, nullable=True)


class IPAddress(db.Model):
    __tablename__ = "ip_address"
    id = db.Column(db.Integer, primary_key=True)
    upload_file_id = db.Column(
        db.Integer, db.ForeignKey("upload_file.id"), nullable=False
    )
    ip = db.Column(EncryptedIdentifier(), nullable=False)


class UploadRecord(db.Model):
    __tablename__ = "upload_record"
    __table_args__ = (db.Index("ix_upload_record_upload_file_id", "upload_file_id"),)
    id = db.Column(db.Integer, primary_key=True)
    upload_file_id = db.Column(
        db.Integer, db.ForeignKey("upload_file.id"), nullable=False
    )
    item_id = db.Column(db.String(10), nullable=False)
    result = db.Column(db.String(20), nullable=False)
    comment = db.Column(EncryptedText())
    data = db.Column(EncryptedText())
    ip = db.Column(EncryptedIdentifier(), nullable=False)
    reg_name = db.Column(STRING, nullable=True)


class AssetInfo(db.Model):
    __tablename__ = "asset_info"
    __table_args__ = (db.Index("ix_asset_platform", "platform"),)
    hostname = db.Column(EncryptedIdentifier(253))
    id = db.Column(
        db.Integer, primary_key=True, autoincrement=True
    )  # Sequence number (automatic) / 순번 (자동)
    asset_type = db.Column(
        db.String(20), nullable=False
    )  # Asset type (server or cloud) / 자산종류 (server/cloud)
    ip_address = db.Column(
        EncryptedIdentifier(45), nullable=False
    )  # IP address / IP 주소
    platform = db.Column(db.String(20), nullable=False)  # Platform / 플랫폼
    purpose = db.Column(db.String(100))  # Purpose / 용도
    manager_main = db.Column(db.String(50))  # Primary administrator / 관리자(정)
    manager_sub = db.Column(db.String(50))  # Backup administrator / 관리자(부)
    memo = db.Column(LONG_TEXT)  # Notes / 메모


class LoginAttempt(db.Model):
    __tablename__ = "login_attempt"
    id = db.Column(db.String(32), primary_key=True)
    source = db.Column(db.String(64), nullable=False, index=True)
    account = db.Column(db.String(64), nullable=False, index=True)
    timestamp = db.Column(db.Integer, nullable=False, index=True)


class TenantBinding(db.Model):
    __tablename__ = "tenant_binding"
    slot = db.Column(db.String(8), primary_key=True)
    tenant = db.Column(db.String(48), nullable=False)


class AuditEvent(db.Model):
    mac = db.Column(db.String(64))
    __tablename__ = "audit_event"
    id = db.Column(db.Integer, primary_key=True)
    created = db.Column(
        TIMESTAMP, default=lambda: datetime.now(UTC), nullable=False, index=True
    )
    action = db.Column(db.String(48), nullable=False)
    status = db.Column(db.Integer, nullable=False)
    actor = db.Column(db.String(64))
    source = db.Column(db.String(64))
    target = db.Column(db.String(96))


class Checklist(db.Model):
    __tablename__ = "checklist"
    __table_args__ = (
        db.UniqueConstraint("platform", "name", "version", name="uq_checklist_version"),
    )
    id = db.Column(db.Integer, primary_key=True)
    platform = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(80), nullable=False)
    version = db.Column(db.String(32), nullable=False)
    published_at = db.Column(TIMESTAMP)


class Finding(db.Model):
    __tablename__ = "finding"
    __table_args__ = (
        db.UniqueConstraint(
            "asset_id", "checklist_id", "item_id", name="uq_finding_item"
        ),
        db.Index("ix_finding_queue", "state", "due"),
    )
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset_info.id"), nullable=False)
    asset = db.relationship("AssetInfo")
    checklist_id = db.Column(db.Integer, db.ForeignKey("checklist.id"), nullable=False)
    checklist = db.relationship("Checklist")
    item_id = db.Column(db.String(10), nullable=False)
    state = db.Column(db.String(16), nullable=False, default="new")
    severity = db.Column(db.String(12), nullable=False, default="unrated")
    assignee = db.Column(STRING, db.ForeignKey("user.id"), index=True)
    due = db.Column(db.Date)
    sla_due = db.Column(db.Date)
    exception_until = db.Column(db.Date)
    last_weak = db.Column(TIMESTAMP, nullable=False)
    review_at = db.Column(TIMESTAMP)
    resolved_at = db.Column(TIMESTAMP)
    recurrences = db.Column(db.Integer, nullable=False, default=0)
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}


class FindingEvent(db.Model):
    __tablename__ = "finding_event"
    __table_args__ = (db.Index("ix_event_created", "created"),)
    severity = db.Column(db.String(12))
    id = db.Column(db.Integer, primary_key=True)
    finding_id = db.Column(
        db.Integer, db.ForeignKey("finding.id"), nullable=False, index=True
    )
    finding = db.relationship("Finding")
    created = db.Column(TIMESTAMP, nullable=False, default=lambda: datetime.now(UTC))
    actor = db.Column(db.String(128), nullable=False)
    action = db.Column(db.String(20), nullable=False)
    note = db.Column(EncryptedText())
    evidence = deferred(db.Column(EncryptedText()))
    report_id = db.Column(
        db.Integer, db.ForeignKey("upload_file.id", ondelete="SET NULL"), index=True
    )
    checked_at = db.Column(TIMESTAMP)
    sla_due = db.Column(db.Date)


class ControlMapping(db.Model):
    __tablename__ = "control_mapping"
    __table_args__ = (
        db.UniqueConstraint(
            "checklist_id",
            "framework",
            "edition",
            "code",
            "item_id",
            name="uq_control_item",
        ),
    )
    id = db.Column(db.Integer, primary_key=True)
    checklist_id = db.Column(db.Integer, db.ForeignKey("checklist.id"), nullable=False)
    framework = db.Column(db.String(32), nullable=False)
    edition = db.Column(db.String(32), nullable=False)
    code = db.Column(db.String(48), nullable=False)
    title = db.Column(db.String(120), nullable=False)
    item_id = db.Column(db.String(10), nullable=False)


class AgentSchedule(db.Model):
    __tablename__ = "agent_schedule"
    id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset_info.id"), nullable=False)
    checklist_id = db.Column(db.Integer, db.ForeignKey("checklist.id"), nullable=False)
    __table_args__ = (
        db.UniqueConstraint("asset_id", "checklist_id", name="uq_agent_scope"),
    )
    asset = db.relationship("AssetInfo")
    checklist = db.relationship("Checklist")
    credential = db.Column(db.String(64), nullable=False, unique=True)
    hours = db.Column(db.Integer, nullable=False)
    started = db.Column(TIMESTAMP, nullable=False)
    expires = db.Column(TIMESTAMP, nullable=False)
    last_checked = db.Column(TIMESTAMP)
    last_digest = db.Column(db.String(64))

    @property
    def due(self):
        return (self.last_checked or self.started) + timedelta(hours=self.hours)


class Delivery(db.Model):
    __tablename__ = "delivery"
    day = db.Column(db.Date, primary_key=True)
    channel = db.Column(db.String(12), primary_key=True)
    state = db.Column(db.String(12), nullable=False)
    attempts = db.Column(db.Integer, nullable=False)
    updated = db.Column(TIMESTAMP, nullable=False)


class SSOIdentity(db.Model):
    __tablename__ = "sso_identity"
    provider = db.Column(db.String(16), primary_key=True)
    identity = db.Column(db.String(64), primary_key=True)
    user_id = db.Column(
        STRING, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False
    )
    __table_args__ = (
        db.UniqueConstraint("user_id", "provider", name="uq_sso_user_provider"),
    )


class SSOTicket(db.Model):
    __tablename__ = "sso_ticket"
    id = db.Column(db.String(64), primary_key=True)
    expires = db.Column(TIMESTAMP, nullable=False, index=True)
    payload = db.Column(db.LargeBinary, nullable=False)


class CVE(db.Model):
    __tablename__ = "cve"
    id = db.Column(db.String(40), primary_key=True)
    status = db.Column(db.String(48), nullable=False)
    published = db.Column(TIMESTAMP, nullable=False)
    modified = db.Column(TIMESTAMP, nullable=False, index=True)
    cvss = db.Column(db.String(8))
    score = db.Column(
        db.Integer
    )  # integer tenths, identical across DB engines / DB 엔진과 무관하게 소수점 첫째 자리까지의 값을 정수로 저장한다.
    severity = db.Column(db.String(12), nullable=False, index=True)
    kev = db.Column(db.Date)
    priority = column_property(
        db.case(
            (severity == "rejected", None),
            (kev.is_not(None) | (severity == "critical"), "P1"),
            (severity.in_(("high", "unknown")), "P2"),
            (severity == "medium", "P3"),
            else_="P4",
        )
    )


class CVESync(db.Model):
    __tablename__ = "cve_sync"
    id = db.Column(db.String(8), primary_key=True)
    since = db.Column(TIMESTAMP, nullable=False)
    through = db.Column(TIMESTAMP, nullable=False)
    completed = db.Column(TIMESTAMP, nullable=False)


class PatchRequest(db.Model):
    __tablename__ = "patch_request"
    __table_args__ = (
        db.UniqueConstraint("cve_id", "asset_id", "active", name="uq_active_patch"),
    )
    id = db.Column(db.Integer, primary_key=True)
    cve_id = db.Column(db.String(40), db.ForeignKey("cve.id"), nullable=False)
    cve = db.relationship("CVE")
    asset_id = db.Column(
        db.Integer, db.ForeignKey("asset_info.id"), nullable=False, index=True
    )
    asset = db.relationship("AssetInfo")
    requester = db.Column(STRING, db.ForeignKey("user.id"), nullable=False, index=True)
    state = db.Column(db.String(16), nullable=False)
    # NULL releases the unique slot without removing closed requests.
    # 종료한 요청은 보존하고 NULL로 고유 키를 해제한다.
    active = db.Column(db.Boolean)
    reviewed_revision = db.Column(TIMESTAMP, nullable=False)
    first_approver = db.Column(STRING)
    deferred_until = db.Column(db.Date)
    updated = db.Column(TIMESTAMP, nullable=False)
    version = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version}

    @classmethod
    def awaiting(cls, day):
        return (cls.state == "pending") & (
            cls.deferred_until.is_(None) | (cls.deferred_until < day)
        )

    def display_state(self, day):
        if self.deferred_until:
            return "expired" if self.deferred_until < day else "deferred"
        return self.state


class PatchEvent(db.Model):
    __tablename__ = "patch_event"
    __table_args__ = (db.Index("ix_patch_event_created", "created"),)
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("patch_request.id"), nullable=False, index=True
    )
    actor = db.Column(STRING, nullable=False)
    action = db.Column(db.String(16), nullable=False)
    created = db.Column(TIMESTAMP, nullable=False)
    revision = db.Column(TIMESTAMP, nullable=False)
    note = db.Column(EncryptedText(), nullable=False)


class CVEAlert(db.Model):
    __tablename__ = "cve_alert"
    __table_args__ = (db.Index("ix_cve_alert_queue", "channel", "state", "updated"),)
    cve_id = db.Column(db.String(40), db.ForeignKey("cve.id"), primary_key=True)
    channel = db.Column(db.String(12), primary_key=True)
    revision = db.Column(TIMESTAMP, primary_key=True)
    state = db.Column(db.String(16), nullable=False)
    attempts = db.Column(db.Integer, nullable=False)
    updated = db.Column(TIMESTAMP, nullable=False)


class SLAPolicy(db.Model):
    __tablename__ = "sla_policy"
    name = db.Column(db.String(16), primary_key=True)
    version = db.Column(db.Integer, nullable=False)
    critical = db.Column(db.Integer, nullable=False)
    high = db.Column(db.Integer, nullable=False)
    medium = db.Column(db.Integer, nullable=False)
    low = db.Column(db.Integer, nullable=False)


class MonthlyReport(db.Model):
    __tablename__ = "monthly_report"
    month = db.Column(db.String(7), primary_key=True)
    created = db.Column(TIMESTAMP, nullable=False)
    summary = db.Column(db.Text, nullable=False)


class InstalledRelease(db.Model):
    __tablename__ = "installed_release"
    __table_args__ = (db.Index("ix_installed_release_product", "product"),)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset_info.id"), primary_key=True)
    product = db.Column(db.String(200), primary_key=True)


class AdvisoryRelease(db.Model):
    __tablename__ = "advisory_release"
    __table_args__ = (db.Index("ix_advisory_release_product", "product"),)
    cve_id = db.Column(db.String(40), db.ForeignKey("cve.id"), primary_key=True)
    product = db.Column(db.String(200), primary_key=True)
    revision = db.Column(TIMESTAMP, nullable=False)


class PatchIssue(db.Model):
    __tablename__ = "patch_issue"
    request_id = db.Column(
        db.Integer, db.ForeignKey("patch_request.id"), primary_key=True
    )
    provider = db.Column(db.String(8), primary_key=True)
    destination = db.Column(db.String(180), nullable=False)
    reference = db.Column(db.String(40))
    state = db.Column(db.String(12), nullable=False)
    updated = db.Column(TIMESTAMP, nullable=False)
