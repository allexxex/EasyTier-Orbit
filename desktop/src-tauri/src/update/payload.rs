//! Install only application-owned files. Never flatten the installation root:
//! it may contain a user's own core, configuration, and the Lite uninstaller.
use super::{Result, INSTALL, INVALID, VERSION};
use crate::{catalog, engine::verified_file, runtime, versions};
use flate2::{Crc, Decompress, FlushDecompress, Status};
use ring::rand::{SecureRandom, SystemRandom};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{self, Write},
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
        io::{FromRawHandle, OwnedHandle},
    },
    path::{Path, PathBuf},
    process::Command,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, GetLastError, ERROR_ALREADY_EXISTS, WAIT_OBJECT_0},
    Storage::FileSystem::{MoveFileExW, FILE_ATTRIBUTE_REPARSE_POINT, MOVEFILE_WRITE_THROUGH},
    System::Threading::{CreateMutexW, OpenProcess, WaitForSingleObject, PROCESS_SYNCHRONIZE},
};
use winreg::{
    enums::{HKEY_CURRENT_USER, KEY_QUERY_VALUE, KEY_SET_VALUE, KEY_WOW64_64KEY},
    RegKey,
};

// The desktop executable is committed last. Each path is a compile-time
// constant shared with installer/lite.py's FILES list, never an archive path.
const APP: &str = "easytier-orbit.exe";
const FILES: [&str; 17] = [
    "Import-Core.ps1",
    "README.md",
    "notices/THIRD-PARTY-NOTICES.zip",
    "notices/vue.txt",
    "notices/lucide-vue.txt",
    "notices/fontsource-variable-inter.txt",
    "notices/tauri-api-MIT.txt",
    "notices/tauri-api-APACHE.txt",
    "notices/EasyTier-2a1d058-source.tar.gz",
    "notices/EasyTier-Bundled-README.txt",
    "notices/EasyTier-Bundled-SHA256SUMS",
    "notices/EasyTier-GPL-3.0.txt",
    "notices/EasyTier-LGPL-3.0.txt",
    "notices/EasyTier-Wintun-LICENSE.txt",
    "bundled-core/easytier-core.exe",
    "bundled-core/wintun.dll",
    APP,
];
const DIRS: [&str; 2] = ["notices", "bundled-core"];

// v0.11.8 already saves the outgoing installation under this name. A
// directory name orders candidates only. It never authenticates an image.
fn backups(app: &Path, lite: bool) -> io::Result<Vec<PathBuf>> {
    let root = if lite {
        app.parent().ok_or(io::ErrorKind::InvalidInput)?
    } else {
        app
    };
    let _locks = runtime::lock_tree(root)?;
    let current = semver::Version::parse(VERSION).map_err(|_| io::ErrorKind::InvalidData)?;
    let mut found = Vec::new();
    for entry in fs::read_dir(root)?.flatten() {
        let name = entry.file_name();
        let Some((version, nonce)) = name
            .to_str()
            .and_then(|s| s.strip_prefix(".orbit-previous-"))
            .and_then(|s| s.rsplit_once('-'))
        else {
            continue;
        };
        let Ok(version) = semver::Version::parse(version) else {
            continue;
        };
        if version < semver::Version::new(0, 11, 8)
            || version >= current
            || !version.pre.is_empty()
            || !version.build.is_empty()
            || nonce.len() != 24
            || !nonce
                .bytes()
                .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
            || !entry.file_type().is_ok_and(|t| t.is_dir())
        {
            continue;
        }
        found.push((version, entry.path().join("bundled-core")));
    }
    found.sort_unstable_by(|a, b| b.cmp(a));
    Ok(found.into_iter().take(16).map(|(_, path)| path).collect())
}

pub(crate) fn previous_bundles(app: &Path) -> Vec<PathBuf> {
    let Ok(lite) = lite_registration(app) else {
        return Vec::new();
    };
    backups(app, lite.is_some()).unwrap_or_default()
}

