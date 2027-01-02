"""Desktop release discovery. Only open the canonical release after confirmation."""

import json
import platform
import re
import sys
from http.client import HTTPSConnection

VERSION = "0.3.8"
ARCH = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
REPO = "nanamix/cce-platform"


def newer_release(releases, system=sys.platform, arch=ARCH):
    extension = {"win32": "exe", "darwin": "pkg", "linux": "deb"}[system]
    best = tuple(map(int, VERSION.split(".")))
    result = None
    if not isinstance(releases, list):
        raise ValueError("Invalid release list")
    for release in releases:
        tag = release.get("tag_name", "")
        if (
            release.get("draft", True)
            or release.get("prerelease", True)
            or not re.fullmatch(r"desktop-v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag)
        ):
            continue
        version = tag.removeprefix("desktop-v")
        parts = tuple(map(int, version.split(".")))
        name = f"cce-platform-{version}-{system}-{arch}.{extension}"
        files = {a["name"] for a in release["assets"] if a.get("state") == "uploaded"}
        if parts > best and {name, name + ".sha256"} <= files:
            best = parts
            result = (version, f"https://github.com/{REPO}/releases/tag/{tag}")
    return result


def check_updates():
    conn = HTTPSConnection("api.github.com", timeout=6)
    try:
        conn.request(
            "GET",
            f"/repos/{REPO}/releases?per_page=20",
            headers={"User-Agent": "CCE-Desktop"},
        )
        response = conn.getresponse()
        body = response.read(2_000_001)
        if response.status != 200 or len(body) > 2_000_000:
            raise ValueError("Release lookup failed")
        return newer_release(json.loads(body))
    finally:
        conn.close()
