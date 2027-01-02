"""Validate a report before creating files or database rows.

파일이나 DB 행을 만들기 전에 보고서를 검증한다."""

import re
from io import BytesIO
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
from .report_tables import TableError, to_xml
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


PLATFORM_NAMES = {
    "linux": "Linux",
    "nginx": "Nginx",
    "apache": "Apache",
    "windows": "Windows",
    "db": "MariaDB",
    "docker": "Docker",
    "k8s": "Kubernetes",
}
PREFIX_SYSTEMS = {fmt[2]: key for key, fmt in FORMATS.items()} | {"KW": "k8s"}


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
            for match in re.finditer(
                r"\binet6?\s+([0-9a-fA-F:.]+)(?=/|\s|$)", node.text or ""
            )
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
    for node in root.iter():
        if node.tag not in {"Code", "CODE"}:
            continue
        item = node.get("id") or node.get("Id", "")
        code, _, number = item.partition("-")
        if code in PREFIX_SYSTEMS and code != prefix:
            name = PLATFORM_NAMES[PREFIX_SYSTEMS[code]]
            raise InvalidReportError(
                f"{name} 항목({code})이 선택한 시스템 또는 노드 유형({prefix})과 다릅니다. 원본을 확인하세요."
            )
        # MariaDB emits both CODE/id and Code/Id depending on version.
        if (
            code != prefix
            or not re.fullmatch("[0-9]{2}", number)
            or (system != "db" and (node.tag != tag or attribute not in node.attrib))
            or ("id" in node.attrib and "Id" in node.attrib)
        ):
            raise InvalidReportError(
                f"점검 항목 형식을 확인하세요. 예시 {tag} {attribute}={prefix}-01"
            )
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


def prepare_upload(upload, system):
    if system not in FORMATS:
        raise InvalidReportError("지원하지 않는 시스템 유형입니다.")
    if not upload or not upload.filename:
        raise InvalidReportError("CSV, Excel(.xlsx) 또는 XML 파일을 선택하세요.")
    kind = Path(upload.filename).suffix.lower().lstrip(".")
    if kind not in {"csv", "xlsx", "xml"}:
        raise InvalidReportError(
            "CSV, Excel(.xlsx) 또는 XML 형식만 지원합니다. .xls 파일은 .xlsx로 저장하세요."
        )
    limit = current_app.config["MAX_CONTENT_LENGTH"]
    body = upload.stream.read(limit + 1)
    if len(body) > limit:
        raise InvalidReportError("파일 크기 제한을 초과했습니다.")
    if kind != "xml":
        try:
            body = to_xml(body, kind, system, FORMATS[system], limit)
        except TableError as exc:
            raise InvalidReportError(str(exc)) from exc
    return body, parse_report(BytesIO(body), system)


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
    body, parsed = prepare_upload(upload, system)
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
