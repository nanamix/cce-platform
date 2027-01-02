"""Discover Desktop releases and stage verified installers without executing them."""

import hashlib
import json
import platform
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

VERSION = "0.3.10"
ARCH = {
    "amd64": "x86_64",
    "x86_64": "x86_64",
    "aarch64": "arm64",
    "arm64": "arm64",
}.get(platform.machine().lower(), "unsupported")
REPO = "nanamix/cce-platform"
MAX_INSTALLER = 512 * 1024 * 1024


@dataclass(frozen=True)
class Update:
    version: str
    filename: str
    size: int
    digest: str
    checksum_digest: str

    @property
    def url(self):
        return f"https://github.com/{REPO}/releases/download/desktop-v{self.version}/{self.filename}"


def _select(releases, system, arch):
    extension = {"win32": "exe", "darwin": "pkg", "linux": "deb"}[system]
    best = tuple(map(int, VERSION.split(".")))
    result = None
    if not isinstance(releases, list):
        raise ValueError("Invalid release list")
    for release in releases:
        tag = release.get("tag_name", "")
        if (
            release.get("draft") is not False
            or release.get("prerelease") is not False
            or not re.fullmatch(r"desktop-v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag)
        ):
            continue
        version = tag.removeprefix("desktop-v")
        parts = tuple(map(int, version.split(".")))
        name = f"cce-platform-{version}-{system}-{arch}.{extension}"
        files = {
            a["name"]: a for a in release["assets"] if a.get("state") == "uploaded"
        }
        if parts > best and {name, name + ".sha256"} <= files.keys():
            best = parts
            result = (version, name, files)
    return result


def newer_release(releases, system=sys.platform, arch=ARCH):
    selected = _select(releases, system, arch)
    if selected:
        version = selected[0]
        return version, f"https://github.com/{REPO}/releases/tag/desktop-v{version}"
    return None


def update_info(releases, system=sys.platform, arch=ARCH):
    if arch not in {"arm64", "x86_64"}:
        raise ValueError("Unsupported CPU")
    selected = _select(releases, system, arch)
    if not selected:
        return None
    version, name, files = selected
    size = files[name].get("size", 0)
    if not isinstance(size, int) or not 0 < size <= MAX_INSTALLER:
        raise ValueError("Invalid installer size")
    hashes = []
    for key in (name, name + ".sha256"):
        digest = files[key].get("digest") or ""
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
            raise ValueError("Missing release digest")
        hashes.append(digest[7:])
    return Update(version, name, size, *hashes)


def check_updates():
    conn = HTTPSConnection("api.github.com", timeout=10)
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
        return update_info(json.loads(body))
    finally:
        conn.close()


def _chunks(url, limit, cancel):
    deadline = time.monotonic() + 900
    for _ in range(4):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in {
            "github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }:
            raise ValueError("Unexpected download host")
        if cancel.is_set():
            raise InterruptedError
        conn = HTTPSConnection(parts.netloc, timeout=15)
        try:
            path = parts.path + ("?" + parts.query if parts.query else "")
            conn.request("GET", path, headers={"User-Agent": "CCE-Desktop"})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                url = response.getheader("Location", "")
                continue
            if (
                response.status != 200
                or int(response.getheader("Content-Length", "0")) > limit
            ):
                raise ValueError("Invalid download response")
            total = 0
            while block := response.read1(128 * 1024):
                total += len(block)
                if cancel.is_set() or time.monotonic() > deadline:
                    raise InterruptedError
                if total > limit:
                    raise ValueError("Download too large")
                yield block
            return
        finally:
            conn.close()
    raise ValueError("Too many redirects")


def verified(path, update):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != update.size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == update.digest


def mark_download(path):
    # Keep the OS's normal downloaded-file protections for native installers.
    if sys.platform == "darwin":
        subprocess.run(
            [
                "/usr/bin/xattr",
                "-w",
                "com.apple.quarantine",
                f"0081;{int(time.time()):x};CCE Platform;",
                path,
            ],
            check=True,
            timeout=10,
        )
    elif sys.platform == "win32":
        Path(str(path) + ":Zone.Identifier").write_bytes(
            b"[ZoneTransfer]\r\nZoneId=3\r\n"
        )


def download_update(update, folder, cancel, progress=None):
    if folder.is_symlink():
        raise ValueError("Invalid cache folder")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / update.filename
    checksum = b"".join(_chunks(update.url + ".sha256", 512, cancel))
    if hashlib.sha256(checksum).hexdigest() != update.checksum_digest:
        raise ValueError("Invalid checksum file")
    if checksum.decode("ascii").split() != [update.digest, update.filename]:
        raise ValueError("Invalid checksum")
    if verified(path, update):
        return path
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        temp = Path(staging) / "download.part"
        with temp.open("xb") as stream:
            for block in _chunks(update.url, update.size, cancel):
                stream.write(block)
                if progress:
                    progress(stream.tell() * 100 // update.size)
        if cancel.is_set() or not verified(temp, update):
            raise ValueError("Invalid installer")
        mark_download(temp)
        temp.replace(path)
        return path
