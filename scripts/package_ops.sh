#!/bin/sh
# Package a native executable, then test a fresh extraction without credentials.
# 네이티브 실행 파일을 패키징한 후 새로 압축을 풀어 자격증명 없이 검증한다.
set -eu
cd "$(dirname "$0")/.."
case "$(uname -s)" in
  Darwin) os=macos ;;
  Linux) os=linux ;;
  *) exit 2 ;;
esac
case "$(uname -m)" in
  aarch64|arm64) arch=arm64 ;;
  x86_64) arch=x86_64 ;;
  *) exit 2 ;;
esac
platform="$os-$arch"
test "${1:-$platform}" = "$platform"
cargo build --locked --release --target-dir target
bin=target/release/cce-ops
version=$("$bin" --version)
version=${version#cce-ops }
name="cce-ops-v$version-$platform"
mkdir -p target/.build.noindex
work=$(mktemp -d target/.build.noindex/package.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM
root="$work/$name"
mkdir -p "$root" "$work/test" target/packages
install -m 755 "$bin" "$root/cce-ops"
cp docs/INSTALL.md "$root/README.md"
"$bin" --demo --format html -o "$root/demo.ops.html"
"$bin" --demo --finops --format html -o "$root/finops.ops.html"
if [ "$os" = macos ]; then
  app=$(sh scripts/build_macos_app.sh "$work")
  ditto "$app" "$root/CCE Ops.app"
  file="$name.zip"
  ditto -c -k --norsrc --keepParent "$root" "$work/$file"
  ditto -x -k "$work/$file" "$work/test"
  codesign --verify --deep --strict "$work/test/$name/CCE Ops.app"
  "$work/test/$name/CCE Ops.app/Contents/Resources/cce-ops" collect --help >/dev/null
else
  file="$name.tar.gz"
  tar -C "$work" -czf "$work/$file" "$name"
  tar -C "$work/test" -xzf "$work/$file"
fi
exe="$work/test/$name/cce-ops"
test "$(PATH='' "$exe" --version)" = "cce-ops $version"
PATH='' "$exe" --demo --format json >/dev/null
PATH='' "$exe" --finops --demo --format json >/dev/null
"$exe" collect ops --input rust/demo/current.txt --format text >/dev/null
for source in ecs cloud-run gke security-hub; do
  "$exe" collect "$source" --help >/dev/null
done
"$exe" agent --help >/dev/null
cp "$work/$file" "target/packages/$file"
(cd target/packages && shasum -a 256 "$file" > "$file.sha256")
printf '%s\n' "target/packages/$file"
