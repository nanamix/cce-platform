"""Build on the target OS with Python 3.12."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.1.0"
OUTPUT = ROOT / "target/desktop"
ARCH = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"


def run(*args):
    subprocess.run(args, check=True, cwd=ROOT)


def build(work):
    data = []
    for folder in ("templates", "static", "migrations"):
        data.extend(["--add-data", f"{folder}:{folder}"])
    run(
        sys.executable,
        "-m",
        "PyInstaller",
        "--log-level",
        "WARN",
        "--name",
        "cce-platform",
        "--specpath",
        work,
        "--workpath",
        work / "build",
        "--distpath",
        work / "dist",
        "--add-data",
        f"{ROOT / 'config.py'}:.",
        *[str(ROOT / x) if ":" in x else x for x in data],
        "--hidden-import",
        "CCE.db_types",
        "--hidden-import",
        "sqlalchemy.dialects.sqlite",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "gunicorn",
        "desktop.py",
    )
    bundle = work / "dist/cce-platform"
    exe = "cce-platform.exe" if os.name == "nt" else "cce-platform"
    run(bundle / exe, "--smoke-test")
    stem = f"cce-platform-{VERSION}-{sys.platform}-{ARCH}"
    if sys.platform == "darwin":
        dest = work / "root/Applications/CCE Platform"
        dest.mkdir(parents=True)
        shutil.move(bundle, dest / "runtime")
        launcher = dest / "CCE Platform.command"
        launcher.write_text('#!/bin/sh\nexec "$(dirname "$0")/runtime/cce-platform"\n')
        launcher.chmod(0o755)
        artifact = OUTPUT / (stem + ".pkg")
        run(
            "pkgbuild",
            "--root",
            work / "root",
            "--identifier",
            "io.nanamix.cce.platform",
            "--version",
            VERSION,
            "--install-location",
            "/",
            artifact,
        )
    elif sys.platform == "linux":
        root = work / "root"
        (root / "DEBIAN").mkdir(parents=True)
        arch = "amd64" if ARCH == "x86_64" else ARCH
        (root / "DEBIAN/control").write_text(f"""Package: cce-platform
Version: {VERSION}
Architecture: {arch}
Maintainer: CCE Platform <noreply@users.noreply.github.com>
Description: Local CCE Platform dashboard
""")
        (root / "opt").mkdir()
        shutil.move(bundle, root / "opt/cce-platform")
        link = root / "usr/bin/cce-platform"
        link.parent.mkdir(parents=True)
        link.symlink_to("/opt/cce-platform/cce-platform")
        entry = root / "usr/share/applications/cce-platform.desktop"
        entry.parent.mkdir(parents=True)
        entry.write_text(
            "[Desktop Entry]\nType=Application\nName=CCE Platform\nExec=/usr/bin/cce-platform\nTerminal=true\nCategories=Utility;\n"
        )
        artifact = OUTPUT / (stem + ".deb")
        run("dpkg-deb", "--build", "--root-owner-group", root, artifact)
    else:
        artifact = OUTPUT / (stem + ".exe")
        run(
            "iscc",
            f"/DSourceDir={bundle}",
            f"/DVersion={VERSION}",
            f"/O{OUTPUT}",
            f"/F{stem}",
            "scripts/desktop.iss",
        )
    digest = hashlib.file_digest
    with artifact.open("rb") as stream:
        checksum = digest(stream, "sha256").hexdigest()
    artifact.with_name(artifact.name + ".sha256").write_text(
        f"{checksum}  {artifact.name}\n"
    )
    print(artifact)


if __name__ == "__main__":
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "target") as directory:
        build(Path(directory))
