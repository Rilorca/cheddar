use std::collections::HashMap;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::Arc;
use std::time::Duration;
use zbus::Connection;
use zbus::zvariant::Value;
use log::{info, warn};

const DEFAULT_DEVICE_ICON: &str = "input-mouse";

pub struct Notifier {
    session_conn: Option<Arc<Connection>>,
    last_notify_id: Arc<tokio::sync::Mutex<u32>>,
}

impl Notifier {
    pub async fn new() -> Self {
        let session_conn = match Connection::session().await {
            Ok(conn) => Some(Arc::new(conn)),
            Err(e) => {
                warn!("notifier: could not connect to session D-Bus: {}", e);
                None
            }
        };
        Self {
            session_conn,
            last_notify_id: Arc::new(tokio::sync::Mutex::new(0)),
        }
    }

    /// Check if the desktop notifications server is currently inhibited (e.g. fullscreen game or DND)
    pub async fn is_inhibited(&self) -> bool {
        if let Some(conn) = &self.session_conn {
            let proxy_res = zbus::Proxy::new(
                conn,
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications",
            )
            .await;

            if let Ok(proxy) = proxy_res {
                return proxy.get_property("Inhibited").await.unwrap_or(false);
            }
        }
        false
    }

    /// Check if the screensaver/screen lock is currently active
    pub async fn is_screen_saver_active(&self) -> bool {
        if let Some(conn) = &self.session_conn {
            let proxy_res = zbus::Proxy::new(
                conn,
                "org.freedesktop.ScreenSaver",
                "/ScreenSaver",
                "org.freedesktop.ScreenSaver",
            )
            .await;

            if let Ok(proxy) = proxy_res {
                let res: zbus::Result<bool> = proxy.call("GetActive", &()).await;
                if let Ok(active) = res {
                    return active;
                }
            }
        }
        false
    }

    /// Send a desktop notification via org.freedesktop.Notifications
    pub async fn notify(&self, summary: &str, body: &str, icon: &str, timeout_ms: i32) {
        if let Some(conn) = &self.session_conn {
            let actions: Vec<String> = Vec::new();
            let mut hints: HashMap<&str, Value> = HashMap::new();

            // When desktop is Inhibited (fullscreen game / DND), use urgency 2 to break through.
            // Otherwise use urgency 1 so it appears as a smooth standard toast that auto-dismisses.
            let is_inhibited = self.is_inhibited().await;
            let urgency_val: u8 = if is_inhibited { 2 } else { 1 };
            hints.insert("urgency", Value::U8(urgency_val));
            hints.insert("transient", Value::Bool(true));
            hints.insert("desktop-entry", Value::from("io.github.rilorca.Cheddar"));
            hints.insert("category", Value::from("device"));
            if icon.starts_with('/') {
                hints.insert("image-path", Value::from(icon));
            }

            let replaces_id = {
                let id_guard = self.last_notify_id.lock().await;
                *id_guard
            };

            let proxy_res = zbus::Proxy::new(
                conn,
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications",
            )
            .await;

            match proxy_res {
                Ok(proxy) => {
                    let res: zbus::Result<u32> = proxy
                        .call(
                            "Notify",
                            &(
                                "Cheddar AutoPilot",
                                replaces_id,
                                icon,
                                summary,
                                body,
                                &actions,
                                &hints,
                                timeout_ms,
                            ),
                        )
                        .await;

                    match res {
                        Ok(id) => {
                            {
                                let mut id_guard = self.last_notify_id.lock().await;
                                *id_guard = id;
                            }
                            info!("Sent notification id {}: '{} - {}'", id, summary, body);

                            // Explicitly close after timeout_ms because some desktop servers ignore expire_timeout.
                            if timeout_ms > 0 {
                                let conn_clone = Arc::clone(conn);
                                let last_id_clone = Arc::clone(&self.last_notify_id);
                                tokio::spawn(async move {
                                    tokio::time::sleep(Duration::from_millis(timeout_ms as u64)).await;
                                    if *last_id_clone.lock().await != id {
                                        return;
                                    }
                                    if let Ok(p) = zbus::Proxy::new(
                                        &conn_clone,
                                        "org.freedesktop.Notifications",
                                        "/org/freedesktop/Notifications",
                                        "org.freedesktop.Notifications",
                                    )
                                    .await
                                    {
                                        let _res: zbus::Result<()> = p.call("CloseNotification", &(id,)).await;
                                    }
                                });
                            }
                        }
                        Err(e) => warn!("notifier: D-Bus notify call failed: {}", e),
                    }
                }
                Err(e) => {
                    warn!("notifier: could not create notification proxy: {}", e);
                }
            }
        } else {
            warn!("notifier: no session D-Bus connection available");
        }
    }
}

