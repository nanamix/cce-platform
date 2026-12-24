import pytest
from cryptography.fernet import Fernet

from app import create_app
from CCE.models import AssetInfo, UploadFile, Users, db
from CCE.schema import upgrade_database

from .support import ASSET, HASH


@pytest.fixture()
def app(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "REPORT_KEY": Fernet.generate_key(),
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "UPLOAD_FOLDER": str(tmp_path),
            "SESSION_COOKIE_SECURE": False,
        }
    )
    with app.app_context():
        upgrade_database()
        db.session.add_all(
            [
                Users(id="alice", lv=1, passwd=HASH),
                Users(id="admin", lv=9, passwd=HASH),
                UploadFile(filename="private.xml", reg_name="bob", systems="linux"),
                AssetInfo(**ASSET),
            ]
        )
        db.session.commit()
    yield app
    with app.app_context():
        db.engine.dispose()


@pytest.fixture()
def client(app):
    return app.test_client()
