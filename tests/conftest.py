import os
import secrets
import subprocess
import time
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import URL, create_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app import create_app
from CCE.models import AssetInfo, UploadFile, Users, db
from CCE.schema import upgrade_database

from .support import ASSET, HASH


@pytest.fixture(autouse=True)
def isolate_runtime(monkeypatch):
    # Even tests that construct their own app must never use an operator's DB.
    for name in tuple(os.environ):
        if name.startswith("CCE_"):
            monkeypatch.delenv(name)


def pytest_addoption(parser):
    parser.addoption(
        "--postgres",
        action="store_true",
        help="Test with a disposable PostgreSQL 17 Docker container",
    )


@pytest.fixture(scope="session")
def postgres(request):
    if not request.config.getoption("--postgres"):
        yield None
        return
    # Never accept an external test URL. Isolate each run on loopback and tmpfs.
    ephemeral = secrets.token_urlsafe(32)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_PASSWORD",
            "postgres:17@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9",
        ],
        env={**os.environ, "POSTGRES_PASSWORD": ephemeral},
        text=True,
    ).strip()
    try:
        port = (
            subprocess.check_output(
                ["docker", "port", container, "5432/tcp"], text=True
            )
            .strip()
            .rsplit(":", 1)[1]
        )
        engine = create_engine(
            URL.create(
                "postgresql+psycopg",
                username="postgres",
                password=ephemeral,
                host="127.0.0.1",
                port=int(port),
                database="postgres",
            ),
            hide_parameters=True,
        )
        for _ in range(90):
            if (
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        container,
                        "pg_isready",
                        "-h",
                        "127.0.0.1",
                        "-U",
                        "postgres",
                    ],
                    capture_output=True,
                ).returncode
                == 0
            ):
                break
            time.sleep(0.5)
        else:
            pytest.fail("PostgreSQL did not become ready")
        yield engine
        engine.dispose()
    finally:
        subprocess.run(["docker", "stop", "-t", "3", container], check=True)


@pytest.fixture()
def database(postgres):
    if postgres is None:
        yield {"SQLALCHEMY_DATABASE_URI": "sqlite://"}
        return
    schema = "test_" + uuid4().hex
    with postgres.begin() as conn:
        conn.execute(CreateSchema(schema))
    try:
        yield {
            "SQLALCHEMY_DATABASE_URI": postgres.url,
            "SQLALCHEMY_ENGINE_OPTIONS": {
                "hide_parameters": True,
                "connect_args": {"options": f"-c search_path={schema} -c timezone=UTC"},
            },
        }
    finally:
        with postgres.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))


@pytest.fixture()
def app(tmp_path, database):
    app = create_app(
        {
            "TESTING": True,
            "REPORT_KEY": Fernet.generate_key(),
            **database,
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
