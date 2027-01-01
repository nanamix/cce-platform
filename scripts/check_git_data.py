"""Check the index or summarize historical data paths without reading file contents.

인덱스를 검사하거나 파일 내용을 읽지 않고 과거 데이터 경로를 요약한다."""

import argparse
import subprocess
from collections import Counter
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]


def classify(raw):
    path = PurePosixPath(raw.lower())
    if path.parts[0] in {"private", "deploy-private"} or ".terraform" in path.parts:
        return "private-deployment"
    if path.name.endswith(
        (
            ".tfvars",
            ".tfvars.json",
            ".tfbackend",
            ".tfplan",
            ".tfstate",
            ".tfstate.backup",
        )
    ):
        return "infrastructure-state"
    if path.name == "keys.enc" or path.name.endswith(
        (".prom", ".ops.json", ".ops.html", ".finops.json")
    ):
        return "runtime"
    if path.suffix in {".db", ".sqlite", ".sqlite3"} or path.name.endswith(
        ("-journal", "-wal", "-shm")
    ):
        return "database"
    if path.suffix in {".pyc", ".pyo"}:
        return "bytecode"
    if path.suffix in {".zip", ".ccebak"}:
        return "archive"
    if path.suffix in {".xml", ".csv"} or path.name.endswith(".xml.enc"):
        return "xml"
    if path.suffix in {".key", ".pem", ".p12", ".pfx"} or (
        path.name.startswith(".env") and path.name != ".env.example"
    ):
        return "secret-file"
    if path.parts[0] in {"uploads", "instance"}:
        return "runtime"
    return None


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--history", action="store_true", help="Report unique paths across local refs"
    )
    history = parser.parse_args().history
    if history:
        data = git(
            "log",
            "--all",
            "--full-history",
            "-m",
            "--no-renames",
            "--name-only",
            "--format=",
            "-z",
        )
    else:
        data = git("ls-files", "-z")
    names = {p.decode(errors="replace") for p in data.split(b"\0") if p}
    counts = Counter(kind for path in names if (kind := classify(path)))
    print("history" if history else "index", dict(sorted(counts.items())) or "clean")
    return int(bool(counts))


if __name__ == "__main__":
    raise SystemExit(main())