fn find_gresource_path() -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Some(data_dir) = dirs::data_dir() {
        candidates.push(data_dir.join("cheddar/cheddar.gresource"));
    }
    candidates.push(PathBuf::from("/usr/local/share/cheddar/cheddar.gresource"));
    candidates.push(PathBuf::from("/usr/share/cheddar/cheddar.gresource"));
    candidates.into_iter().find(|p| p.is_file())
}

fn lookup_svg_filename<'a>(ini: &'a str, model: &str) -> Option<&'a str> {
    let model_lower = model.trim().to_ascii_lowercase();
    if !model_lower.starts_with("usb:") && !model_lower.starts_with("bluetooth:") {
        return None;
    }
    let parts: Vec<&str> = model_lower.split(':').collect();
    let short_id = if parts.len() >= 3 {
        format!("{}:{}:{}", parts[0], parts[1], parts[2])
    } else {
        model_lower.clone()
    };

    let mut matched = false;
    for line in ini.lines() {
        let line = line.trim();
        if line.starts_with('[') {
            matched = false;
        } else if let Some(val) = line.strip_prefix("DeviceMatch=") {
            matched = val.split(';').any(|m| {
                let m = m.trim().to_ascii_lowercase();
                m == model_lower || m == short_id
            });
        } else if matched {
            if let Some(svg) = line.strip_prefix("Svg=") {
                let svg = svg.trim();
                if !svg.is_empty() && svg != "fallback.svg" {
                    return Some(svg);
                }
                return None;
            }
        }
    }
    None
}

