import os
import secrets
import subprocess
import time
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.schema import CreateSchema, DropSchema

from app import create_app
from CCE.db_config import settings
from CCE.models import AssetInfo, UploadFile, Users, db
from CCE.schema import upgrade_database

from .support import ASSET, HASH


@pytest.fixture(autouse=True)
def isolate_runtime(monkeypatch):
    # Even tests that construct their own app must never use an operator's DB.
    # 테스트가 자체 앱을 생성하더라도 운영 DB에 연결하지 않는다.
    for name in tuple(os.environ):
        if name.startswith("CCE_"):
            monkeypatch.delenv(name)


MYSQL_IMAGES = {
    "mysql": "mysql:8.4@sha256:40cbe63f35f4ebcf8261d4bf3eceabce8a7d0043fef38b36315206a0c91a60ea",
    "mariadb": "mariadb:11.8@sha256:2b25eed044d8a905fc485627cd479a424b44561ae5f5a39b63cc3e89edbb20d8",
}


def pytest_addoption(parser):
    for name in MYSQL_IMAGES:
        parser.addoption(
            "--" + name, action="store_true", help="Test against disposable " + name
        )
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
    # 외부 테스트 URL을 허용하지 않고 루프백과 tmpfs로 실행마다 격리한다.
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


@pytest.fixture(scope="session")
def mysql_server(request):
    selected = [name for name in MYSQL_IMAGES if request.config.getoption("--" + name)]
    if not selected:
        yield None
        return
    if len(selected) != 1 or request.config.getoption("--postgres"):
        raise pytest.UsageError("Select only one database")
    name = selected[0]
    secret_name = name.upper() + "_ROOT_PASSWORD"
    ephemeral = secrets.token_urlsafe(32)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "--tmpfs",
            "/var/lib/mysql:rw,size=1g",
            "-p",
            "127.0.0.1::3306",
            "-e",
            secret_name,
            "-e",
            name.upper() + "_ROOT_HOST=%",
            MYSQL_IMAGES[name],
        ],
        env={**os.environ, secret_name: ephemeral},
        text=True,
    ).strip()
    try:
        port = (
            subprocess.check_output(
                ["docker", "port", container, "3306/tcp"], text=True
            )
            .strip()
            .rsplit(":", 1)[1]
        )
        engine = create_engine(
            URL.create(
                "mysql+pymysql",
                username="root",
                password=ephemeral,
                host="127.0.0.1",
                port=int(port),
            ),
            connect_args={"ssl_disabled": True, "connect_timeout": 3},
            hide_parameters=True,
        )
        try:
            for _ in range(120):
                try:
                    with engine.connect() as connection:
                        connection.execute(text("SELECT 1"))
                    break
                except OperationalError:
                    time.sleep(0.5)
            else:
                pytest.fail(name + " did not become ready")
            yield engine, name
        finally:
            engine.dispose()
    finally:
        subprocess.run(["docker", "stop", "-t", "5", container], check=True)


@pytest.fixture()
def database(postgres, mysql_server, monkeypatch):
    if mysql_server:
        engine, name = mysql_server
        schema = "test_" + uuid4().hex
        collation = "utf8mb4_nopad_bin" if name == "mariadb" else "utf8mb4_0900_bin"
        with engine.begin() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE {schema} CHARACTER SET utf8mb4 COLLATE {collation}"
                )
            )
        try:
            for key, value in {
                "HOST": engine.url.host,
                "PORT": str(engine.url.port),
                "USER": "root",
                "DATABASE": schema,
                "PASSWORD": engine.url.password,
                "SSLMODE": "disable",
            }.items():
                monkeypatch.setenv("TEST_MYSQL_" + key, value)
            uri, options = settings("TEST_")
            yield {"SQLALCHEMY_DATABASE_URI": uri, "SQLALCHEMY_ENGINE_OPTIONS": options}
        finally:
            with engine.begin() as conn:
                conn.execute(DropSchema(schema))
        return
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
