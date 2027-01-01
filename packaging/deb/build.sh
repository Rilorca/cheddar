#!/usr/bin/env bash
# Build a Debian package for Cheddar (GUI + native Rust AutoPilot daemon).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

VERSION="${VERSION:-}"
if [ -z "$VERSION" ]; then
  VERSION="$(git describe --tags --abbrev=0 2>/dev/null | sed 's/^v//' || true)"
fi
VERSION="${VERSION:-0.8}"
ARCH="${ARCH:-amd64}"
BUILD_ROOT="${BUILD_ROOT:-$ROOT/dist/.deb-build}"
STAGE="$BUILD_ROOT/stage"

rm -rf "$BUILD_ROOT"
mkdir -p "$STAGE"

meson setup "$BUILD_ROOT/meson" \
  --prefix=/usr \
  -Druntime-dependency-checks=false \
  -Drust-daemon=disabled \
  -Dpython.purelibdir=lib/python3/dist-packages \
  -Dpython.platlibdir=lib/python3/dist-packages \
  >/dev/null
DESTDIR="$STAGE" ninja -C "$BUILD_ROOT/meson" install >/dev/null

DAEMON_BIN="${CHEDDAR_DAEMON_BIN:-}"
if [ -z "$DAEMON_BIN" ] && [ -x "$ROOT/daemon-rs/target/release/cheddar-autopilot" ]; then
  DAEMON_BIN="$ROOT/daemon-rs/target/release/cheddar-autopilot"
fi
if [ -z "$DAEMON_BIN" ] && command -v cargo >/dev/null 2>&1; then
  cargo build --manifest-path "$ROOT/daemon-rs/Cargo.toml" --release
  DAEMON_BIN="$ROOT/daemon-rs/target/release/cheddar-autopilot"
fi
if [ -n "$DAEMON_BIN" ] && [ -f "$DAEMON_BIN" ]; then
  install -Dm755 "$DAEMON_BIN" "$STAGE/usr/bin/cheddar-autopilot"
else
  echo "warning: cheddar-autopilot binary not found; packaging GUI only" >&2
fi

OUTPUT="$ROOT/dist/cheddar_${VERSION}_${ARCH}.deb"
python3 "$ROOT/packaging/deb/build_deb.py" \
  --root "$STAGE" \
  --output "$OUTPUT" \
  --version "$VERSION" \
  --arch "$ARCH"
echo "created $OUTPUT"
