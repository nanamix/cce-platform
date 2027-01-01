#!/bin/sh
# Generate a CycloneDX inventory and fail on fixable high/critical findings.
set -eu
image=${1:?image name required}
out=${2:-target/security}
mkdir -p "$out"
id=$(docker image inspect --format '{{.Id}}' "$image")
trivy image --image-src docker --scanners vuln --format cyclonedx --output "$out/sbom.cdx.json" "$id"
python3 - "$out/sbom.cdx.json" <<'CHECK'
import json
import sys
with open(sys.argv[1]) as source:
    packages = {item["name"].lower() for item in json.load(source)["components"]}
if not {"flask", "gunicorn"} <= packages:
    sys.exit("Missing server packages in SBOM")
CHECK
trivy sbom --skip-db-update --offline-scan --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --format json --output "$out/vulnerabilities.json" "$out/sbom.cdx.json"
