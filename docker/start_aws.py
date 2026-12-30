"""Prepare task-local TLS files without writing to the shared reports volume.

공유 보고서 볼륨에 쓰지 않고 태스크별 TLS 파일을 준비한다."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

RUNTIME_DIR = Path("/run/cce")


def prepare():
    ca = "CCE_AURORA_CA" if os.environ.get("CCE_AURORA_ENGINE") else "CCE_PG_CA"
    for name in ("CCE_TLS_CERT", "CCE_TLS_KEY", ca):
        path = Path(os.environ[name])
        pem = os.environ.pop(name + "_PEM")
        if not pem.strip() or path.parent != RUNTIME_DIR:
            raise RuntimeError(f"{name} 런타임 파일 설정을 확인하세요.")
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(pem.encode())
        os.replace(tmp.name, path)
    data = Path(os.environ["CCE_DATA_DIR"])
    data.mkdir(mode=0o700, exist_ok=True)
    if data.is_symlink() or data.stat().st_mode & 0o077:
        raise RuntimeError("보고서 저장소의 권한을 확인하세요.")


if __name__ == "__main__":
    prepare()
    os.execlp(
        "gunicorn",
        "gunicorn",
        "-c",
        "gunicorn.conf.py",
        "--bind",
        "0.0.0.0:8443",
        "wsgi:production_app()",
    )