fn unpack(zip: &[u8]) -> Result<Vec<Vec<u8>>> {
    let mut output = vec![Vec::new(); FILES.len()];
    let mut total = 0usize;
    catalog::visit_zip(zip, |name, packed, h| {
        let name = name.strip_prefix(b"EasyTier-Orbit/").ok_or(INVALID)?;
        let index = FILES
            .iter()
            .position(|n| n.as_bytes() == name)
            .ok_or(INVALID)?;
        let size = u32::from_le_bytes(h[24..28].try_into().unwrap()) as usize;
        total = total.checked_add(size).ok_or(INVALID)?;
        if !output[index].is_empty()
            || !matches!(h[41] & 0xf0, 0 | 0x80)
            || u16::from_le_bytes([h[38], h[39]]) & 0x410 != 0
            || h[10..12] != [8, 0]
            || !(1..=64 * 1024 * 1024).contains(&size)
            || total > 160 * 1024 * 1024
        {
            return Err(INVALID.into());
        }
        let mut decoded = Vec::with_capacity(size + 1);
        let mut decoder = Decompress::new(false);
        if decoder
            .decompress_vec(packed, &mut decoded, FlushDecompress::Finish)
            .map_err(|_| INVALID)?
            != Status::StreamEnd
            || decoder.total_in() != packed.len() as u64
            || decoded.len() != size
        {
            return Err(INVALID.into());
        }
        let mut crc = Crc::new();
        crc.update(&decoded);
        if crc.sum().to_le_bytes() != h[16..20] {
            return Err(INVALID.into());
        }
        output[index] = decoded;
        Ok(())
    })
    .map_err(|_| INVALID)?;
    if output.iter().any(Vec::is_empty) {
        return Err(INVALID);
    }
    Ok(output)
}

fn locked_tree(root: &Path) -> io::Result<Vec<File>> {
    let mut locks = runtime::lock_tree(root)?;
    for dir in DIRS {
        locks.extend(runtime::lock_tree(&root.join(dir))?);
    }
    Ok(locks)
}

struct Work {
    root: PathBuf,
    locks: Vec<File>,
    keep: bool,
}
impl Work {
    fn new(app: &Path, label: &str) -> io::Result<Self> {
        let mut bytes = [0; 12];
        SystemRandom::new()
            .fill(&mut bytes)
            .map_err(|_| io::ErrorKind::Other)?;
        let nonce = bytes
            .into_iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>();
        let root = app.join(format!(".orbit-{label}-{VERSION}-{nonce}"));
        fs::create_dir(&root)?;
        let locks = runtime::lock_tree(&root)?;
        let mut work = Self {
            root,
            locks,
            keep: false,
        };
        for dir in DIRS {
            let child = work.root.join(dir);
            fs::create_dir(&child)?;
            work.locks.extend(runtime::lock_tree(&child)?);
        }
        Ok(work)
    }
}
impl Drop for Work {
    fn drop(&mut self) {
        if self.keep {
            return;
        }
        // Never recurse into untrusted names or through a directory link.
        if let Ok(locks) = locked_tree(&self.root) {
            for file in FILES {
                let _ = fs::remove_file(self.root.join(file));
            }
            drop(locks);
        }
        self.locks.clear();
        for dir in DIRS {
            let _ = fs::remove_dir(self.root.join(dir));
        }
        let _ = fs::remove_dir(&self.root);
    }
}

