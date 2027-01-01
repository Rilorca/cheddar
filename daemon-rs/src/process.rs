use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::Path;
use std::process::Command;
use regex::Regex;
use std::sync::LazyLock;

static ARCH_SUFFIX: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)[-_]?(?:x86_64|x86|x64|64|32|win64|win32|shipping)+$").unwrap()
});

static WINDOW_ID_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"0x[0-9a-fA-F]+").unwrap()
});

static PID_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"= (\d+)$").unwrap()
});

static COMPATDATA_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)(?:^|/)compatdata/(\d+)(?:/|$)").unwrap()
});

pub fn add_name(exes: &mut HashSet<String>, raw_name: &str) {
    let name = raw_name.trim().to_lowercase();
    if name.is_empty() {
        return;
    }
    exes.insert(name.clone());

    let has_exe = name.ends_with(".exe");
    let stem = if has_exe {
        name[..name.len() - 4].to_string()
    } else {
        name.clone()
    };
    exes.insert(stem.clone());

    let base = ARCH_SUFFIX.replace(&stem, "").to_string();
    if !base.is_empty() && base != stem {
        exes.insert(base.clone());
        exes.insert(format!("{}.exe", base));
    }

    if name.contains(' ') {
        exes.insert(name.replace(' ', ""));
        if has_exe {
            exes.insert(stem.replace(' ', ""));
        }
    }
}

pub fn basename_any_os(path: &str) -> String {
    let normalized = path.replace('\\', "/");
    normalized
        .rsplit('/')
        .next()
        .unwrap_or(path)
        .to_string()
}

pub fn normalize_wine_prefix(path: &str) -> String {
    let resolved = fs::canonicalize(path).unwrap_or_else(|_| Path::new(path).to_path_buf());
    let normalized = resolved.to_string_lossy().replace('\\', "/");
    normalized.trim_end_matches('/').to_lowercase()
}

pub fn add_process_identity(
    names: &mut HashSet<String>,
    argv0: &str,
    env: &HashMap<String, String>,
) {
    let exe_name = basename_any_os(argv0).to_lowercase();
    if exe_name.is_empty() {
        return;
    }

    for key in ["SteamAppId", "SteamGameId"] {
        if let Some(value) = env.get(key) {
            let appid = value.trim();
            if !appid.is_empty() && appid.chars().all(|c| c.is_ascii_digit()) {
                names.insert(format!("steam:{}:{}", appid, exe_name));
            }
        }
    }

    let mut prefixes: HashSet<String> = HashSet::new();
    for key in ["WINEPREFIX", "STEAM_COMPAT_DATA_PATH"] {
        let Some(raw) = env.get(key) else {
            continue;
        };
        let raw = raw.trim();
        if raw.is_empty() {
            continue;
        }
        let normalized = normalize_wine_prefix(raw);
        if !normalized.is_empty() {
            if normalized.ends_with("/pfx") && normalized.len() > 4 {
                prefixes.insert(normalized[..normalized.len() - 4].to_string());
            }
            prefixes.insert(normalized);
        }
        let posix = raw.replace('\\', "/");
        for caps in COMPATDATA_RE.captures_iter(&posix) {
            if let Some(appid) = caps.get(1) {
                names.insert(format!("steam:{}:{}", appid.as_str(), exe_name));
            }
        }
    }

    for prefix in prefixes {
        let token = format!("wineprefix:{}:{}", prefix, exe_name);
        names.insert(token.replace(' ', ""));
        names.insert(token);
    }
}

