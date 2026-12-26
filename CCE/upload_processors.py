"""Validate a report before creating files or database rows.

파일이나 DB 행을 만들기 전에 보고서를 검증한다."""

import re
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from flask import current_app

from .database import write_lock
from .inventory import match_asset, normalize_host
from .models import Checklist, IPAddress, UploadFile, UploadRecord, db
from .protection import redact
from .remediation import detect
from .report_storage import report_store
from .security import stage_audit

# The collectors differ in the capitalization of element and attribute names.
# Collector마다 요소와 속성 이름의 대소문자가 다르다.
FORMATS = {
    "linux": ("Code", "id", "U"),
    "nginx": ("Code", "id", "WM"),
    "apache": ("Code", "id", "AP"),
    "windows": ("Code", "Id", "PC"),
    "db": ("CODE", "id", "DY"),
    "docker": ("CODE", "Id", "DK"),
    "k8s": ("CODE", "Id", "KM"),
}


class InvalidReportError(Exception):
    pass


def read_root(stream):
    depth = 0
    try:
        parser = ElementTree.iterparse(stream, events=("start", "end"), forbid_dtd=True)
        for count, (event, _) in enumerate(parser, 1):
            depth += 1 if event == "start" else -1
            if depth > 64 or count > 40000:
                raise InvalidReportError("XML 구조가 허용 범위를 초과합니다.")
        return parser.root
    except (ParseError, DefusedXmlException, LookupError, ValueError) as exc:
        raise InvalidReportError("XML 형식이나 인코딩을 확인하세요.") from exc


def extract_addresses(root, system):
    if system in {"linux", "nginx", "apache"}:
        candidates = (
            match[1]
            for node in root.iter("ipAddress")
            for match in re.finditer(r"\binet\s+([0-9.]+)(?=/|\s|$)", node.text or "")
        )
    else:
        candidates = [root.findtext(".//IPAddress", "").strip()]

    addresses = {}
    for candidate in candidates:
        try:
            address = str(ip_address(candidate))
        except ValueError as exc:
            raise InvalidReportError("IP 주소 형식을 확인하세요.") from exc
        if len(address) > 45 or "%" in address:
            raise InvalidReportError("IP 주소 형식을 확인하세요.")
        addresses[address] = None
        if len(addresses) > 256:
            raise InvalidReportError("IP 주소가 너무 많습니다.")
    if not addresses and system != "apache":
        raise InvalidReportError("점검 대상 IP 주소가 없습니다.")
    return list(addresses)


def parse_report(stream, system):
    if system not in FORMATS:
        raise InvalidReportError("지원하지 않는 시스템 유형입니다.")
    root = read_root(stream)
    tag, attribute, prefix = FORMATS[system]
    if system == "k8s":
        index = root.findtext(".//index", "K8S-MASTER").strip()
        if index == "K8S-WORKER":
            prefix = "KW"
        elif index != "K8S-MASTER":
            raise InvalidReportError("Kubernetes 노드 유형을 확인하세요.")

    addresses = extract_addresses(root, system)
    records = []
    # MariaDB collectors emit both CODE/id and Code/Id depending on version.
    # MariaDB Collector는 버전에 따라 CODE/id 또는 Code/Id를 출력한다.
    for node in root.iter():
        if system == "db" and node.tag in ("CODE", "Code"):
            item = node.get("id") or node.get("Id", "")
        elif node.tag == tag:
            item = node.get(attribute, "")
        else:
            continue
        if not re.fullmatch(rf"{prefix}-[0-9]{{2}}", item):
            continue
        result = node.findtext("Result", "N/A").strip()
        if len(records) >= 500 or len(result) > 20:
            raise InvalidReportError("점검 항목 수 또는 결과 길이를 확인하세요.")
        records.append(
            UploadRecord(
                item_id=item,
                result=redact(result),
                ip=addresses[0] if addresses else "",
                comment=redact(node.findtext("Comment", "")),
                data=redact(node.findtext("DATA", "").strip()),
            )
        )
    if not records:
        raise InvalidReportError("선택한 시스템에 맞는 점검 결과가 없습니다.")
    try:
        host = normalize_host(
            next(
                (
                    node.text
                    for node in root.iter()
                    if node.tag.lower() == "hostname" and node.text
                ),
                "",
            )
        )
    except ValueError as exc:
        raise InvalidReportError("호스트 이름 형식을 확인하세요.") from exc
    return addresses, records, host, prefix + "-v1"


def save_report(
    upload,
    system,
    username,
    directory,
    checklist_id=None,
    checked_at=None,
    *,
    response_status=200,
):
    if not upload or not upload.filename.lower().endswith(".xml"):
        raise InvalidReportError("XML 파일을 선택하세요.")
    parsed = parse_report(upload.stream, system)
    upload.stream.seek(0)
    body = upload.stream.read()
    write_lock()
    return persist_report(
        body,
        parsed,
        system,
        username,
        directory,
        checklist_id,
        checked_at,
        response_status,
    )


def persist_report(
    body,
    parsed,
    system,
    username,
    directory,
    checklist_id,
    checked_at,
    response_status,
    *,
    agent=None,
):
    """Requires the caller to hold the write lock.

    호출자가 쓰기 잠금을 보유해야 한다."""
    addresses, records, host, profile = parsed
    applied = False
    if checklist_id:
        applied = (
            db.session.query(Checklist.published_at).filter_by(id=checklist_id).scalar()
            is not None
        )
    asset_id, match_status = (
        (agent.asset_id, "agent")
        if agent
        else match_asset(system, addresses, hostname=host)
    )
    encrypted = current_app.extensions["reports"].encrypt(body)
    store = report_store()
    path = etag = None
    try:
        if store:
            name = f"report_{uuid4().hex}.xml.enc"
            etag = store.write(name, encrypted)
        else:
            with NamedTemporaryFile(
                dir=directory, prefix="report_", suffix=".xml.enc", delete=False
            ) as output:
                path = Path(output.name)
                output.write(encrypted)
            name = path.name
        report = UploadFile(
            filename=name,
            hostname=host,
            profile=profile,
            checklist_id=checklist_id,
            controls_applied=applied,
            checked_at=checked_at,
            asset_id=asset_id,
            match_status=match_status,
            systems=system,
            reg_name=username,
            ip_addresses=[IPAddress(ip=ip) for ip in addresses],
        )
        db.session.add(report)
        db.session.flush()
        for record in records:
            record.upload_file_id = report.id
            record.reg_name = username
        db.session.add_all(records)
        detect(report, f"agent:{agent.id}" if agent else username)
        stage_audit(response_status, str(report.id))
        db.session.commit()
    except Exception:
        db.session.rollback()
        if etag is not None:
            store.delete(name, etag)
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return report, addresses, records