// Move within one volume. Never replace a file created by another process
// between our initial inspection and the commit/rollback.
fn rename(src: &Path, dst: &Path) -> io::Result<()> {
    let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<_>>();
    let (old, new) = (wide(src), wide(dst));
    if unsafe { MoveFileExW(old.as_ptr(), new.as_ptr(), MOVEFILE_WRITE_THROUGH) } == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn replace(
    app: &Path,
    lite: bool,
    files: &[Vec<u8>],
    launch: impl FnOnce(&Path) -> io::Result<()>,
) -> Result<()> {
    let _locks = locked_tree(app).map_err(|_| INSTALL)?;
    if files.len() != FILES.len() {
        return Err(INVALID);
    }
    // NSIS deliberately rejects unknown contents in the Lite application
    // directory on reinstall. Keep both private workspaces outside that root.
    // locked_tree already pins the parent, on the same non-junction volume.
    // Portable installs may be on a drive root and stay self-contained.
    let base = if lite {
        app.parent().ok_or(INSTALL)?
    } else {
        app
    };
    let stage = Work::new(base, "update").map_err(|_| INSTALL)?;
    let mut previous = Work::new(base, "previous").map_err(|_| INSTALL)?;
    let mut digests = Vec::new();
    for (name, bytes) in FILES.iter().zip(files) {
        let meta = fs::symlink_metadata(app.join(name)).map_err(|_| INSTALL)?;
        if !meta.is_file() || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err(INSTALL);
        }
        let mut f = File::options()
            .write(true)
            .create_new(true)
            .share_mode(0)
            .open(stage.root.join(name))
            .map_err(|_| INSTALL)?;
        f.write_all(bytes)
            .and_then(|_| f.sync_all())
            .map_err(|_| INSTALL)?;
        digests.push(format!("{:x}", Sha256::digest(bytes)));
    }
    let mut saved = 0;
    let mut committed = 0;
    previous.keep = true;
    let applied = (|| -> io::Result<()> {
        let mut pins = Vec::new();
        for (name, digest) in FILES.iter().zip(&digests) {
            let old = app.join(name);
            rename(&old, &previous.root.join(name))?;
            saved += 1;
            rename(&stage.root.join(name), &old)?;
            committed += 1;
            pins.push(verified_file(&old, digest)?);
        }
        launch(&app.join(APP))
    })();
    if applied.is_ok() {
        return Ok(());
    }
    // Fail closed. A failed restoration keeps the backup and staged files so
    // that recovery never discards the last copy of the user's old binaries.
    for i in (0..saved).rev() {
        let name = FILES[i];
        let target = app.join(name);
        if i < committed {
            rename(&target, &stage.root.join(name)).map_err(|_| "update_recovery")?;
        }
        rename(&previous.root.join(name), &target).map_err(|_| "update_recovery")?;
    }
    previous.keep = false;
    Err("update_rollback")
}

