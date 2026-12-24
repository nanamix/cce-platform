from datetime import UTC, datetime

from flask_sqlalchemy import SQLAlchemy

from .protection import EncryptedText

db = SQLAlchemy(session_options={"expire_on_commit": False})


class Users(db.Model):
    __tablename__ = "user"
    id = db.Column(db.String, primary_key=True)
    lv = db.Column(db.Integer)
    passwd = db.Column(db.String, nullable=False)
    lastlogin = db.Column(db.DateTime)
    dept = db.Column(db.String, nullable=True)
    dept_name = db.Column(db.String, nullable=True)
    up_dept = db.Column(db.String, nullable=True)


class Depts(db.Model):
    __tablename__ = "dept"
    dept = db.Column(db.String, primary_key=True)
    dept_name = db.Column(db.String, nullable=False)
    up_dept = db.Column(db.String, nullable=False)


class UploadFile(db.Model):
    __tablename__ = "upload_file"
    checklist_id = db.Column(db.Integer, db.ForeignKey("checklist.id"))
    checklist = db.relationship("Checklist")
    id = db.Column(db.Integer, primary_key=True)
    __table_args__ = (db.Index("ix_upload_owner_time", "reg_name", "upload_time"),)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset_info.id"), index=True)
    hostname = db.Column(db.String(253))
    match_status = db.Column(
        db.String(16), nullable=False, default="pending", server_default="pending"
    )
    profile = db.Column(db.String(32))
    filename = db.Column(db.String, unique=True)
    upload_time = db.Column(db.DateTime, default=lambda: datetime.now(UTC))
    systems = db.Column(db.String, nullable=True)
    ip_addresses = db.relationship(
        "IPAddress", backref="upload_file", cascade="all, delete-orphan"
    )
    reg_name = db.Column(db.String, nullable=True)


class IPAddress(db.Model):
    __tablename__ = "ip_address"
    id = db.Column(db.Integer, primary_key=True)
    upload_file_id = db.Column(
        db.Integer, db.ForeignKey("upload_file.id"), nullable=False
    )
    ip = db.Column(db.String, nullable=False)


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
    ip = db.Column(db.String, nullable=False)
    reg_name = db.Column(db.String, nullable=True)


class AssetInfo(db.Model):
    __tablename__ = "asset_info"
    __table_args__ = (db.Index("ix_asset_match", "platform", "ip_address"),)
    hostname = db.Column(db.String(253))
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)  # 순번 (자동)
    asset_type = db.Column(db.String(20), nullable=False)  # 자산종류 (server/cloud)
    ip_address = db.Column(db.String(45), nullable=False)  # IP
    platform = db.Column(db.String(20), nullable=False)  # 플렛폼
    purpose = db.Column(db.String(100))  # 용도
    manager_main = db.Column(db.String(50))  # 관리자(정)
    manager_sub = db.Column(db.String(50))  # 관리자(부)
    memo = db.Column(db.Text)  # 메모


class LoginAttempt(db.Model):
    __tablename__ = "login_attempt"
    id = db.Column(db.String(32), primary_key=True)
    source = db.Column(db.String(64), nullable=False, index=True)
    account = db.Column(db.String(64), nullable=False, index=True)
    timestamp = db.Column(db.Integer, nullable=False, index=True)


class AuditEvent(db.Model):
    __tablename__ = "audit_event"
    id = db.Column(db.Integer, primary_key=True)
    created = db.Column(
        db.DateTime, default=lambda: datetime.now(UTC), nullable=False, index=True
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
