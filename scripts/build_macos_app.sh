#!/bin/sh
# Local Finder bundle, with no installer or network access at run time.
# 설치 프로그램과 실행 중 네트워크 연결이 필요 없는 로컬 Finder 번들.
set -eu
cd "$(dirname "$0")/.."
if [ "$(uname -s)" != Darwin ]; then
    echo 'macOS에서 실행하세요.' >&2
    exit 1
fi
cargo build --locked --release --target-dir target
out=$(mktemp -d target/macos.XXXXXX)
app="$out/CCE Ops.app"
osacompile -o "$app" rust/macos/launcher.applescript
install -m 755 target/release/cce-ops "$app/Contents/Resources/cce-ops"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
"$app/Contents/Resources/cce-ops" --demo --format html --output "$out/demo.ops.html"
"$app/Contents/Resources/cce-ops" --finops --demo --format html --output "$out/finops.ops.html"
printf '%s\n' "$app"
