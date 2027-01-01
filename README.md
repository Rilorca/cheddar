<p align="center">
  <img src="data/io.github.rilorca.Cheddar.png" width="128" height="128" alt="Cheddar Logo">
</p>

<h1 align="center">Cheddar</h1>

<p align="center">
  <strong>The open-source Logitech G HUB alternative for Linux 🧀🖱️</strong><br>
  <em>Per-game mouse profiles, unlimited software profiles, G HUB game actions, macros, DPI, LEDs, and a tiny Rust AutoPilot daemon.</em>
</p>

<p align="center">
  <a href="#why-cheddar">Why Cheddar?</a> •
  <a href="#screenshots">Screenshots</a> •
  <a href="#features">Features</a> •
  <a href="#architecture">Architecture</a> •
  <a href="#installation">Installation</a> •
  <a href="#releasing">Generating a Release</a> •
  <a href="#troubleshooting">Troubleshooting</a>
</p>

---

## Why Cheddar?

**Cheddar is a free, open-source alternative to Logitech G HUB on Linux.** On Windows, G HUB detects when you launch a game and reconfigures your mouse instantly with your custom button bindings, DPI stages, macros, and per-game actions. On Linux, Cheddar brings that same workflow to gaming mice supported by `libratbag`/`ratbagd`, without Logitech's account, telemetry, or 500 MB Electron footprint.

