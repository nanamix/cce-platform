#!/bin/sh
# Build the Finder bundle and verify its commands without calling cloud APIs.
# Finder 번들을 만들고 클라우드 API 호출 없이 명령 구성을 검증한다.
set -eu
cd "$(dirname "$0")/.."
if [ "$(uname -s)" != Darwin ]; then
    echo 'macOS에서 실행하세요.' >&2
    exit 1
fi
cargo build --locked --release --target-dir target
if [ "$#" -eq 0 ]; then
    mkdir -p target/.build.noindex
    out=$(mktemp -d target/.build.noindex/macos.XXXXXX)
else
    out=$(mktemp -d "$1/macos.XXXXXX")
fi
app="$out/CCE Ops.app"
osacompile -o "$app" rust/macos/launcher.applescript
exe="$app/Contents/Resources/cce-ops"
install -m 755 target/release/cce-ops "$exe"
version=$("$exe" --version)
version=${version#cce-ops }
plist="$app/Contents/Info.plist"
plutil -replace CFBundleIdentifier -string io.github.nanamix.cce-ops "$plist"
plutil -replace CFBundleShortVersionString -string "$version" "$plist"
plutil -replace CFBundleVersion -string "$version" "$plist"
codesign --force --sign - "$exe"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
for source in ecs cloud-run gke ops; do
    "$exe" collect "$source" --help >/dev/null
done
"$exe" --demo --format html --output "$out/demo.ops.html"
"$exe" --finops --demo --format html --output "$out/finops.ops.html"
printf '%s\n' "$app"
