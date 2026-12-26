"""Extract only bounded release identifiers. Never fetch references or keep the document.

길이를 제한한 릴리스 식별자만 추출하며 참조를 조회하거나 문서를 보관하지 않는다."""

import json
import re

MAX_BYTES = 2 * 1024 * 1024
MAX_COMPONENTS = 1000
PRODUCT = re.compile(
    r"([A-Za-z0-9][A-Za-z0-9_.-]{0,59}/[A-Za-z0-9][A-Za-z0-9_.-]{0,79})@([A-Za-z0-9][A-Za-z0-9_.+-]{0,57})"
)


def normalize_product(value):
    match = PRODUCT.fullmatch(value)
    if not match:
        raise ValueError
    return match[1].lower() + "@" + match[2]


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def component_id(row, cyclone):
    name = row.get("name")
    version = row.get("version" if cyclone else "versionInfo")
    supplier = row.get("supplier")
    if cyclone:
        vendor = row.get("group") or (
            supplier.get("name") if isinstance(supplier, dict) else None
        )
    else:
        vendor = (
            supplier.removeprefix("Organization: ").strip()
            if isinstance(supplier, str) and supplier.startswith("Organization: ")
            else None
        )
    if not all(
        isinstance(x, str) and x and x not in ("NOASSERTION", "NONE")
        for x in (vendor, name, version)
    ):
        raise ValueError
    return normalize_product(f"{vendor}/{name}@{version}")


def invalid_constant(value):
    raise ValueError


def preview(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError
    doc = json.loads(
        raw.decode("utf-8-sig"),
        object_pairs_hook=unique_fields,
        parse_constant=invalid_constant,
    )
    if not isinstance(doc, dict):
        raise ValueError
    cyclone = doc.get("bomFormat") == "CycloneDX"
    if (
        cyclone
        and doc.get("specVersion") in ("1.4", "1.5", "1.6", "1.7")
        and "spdxVersion" not in doc
    ):
        label = "CycloneDX " + doc["specVersion"]
        rows = doc.get("components")
    elif "bomFormat" not in doc and doc.get("spdxVersion") in ("SPDX-2.2", "SPDX-2.3"):
        label = doc["spdxVersion"]
        rows = doc.get("packages")
    else:
        raise ValueError
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_COMPONENTS:
        raise ValueError
    products = set()
    skipped = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError
        if cyclone:
            children = row.get("components", [])
            if (
                not isinstance(children, list)
                or len(rows) + len(children) > MAX_COMPONENTS
            ):
                raise ValueError
            rows.extend(children)
        try:
            products.add(component_id(row, cyclone))
        except ValueError:
            skipped += 1
    return label, sorted(products), skipped, len(rows) - skipped - len(products)
