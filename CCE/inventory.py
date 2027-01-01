import re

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
    if not addresses and not hostname:
        return None, "pending"
    addresses = set(addresses)
    found = None
    candidates = AssetInfo.query.filter_by(platform=system).with_entities(
        AssetInfo.id, AssetInfo.ip_address, AssetInfo.hostname
    )
    for row in candidates.yield_per(256):
        ip_match = row.ip_address in addresses
        host_match = hostname and row.hostname and row.hostname.lower() == hostname
        if ip_match or host_match:
            if found:
                return None, "ambiguous"
            found = row
    if not found:
        return None, "pending"
    if (addresses and found.ip_address not in addresses) or (
        hostname and found.hostname and found.hostname.lower() != hostname
    ):
        return None, "conflict"
    return found.id, "auto"
