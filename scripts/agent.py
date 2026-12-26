"""Forward finished UTC-stamped XML files from a dedicated local inbox.

전용 로컬 수신 폴더에서 작성이 완료된 UTC 시각 포함 XML 파일을 전달한다."""

import argparse
import json
import os
import re
import ssl
import stat
import time
from datetime import UTC, datetime
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

LIMIT = 5 * 1024 * 1024
STAMP = "%Y%m%dT%H%M%SZ"


def exchange(base, key, stamp=None, body=None):
    url = urlsplit(base)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or url.path not in ("", "/")
        or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", key)
    ):
        raise ValueError
    headers = {"Authorization": "Bearer " + key}
    if stamp:
        headers.update({"Content-Type": "application/xml", "X-Checked-At": stamp})
    conn = HTTPSConnection(
        url.hostname, url.port, timeout=20, context=ssl.create_default_context()
    )
    try:
        conn.request(
            "POST" if stamp else "GET",
            "/api/v1/agent/" + ("reports" if stamp else "schedule"),
            body=body,
            headers=headers,
        )
        with conn.getresponse() as response:
            if response.status not in (200, 201):
                raise HTTPException(f"HTTP {response.status}")
            return json.loads(response.read(4096))
    finally:
        conn.close()


def read_report(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not 0 < before.st_size <= LIMIT
        ):
            raise ValueError
        data = stream.read(LIMIT + 1)
        if (
            len(data) != before.st_size
            or os.fstat(fd).st_mtime_ns != before.st_mtime_ns
        ):
            raise ValueError
        return data


def collect(inbox, send):
    if inbox.is_symlink() or not inbox.is_dir():
        raise ValueError
    base = os.environ.get("CCE_AGENT_SERVER", "")
    key = os.environ.get("CCE_AGENT_TOKEN", "")
    schedule = exchange(base, key) if send else {}
    now = datetime.now(UTC).strftime(STAMP)
    count = 0
    for path in sorted(inbox.glob("*.xml")):
        stamp = path.stem
        if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", stamp):
            continue
        datetime.strptime(stamp, STAMP)
        if (
            stamp < schedule.get("started", "")
            or stamp <= (schedule.get("last_checked") or "")
            or stamp > now
        ):
            continue
        data = read_report(path)
        if send and exchange(base, key, stamp, data)["status"] not in (
            "accepted",
            "duplicate",
        ):
            raise ValueError
        count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inbox", type=Path)
    parser.add_argument(
        "--send",
        action="store_true",
        help="HTTPS로 제출합니다. 기본은 로컬 파일 확인입니다.",
    )
    parser.add_argument(
        "--watch", type=int, metavar="MINUTES", help="지정한 분 간격으로 반복합니다."
    )
    args = parser.parse_args()
    if args.watch is not None and not 1 <= args.watch <= 1440:
        parser.error("주기는 1~1440분입니다.")
    while True:
        try:
            count = collect(args.inbox, args.send)
            print("제출" if args.send else "로컬 후보", count, flush=True)
        except (HTTPException, OSError, ValueError, KeyError, TypeError, OverflowError):
            print("수집 중단. 연결, 키, 일정과 미처리 파일을 확인하세요.", flush=True)
            if not args.watch:
                return 1
        if not args.watch:
            return 0
        time.sleep(args.watch * 60)


if __name__ == "__main__":
    raise SystemExit(main())