fn lite_registration(app: &Path) -> Result<Option<RegKey>> {
    let exists = match fs::symlink_metadata(app.join("Uninstall.exe")) {
        Ok(meta)
            if meta.is_file() && meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0 =>
        {
            true
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => false,
        _ => return Err(INSTALL),
    };
    let key = RegKey::predef(HKEY_CURRENT_USER).open_subkey_with_flags(
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EasyTierOrbitLite",
        KEY_QUERY_VALUE | KEY_SET_VALUE | KEY_WOW64_64KEY,
    );
    let Some(key) = key.ok().filter(|key| {
        key.get_value::<String, _>("InstallLocation")
            .is_ok_and(|s| {
                Path::new(&s)
                    .as_os_str()
                    .eq_ignore_ascii_case(app.as_os_str())
            })
    }) else {
        return if exists { Err(INSTALL) } else { Ok(None) };
    };
    if !exists || key.get_value::<String, _>("InstallVersion").is_err() {
        return Err(INSTALL);
    }
    Ok(Some(key))
}

// Use the same per-session mutex as both sections of installer/lite.nsi.
// A second installer must not see a half-committed file set or registry key.
fn reserve_lite() -> Result<OwnedHandle> {
    let name: Vec<u16> = r"Local\EasyTierOrbitLiteInstaller"
        .encode_utf16()
        .chain([0])
        .collect();
    let handle = unsafe { CreateMutexW(std::ptr::null(), 0, name.as_ptr()) };
    if handle.is_null() {
        return Err(INSTALL);
    }
    let existing = unsafe { GetLastError() } == ERROR_ALREADY_EXISTS;
    let guard = unsafe { OwnedHandle::from_raw_handle(handle) };
    if existing {
        return Err("update_busy");
    }
    Ok(guard)
}

pub(super) fn install(zip: &[u8], version: &str) -> Result<()> {
    let app = runtime::app_dir().map_err(|_| INSTALL)?;
    if std::env::current_exe().map_err(|_| INSTALL)? != app.join(APP) {
        return Err(INSTALL);
    }
    let files = unpack(zip)?;
    let _reservation = reserve_lite()?;
    let lite = lite_registration(&app)?;
    replace(&app, lite.is_some(), &files, |exe| {
        let mut probe = Command::new(exe)
            .current_dir(&app)
            .args(["--orbit-update-probe", version])
            .spawn()?;
        let start = Instant::now();
        loop {
            if let Some(status) = probe.try_wait()? {
                if status.success() {
                    break;
                }
                return Err(io::ErrorKind::InvalidData.into());
            }
            if start.elapsed() > Duration::from_secs(25) {
                let _ = probe.kill();
                let _ = probe.wait();
                return Err(io::ErrorKind::TimedOut.into());
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        // The new process waits for release of the old single-instance lock.
        Command::new(exe)
            .current_dir(&app)
            .arg("--orbit-updated")
            .arg(std::process::id().to_string())
            .spawn()?;
        Ok(())
    })?;
    if let Some(key) = lite {
        // InstallVersion belongs to Uninstall.exe and must match the original
        // NSIS package even after several application upgrades.
        let _ = key.set_value("DisplayVersion", &version);
    }
    Ok(())
}

pub fn probe() -> bool {
    let Ok(app) = runtime::app_dir() else {
        return false;
    };
    let Ok(_locks) = locked_tree(&app) else {
        return false;
    };
    std::env::args_os().nth(2).is_some_and(|v| v == VERSION)
        && verified_file(
            &app.join("bundled-core/easytier-core.exe"),
            versions::BUNDLED_CORE,
        )
        .is_ok()
        && verified_file(&app.join("bundled-core/wintun.dll"), versions::BUNDLED_TUN).is_ok()
}

pub fn wait_for_previous() -> bool {
    let Some(pid) = std::env::args_os()
        .nth(2)
        .and_then(|v| v.to_str()?.parse::<u32>().ok())
    else {
        return false;
    };
    if pid == 0 || pid == std::process::id() {
        return false;
    }
    let handle = unsafe { OpenProcess(PROCESS_SYNCHRONIZE, 0, pid) };
    if handle.is_null() {
        return true;
    } // The previous process may have already exited.
    let signaled = unsafe { WaitForSingleObject(handle, 30_000) };
    unsafe { CloseHandle(handle) };
    signaled == WAIT_OBJECT_0
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::catalog::tests::fixture_zip;

    #[test]
    fn discover_only_legacy_update_backups_in_the_correct_installation() {
        let parent = Work::new(&std::env::temp_dir(), "discovery").unwrap();
        let app = Work::new(&parent.root, "app").unwrap();
        let dir = ".orbit-previous-0.11.8-0123456789abcdef01234567";
        for base in [&app.root, &parent.root] {
            fs::create_dir(base.join(dir)).unwrap();
        }
        let invalid = [
            ".orbit-previous-0.11.7-0123456789abcdef01234567",
            ".orbit-previous-0.11.8-not-a-nonce",
            ".orbit-previous-0.11.8-0123456789abcdef0123456A",
            ".orbit-update-0.11.8-0123456789abcdef01234567",
            ".orbit-previous-99.0.0-0123456789abcdef01234567",
        ];
        for name in invalid {
            fs::create_dir(app.root.join(name)).unwrap();
        }
        assert_eq!(
            backups(&app.root, false).unwrap(),
            [app.root.join(dir).join("bundled-core")]
        );
        assert_eq!(
            backups(&app.root, true).unwrap(),
            [parent.root.join(dir).join("bundled-core")]
        );
        for name in invalid {
            fs::remove_dir(app.root.join(name)).unwrap();
        }
        fs::remove_dir(app.root.join(dir)).unwrap();
        fs::remove_dir(parent.root.join(dir)).unwrap();
    }

    #[test]
    fn exact_signed_layout_no_duplicate_extra_escape_or_truncation() {
        let zip = fixture_zip("EasyTier-Orbit/", &FILES);
        assert_eq!(unpack(&zip).unwrap().len(), FILES.len());
        for cut in [0, 20, 55, zip.len() - 1] {
            assert!(unpack(&zip[..cut]).is_err());
        }
        let mut changed = zip;
        changed[14] ^= 1;
        assert!(unpack(&changed).is_err());
        for wrong in ["../steal", "notices/..\\extra", "core/wintun.dll", APP] {
            let mut bad = FILES;
            bad[0] = wrong;
            assert!(unpack(&fixture_zip("EasyTier-Orbit/", &bad)).is_err());
        }
        assert!(unpack(&fixture_zip("Elsewhere/", &FILES)).is_err());
        assert!(unpack(&fixture_zip("EasyTier-Orbit/", &FILES[..16])).is_err());
    }

    #[test]
    fn replacement_restores_all_files_on_probe_failure_and_never_touches_user_data() {
        let fixture = Work::new(&std::env::temp_dir(), "test").unwrap();
        let app = &fixture.root;
        let unrelated = app.join("user.json");
        fs::write(&unrelated, b"preserve").unwrap();
        let files = FILES
            .iter()
            .map(|f| format!("new {f}").into_bytes())
            .collect::<Vec<_>>();
        for name in FILES {
            fs::write(app.join(name), format!("old {name}")).unwrap();
        }
        let run = |exe: &Path| {
            assert_eq!(fs::read(exe).unwrap(), files.last().unwrap().as_slice());
            Err(io::ErrorKind::InvalidData.into())
        };
        assert_eq!(replace(app, false, &files, run), Err("update_rollback"));
        for name in FILES {
            assert_eq!(
                fs::read_to_string(app.join(name)).unwrap(),
                format!("old {name}")
            );
        }
        // A held image must stop before replacing it and roll back prior members.
        let lock = File::options()
            .read(true)
            .share_mode(1)
            .open(app.join(APP))
            .unwrap();
        assert_eq!(
            replace(app, false, &files, |_| panic!("must not launch")),
            Err("update_rollback")
        );
        drop(lock);
        for name in FILES {
            assert_eq!(
                fs::read_to_string(app.join(name)).unwrap(),
                format!("old {name}")
            );
        }
        replace(app, false, &files, |_| Ok(())).unwrap();
        let old = fs::read_dir(app)
            .unwrap()
            .flatten()
            .find(|e| {
                e.file_name()
                    .to_string_lossy()
                    .starts_with(".orbit-previous-")
            })
            .unwrap()
            .path();
        for name in FILES {
            assert_eq!(
                fs::read_to_string(app.join(name)).unwrap(),
                format!("new {name}")
            );
            assert_eq!(
                fs::read_to_string(old.join(name)).unwrap(),
                format!("old {name}")
            );
        }
        assert_eq!(fs::read(&unrelated).unwrap(), b"preserve");
        fs::remove_file(unrelated).unwrap();
        drop(Work {
            root: old,
            locks: vec![],
            keep: false,
        });
    }

    #[test]
    fn lite_backup_is_outside_the_reinstall_directory() {
        let parent = Work::new(&std::env::temp_dir(), "programs").unwrap();
        let app = Work::new(&parent.root, "lite").unwrap();
        let core = app.root.join("core");
        let uninstaller = app.root.join("Uninstall.exe");
        fs::create_dir(&core).unwrap();
        fs::write(&uninstaller, b"original").unwrap();
        for name in FILES {
            fs::write(app.root.join(name), b"old").unwrap();
        }
        let files = vec![b"new".to_vec(); FILES.len()];
        replace(&app.root, true, &files, |_| Ok(())).unwrap();
        let old = fs::read_dir(&parent.root)
            .unwrap()
            .flatten()
            .find(|e| {
                e.file_name()
                    .to_string_lossy()
                    .starts_with(".orbit-previous-")
            })
            .unwrap()
            .path();
        assert_eq!(fs::read(&uninstaller).unwrap(), b"original");
        fs::remove_file(uninstaller).unwrap();
        for name in FILES {
            assert_eq!(fs::read(old.join(name)).unwrap(), b"old");
            assert_eq!(fs::read(app.root.join(name)).unwrap(), b"new");
            fs::remove_file(app.root.join(name)).unwrap();
        }
        // The NSIS uninstall section removes the owned files and two empty
        // directories. Reinstall permits only the optional user core.
        for entry in fs::read_dir(&app.root).unwrap() {
            let name = entry.unwrap().file_name();
            assert!(name == "core" || DIRS.iter().any(|d| name == *d));
        }
        fs::remove_dir(core).unwrap();
        drop(Work {
            root: old,
            locks: vec![],
            keep: false,
        });
    }

    #[test]
    #[ignore = "set ORBIT_UPDATE_TEST_ZIP to a verified public ZIP"]
    fn package_matches_actual_windows_layout() {
        let path = std::env::var_os("ORBIT_UPDATE_TEST_ZIP").expect("missing ZIP");
        let data = fs::read(path).unwrap();
        let files = unpack(&data).unwrap();
        assert_eq!(files.len(), FILES.len());
        assert!(files.last().unwrap().starts_with(b"MZ"));
    }
}
