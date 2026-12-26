"""Consume terraform test -json -verbose. Only the mocked plans reach Helm."""

import json
import subprocess
import sys
from pathlib import Path

CHART = Path(__file__).resolve().parents[1] / "chart"


def check_chart(mode, values):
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
        values["volumeHandle"],
        "readOnlyRootFilesystem: true",
        "mountOptions: [tls]",
        "alb.ingress.kubernetes.io/backend-protocol: HTTPS",
        "alb.ingress.kubernetes.io/healthcheck-path: /healthz",
        values["certificateArn"],
        values["clientCidr"],
    ]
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
    print(f"Helm {mode} lint + template OK")


def main():
    pending = {"managed_default": "managed", "auto_opt_in": "auto"}
    success = False
    passed = set()
    for line in sys.stdin:
        event = json.loads(line)
        if event["type"] == "test_run" and event["test_run"].get("status") == "pass":
            passed.add(event["@testrun"])
        if event["type"] == "diagnostic" and event.get("@testrun") in passed:
            continue  # expected input validation failures
        if event["type"] in ("diagnostic", "test_summary", "test_run"):
            print(event["@message"])
            if "diagnostic" in event:
                print(event["diagnostic"].get("detail", ""))
        if event["type"] == "test_summary":
            success = event["test_summary"]["status"] == "pass"
        run = event.get("@testrun")
        if event["type"] == "test_plan" and run in pending:
            output = event["test_plan"]["output_changes"]["helm_values"]
            check_chart(pending.pop(run), output["after"])
        del event
    if pending or not success:
        raise SystemExit("Terraform test or chart output missing/failed")


if __name__ == "__main__":
    main()
