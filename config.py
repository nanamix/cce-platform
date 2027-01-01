import os
import secrets
from datetime import timedelta
from pathlib import Path

from CCE.db_config import external_db, settings

# A per-process fallback keeps local development independent of external secrets.
# 프로세스별 대체 값을 사용해 외부 비밀 값 없이 로컬에서 개발할 수 있다.
SECRET_KEY = os.environ.get("CCE_SECRET_KEY") or secrets.token_hex(32)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = os.environ.get("CCE_HTTPS") == "1"
PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

data_dir = Path(
    os.environ.get("CCE_DATA_DIR") or Path(__file__).parent / "instance"
).resolve()
UPLOAD_FOLDER = str(data_dir / "uploads")
REPORT_STORAGE = os.environ.get("CCE_REPORT_STORAGE", "filesystem")
REPORT_BUCKET = os.environ.get("CCE_REPORT_BUCKET", "")
REPORT_REGION = os.environ.get("CCE_REPORT_REGION", "")
REPORT_BUCKET_OWNER = os.environ.get("CCE_REPORT_BUCKET_OWNER", "")
MAX_CONTENT_LENGTH = 5 * 1024 * 1024
MAX_FORM_PARTS = 24
SQLALCHEMY_DATABASE_URI, SQLALCHEMY_ENGINE_OPTIONS = settings(
    sqlite_path=None if external_db() else data_dir / "uploads.db"
)
SQLALCHEMY_TRACK_MODIFICATIONS = False

MASK_ASSET_DETAILS = os.environ.get("CCE_SERVER_PROFILE") == "managed"

LOGIN_WINDOW = 300
LOGIN_ACCOUNT_LIMIT = 5
LOGIN_IP_LIMIT = 30

MFA_KEY = os.environ.get("CCE_MFA_KEY")
REQUIRE_MFA = os.environ.get("CCE_REQUIRE_MFA") == "1"
PREVIOUS_REPORT_KEY = os.environ.get("CCE_PREVIOUS_REPORT_KEY")
REPORT_KEY = os.environ.get("CCE_REPORT_KEY")
AUDIT_KEY = os.environ.get("CCE_AUDIT_KEY")
METRICS_TOKEN = os.environ.get("CCE_METRICS_TOKEN")
DOWNLOAD_DIR = str(Path(__file__).parent / "download")