Built with a modern GTK 4 + Libadwaita interface as a supercharged evolution of [Piper](https://github.com/libratbag/piper), Cheddar combines:

- 🎮 **Zero-Effort AutoPilot:** Launch Steam, Proton, Lutris, Heroic, or Faugus Launcher games, and your mouse profile switches instantly in the background. Alt-tab between games or back to the desktop, and your settings follow seamlessly.
- ♾️ **Unlimited Game Profiles:** Don't let your mouse's onboard memory slots limit your gaming library. Cheddar stores unlimited custom profiles on your PC and dynamically writes them onto your mouse hardware on the fly.
- 🦀 **Ultra-Lightweight Rust Daemon (~4–12 MB RAM):** Cheddar includes a dedicated native background daemon written in Rust (`cheddar-autopilot`). While proprietary apps like Logitech G HUB frequently consume **500+ MB**, Cheddar's Rust daemon idles at only **~4–12 MB of RAM** and **0.0% CPU**, leaving your computer's full performance for your games.
- 🎯 **Full Hardware Synchronization:** Real-time DPI stage tracking (including physical mouse DPI buttons), desktop notifications, and tray state indicators that update instantaneously.
- 🖱️ **Universal Device Support:** Fully supports over **70+ Logitech gaming mice** (G502 Hero/Lightspeed/X, G Pro / Superlight, G305, G203, G600, G703, G903, G403, etc.) as well as mice from SteelSeries, Roccat, and ASUS supported by `libratbag`.

---

## Screenshots

<div align="center">
  <img src="data/screenshots/autopilot.png" alt="Cheddar AutoPilot page with per-game profiles and optional KDE glass appearance" width="100%">
  <p><strong>AutoPilot — automatic per-game profile switching</strong><br>
  <sub>Installed games are detected automatically and switched to custom profiles on launch. The optional KDE glass appearance adds adjustable transparency and blur.</sub></p>
</div>

<table>
<tr>
<td width="50%" align="center" valign="top">
  <img src="data/screenshots/buttons.png" alt="Cheddar mouse setup page with G600 interactive map, DPI stages and button bindings" width="100%">
  <strong>Full mouse control</strong><br>
  <sub>Remap buttons, tune DPI stages, change report rate and LEDs with an interactive SVG mouse map.</sub>
</td>
<td width="50%" align="center" valign="top">
  <img src="data/screenshots/game-actions.png" alt="Cheddar button configuration dialog showing Overwatch game actions and key bindings" width="100%">
  <strong>G HUB-style game actions</strong><br>
  <sub>Pick named actions such as Jump, Crouch or Reload from Logitech's public catalog, or record a custom key combination.</sub>
</td>
</tr>
<tr>
<td width="50%" align="center" valign="top">
  <img src="data/screenshots/rule-editor.png" alt="Cheddar add game rule dialog with detected installed games" width="100%">
  <strong>Zero-guesswork game rules</strong><br>
  <sub>Choose an installed game and target profile; Cheddar resolves the executable and launcher identity for you.</sub>
</td>
<td width="50%" align="center" valign="top">
  <strong>Also built for real hardware</strong><br>
  <sub>Software profiles use the onboard scratch slot with automatic backup/restore, profile locks, JSON export/import, and G HUB settings.db import. The Rust daemon idles around 4–12 MB RAM.</sub>
</td>
</tr>
</table>

> Screenshots show the optional KDE glass appearance (GTK 4.24+ with compositor blur, e.g. KDE Plasma with Darkly / Better Blur DX). Cheddar also runs with the normal solid Libadwaita style.

---

## Features

- **Per-Game Profile Switching:** Map any game to a custom profile. Cheddar applies it when the game launches and reverts to your default profile when it closes.
- **Focus-Aware (Alt-Tab Follows You):** When running multiple games or alt-tabbing to your browser, Cheddar instantly gives priority to the focused window.
- **Full Wine / Proton / UMU & Native Support:** Seamlessly detects Windows games running under Proton/Wine (including Battle.net, Steam, Lutris, Heroic, and Faugus Launcher), not just native Linux executables.
- **Automated Game Library Indexing:** The rule editor automatically scans and displays your installed games with high-resolution artwork—no guesswork or manual binary paths required.
- **Game Action Catalog:** Fetches Logitech G HUB's public game command catalog at runtime (cached locally, never bundled) so game profiles offer named actions like **Jump** or **Reload** instead of raw keystrokes.
- **Profile Locks:** Lock DPI, LEDs, buttons or report rate on software profiles so game profiles can share a base setup and only override what matters.
- **Profile Portability:** Duplicate, export and import profiles as JSON, or import existing profiles from a Logitech G HUB `settings.db`.
- **Native HID++ Fallback:** Mice that the installed `libratbag`/`ratbagd` does not recognize are detected directly over Logitech HID++ 2.0 (`hidraw`). Cheddar reads their capability table, DPI range, polling rate, lighting zones and mouse button remapping; DPI, polling rate, live LEDs and button mappings can be edited, and software profiles / AutoPilot work with these devices too. Key/macro mappings and onboard-memory slots remain available through ratbagd for now; unsupported controls are hidden automatically.
- **Safe Onboard Writes:** Automatically backs up the scratch-slot profile before overwriting it, can restore it from backup, and refuses profiles that would leave the mouse without a primary click.
- **Optional Frosted Glass Appearance:** Toggle a translucent window style with adjustable transparency and background blur sliders on compositors that support it (GTK 4.24+ and `ext-background-effect-v1`, e.g. KDE Plasma 6.8+). Dark translucent cards, a glass header and subtle text shadows keep content readable at high transparency, matching a KDE Darkly / Better Blur DX look.
- **System Tray (StatusNotifierItem):** Clean, native system tray with:
  - `Abrir Cheddar` (opens the configuration GUI)
  - `Cerrar Cheddar` (closes the app and daemon)
  - Active profile status display
  - Real-time active DPI display (synchronized with mouse hardware buttons)
- **Adaptive Symbolic Icon:** Includes a 3D perspective symbolic vector icon that automatically respects system dark and light modes.
- **Unlimited Software Profiles:** Store hundreds of named profiles on your disk; Cheddar uses an onboard scratch slot to flash them to the mouse seamlessly.

> The game action catalog is downloaded from Logitech's public CDN and cached locally in the user data directory; Logitech catalog files and artwork are not part of Cheddar's source tree or Flatpak bundle.

---

## Architecture

UI windows and pages are GtkBuilder XML files authored in [Cambalache](https://flathub.org/apps/ar.xjuan.Cambalache) (`data/cheddar.cmb`).

Cheddar uses a modern hybrid architecture:

| Component | Technology | Role |
| :--- | :--- | :--- |
| **Cheddar GUI** | Python 3 + GTK 4 + Libadwaita | Visual configuration, profile editor, button remapping, LED controls, rule management. |
| **AutoPilot Daemon** | Rust + Tokio + zbus + ksni | Lightweight background service (`cheddar-autopilot`). Monitors processes, listens to D-Bus `ratbagd` signals, manages the system tray, and triggers desktop notifications. |
| **HID++ Fallback** | Python + hidraw | Direct HID++ 2.0 support for Logitech mice unknown to ratbagd: feature discovery, DPI, polling rate, LEDs, mouse-button remapping and AutoPilot targets. |

When the Rust daemon is running, the GUI detects it automatically and operates in zero-conflict coordination mode.

---

## Installation

> [!NOTE]
> Cheddar communicates with the host system's `ratbagd` daemon via D-Bus. Ensure `ratbagd` is installed and running on your host system:
> ```sh
> sudo systemctl enable --now ratbagd
> ```

> [!IMPORTANT]
> For Logitech HID++ 2.0 mice not yet supported by your installed `libratbag`, Cheddar uses `hidraw` directly. Grant the logged-in desktop user access once with the included udev rule:
> ```sh
> sudo cp data/70-cheddar-hidpp.rules /etc/udev/rules.d/
> sudo udevadm control --reload-rules
> sudo udevadm trigger --action=add --subsystem-match=hidraw
> ```
> Then reconnect the mouse or its LIGHTSPEED/Unifying/Bolt receiver. System-wide native installs and the `.deb` package install this rule under `/usr/lib/udev/rules.d/`; after installing the `.deb`, the package post-install script reloads udev automatically. Check detection with:
> ```sh
> python3 -m cheddar.hidpp_cli probe
> ```
> Inside Flatpak use `flatpak run --command=python3 io.github.rilorca.Cheddar -m cheddar.hidpp_cli probe`.

### Method 1: Flatpak Bundle (Recommended for GUI) 📦

For any Linux distribution with Flatpak enabled, you can install the standalone bundle directly from GitHub Releases. The host still needs `ratbagd` (see the note above) because Flatpak talks to the system D-Bus service.

1. Download **`io.github.rilorca.Cheddar.flatpak`** from [GitHub Releases](https://github.com/Rilorca/cheddar/releases).
2. Make sure Flathub is configured (needed for the `org.gnome.Platform//51` runtime), then install the bundle:
   ```sh
   flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
   flatpak install --user ./io.github.rilorca.Cheddar.flatpak
   ```
   You can also open the downloaded file with GNOME Software / Discover.
3. Launch Cheddar from your desktop applications menu, or run:
   ```sh
   flatpak run io.github.rilorca.Cheddar
   ```

### Method 1b: GitHub Release Packages (.deb / AppImage) 📦

Every tagged release also publishes Linux packages built by GitHub Actions:

- **Debian/Ubuntu `.deb`** (`cheddar_<version>_amd64.deb`):
  ```sh
  sudo apt install ./cheddar_<version>_amd64.deb
  ```
  Includes the GTK 4 GUI, resources, desktop entry, and the Rust
  `cheddar-autopilot` daemon/service unit. It requires GTK 4.10+ and
  **libadwaita 1.8+**, `ratbagd`, PyGObject, `python3-lxml`, `python3-evdev`,
  and `python3-cairo`. Because of the libadwaita requirement, use **Ubuntu
  26.04+ / Debian testing or sid** (or newer); on older releases use the
  Flatpak bundle instead.
- **AppImage** (`Cheddar-<version>-x86_64.AppImage`):
  ```sh
  chmod +x Cheddar-<version>-x86_64.AppImage
  ./Cheddar-<version>-x86_64.AppImage
  ```
  The AppImage bundles Cheddar and its UI resources, but uses the system
  Python/GTK runtime and the host `ratbagd` service. It requires GTK 4.10+,
  libadwaita 1.8+, PyGObject (`python3-gi`), `python3-lxml`, `python3-evdev`,
  `python3-cairo`, `gir1.2-rsvg-2.0`, `gir1.2-gdkpixbuf-2.0`,
  `gir1.2-gtk-4.0`, `gir1.2-adw-1`, and `ratbagd` on the host.
  - Ubuntu 26.04+ / Debian sid example:
    ```sh
    sudo apt install ratbagd python3-gi python3-gi-cairo python3-lxml python3-evdev \
      python3-cairo gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gdkpixbuf-2.0 \
      gir1.2-rsvg-2.0
    ```
  - Arch / CachyOS example:
    ```sh
    sudo pacman -S --needed libratbag python-gobject python-lxml python-evdev \
      python-cairo gtk4 libadwaita
    ```

---

### Method 2: Native Installation (Full GUI + Rust Daemon) ⚡

Building natively compiles both the Python GTK 4 graphical app and the native Rust AutoPilot daemon. All UI layouts are `.ui` XML files under `data/ui/` authored with Cambalache.

> If this branch has not been merged into `main` yet, clone it explicitly with:<br>
> `git clone --branch feature/gtk4-libadwaita-ui https://github.com/Rilorca/cheddar.git`

#### Dependencies by Distribution

<details>
<summary><b>Arch Linux / CachyOS / Manjaro</b></summary>

```sh
# 1. Install dependencies
sudo pacman -S --needed meson ninja gettext rust cargo libratbag gtk4 libadwaita \
                        python-gobject python-lxml python-evdev python-cairo \
                        xorg-xprop desktop-file-utils

# 2. Enable mouse daemon
sudo systemctl enable --now ratbagd
```
</details>

<details>
<summary><b>Fedora / Nobara / RHEL</b></summary>

```sh
# 1. Install dependencies
sudo dnf install meson ninja-build gettext rust cargo pkg-config libratbag-ratbagd \
                 gtk4 libadwaita python3-gobject python3-gobject-devel python3-lxml \
                 python3-evdev python3-cairo xprop desktop-file-utils

# 2. Enable mouse daemon
sudo systemctl enable --now ratbagd
```
</details>

<details>
<summary><b>Debian / Ubuntu / Linux Mint / Pop!_OS</b></summary>

```sh
# 1. Install dependencies (requires Ubuntu 26.04+ / Debian sid for libadwaita 1.8+)
sudo apt update
sudo apt install meson ninja-build gettext pkg-config libglib2.0-dev-bin libgtk-4-bin \
                 desktop-file-utils cargo rustc ratbagd gir1.2-gtk-4.0 gir1.2-adw-1 \
                 gir1.2-gdkpixbuf-2.0 gir1.2-rsvg-2.0 gir1.2-notify-0.7 \
                 python3 python3-gi python3-gi-cairo python-gi-dev python3-lxml \
                 python3-evdev python3-cairo x11-utils

# 2. Enable mouse daemon
sudo systemctl enable --now ratbagd
```
</details>

#### Build and Install

**System-wide install:**

```sh
# 1. Clone the repository
git clone --branch feature/gtk4-libadwaita-ui https://github.com/Rilorca/cheddar.git
cd cheddar

# 2. Configure and build (compiles GUI + Rust daemon)
meson setup builddir --prefix=/usr
ninja -C builddir

# 3. Install system-wide
sudo ninja -C builddir install

# 4. Refresh the desktop menu, udev rules and AutoPilot user service
sudo update-desktop-database /usr/share/applications || true
sudo udevadm control --reload-rules || true
sudo udevadm trigger --action=add --subsystem-match=hidraw || true
systemctl --user daemon-reload
systemctl --user enable --now cheddar-autopilot
```

**User-only install (no `sudo`, recommended if you already have Cheddar):**

```sh
meson setup builddir --prefix="$HOME/.local" \
  -Dsystemd-unit-dir="$HOME/.local/share/systemd/user"
ninja -C builddir
ninja -C builddir install
sudo cp data/70-cheddar-hidpp.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --action=add --subsystem-match=hidraw
systemctl --user daemon-reload
systemctl --user enable --now cheddar-autopilot
```

Make sure `~/.local/bin` is in your `PATH`; the user-level launcher then overrides any older system-wide copy. To uninstall the user copy, remove `~/.local/bin/cheddar*`, `~/.local/lib/python*/site-packages/cheddar`, `~/.local/share/cheddar`, `~/.local/share/applications/io.github.rilorca.Cheddar.desktop`, and the installed icon/locale files.

> [!TIP]
> **GNOME Users:** If Cheddar does not appear immediately in your desktop app grid or search after building, GNOME's app launcher cache may need to be refreshed:
> ```sh
> # Refresh desktop applications database
> update-desktop-database ~/.local/share/applications /usr/share/applications
> 
> # If using Wayland and GNOME Shell needs a quick reload, log out and back in, or run:
> gnome-shell --replace &   # (On X11: press Alt + F2, type 'r', and press Enter)
> ```

---

### Method 3: Standalone Rust Daemon (Headless / Minimalist) 🦀

If you want the background profile switcher and system tray running with minimal overhead without installing the full GUI:

1. Download `cheddar-autopilot-linux-x86_64.tar.gz` from [GitHub Releases](https://github.com/Rilorca/cheddar/releases).
2. Extract and install:
   ```sh
   tar -xvf cheddar-autopilot-linux-x86_64.tar.gz
   sudo cp cheddar-autopilot /usr/local/bin/
   mkdir -p ~/.config/systemd/user/
   cp cheddar-autopilot.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now cheddar-autopilot
   ```

---

## Releasing

To create a new release and automatically build the Flatpak bundle, Rust daemon, `.deb`, and AppImage:

1. Ensure all changes are committed and pushed.
2. Create and push a version tag (e.g. `v0.8.17`):
   ```sh
   git tag v0.8.17
   git push origin v0.8.17
   ```
3. GitHub Actions (`.github/workflows/flatpak-release.yml`) will automatically:
   - Compile and package the Flatpak bundle (`io.github.rilorca.Cheddar.flatpak`)
   - Compile `cheddar-autopilot` (Rust daemon release binary tarball)
   - Build the Debian/Ubuntu package (`dist/cheddar_<version>_amd64.deb`)
   - Build the AppImage (`dist/Cheddar-<version>-x86_64.AppImage`)
   - Create a GitHub Release with release notes and attach all release assets.

---

## Troubleshooting

- **"Cannot find any devices" / Welcome screen:** `ratbagd` isn't running or your mouse needs re-enumeration. Run `sudo systemctl start ratbagd` and replug the mouse.
- **Solaar conflict (Logitech wireless mice):** If [Solaar](https://pwr-solaar.github.io/Solaar/) is running when `ratbagd` starts, it may claim the device first, causing `ratbagd` to fail reading profiles. Stop Solaar (`killall solaar`), restart ratbagd (`sudo systemctl restart ratbagd`), and replug your mouse.
- **Check Daemon Logs:**
  ```sh
  journalctl --user -u cheddar-autopilot -f
  ```
- **Restart Daemon:**
  ```sh
  systemctl --user restart cheddar-autopilot
  ```

---

## Contributing & Development

To test and develop without installing system-wide:

```sh
meson setup builddir
ninja -C builddir
./builddir/cheddar.devel
```

Run test suites:
```sh
# Meson & Python unit tests
ninja -C builddir test

# Rust daemon unit tests
cargo test --manifest-path daemon-rs/Cargo.toml
```

---

## License

GPL-2.0-or-later, same as upstream Piper. See [COPYING](COPYING).  
Cheddar is built on the foundation of [Piper](https://github.com/libratbag/piper) by the libratbag project.