/// Resolve a ratbagd device `Model` string (e.g. "usb:046d:c24a:0") to a cached PNG
/// rendered from Cheddar's `#Device` SVG layer, falling back to `"input-mouse"`.
pub fn resolve_device_icon(model: &str) -> String {
    let Some(gresource) = find_gresource_path() else {
        warn!("resolve_device_icon: cheddar.gresource not found");
        return DEFAULT_DEVICE_ICON.to_string();
    };
    let Ok(ini_out) = Command::new("gresource")
        .args(["extract", gresource.to_str().unwrap_or_default(), "/io/github/rilorca/Cheddar/svgs/svg-lookup.ini"])
        .output()
    else {
        warn!("resolve_device_icon: failed to run gresource");
        return DEFAULT_DEVICE_ICON.to_string();
    };
    if !ini_out.status.success() {
        warn!("resolve_device_icon: gresource extract svg-lookup.ini failed");
        return DEFAULT_DEVICE_ICON.to_string();
    }
    let ini = String::from_utf8_lossy(&ini_out.stdout);
    let Some(svg_file) = lookup_svg_filename(&ini, model) else {
        warn!("resolve_device_icon: no SVG match for model '{}'", model);
        return DEFAULT_DEVICE_ICON.to_string();
    };

    let stem = svg_file.strip_suffix(".svg").unwrap_or(svg_file);
    let Some(cache_root) = dirs::cache_dir() else {
        return DEFAULT_DEVICE_ICON.to_string();
    };
    let icon_dir = cache_root.join("cheddar/device-icons");
    let png_path = icon_dir.join(format!("{}.png", stem));
    if png_path.is_file() {
        return png_path.to_string_lossy().into_owned();
    }

    if std::fs::create_dir_all(&icon_dir).is_err() {
        return DEFAULT_DEVICE_ICON.to_string();
    }
    let resource_path = format!("/io/github/rilorca/Cheddar/svgs/{}", svg_file);
    let mut extract = match Command::new("gresource")
        .args(["extract", gresource.to_str().unwrap_or_default(), &resource_path])
        .stdout(Stdio::piped())
        .spawn()
    {
        Ok(child) => child,
        Err(e) => {
            warn!("resolve_device_icon: failed to spawn gresource for {}: {}", resource_path, e);
            return DEFAULT_DEVICE_ICON.to_string();
        }
    };
    let Some(svg_stdout) = extract.stdout.take() else {
        return DEFAULT_DEVICE_ICON.to_string();
    };
    let status = Command::new("rsvg-convert")
        .args(["--export-id=Device", "-h", "128", "-f", "png", "-o"])
        .arg(&png_path)
        .stdin(svg_stdout)
        .status();
    let _ = extract.wait();

    if status.map(|s| s.success()).unwrap_or(false) && png_path.is_file() {
        png_path.to_string_lossy().into_owned()
    } else {
        warn!("resolve_device_icon: rsvg-convert failed for {}", svg_file);
        let _ = std::fs::remove_file(&png_path);
        DEFAULT_DEVICE_ICON.to_string()
    }
}

fn normalize_alnum(s: &str) -> String {
    s.chars()
        .filter(|c| c.is_ascii_alphanumeric())
        .flat_map(|c| c.to_lowercase())
        .collect()
}

fn acf_value(content: &str, key: &str) -> Option<String> {
    let target = format!("\"{}\"", key);
    for line in content.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed.strip_prefix(&target) {
            let rest = rest.trim();
            if let Some(inner) = rest.strip_prefix('"').and_then(|s| s.strip_suffix('"')) {
                return Some(inner.to_string());
            }
        }
    }
    None
}

fn dir_contains_exe(dir: &std::path::Path, target_lower: &str, depth: usize) -> bool {
    if depth == 0 {
        return false;
    }
    let Ok(entries) = std::fs::read_dir(dir) else {
        return false;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
            if name.eq_ignore_ascii_case(target_lower) && path.is_file() {
                return true;
            }
        }
        if path.is_dir() && dir_contains_exe(&path, target_lower, depth - 1) {
            return true;
        }
    }
    false
}

fn steam_icon_for_appid(steam_root: &std::path::Path, appid: &str) -> Option<String> {
    if let Some(data_dir) = dirs::data_dir() {
        for size in ["256x256", "128x128", "96x96", "64x64", "48x48"] {
            let p = data_dir.join(format!("icons/hicolor/{}/apps/steam_icon_{}.png", size, appid));
            if p.is_file() {
                return Some(p.to_string_lossy().into_owned());
            }
        }
    }
    let cache = steam_root.join("appcache/librarycache");
    let legacy = cache.join(format!("{}_icon.jpg", appid));
    if legacy.is_file() {
        return Some(legacy.to_string_lossy().into_owned());
    }
    let appdir = cache.join(appid);
    if let Ok(entries) = std::fs::read_dir(appdir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if !p.is_file() {
                continue;
            }
            if let Some(stem) = p.file_stem().and_then(|s| s.to_str()) {
                if stem.len() == 40 && stem.chars().all(|c| c.is_ascii_hexdigit()) {
                    return Some(p.to_string_lossy().into_owned());
                }
            }
        }
    }
    None
}

