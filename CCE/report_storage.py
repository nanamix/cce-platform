"""Store encrypted XML under a deployment-specific S3 prefix.

배포 환경별 S3 접두사 아래에 암호화된 XML을 보관한다."""

import re
from contextlib import closing, contextmanager
from functools import cached_property

import click
from flask import current_app


def configure_storage(app):
    config = app.config
    backend = config["REPORT_STORAGE"]
    bucket = config["REPORT_BUCKET"]
    region = config["REPORT_REGION"]
    owner = config["REPORT_BUCKET_OWNER"]
    if backend == "filesystem" and not any((bucket, region, owner)):
        return
    if (
        backend != "s3"
        or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket)
        or not re.fullmatch(r"[a-z]{2}(-[a-z]+)+-[0-9]+", region)
        or not re.fullmatch(r"[0-9]{12}", owner)
    ):
        raise ValueError(
            "CCE_REPORT_STORAGE와 S3 버킷·리전·소유 계정 설정을 확인하세요."
        )
    scope = config.get("TENANT_ID")
    prefix = f"tenants/{scope}/reports/" if scope else "reports/"
    app.extensions["s3_reports"] = S3Reports(bucket, region, owner, prefix)


def report_store():
    return current_app.extensions.get("s3_reports")


@contextmanager
def storage_errors():
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        yield
    except (BotoCoreError, ClientError) as exc:
        raise OSError("S3 보고서 저장소 요청에 실패했습니다.") from exc


class S3Reports:
    def __init__(self, bucket, region, owner, prefix):
        self.params = {"Bucket": bucket, "ExpectedBucketOwner": owner}
        self.region = region
        self.prefix = prefix

    @cached_property
    def client(self):
        import boto3
        from botocore.config import Config

        client = boto3.client(
            "s3",
            region_name=self.region,
            config=Config(
                ignore_configured_endpoint_urls=True,
                connect_timeout=3,
                read_timeout=15,
                retries={"total_max_attempts": 3},
            ),
        )

        versioning = client.get_bucket_versioning(**self.params)
        access = client.get_public_access_block(**self.params)[
            "PublicAccessBlockConfiguration"
        ]
        flags = (
            "BlockPublicAcls",
            "IgnorePublicAcls",
            "BlockPublicPolicy",
            "RestrictPublicBuckets",
        )
        if versioning.get("Status") != "Enabled" or not all(
            access.get(flag) for flag in flags
        ):
            raise OSError("S3 버전 관리와 퍼블릭 액세스 차단 설정을 확인하세요.")
        return client

    def key(self, name):
        if not re.fullmatch(r"report_[a-zA-Z0-9_-]+[.]xml[.]enc", name):
            raise click.ClickException("S3 보고서 파일명을 확인하세요.")
        return self.prefix + name

    def names(self):
        with storage_errors():
            pages = self.client.get_paginator("list_objects_v2").paginate(
                **self.params, Prefix=self.prefix
            )
            return {
                item["Key"].removeprefix(self.prefix)
                for page in pages
                for item in page.get("Contents", [])
            }

    def read(self, name):
        with storage_errors():
            response = self.client.get_object(**self.params, Key=self.key(name))
            limit = 2 * current_app.config["MAX_CONTENT_LENGTH"] + 1024
            with closing(response["Body"]) as stream:
                if response["ContentLength"] > limit:
                    raise OSError("S3 보고서 크기 제한을 초과했습니다.")
                body = stream.read()
                if len(body) != response["ContentLength"]:
                    raise OSError("S3 보고서를 완전히 읽지 못했습니다.")
                return body, response["ETag"]

    def write(self, name, ciphertext, *, etag=None):
        condition = {"IfNoneMatch": "*"} if etag is None else {"IfMatch": etag}
        with storage_errors():
            response = self.client.put_object(
                **self.params,
                Key=self.key(name),
                Body=ciphertext,
                ServerSideEncryption="AES256",
                **condition,
            )
            return response["ETag"]

    def etag(self, name):
        with storage_errors():
            return self.client.head_object(**self.params, Key=self.key(name))["ETag"]

    def delete(self, name, etag):
        with storage_errors():
            self.client.delete_object(**self.params, Key=self.key(name), IfMatch=etag)