fn read_process_identity_env(pid_str: &str) -> HashMap<String, String> {
    let wanted = [
        "SteamAppId",
        "SteamGameId",
        "WINEPREFIX",
        "STEAM_COMPAT_DATA_PATH",
    ];
    let mut env = HashMap::new();
    let path = Path::new("/proc").join(pid_str).join("environ");
    let Ok(bytes) = fs::read(&path) else {
        return env;
    };
    for item in bytes.split(|&b| b == 0) {
        let Some(eq) = item.iter().position(|&b| b == b'=') else {
            continue;
        };
        let key = String::from_utf8_lossy(&item[..eq]);
        if wanted.contains(&key.as_ref()) {
            let value = String::from_utf8_lossy(&item[eq + 1..]).to_string();
            env.insert(key.to_string(), value);
        }
    }
    env
}

pub fn is_flatpak() -> bool {
    Path::new("/.flatpak-info").exists()
}

pub fn scan_processes() -> HashMap<u32, HashSet<String>> {
    let mut procs: HashMap<u32, HashSet<String>> = HashMap::new();

    if is_flatpak() {
        let script = r#"import os, sys
for entry in os.scandir('/proc'):
    if not entry.name.isdigit(): continue
    try:
        exe = os.readlink(f'/proc/{entry.name}/exe')
    except OSError:
        exe = ''
    try:
        with open(f'/proc/{entry.name}/cmdline', 'rb') as f:
            argv0 = f.read(4096).split(b'\0', 1)[0].decode('utf-8', 'replace')
    except OSError:
        argv0 = ''
    env = {}
    try:
        with open(f'/proc/{entry.name}/environ', 'rb') as f:
            raw = f.read(8192)
        for item in raw.split(b'\0'):
            if b'=' not in item: continue
            k, v = item.split(b'=', 1)
            k = k.decode('utf-8', 'replace')
            if k in ('SteamAppId', 'SteamGameId', 'WINEPREFIX', 'STEAM_COMPAT_DATA_PATH'):
                env[k] = v.decode('utf-8', 'replace')
    except OSError:
        pass
    if exe or argv0:
        sys.stdout.write(f'{entry.name}\t{os.path.basename(exe)}\t{argv0}\t{env.get("SteamAppId", "")}\t{env.get("SteamGameId", "")}\t{env.get("WINEPREFIX", "")}\t{env.get("STEAM_COMPAT_DATA_PATH", "")}\n')
"#;

        if let Ok(output) = Command::new("flatpak-spawn")
            .args(["--host", "python3", "-c", script])
            .output()
        {
            let stdout = String::from_utf8_lossy(&output.stdout);
            for line in stdout.lines() {
                let parts: Vec<&str> = line.split('\t').collect();
                if parts.len() >= 2 {
                    if let Ok(pid) = parts[0].parse::<u32>() {
                        let mut names = HashSet::new();
                        let exe_name = parts[1];
                        let argv0 = parts.get(2).copied().unwrap_or("");
                        if !exe_name.is_empty() {
                            add_name(&mut names, exe_name);
                        }
                        if !argv0.is_empty() {
                            add_name(&mut names, &basename_any_os(argv0));
                        }
                        let mut env = HashMap::new();
                        for (index, key) in [
                            (3, "SteamAppId"),
                            (4, "SteamGameId"),
                            (5, "WINEPREFIX"),
                            (6, "STEAM_COMPAT_DATA_PATH"),
                        ] {
                            if let Some(value) = parts.get(index) {
                                if !value.is_empty() {
                                    env.insert(key.to_string(), value.to_string());
                                }
                            }
                        }
                        add_process_identity(&mut names, argv0, &env);
                        if !names.is_empty() {
                            procs.insert(pid, names);
                        }
                    }
                }
            }
            return procs;
        }
    }

    let proc_dir = match fs::read_dir("/proc") {
        Ok(dir) => dir,
        Err(_) => return procs,
    };

    for entry in proc_dir.flatten() {
        let file_name = entry.file_name();
        let pid_str = match file_name.to_str() {
            Some(s) if s.chars().all(|c| c.is_ascii_digit()) => s,
            _ => continue,
        };

        let pid: u32 = match pid_str.parse() {
            Ok(p) => p,
            Err(_) => continue,
        };

        let mut names = HashSet::new();

        // 1. Check /proc/PID/exe (native binary symlink)
        let exe_path = Path::new("/proc").join(pid_str).join("exe");
        if let Ok(target) = fs::read_link(&exe_path) {
            if let Some(target_name) = target.file_name().and_then(|n| n.to_str()) {
                add_name(&mut names, target_name);
            }
        }

        // 2. Check /proc/PID/cmdline (all argv arguments, critical for Wine/Proton and Python scripts)
        let cmdline_path = Path::new("/proc").join(pid_str).join("cmdline");
        let mut argv0 = String::new();
        if let Ok(bytes) = fs::read(&cmdline_path) {
            for (index, arg_bytes) in bytes.split(|&b| b == 0).enumerate() {
                if !arg_bytes.is_empty() {
                    let arg = String::from_utf8_lossy(arg_bytes);
                    if index == 0 {
                        argv0 = arg.to_string();
                    }
                    add_name(&mut names, &basename_any_os(&arg));
                }
            }
        }
        if !argv0.is_empty() {
            let env = read_process_identity_env(pid_str);
            add_process_identity(&mut names, &argv0, &env);
        }

        if !names.is_empty() {
            procs.insert(pid, names);
        }
    }

    procs
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct FocusedWindow {
    pub pid: Option<u32>,
    pub names: HashSet<String>,
}

pub fn parse_xprop_window_id(output: &str) -> Option<String> {
    WINDOW_ID_RE.find(output).map(|m| m.as_str().to_string())
}

pub fn parse_xprop_properties(output: &str) -> (Option<u32>, HashSet<String>) {
    let mut pid = None;
    let mut names = HashSet::new();

    for line in output.lines() {
        let trimmed = line.trim();
        if trimmed.starts_with("_NET_WM_PID") {
            if let Some(caps) = PID_RE.captures(trimmed) {
                if let Some(p) = caps.get(1).and_then(|m| m.as_str().parse::<u32>().ok()) {
                    if p > 0 {
                        pid = Some(p);
                    }
                }
            }
        } else if trimmed.starts_with("WM_CLASS") || trimmed.starts_with("_NET_WM_NAME") || trimmed.starts_with("WM_NAME") {
            // Extract string values inside quotes: e.g. "Overwatch", "steam_app_2357570"
            for part in trimmed.split('"').enumerate() {
                // Odd indices contain quoted strings
                if part.0 % 2 == 1 {
                    let val = part.1.trim();
                    if !val.is_empty() {
                        add_name(&mut names, val);
                        if !val.to_lowercase().ends_with(".exe") {
                            add_name(&mut names, &format!("{}.exe", val));
                        }
                    }
                }
            }
        }
    }

    (pid, names)
}

pub fn focused_window() -> Option<FocusedWindow> {
    let mut cmd = if is_flatpak() {
        let mut c = Command::new("flatpak-spawn");
        c.args(["--host", "xprop"]);
        c
    } else {
        Command::new("xprop")
    };

    let output = cmd
        .args(["-root", "_NET_ACTIVE_WINDOW"])
        .output()
        .ok()?;

    if output.status.success() {
        let stdout = String::from_utf8_lossy(&output.stdout);
        if let Some(win_id_str) = parse_xprop_window_id(&stdout) {
            let win_id = u64::from_str_radix(win_id_str.trim_start_matches("0x"), 16).unwrap_or(0);
            if win_id > 0 {
                let mut prop_cmd = if is_flatpak() {
                    let mut c = Command::new("flatpak-spawn");
                    c.args(["--host", "xprop"]);
                    c
                } else {
                    Command::new("xprop")
                };

                if let Ok(prop_output) = prop_cmd.args(["-id", &win_id_str, "_NET_WM_PID", "WM_CLASS", "_NET_WM_NAME", "WM_NAME"]).output() {
                    if prop_output.status.success() {
                        let prop_str = String::from_utf8_lossy(&prop_output.stdout);
                        let (pid, names) = parse_xprop_properties(&prop_str);
                        return Some(FocusedWindow { pid, names });
                    }
                }
            }
        }
    }

    None
}

#[allow(dead_code)]
pub fn focused_pid() -> Option<u32> {
    focused_window().and_then(|w| w.pid)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_add_name_aliases() {
        let mut names = HashSet::new();
        add_name(&mut names, "HeroesOfTheStorm_x64.exe");

        assert!(names.contains("heroesofthestorm_x64.exe"));
        assert!(names.contains("heroesofthestorm_x64"));
        assert!(names.contains("heroesofthestorm.exe"));
        assert!(names.contains("heroesofthestorm"));
    }

    #[test]
    fn test_add_name_spaces() {
        let mut names = HashSet::new();
        add_name(&mut names, "heroes of the storm.exe");

        assert!(names.contains("heroes of the storm.exe"));
        assert!(names.contains("heroes of the storm"));
        assert!(names.contains("heroesofthestorm.exe"));
        assert!(names.contains("heroesofthestorm"));
    }

    #[test]
    fn test_basename_any_os() {
        assert_eq!(
            basename_any_os(r"Z:\Games\Overwatch\Overwatch.exe"),
            "Overwatch.exe"
        );
        assert_eq!(
            basename_any_os("/usr/bin/disco.exe"),
            "disco.exe"
        );
    }

    #[test]
    fn test_parse_xprop_window_id() {
        let output = "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x6c00005\n";
        assert_eq!(parse_xprop_window_id(output), Some("0x6c00005".to_string()));

        let root_no_id = "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x0\n";
        assert_eq!(parse_xprop_window_id(root_no_id), Some("0x0".to_string()));
    }

    #[test]
    fn test_parse_xprop_properties() {
        let sample = r#"
_NET_WM_PID(CARDINAL) = 96850
WM_CLASS(STRING) = "steam_app_2357570", "steam_app_2357570"
_NET_WM_NAME(UTF8_STRING) = "Overwatch"
"#;
        let (pid, names) = parse_xprop_properties(sample);
        assert_eq!(pid, Some(96850));
        assert!(names.contains("overwatch"));
        assert!(names.contains("overwatch.exe"));
        assert!(names.contains("steam_app_2357570"));
    }

    #[test]
    fn test_add_process_identity_steam_and_wine_prefix() {
        let mut steam_names = HashSet::new();
        let mut steam_env = HashMap::new();
        steam_env.insert("SteamAppId".to_string(), "2357570".to_string());
        add_process_identity(
            &mut steam_names,
            r"Z:\home\rodrigo\.local\share\Steam\steamapps\common\Overwatch\Overwatch.exe",
            &steam_env,
        );
        assert!(steam_names.contains("steam:2357570:overwatch.exe"));

        let mut faugus_names = HashSet::new();
        let mut faugus_env = HashMap::new();
        faugus_env.insert(
            "WINEPREFIX".to_string(),
            "/home/rodrigo/Faugus/battlenet".to_string(),
        );
        add_process_identity(
            &mut faugus_names,
            r"C:\Program Files (x86)\Overwatch\_retail_\Overwatch.exe",
            &faugus_env,
        );
        assert!(faugus_names.contains(
            "wineprefix:/home/rodrigo/faugus/battlenet:overwatch.exe"
        ));

        let mut compat_names = HashSet::new();
        let mut compat_env = HashMap::new();
        compat_env.insert(
            "STEAM_COMPAT_DATA_PATH".to_string(),
            "/home/rodrigo/.local/share/Steam/steamapps/compatdata/2357570".to_string(),
        );
        add_process_identity(
            &mut compat_names,
            r"Z:\home\rodrigo\.local\share\Steam\steamapps\common\Overwatch\Overwatch.exe",
            &compat_env,
        );
        assert!(compat_names.contains("steam:2357570:overwatch.exe"));
    }
}