/// Find a local icon file for a game executable (Steam high-res icon / librarycache, Lutris fallback).
pub fn resolve_game_icon(exe_name: &str) -> Option<String> {
    let exe_lower = exe_name.trim().to_ascii_lowercase();
    let stem = exe_lower.strip_suffix(".exe").unwrap_or(&exe_lower);
    let norm_stem = normalize_alnum(stem);
    if norm_stem.is_empty() {
        return None;
    }

    if let Some(home) = dirs::home_dir() {
        let steam_roots = [
            home.join(".local/share/Steam"),
            home.join(".steam/steam"),
            home.join(".var/app/com.valvesoftware.Steam/.local/share/Steam"),
        ];
        for root in &steam_roots {
            let steamapps = root.join("steamapps");
            let Ok(entries) = std::fs::read_dir(&steamapps) else {
                continue;
            };
            for entry in entries.flatten() {
                let path = entry.path();
                let fname = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
                if !fname.starts_with("appmanifest_") || !fname.ends_with(".acf") {
                    continue;
                }
                let Ok(content) = std::fs::read_to_string(&path) else {
                    continue;
                };
                let Some(appid) = acf_value(&content, "appid") else {
                    continue;
                };
                let name = acf_value(&content, "name").unwrap_or_default();
                let installdir = acf_value(&content, "installdir").unwrap_or_default();
                let name_match = normalize_alnum(&name) == norm_stem
                    || normalize_alnum(&installdir) == norm_stem;
                let exe_match = if !name_match && !installdir.is_empty() {
                    dir_contains_exe(&steamapps.join("common").join(&installdir), &exe_lower, 3)
                } else {
                    false
                };
                if name_match || exe_match {
                    if let Some(icon) = steam_icon_for_appid(root, &appid) {
                        return Some(icon);
                    }
                }
            }
        }
    }

    if let Some(data_dir) = dirs::data_dir() {
        let lutris_icon = data_dir.join(format!("icons/hicolor/128x128/apps/lutris_{}.png", norm_stem));
        if lutris_icon.is_file() {
            return Some(lutris_icon.to_string_lossy().into_owned());
        }
        let papirus_icon = data_dir.join(format!("icons/Papirus/64x64/apps/{}.svg", norm_stem));
        if papirus_icon.is_file() {
            return Some(papirus_icon.to_string_lossy().into_owned());
        }
    }

    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_lookup_svg_filename() {
        let ini = "\
[Logitech G600]
DeviceMatch=usb:046d:c24a
Svg=logitech-g600.svg

[Logitech G502 Hero Wireless]
DeviceMatch=usb:046d:407f;usb:046d:c08d;usb:046d:c539
Svg=logitech-g502.svg

[Fallback]
DeviceMatch=usb:1ea7:4011
Svg=fallback.svg
";
        assert_eq!(lookup_svg_filename(ini, "usb:046d:c24a:0"), Some("logitech-g600.svg"));
        assert_eq!(lookup_svg_filename(ini, "usb:046d:c24a:0111"), Some("logitech-g600.svg"));
        assert_eq!(lookup_svg_filename(ini, "USB:046D:C24A:0"), Some("logitech-g600.svg"));
        assert_eq!(lookup_svg_filename(ini, "usb:046d:c539:0"), Some("logitech-g502.svg"));
        assert_eq!(lookup_svg_filename(ini, "usb:1ea7:4011:0"), None);
        assert_eq!(lookup_svg_filename(ini, "usb:dead:beef:0"), None);
    }

    #[test]
    fn test_acf_value_and_normalize() {
        let acf = "\t\"appid\"\t\t\"2357570\"\n\t\"name\"\t\t\"Overwatch®\"\n\t\"installdir\"\t\t\"Overwatch\"";
        assert_eq!(acf_value(acf, "appid").as_deref(), Some("2357570"));
        assert_eq!(acf_value(acf, "name").as_deref(), Some("Overwatch®"));
        assert_eq!(normalize_alnum("Overwatch®"), "overwatch");
    }
}
