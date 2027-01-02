"""Build on the target OS with Python 3.12."""

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from .desktop_release import ARCH, VERSION
else:
    from desktop_release import ARCH, VERSION

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "target/desktop"


def run(*args):
    subprocess.run(args, check=True, cwd=ROOT)


def stage_resources(work, root=ROOT):
    """Include only tracked UI assets and migration sources, never local exports."""
    stage = work / "resources"
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "templates", "static", "migrations"], cwd=root
    )
    allowed = {
        "templates": ".html",
        "static/css": ".css",
        "static/js": ".js",
        "migrations/versions": ".py",
    }
    for raw in paths.split(b"\0"):
        if not raw:
            continue
        relative = Path(os.fsdecode(raw))
        if (
            relative.as_posix() != "migrations/env.py"
            and allowed.get(relative.parent.as_posix()) != relative.suffix
        ):
            raise ValueError(f"Unsupported Desktop resource: {relative}")
        source = root / relative
        if source.is_symlink() or source.resolve() != root.resolve() / relative:
            raise ValueError(f"Linked Desktop resource: {relative}")
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    return stage


def signing_config():
    values = tuple(
        os.getenv(key, "").strip()
        for key in (
            "CCE_MAC_APPLICATION_ID",
            "CCE_MAC_INSTALLER_ID",
            "CCE_MAC_NOTARY_PROFILE",
        )
    )
    if not any(values):
        return None
    if (
        sys.platform != "darwin"
        or not all(values)
        or not values[0].startswith("Developer ID Application: ")
        or not values[1].startswith("Developer ID Installer: ")
    ):
        raise ValueError("Developer ID 인증서 두 개와 공증 프로필을 모두 지정하세요.")
    return values


def notarize(package, profile):
    response = subprocess.check_output(
        [
            "xcrun",
            "notarytool",
            "submit",
            package,
            "--keychain-profile",
            profile,
            "--wait",
            "--timeout",
            "30m",
            "--output-format",
            "json",
        ]
    )
    if json.loads(response)["status"] != "Accepted":
        raise RuntimeError("Apple 공증 거부")
    run("xcrun", "stapler", "staple", package)
    run("xcrun", "stapler", "validate", package)
    run("pkgutil", "--check-signature", package)
    run("spctl", "--assess", "--type", "install", package)


def build(work):
    signing = signing_config()
    stage = stage_resources(work)
    run(
        sys.executable,
        "-m",
        "PyInstaller",
        "--log-level",
        "WARN",
        "--windowed",
        "--collect-data",
        "fido2",
        *(["--codesign-identity", signing[0]] if signing else []),
        "--osx-bundle-identifier",
        "io.nanamix.cce.platform",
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
        "--add-data",
        f"{stage}:.",
        "--exclude-module",
        "psycopg",
        "--exclude-module",
        "pymysql",
        "--exclude-module",
        "boto3",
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
    if sys.platform == "darwin":
        bundle = work / "dist/cce-platform.app"
        if signing:
            run("codesign", "--verify", "--deep", "--strict", bundle)
    # Smoke-test the installed runtime without developer tools on PATH.
    launcher = (
        bundle / "Contents/MacOS" / exe if sys.platform == "darwin" else bundle / exe
    )
    subprocess.run(
        [launcher, "--smoke-test"], env=dict(os.environ, PATH=""), cwd=work, check=True
    )
    stem = f"cce-platform-{VERSION}-{sys.platform}-{ARCH}"
    if sys.platform == "darwin":
        dest = work / "root/Applications"
        dest.mkdir(parents=True)
        shutil.move(bundle, dest / "CCE Platform.app")
        # Keep Qt frameworks inside this app even if another app ships Qt.
        spec = work / "components.plist"
        run("pkgbuild", "--analyze", "--root", work / "root", spec)
        components = plistlib.loads(spec.read_bytes())
        pending = list(components)
        while pending:
            component = pending.pop()
            component["BundleIsRelocatable"] = False
            pending.extend(component.get("ChildBundles", []))
        spec.write_bytes(plistlib.dumps(components))
        artifact = work / (stem + ".pkg")
        run(
            "pkgbuild",
            "--root",
            work / "root",
            "--component-plist",
            spec,
            "--identifier",
            "io.nanamix.cce.platform",
            "--version",
            VERSION,
            *(["--sign", signing[1], "--timestamp"] if signing else []),
            "--install-location",
            "/",
            artifact,
        )
        if signing:
            notarize(artifact, signing[2])
        artifact = artifact.replace(OUTPUT / artifact.name)
    elif sys.platform == "linux":
        root = work / "root"
        (root / "DEBIAN").mkdir(parents=True)
        arch = "amd64" if ARCH == "x86_64" else ARCH
        (root / "DEBIAN/control").write_text(f"""Package: cce-platform
Version: {VERSION}
Architecture: {arch}
Depends: libxcb-cursor0, libxkbcommon-x11-0, libgl1, libegl1, libdbus-1-3, libxcb-icccm4, libxcb-keysyms1, libxcb-shape0, libxcb-xinerama0, libxcb-randr0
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
            "[Desktop Entry]\nType=Application\nName=CCE Platform\nExec=/usr/bin/cce-platform\nTerminal=false\nCategories=Utility;\n"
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
    scratch = ROOT / "target/.build.noindex"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        build(Path(directory))
