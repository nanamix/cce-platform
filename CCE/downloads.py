"""Release only the reviewed archive bytes, never a mutable path.

검토한 압축 파일의 바이트만 배포하고 변경 가능한 경로를 전달하지 않는다."""

import hashlib
from io import BytesIO
from pathlib import Path

from flask import abort, current_app, g, send_file

# Changes must be reviewed before updating a digest.
# 변경 내역을 검토한 후에만 다이제스트를 갱신한다.
RELEASES = {
    "nginx.zip": (
        "Nginx",
        "5c70e57139a19399c27d071566286a848439446ec8a5ef286cf3228cefa2ebeb",
        "빈 작업 폴더에서 실행하세요. 고정된 이름의 임시 파일을 삭제합니다.",
    ),
    "apache2.zip": (
        "Apache",
        "150122eeae88a0dab8adfa5510d79436b556b457f4c60d73cfe3814112c66582",
        "실행 전 줄바꿈을 LF로 변환하세요.",
    ),
    "pc.zip": (
        "Windows",
        "e8690a6edbe7623ac6240fc4f186d359e99569b4dd924d9df122386de38adb3c",
        "공유 설정이 중간 파일에 남을 수 있습니다. 전용 폴더를 사용하세요.",
    ),
    "k8s_master.zip": (
        "Kubernetes Master",
        "06dbdbc7377eae8f6317a1ea7e52d8df4aef787a4b931f999b2afe71da81d4f0",
        "LF 변환 후 사용하세요. 결과에 클러스터 설정이 포함될 수 있습니다.",
    ),
    "k8s_worker.zip": (
        "Kubernetes Worker",
        "fbca82ebea2859f5a7470bbef515a7411be0be7d44309865f511d07fda630b08",
        "실행 전 줄바꿈을 LF로 변환하세요.",
    ),
}
HELD = {
    "linux.zip": "암호화된 원본으로 내용 검토가 필요합니다.",
    "maria.zip": "인증 관련 데이터 수집을 제거한 뒤 재검토가 필요합니다.",
    "docker.zip": "점검 조건의 오류와 컨테이너 내부 명령 실행을 재검토해야 합니다.",
}


HELD_LABELS = {"linux.zip": "Linux", "maria.zip": "MariaDB", "docker.zip": "Docker"}


def read_archive(filename):
    directory = Path(current_app.config["DOWNLOAD_DIR"])
    path = directory / filename
    try:
        if directory.is_symlink() or path.is_symlink():
            return "링크 차단", None
        path.stat()
        if not path.is_file():
            return "파일 오류", None
        with path.open("rb") as stream:
            content = stream.read(1024 * 1024 + 1)
    except FileNotFoundError:
        return "미설치", None
    except OSError:
        return "읽기 오류", None
    if hashlib.sha256(content).hexdigest() != RELEASES[filename][1]:
        return "무결성 오류", None
    return "다운로드 가능", content


def download(filename):
    if filename in HELD:
        g.audit_target = filename
        abort(403, description="배포가 보류된 점검 파일입니다.")
    if filename not in RELEASES:
        abort(404)
    g.audit_target = filename
    status, content = read_archive(filename)
    if content is None:
        current_app.logger.error("Archive unavailable: %s (%s)", filename, status)
        abort(503)
    return send_file(
        BytesIO(content),
        as_attachment=True,
        download_name=filename,
        mimetype="application/zip",
    )
