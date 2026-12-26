"""Exercise S3 requests and recovery without credentials or network access.

자격증명이나 네트워크 연결 없이 S3 요청과 복구 절차를 검증한다."""

import io
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

import boto3
import click
import pytest
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.stub import Stubber
from cryptography.fernet import Fernet

from app import create_app
from CCE.models import UploadFile, Users, db
from CCE.protection import protect_app
from CCE.report_storage import configure_storage, report_store
from CCE.schema import upgrade_database

from .support import HASH, login
from .test_app import upload

CONFIG = {
    "REPORT_STORAGE": "s3",
    "REPORT_BUCKET": "cce-test-private-reports",
    "REPORT_BUCKET_OWNER": "123456789012",
    "REPORT_REGION": "ap-northeast-2",
}
XML = b'<report><Code id="AP-01"/></report>'
FLAGS = {
    "BlockPublicAcls": True,
    "IgnorePublicAcls": True,
    "BlockPublicPolicy": True,
    "RestrictPublicBuckets": True,
}


@pytest.fixture
def remote(tmp_path):
    app = create_app(
        dict(
            CONFIG,
            TESTING=True,
            REPORT_KEY=Fernet.generate_key(),
            SESSION_COOKIE_SECURE=False,
            UPLOAD_FOLDER=str(tmp_path / "uploads"),
            SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/data.db",
        )
    )
    with app.app_context():
        upgrade_database()
        db.session.add(Users(id="alice", lv=1, passwd=HASH))
        db.session.commit()
        store = report_store()
    api = Mock()
    api.get_bucket_versioning.return_value = {"Status": "Enabled"}
    api.get_public_access_block.return_value = {"PublicAccessBlockConfiguration": FLAGS}
    api.put_object.return_value = {"ETag": '"first"'}
    with patch("boto3.client", return_value=api):
        yield app, store, api
    with app.app_context():
        db.engine.dispose()


@pytest.mark.parametrize(
    "bad",
    [
        {"REPORT_BUCKET": ""},
        {"REPORT_STORAGE": "filesystem"},
        {"REPORT_STORAGE": "unknown"},
        {"REPORT_REGION": "x/y"},
        {"REPORT_BUCKET_OWNER": "123"},
    ],
)
def test_storage_config(app, bad):
    app.config.update(CONFIG | bad)
    with pytest.raises(ValueError):
        configure_storage(app)


def test_s3_api_contract(remote, monkeypatch):
    app, store, _ = remote
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    client = boto3.session.Session().client(
        "s3",
        region_name=store.region,
        config=Config(signature_version=UNSIGNED, ignore_configured_endpoint_urls=True),
    )
    store.client = client
    name = "report_test.xml.enc"
    opts = dict(store.params, Key="reports/" + name)
    with app.app_context(), Stubber(client) as stub:
        stub.add_response(
            "put_object",
            {"ETag": '"one"'},
            dict(opts, Body=b"test", IfNoneMatch="*", ServerSideEncryption="AES256"),
        )
        stub.add_response(
            "list_objects_v2",
            {"IsTruncated": True, "NextContinuationToken": "page"},
            dict(store.params, Prefix="reports/"),
        )
        stub.add_response(
            "list_objects_v2",
            {"Contents": [{"Key": opts["Key"]}]},
            dict(store.params, Prefix="reports/", ContinuationToken="page"),
        )
        stub.add_response(
            "get_object",
            {"ETag": '"one"', "Body": io.BytesIO(b"test"), "ContentLength": 4},
            opts,
        )
        stub.add_response(
            "put_object",
            {"ETag": '"two"'},
            dict(opts, Body=b"new", IfMatch='"one"', ServerSideEncryption="AES256"),
        )
        stub.add_response("head_object", {"ETag": '"two"'}, opts)
        stub.add_response("delete_object", {}, dict(opts, IfMatch='"two"'))
        assert store.write(name, b"test") == '"one"'
        assert store.names() == {name}
        assert store.read(name) == (b"test", '"one"')
        store.write(name, b"new", etag='"one"')
        store.delete(name, store.etag(name))
        stub.assert_no_pending_responses()
        with pytest.raises(click.ClickException):
            store.read("../report_test.xml.enc")


