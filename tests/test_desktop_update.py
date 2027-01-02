"""Offline update checks. Fixtures are inert bytes, never installers."""

import hashlib
from threading import Event
from unittest.mock import patch

import pytest

from scripts import desktop_release as updates

DATA = b"desktop-test"
NAME = "cce-platform-9.1.2-linux-arm64.deb"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def metadata(data=DATA):
    checksum = f"{digest(data)}  {NAME}\n".encode()
    return {
        "tag_name": "desktop-v9.1.2",
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "state": "uploaded",
                "name": name,
                "size": len(body),
                "digest": "sha256:" + digest(body),
            }
            for name, body in [(NAME, data), (NAME + ".sha256", checksum)]
        ],
    }, checksum


def plan():
    release, checksum = metadata()
    return updates.update_info([release], "linux", "arm64"), checksum


def test_release_requirements():
    release, _ = metadata()
    assert updates.update_info([release], "darwin", "arm64") is None
    for key, value in (
        ("draft", True),
        ("prerelease", True),
        ("tag_name", "v9.1.2"),
        ("tag_name", "desktop-v0.0.1"),
    ):
        assert updates.update_info([{**release, key: value}], "linux", "arm64") is None
    for key, value in (
        ("size", 0),
        ("size", updates.MAX_INSTALLER + 1),
        ("digest", None),
        ("digest", "sha256:abcd"),
    ):
        release, _ = metadata()
        release["assets"][0][key] = value
        with pytest.raises(ValueError):
            updates.update_info([release], "linux", "arm64")


def test_update_and_reuse(tmp_path):
    info, checksum = plan()
    assert (
        info.url
        == f"https://github.com/nanamix/cce-platform/releases/download/desktop-v9.1.2/{NAME}"
    )
    with (
        patch.object(
            updates, "_chunks", side_effect=[[checksum], [DATA], [checksum]]
        ) as chunks,
        patch.object(updates, "mark_download") as mark,
    ):
        path = updates.download_update(info, tmp_path, Event())
        assert updates.download_update(info, tmp_path, Event()) == path
        assert chunks.call_count == 3
        mark.assert_called_once()
    assert updates.verified(path, info)
    path.write_bytes(b"x" * len(DATA))
    assert not updates.verified(path, info)


@pytest.mark.parametrize(
    "problem", ["checksum", "truncated", "changed", "cancel", "wrong_name"]
)
def test_bad_update_preserves_existing_file(tmp_path, problem):
    info, checksum = plan()
    cancel = Event()
    if problem == "checksum":
        checksum = b"invalid"
    if problem == "cancel":
        cancel.set()
    if problem == "wrong_name":
        from dataclasses import replace

        checksum = checksum.replace(b".deb", b".exe")
        info = replace(info, checksum_digest=digest(checksum))
    payload = {"truncated": DATA[:-1], "changed": b"z" * len(DATA)}.get(problem, DATA)
    path = tmp_path / NAME
    path.write_bytes(b"keep")
    with (
        patch.object(updates, "_chunks", side_effect=[[checksum], [payload]]),
        pytest.raises(ValueError),
    ):
        updates.download_update(info, tmp_path, cancel)
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == b"keep"


@pytest.mark.parametrize(
    "location",
    [
        "http://github.com/file",
        "https://other.invalid/file",
        "https://github.com@other.invalid/file",
    ],
)
def test_redirect_rejected(location):
    with patch.object(updates, "HTTPSConnection") as connection:
        response = connection.return_value.getresponse.return_value
        response.status = 302
        response.getheader.return_value = location
        with pytest.raises(ValueError):
            list(updates._chunks("https://github.com/file", 512, Event()))
        connection.assert_called_once()
        connection.return_value.close.assert_called_once()


def test_stream_limit():
    with patch.object(updates, "HTTPSConnection") as connection:
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "0"
        response.read1.side_effect = [b"abc", b"def", b""]
        with pytest.raises(ValueError):
            list(updates._chunks("https://github.com/file", 5, Event()))


def test_download_marker_on_mac(tmp_path):
    import subprocess
    import sys

    if sys.platform != "darwin":
        pytest.skip("macOS only")
    path = tmp_path / "download.part"
    path.write_bytes(DATA)
    updates.mark_download(path)
    installer = path.replace(tmp_path / "test.pkg")
    marker = subprocess.check_output(
        ["/usr/bin/xattr", "-p", "com.apple.quarantine", installer]
    )
    assert marker.startswith(b"0081;")
