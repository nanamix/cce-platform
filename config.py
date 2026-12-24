import os
import secrets
from datetime import timedelta
from pathlib import Path

from CCE.db_config import external_db, settings

# A per-process fallback keeps local development independent of external secrets.
SECRET_KEY = os.environ.get("CCE_SECRET_KEY") or secrets.token_hex(32)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = os.environ.get("CCE_HTTPS") == "1"
PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

data_dir = Path(
    os.environ.get("CCE_DATA_DIR") or Path(__file__).parent / "instance"
).resolve()
UPLOAD_FOLDER = str(data_dir / "uploads")
MAX_CONTENT_LENGTH = 5 * 1024 * 1024
MAX_FORM_PARTS = 24
SQLALCHEMY_DATABASE_URI, SQLALCHEMY_ENGINE_OPTIONS = settings(
    sqlite_path=None if external_db() else data_dir / "uploads.db"
)
SQLALCHEMY_TRACK_MODIFICATIONS = False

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
