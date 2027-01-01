#!/usr/bin/env bash
# Build a portable AppImage of Cheddar (uses the system Python/GTK runtime).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

VERSION="${VERSION:-}"
if [ -z "$VERSION" ]; then
  VERSION="$(git describe --tags --abbrev=0 2>/dev/null | sed 's/^v//' || true)"
fi
VERSION="${VERSION:-0.8}"
ARCH="${ARCH:-x86_64}"
BUILD_ROOT="${BUILD_ROOT:-$ROOT/dist/.appimage-build}"
STAGE="$BUILD_ROOT/stage"
APPDIR="$BUILD_ROOT/Cheddar.AppDir"

rm -rf "$BUILD_ROOT"
mkdir -p "$STAGE"

meson setup "$BUILD_ROOT/meson" \
  --prefix=/usr \
  -Druntime-dependency-checks=false \
  -Drust-daemon=disabled \
  >/dev/null
DESTDIR="$STAGE" ninja -C "$BUILD_ROOT/meson" install >/dev/null

mkdir -p "$APPDIR"
cp -a "$STAGE/usr" "$APPDIR/usr"
rm -rf "$APPDIR/usr/lib/systemd"

SITE_REL="$(cd "$STAGE" && find usr -type f -path '*/cheddar/__init__.py' | head -n1 | sed 's#/cheddar/__init__.py$##')"
if [ -z "$SITE_REL" ]; then
  echo "could not locate installed cheddar package" >&2
  exit 1
fi
sed "s|@SITE_DIR@|$SITE_REL|g" \
  "$ROOT/packaging/appimage/launcher.py.in" \
  > "$APPDIR/usr/bin/cheddar-appimage"
chmod 755 "$APPDIR/usr/bin/cheddar-appimage"

cp "$ROOT/packaging/appimage/AppRun" "$APPDIR/AppRun"
chmod 755 "$APPDIR/AppRun"

cp "$ROOT/data/icons/256x256/io.github.rilorca.Cheddar.png" \
  "$APPDIR/io.github.rilorca.Cheddar.png"
ln -sf io.github.rilorca.Cheddar.png "$APPDIR/.DirIcon"
sed 's|^Exec=.*|Exec=AppRun|' \
  "$STAGE/usr/share/applications/io.github.rilorca.Cheddar.desktop" \
  > "$APPDIR/io.github.rilorca.Cheddar.desktop"

APPIMAGETOOL="${APPIMAGETOOL:-appimagetool}"
if ! command -v "$APPIMAGETOOL" >/dev/null 2>&1 && [ ! -x "$APPIMAGETOOL" ]; then
  echo "appimagetool not found; set APPIMAGETOOL=/path/to/appimagetool" >&2
  exit 1
fi

OUTPUT="$ROOT/dist/Cheddar-${VERSION}-${ARCH}.AppImage"
mkdir -p "$ROOT/dist"
ARCH="$ARCH" "$APPIMAGETOOL" --no-appstream "$APPDIR" "$OUTPUT"
echo "created $OUTPUT"
