"""Consume terraform test -json -verbose. Only the mocked plans reach Helm.

terraform test의 상세 JSON을 읽고 모의 계획만 Helm으로 전달한다."""

import json
import subprocess
import sys
from pathlib import Path

CHART = Path(__file__).resolve().parents[1] / "chart"


def check_chart(mode, values, s3):
    if values["mode"] != mode:
        raise ValueError(f"Expected {mode} Helm output")
    for action in ("lint", "template"):
        result = subprocess.run(
            ["helm", action, str(CHART), "--namespace", "cce", "-f", "-"],
            input=json.dumps(values),
            text=True,
            stdout=subprocess.PIPE,
            check=True,
        )
    rendered = result.stdout
    required = [
        values["image"],
        "readOnlyRootFilesystem: true",
        "name: CCE_SERVER_PROFILE",
        "alb.ingress.kubernetes.io/backend-protocol: HTTPS",
        "alb.ingress.kubernetes.io/healthcheck-path: /healthz",
        values["certificateArn"],
        values["clientCidr"],
    ]
    if s3:
        required += [
            "kind: ServiceAccount",
            "serviceAccountName: cce-reports",
            "CCE_REPORT_BUCKET_OWNER",
            "cce-test-private-reports",
            "/run/cce/data",
            "CCE_REPORT_REGION",
            "CCE_REPORT_STORAGE",
        ]
        if values["volumeHandle"] or any(
            x in rendered
            for x in (
                "PersistentVolume",
                "/var/lib/cce",
                "efs.csi",
                "persistentVolumeClaim",
            )
        ):
            raise ValueError("EFS resources in S3 deployment")
    else:
        required += [
            values["volumeHandle"],
            "mountOptions: [tls]",
            "persistentVolumeClaim:",
        ]
        if "CCE_REPORT_BUCKET" in rendered or "cce-reports" in rendered:
            raise ValueError("Unexpected S3 configuration")
    if mode == "auto":
        required += ["controller: eks.amazonaws.com/alb", "scheme: internal"]
        forbidden = "alb.ingress.kubernetes.io/scheme:"
    else:
        required += [
            "ingressClassName: alb",
            "alb.ingress.kubernetes.io/scheme: internal",
        ]
        forbidden = "kind: IngressClass"
    for field in required:
        if field not in rendered:
            raise ValueError(f"Missing {mode} field {field}")
    if forbidden in rendered or rendered.count("secretKeyRef:") != 8:
        raise ValueError(f"Invalid {mode} controller or runtime secret bindings")
    print(f"Helm {mode} {'S3' if s3 else 'EFS'} lint + template OK")


def main():
    pending = {
        "managed_default": "managed",
        "auto_opt_in": "auto",
        "managed_s3": "managed",
        "auto_s3": "auto",
    }
    success = False
    passed = set()
    for line in sys.stdin:
        event = json.loads(line)
        if event["type"] == "test_run" and event["test_run"].get("status") == "pass":
            passed.add(event["@testrun"])
        if event["type"] == "diagnostic" and event.get("@testrun") in passed:
            continue  # expected input validation failures / 예상한 입력 검증 실패
        if event["type"] in ("diagnostic", "test_summary", "test_run"):
            print(event["@message"])
            if "diagnostic" in event:
                print(event["diagnostic"].get("detail", ""))
        if event["type"] == "test_summary":
            success = event["test_summary"]["status"] == "pass"
        run = event.get("@testrun")
        if event["type"] == "test_plan" and run in pending:
            output = event["test_plan"]["output_changes"]["helm_values"]
            check_chart(pending.pop(run), output["after"], run.endswith("_s3"))
        del event
    if pending or not success:
        raise SystemExit("Terraform test or chart output missing/failed")


if __name__ == "__main__":
    main()
