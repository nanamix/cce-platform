import os
from stat import S_IMODE

import pytest

from docker import start_aws


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(start_aws, "RUNTIME_DIR", tmp_path)
    monkeypatch.setenv("CCE_DATA_DIR", str(tmp_path / "data"))
    for name in ("CCE_TLS_CERT", "CCE_TLS_KEY"):
        monkeypatch.setenv(name, str(tmp_path / name))
        monkeypatch.setenv(name + "_PEM", "test-" + name)
    return tmp_path


@pytest.mark.parametrize(
    "engine", [None, "postgresql", "mysql", "aurora-mysql", "aurora-postgresql"]
)
def test_database_ca_is_task_local(runtime, monkeypatch, engine):
    if engine:
        monkeypatch.setenv("CCE_AURORA_ENGINE", engine)
    else:
        monkeypatch.delenv("CCE_AURORA_ENGINE", raising=False)
    ca = "CCE_AURORA_CA" if engine else "CCE_PG_CA"
    monkeypatch.setenv(ca, str(runtime / ca))
    monkeypatch.setenv(ca + "_PEM", "test-" + ca)
    start_aws.prepare()
    for name in ("CCE_TLS_CERT", "CCE_TLS_KEY", ca):
        assert (runtime / name).read_text() == "test-" + name
        assert S_IMODE((runtime / name).stat().st_mode) == 0o600
        assert name + "_PEM" not in os.environ
    assert S_IMODE((runtime / "data").stat().st_mode) == 0o700


def test_aurora_ca_cannot_use_report_volume(runtime, monkeypatch):
    monkeypatch.setenv("CCE_AURORA_ENGINE", "mysql")
    monkeypatch.setenv("CCE_AURORA_CA", str(runtime / "data" / "ca.pem"))
    monkeypatch.setenv("CCE_AURORA_CA_PEM", "test-ca")
    with pytest.raises(RuntimeError, match="CCE_AURORA_CA"):
        start_aws.prepare()
    assert not (runtime / "data" / "ca.pem").exists()
