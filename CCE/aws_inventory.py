"""Opt-in EC2 inventory import. No target connections, updates or deletions."""

import re
from collections import Counter
from ipaddress import IPv4Address

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy.exc import SQLAlchemyError

from .database import check_ready, write_lock
from .inventory import normalize_host
from .models import AssetInfo, db
from .security import audit_event


def collect(session, account, vpc):
    if session.client("sts").get_caller_identity()["Account"] != account:
        raise click.ClickException("AWS 계정이 일치하지 않습니다.")
    pages = (
        session.client("ec2")
        .get_paginator("describe_instances")
        .paginate(
            Filters=[
                {"Name": "vpc-id", "Values": [vpc]},
                {"Name": "instance-state-name", "Values": ["running"]},
                {"Name": "tag:CCEInventory", "Values": ["enabled"]},
            ]
        )
    )
    rows = []
    for page in pages:
        for group in page["Reservations"]:
            for instance in group["Instances"]:
                tags = {t["Key"]: t["Value"] for t in instance.get("Tags", [])}
                if (
                    group.get("OwnerId") != account
                    or instance.get("VpcId") != vpc
                    or instance["State"]["Name"] != "running"
                    or tags.get("CCEInventory") != "enabled"
                ):
                    raise click.ClickException("허용 범위 밖의 자산이 반환되었습니다.")
                platform = tags.get("CCEPlatform")
                if platform not in ("linux", "windows"):
                    raise click.ClickException(
                        "CCEPlatform 태그는 linux 또는 windows여야 합니다."
                    )
                rows.append(
                    (
                        platform,
                        str(IPv4Address(instance["PrivateIpAddress"])),
                        normalize_host(instance.get("PrivateDnsName", "")),
                    )
                )
    return rows


def import_assets(rows, apply):
    if apply:
        write_lock()
    if not check_ready():
        raise click.ClickException("DB 업그레이드가 필요합니다.")
    addresses = Counter(ip for _, ip, _ in rows)
    names = Counter(name for _, _, name in rows if name)
    existing = set(
        db.session.query(
            AssetInfo.platform, AssetInfo.ip_address, AssetInfo.hostname
        ).all()
    )
    known_ips = {ip for _, ip, _ in existing}
    known_names = {name.lower() for _, _, name in existing if name}
    counts = Counter()
    for platform, ip, name in rows:
        if addresses[ip] > 1 or (name and names[name] > 1):
            counts["conflict"] += 1
        elif (platform, ip, name) in existing:
            counts["same"] += 1
        elif ip in known_ips or (name and name in known_names):
            counts["conflict"] += 1
        else:
            counts["new"] += 1
            if apply:
                db.session.add(
                    AssetInfo(
                        asset_type="cloud",
                        platform=platform,
                        ip_address=ip,
                        hostname=name,
                    )
                )
    if apply:
        db.session.add(
            audit_event(
                "ec2_import", 200, f"new={counts['new']},conflict={counts['conflict']}"
            )
        )
        db.session.commit()
    return counts


@click.command("sync-ec2")
@click.option("--account", required=True)
@click.option("--region", required=True)
@click.option("--vpc", required=True)
@click.option("--apply", is_flag=True)
@with_appcontext
def sync_ec2(account, region, vpc, apply):
    if current_app.config.get("DESKTOP_MODE"):
        raise click.ClickException("서버 환경에서 실행하세요.")
    if not (
        re.fullmatch("[0-9]{12}", account)
        and re.fullmatch("[a-z]{2}(-[a-z0-9]+)+-[0-9]+", region)
        and re.fullmatch("vpc-[a-f0-9]{8}([a-f0-9]{9})?", vpc)
    ):
        raise click.UsageError("계정·리전·VPC 형식을 확인하세요.")
    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise click.ClickException("requirements-aws.txt를 설치하세요.") from None
    try:
        rows = collect(boto3.Session(region_name=region), account, vpc)
        counts = import_assets(rows, apply)
    except (BotoCoreError, ClientError, ValueError, KeyError, SQLAlchemyError):
        raise click.ClickException(
            "EC2 조회 또는 저장 실패. 권한과 태그, DB 상태를 확인하세요."
        ) from None
    finally:
        db.session.remove()
    click.echo(
        f"{'반영' if apply else '미리보기'} · 신규 {counts['new']} · 동일 {counts['same']} · 충돌 보류 {counts['conflict']}"
    )
