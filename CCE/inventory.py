import re

from sqlalchemy import func

from .models import AssetInfo


def normalize_host(value):
    name = value.strip().lower().rstrip(".")
    if not name:
        return None
    if len(name) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in name.split(".")
    ):
        raise ValueError("호스트 이름 형식을 확인하세요.")
    return name


def match_asset(system, addresses, hostname):
    candidates = AssetInfo.query.filter(AssetInfo.platform == system)
    ip_rows = (
        candidates.filter(AssetInfo.ip_address.in_(addresses)).all()
        if addresses
        else []
    )
    names = (
        candidates.filter(func.lower(AssetInfo.hostname) == hostname).all()
        if hostname
        else []
    )
    ids = {row.id for row in ip_rows + names}
    if not ids:
        return None, "pending"
    if len(ids) > 1:
        return None, "ambiguous"
    row = (ip_rows or names)[0]
    if (addresses and not ip_rows) or (hostname and row.hostname and not names):
        return None, "conflict"
    return row.id, "auto"