@pytest.mark.parametrize("failure", ["versioning", "access", "put"])
def test_fail_closed(remote, tmp_path, failure):
    app, _, api = remote
    if failure == "versioning":
        api.get_bucket_versioning.return_value = {}
    elif failure == "access":
        api.get_public_access_block.return_value = {
            "PublicAccessBlockConfiguration": dict(FLAGS, BlockPublicPolicy=False)
        }
    else:
        api.put_object.side_effect = ClientError(
            {"Error": {"Code": "PreconditionFailed"}}, "PutObject"
        )
    client = app.test_client()
    assert upload(client, login(client), XML, "apache").status_code == 500
    assert not list((tmp_path / "uploads").iterdir())
    with app.app_context():
        assert UploadFile.query.count() == 0
    api.delete_object.assert_not_called()


def test_db_failure_only_removes_new_object(remote):
    app, store, api = remote
    client = app.test_client()
    token = login(client)
    with patch("CCE.upload_processors.detect", side_effect=OSError):
        assert upload(client, token, XML, "apache").status_code == 500
    api.delete_object.assert_called_once_with(
        **store.params, Key=api.put_object.call_args.kwargs["Key"], IfMatch='"first"'
    )
    with app.app_context():
        assert UploadFile.query.count() == 0


def test_s3_lifecycle(remote, tmp_path, monkeypatch):
    app, store, api = remote
    client = app.test_client()
    assert upload(client, login(client), XML, "apache").status_code == 200
    put = api.put_object.call_args.kwargs
    key = put["Key"]
    body = put["Body"]
    assert key.startswith("reports/report_") and put["IfNoneMatch"] == "*"
    assert not list((tmp_path / "uploads").iterdir())
    old = app.config["REPORT_KEY"]
    assert Fernet(old).decrypt(body) == XML
    api.get_paginator.return_value.paginate.return_value = [
        {"Contents": [{"Key": key}]}
    ]

    def read(**kwargs):
        assert kwargs == dict(store.params, Key=key)
        return {"Body": io.BytesIO(body), "ContentLength": len(body), "ETag": '"first"'}

    api.get_object.side_effect = read
    runner = app.test_cli_runner()
    monkeypatch.setenv("CCE_BACKUP_KEY", Fernet.generate_key().decode())
    backups = tmp_path / "backups"
    backups.mkdir(mode=0o700)
    result = runner.invoke(args=["backup", str(backups)])
    assert result.exit_code == 0, result.output
    (archive,) = backups.glob("*.ccebak")
    reads = api.get_object.call_count
    restored = tmp_path / "restored"
    assert (
        runner.invoke(
            args=["restore", str(archive), str(restored), "--apply"]
        ).exit_code
        == 0
    )
    assert (restored / "uploads" / key.split("/")[-1]).read_bytes() == body
    assert api.get_object.call_count == reads
    app.config.update(PREVIOUS_REPORT_KEY=old, REPORT_KEY=Fernet.generate_key())
    protect_app(app)

    def replace(**kwargs):
        nonlocal body
        assert kwargs["IfMatch"] == '"first"'
        body = kwargs["Body"]
        return {"ETag": '"second"'}

    api.put_object.side_effect = replace
    result = runner.invoke(args=["rotate-reports", "--apply"])
    assert result.exit_code == 0, result.output
    assert Fernet(app.config["REPORT_KEY"]).decrypt(body) == XML
    with app.app_context():
        UploadFile.query.one().upload_time = datetime.now(UTC) - timedelta(days=120)
        db.session.commit()
    api.head_object.return_value = {"ETag": '"second"'}
    assert runner.invoke(args=["retention"]).exit_code == 0
    api.head_object.assert_not_called()
    api.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")
    result = runner.invoke(args=["retention", "--apply"])
    assert result.exit_code != 0 and "DB 정리를 중단" in result.output
    api.head_object.side_effect = None
    with patch.object(db.session, "commit", side_effect=OSError):
        assert runner.invoke(args=["retention", "--apply"]).exit_code != 0
    api.delete_object.assert_not_called()
    api.delete_object.side_effect = ClientError(
        {"Error": {"Code": "PreconditionFailed"}}, "DeleteObject"
    )
    result = runner.invoke(args=["retention", "--apply"])
    assert result.exit_code != 0 and "S3 삭제 실패 1건" in result.output
    api.delete_object.assert_called_once_with(
        **store.params, Key=key, IfMatch='"second"'
    )
    with app.app_context():
        assert not UploadFile.query.count()
