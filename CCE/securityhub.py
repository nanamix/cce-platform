"""Bridge the existing Flask snapshot command to the Rust Security Hub Collector.

기존 Flask 지표 명령에서 Rust Security Hub Collector를 호출한다."""

import json
import os
import re
import shutil
import subprocess

import click

METRICS = {
    "securityhub_open": "Security Hub New or In Progress findings",
    "securityhub_critical": "Open Critical or Fatal findings",
    "securityhub_high": "Open High findings",
    "securityhub_unclassified": "Open Unknown or Other findings",
}


def summarize(values):
    invalid = click.ClickException("Security Hub 집계 형식을 확인하세요.")
    if not isinstance(values, dict) or set(values) != {"cce_" + k for k in METRICS}:
        raise invalid
    if any(type(v) is not int or not 0 <= v < 2**63 for v in values.values()):
        raise invalid
    if sum(values.values()) > 2 * values["cce_securityhub_open"]:
        raise invalid
    return [(name, label, values["cce_" + name]) for name, label in METRICS.items()]


def collect(prefix):
    account = os.getenv(prefix + "SECURITY_HUB_ACCOUNT_ID", "")
    region = os.getenv(prefix + "SECURITY_HUB_REGION", "")
    if not re.fullmatch(r"[0-9]{12}", account) or not re.fullmatch(
        r"[a-z]{2}(-[a-z0-9]+)+-[0-9]+", region
    ):
        raise click.ClickException(
            f"{prefix}SECURITY_HUB_ACCOUNT_ID와 {prefix}SECURITY_HUB_REGION을 확인하세요."
        )
    executable = (
        os.getenv("CCE_OPS_BIN", "")
        if "CCE_OPS_BIN" in os.environ
        else shutil.which("cce-ops")
    )
    if not executable or not os.path.isabs(executable):
        raise click.ClickException("PATH 또는 CCE_OPS_BIN에 cce-ops 경로를 지정하세요.")
    # Pass only the selected scope to the Collector. Keep CCE keys in Flask.
    # 선택한 범위만 Collector에 전달하고 CCE 키는 Flask에 유지한다.
    env = {k: v for k, v in os.environ.items() if not k.startswith("CCE_")}
    env.update(CCE_SECURITY_HUB_ACCOUNT_ID=account, CCE_SECURITY_HUB_REGION=region)
    try:
        result = subprocess.run(
            [executable, "collect", "security-hub"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            check=True,
            timeout=100,
        )
        return f"{account}:{region}", summarize(json.loads(result.stdout))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise click.ClickException(
            "AWS 조회 실패. cce-ops 실행 파일, 계정, 리전과 권한을 확인하세요."
        ) from exc
