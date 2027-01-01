#!/usr/bin/env python3
"""Build a Debian .deb from an installed staging root without dpkg-deb."""

import argparse
import gzip
import hashlib
import io
import os
import stat
import tarfile
import time


def _tar_gz_bytes(entries):
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tar:
            for name, path, arcname in entries:
                info = tarfile.TarInfo(arcname)
                if name == "dir":
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    info.size = 0
                    info.mtime = 0
                    info.uid = info.gid = 0
                    info.uname = info.gname = "root"
                    tar.addfile(info)
                else:
                    st = os.lstat(path)
                    info.mode = stat.S_IMODE(st.st_mode)
                    info.mtime = 0
                    info.uid = info.gid = 0
                    info.uname = info.gname = "root"
                    if stat.S_ISLNK(st.st_mode):
                        info.type = tarfile.SYMTYPE
                        info.linkname = os.readlink(path)
                        info.size = 0
                        tar.addfile(info)
                    else:
                        info.type = tarfile.REGTYPE
                        with open(path, "rb") as f:
                            data = f.read()
                        info.size = len(data)
                        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _ar_member(name, data):
    header = (
        f"{name:<16}{int(time.time()):<12}{0:<6}{0:<6}{0o100644:<8o}{len(data):<10}`\n"
    ).encode("ascii")
    payload = data
    if len(payload) % 2:
        payload += b"\n"
    return header + payload


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--arch", default="amd64")
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        raise SystemExit(f"staging root not found: {root}")

    data_entries = []
    md5_lines = []
    installed_bytes = 0
    for current, dirs, files in os.walk(root):
        dirs.sort()
        files.sort()
        rel_dir = os.path.relpath(current, root)
        arc_dir = "." if rel_dir == "." else "./" + rel_dir.replace(os.sep, "/")
        if arc_dir != ".":
            data_entries.append(("dir", current, arc_dir))
        for dirname in list(dirs):
            path = os.path.join(current, dirname)
            if os.path.islink(path):
                rel = os.path.relpath(path, root).replace(os.sep, "/")
                data_entries.append(("file", path, "./" + rel))
                dirs.remove(dirname)
        for filename in files:
            path = os.path.join(current, filename)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            data_entries.append(("file", path, "./" + rel))
            if os.path.isfile(path) and not os.path.islink(path):
                installed_bytes += os.path.getsize(path)
                h = hashlib.md5()
                with open(path, "rb") as f:
                    for chunk in iter(lambda: f.read(65536), b""):
                        h.update(chunk)
                md5_lines.append(f"{h.hexdigest()}  {rel}")

    installed_kb = max(1, (installed_bytes + 1023) // 1024)
    control = f"""Package: cheddar
Version: {args.version}
Section: utils
Priority: optional
Architecture: {args.arch}
Maintainer: Rilorca <Rilorca@users.noreply.github.com>
Installed-Size: {installed_kb}
Depends: python3 (>= 3.9), python3-gi, python3-gi-cairo, python3-cairo, python3-lxml, python3-evdev, gir1.2-gtk-4.0 (>= 4.10), gir1.2-adw-1 (>= 1.8), gir1.2-gdkpixbuf-2.0, gir1.2-rsvg-2.0, ratbagd, x11-utils
Recommends: gir1.2-notify-0.7
Homepage: https://github.com/Rilorca/cheddar
Description: Configurable mouse utility with AutoPilot per-game profile switching
 Cheddar is a GTK 4 / Libadwaita configuration utility for libratbag/ratbagd
 gaming mice. It provides per-game AutoPilot profile switching, software
 profiles, button/macro editing, DPI, LED controls and a lightweight Rust
 background daemon.
"""
    postinst = """#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
fi
if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules >/dev/null 2>&1 || true
  udevadm trigger --action=add --subsystem-match=hidraw >/dev/null 2>&1 || true
fi
exit 0
"""
    postrm = """#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
"""
    # Build control archive manually so we can inject generated scripts.
    control_tar = io.BytesIO()
    with gzip.GzipFile(fileobj=control_tar, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tar:
            for arcname, data, mode in (
                ("./control", control.encode(), 0o644),
                ("./postinst", postinst.encode(), 0o755),
                ("./postrm", postrm.encode(), 0o755),
                ("./md5sums", ("\n".join(md5_lines) + "\n").encode(), 0o644),
            ):
                info = tarfile.TarInfo(arcname)
                info.size = len(data)
                info.mode = mode
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                tar.addfile(info, io.BytesIO(data))
    control_data = control_tar.getvalue()

    data_data = _tar_gz_bytes(data_entries)
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "wb") as f:
        f.write(b"!<arch>\n")
        f.write(_ar_member("debian-binary", b"2.0\n"))
        f.write(_ar_member("control.tar.gz", control_data))
        f.write(_ar_member("data.tar.gz", data_data))
    print(f"built {args.output}")


if __name__ == "__main__":
    main()
