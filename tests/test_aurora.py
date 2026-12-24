from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from sqlalchemy.exc import DisconnectionError

from CCE.db_config import DatabaseConfigError, external_db, guard_writer, settings

HOST = "demo.cluster-abcdefghijkl.ap-northeast-2.rds.amazonaws.com"


@pytest.fixture
def aurora(monkeypatch, tmp_path):
    ca = tmp_path / "rds-ca.pem"
    ca.touch()

    def setup(engine="postgresql", prefix="CCE_"):
        for name, value in {
            "HOST": HOST,
            "ENGINE": engine,
            "CA": str(ca),
            "PASSWORD": Fernet.generate_key().decode(),
        }.items():
            monkeypatch.setenv(prefix + "AURORA_" + name, value)

    return setup


def test_aurora_postgres(aurora):
    aurora()
    assert external_db()
    url, options = settings()
    assert url.host == HOST and url.port == 5432
    assert url.drivername == "postgresql+psycopg"
    assert url.query["sslmode"] == "verify-full" and url.query["sslrootcert"].endswith(
        "rds-ca.pem"
    )
    assert url.query["target_session_attrs"] == "read-write"
    assert options["pool_pre_ping"] and options["pool_recycle"] == 300


def test_aurora_mysql_target(aurora, monkeypatch):
    aurora("aurora-mysql", "CCE_TARGET_")
    monkeypatch.setenv("CCE_TARGET_AURORA_USER", "migrate")
    assert not external_db()
    with patch("CCE.db_config.ssl.create_default_context") as tls:
        url, options = settings("CCE_TARGET_")
        assert url.host == HOST and url.port == 3306 and url.username == "migrate"
        assert url.drivername == "mysql+pymysql"
        assert tls.call_args.kwargs["cafile"].endswith("rds-ca.pem")
        assert options["connect_args"]["ssl"] is tls.return_value


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AURORA_HOST", HOST.replace("cluster-", "cluster-ro-")),
        ("AURORA_HOST", HOST.replace("cluster-", "cluster-custom-")),
        ("AURORA_HOST", ""),
        ("AURORA_ENGINE", "mariadb"),
        ("AURORA_CA", ""),
        ("AURORA_PASSWORD", ""),
        ("AURORA_SSLMODE", "disable"),
        ("PG_HOST", "db.invalid"),
        ("MYSQL_HOST", "db.invalid"),
    ],
)
def test_reject_invalid_aurora(aurora, monkeypatch, name, value):
    aurora()
    monkeypatch.setenv("CCE_" + name, value)
    with pytest.raises(DatabaseConfigError):
        settings()


@pytest.mark.parametrize(
    ("engine", "writable", "readonly"), [("postgresql", "off", "on"), ("mysql", 0, 1)]
)
def test_stale_reader_discarded(aurora, engine, writable, readonly):
    aurora(engine)
    proxy = MagicMock()
    proxy.dialect.name = engine
    with patch("CCE.db_config.event.listens_for") as listener:
        guard_writer(proxy)
    listener.assert_called_once_with(proxy, "checkout")
    check = listener.return_value.call_args.args[0]
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [(writable,), (readonly,)]
    check(connection, None, None)
    with pytest.raises(DisconnectionError):
        check(connection, None, None)
    assert connection.rollback.call_count == 2


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
def test_preflight_checks_tls_and_aurora_version(engine):
    import click

    from CCE.aurora import probe

    conn = MagicMock()
    conn.dialect.name = engine
    conn.scalar.return_value = "utf8mb4_0900_bin"
    tls, version = MagicMock(), MagicMock()
    tls.scalar_one.return_value = True
    tls.one.return_value = ("Ssl_cipher", "TLS")
    version.scalar_one.return_value = "1.2.3"
    conn.exec_driver_sql.side_effect = [tls, version, tls]
    assert probe(conn) == "1.2.3"
    conn.exec_driver_sql.assert_called_with("SELECT aurora_version()")
    tls.scalar_one.return_value = False
    tls.one.return_value = ("Ssl_cipher", "")
    with pytest.raises(click.ClickException, match="TLS"):
        probe(conn)


def test_preflight_requires_explicit_aurora(app):
    for args in [[], ["--target"]]:
        result = app.test_cli_runner().invoke(args=["aurora-check", *args])
        assert result.exit_code != 0 and "Aurora 설정" in result.output
