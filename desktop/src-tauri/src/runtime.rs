//! Offline, user-initiated import for the portable client. No process is started.
use crate::engine::{verified_file, Engine, PINNED};
use ring::rand::{SecureRandom, SystemRandom};
use std::{
    fs::{self, File},
    io::{self, Read, Seek},
    mem::{offset_of, size_of},
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    },
    path::{Component, Path, PathBuf, Prefix},
};
use windows_sys::Win32::{
    Storage::FileSystem::{
        FileRenameInfo, GetDriveTypeW, GetFileInformationByHandle, SetFileInformationByHandle,
        BY_HANDLE_FILE_INFORMATION, DELETE, FILE_ATTRIBUTE_REPARSE_POINT,
        FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT, FILE_READ_ATTRIBUTES,
        FILE_RENAME_INFO, FILE_SHARE_READ, FILE_SHARE_WRITE,
    },
    System::WindowsProgramming::{DRIVE_FIXED, DRIVE_REMOVABLE},
};

const SOURCE: &str = "core_source";
const EXISTS: &str = "core_exists";
const WRITE: &str = "core_write";

pub(crate) fn app_dir() -> Result<PathBuf, String> {
    // On Windows the Tauri resource directory is the executable's parent.
    std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(Path::to_path_buf))
        .ok_or_else(|| WRITE.to_owned())
}

pub fn status() -> Result<String, String> {
    probe(&app_dir()?).map(str::to_owned)
}

fn probe(app: &Path) -> Result<&'static str, String> {
    let _parents = lock_tree(app).map_err(|_| WRITE)?;
    let core = app.join("core");
    match fs::symlink_metadata(&core) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok("missing"),
        Ok(_) if Engine::preflight(&core).is_ok() => Ok("ready"),
        _ => Ok("invalid"),
    }
}

pub fn import(source: &str) -> Result<String, String> {
    import_from(|app| install(app, source, &PINNED))
}

/// Downloaded bytes never become an arbitrary on-disk archive. Both entry
/// points use the same staging, per-file pins, commit and final verification.
pub(super) fn import_download(files: [Vec<u8>; 3]) -> Result<String, String> {
    import_from(|app| {
        let _destination = lock_tree(app).map_err(|_| WRITE)?;
        publish(app, files.each_ref().map(|data| data.as_slice()), &PINNED)
    })
}

fn import_from(action: impl FnOnce(&Path) -> Result<(), &'static str>) -> Result<String, String> {
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    let app = app_dir()?;
    action(&app)?;
    // Windows requires closing child files before the directory can be
    // renamed. Recheck the published directory before reporting success.
    Engine::preflight(&app.join("core"))?;
    Ok("ready".into())
}

pub(crate) fn local_path(source: &str) -> Result<&Path, &'static str> {
    let path = Path::new(source);
    // Only ordinary rooted DOS paths. Reject device namespaces, UNC, alternate
    // data streams and segments Win32 would silently reinterpret.
    if !path.is_absolute()
        || !matches!(path.components().next(), Some(Component::Prefix(p)) if matches!(p.kind(), Prefix::Disk(_)))
        || source[2..].contains([':', '\0'])
        || source[2..]
            .split(['\\', '/'])
            .any(|s| s.ends_with(['.', ' ']))
    {
        return Err(SOURCE);
    }
    Ok(path)
}

fn lock_dir(path: &Path, access: u32) -> io::Result<File> {
    let directory = File::options()
        .access_mode(FILE_READ_ATTRIBUTES | access)
        .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
        .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
        .open(path)?;
    let meta = directory.metadata()?;
    if !meta.is_dir() || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(directory)
}

pub(crate) fn lock_tree(path: &Path) -> io::Result<Vec<File>> {
    let letter = match path.components().next() {
        Some(Component::Prefix(p)) if path.is_absolute() => match p.kind() {
            Prefix::Disk(c) | Prefix::VerbatimDisk(c) => c,
            _ => return Err(io::ErrorKind::InvalidInput.into()),
        },
        _ => return Err(io::ErrorKind::InvalidInput.into()),
    };
    let drive = [letter as u16, b':' as u16, b'\\' as u16, 0];
    // SAFETY: drive is a NUL-terminated, drive-root-only path.
    if !matches!(
        unsafe { GetDriveTypeW(drive.as_ptr()) },
        DRIVE_FIXED | DRIVE_REMOVABLE
    ) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    // Open root first, then one component at a time. No parent may be
    // renamed during the operation, and no junction is traversed.
    let dirs: Vec<_> = path.ancestors().collect();
    dirs.into_iter().rev().map(|p| lock_dir(p, 0)).collect()
}

fn install(app: &Path, source: &str, pins: &[(&str, &str); 3]) -> Result<(), &'static str> {
    let source = local_path(source)?;
    let _destination = lock_tree(app).map_err(|_| WRITE)?;
    check_destination(app)?;
    let _parents = lock_tree(source).map_err(|_| SOURCE)?;
    let mut inputs = Vec::new();
    for &(name, digest) in pins {
        let mut file = verified_file(&source.join(name), digest).map_err(|e| {
            if e.kind() == io::ErrorKind::InvalidData {
                "core_integrity"
            } else {
                SOURCE
            }
        })?;
        let mut info = BY_HANDLE_FILE_INFORMATION::default();
        // SAFETY: file is live and info has the correct Win32 layout.
        if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0
            || info.nNumberOfLinks != 1
        {
            return Err(SOURCE);
        }
        file.rewind().map_err(|_| SOURCE)?;
        inputs.push(file);
    }
    let inputs: [File; 3] = inputs.try_into().map_err(|_| SOURCE)?;
    publish(app, inputs, pins)
}

fn check_destination(app: &Path) -> Result<(), &'static str> {
    match fs::symlink_metadata(app.join("core")) {
        Ok(_) => Err(EXISTS),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(_) => Err(WRITE),
    }
}

fn publish<R: Read>(
    app: &Path,
    inputs: [R; 3],
    pins: &[(&str, &str); 3],
) -> Result<(), &'static str> {
    check_destination(app)?;
    let target = app.join("core");
    publish_at(app, &target, inputs, pins)
}

pub(super) fn publish_at<R: Read>(
    app: &Path,
    target: &Path,
    inputs: impl IntoIterator<Item = R>,
    pins: &[(&str, &str)],
) -> Result<(), &'static str> {
    let inputs: Vec<_> = inputs.into_iter().collect();
    if inputs.len() != pins.len() {
        return Err(WRITE);
    }
    let mut stage = Stage::create(app).map_err(|_| WRITE)?;
    for (&(name, digest), mut input) in pins.iter().zip(inputs) {
        stage.copy(name, &mut input, digest).map_err(|_| WRITE)?;
    }
    stage.commit(target).map_err(|e| {
        if e.kind() == io::ErrorKind::AlreadyExists || fs::symlink_metadata(&target).is_ok() {
            EXISTS
        } else {
            WRITE
        }
    })
}

struct Stage {
    path: PathBuf,
    handle: Option<File>,
    created: Vec<PathBuf>,
    verified: Vec<File>,
}

impl Stage {
    fn create(app: &Path) -> io::Result<Self> {
        let mut nonce = [0; 16];
        SystemRandom::new()
            .fill(&mut nonce)
            .map_err(|_| io::ErrorKind::Other)?;
        let path = app.join(format!(".orbit-import-{:032x}", u128::from_le_bytes(nonce)));
        fs::create_dir(&path)?;
        let mut stage = Self {
            path,
            handle: None,
            created: Vec::new(),
            verified: Vec::new(),
        };
        stage.handle = Some(lock_dir(&stage.path, DELETE)?);
        Ok(stage)
    }

    fn copy(&mut self, name: &str, input: &mut impl Read, digest: &str) -> io::Result<()> {
        let path = self.path.join(name);
        let mut output = File::options()
            .write(true)
            .create_new(true)
            .share_mode(0)
            .open(&path)?;
        self.created.push(path.clone());
        io::copy(input, &mut output)?;
        output.sync_all()?;
        drop(output);
        self.verified.push(verified_file(&path, digest)?);
        Ok(())
    }

    fn commit(mut self, target: &Path) -> io::Result<()> {
        // Rename the locked directory itself on the same volume. Zeroed
        // ReplaceIfExists is essential if a second importer raced us.
        let name: Vec<u16> = target.as_os_str().encode_wide().collect();
        let offset = offset_of!(FILE_RENAME_INFO, FileName);
        let bytes = name.len() * 2;
        let size = offset + bytes + 2;
        let mut storage = vec![0usize; size.div_ceil(size_of::<usize>())];
        let raw = storage.as_mut_ptr().cast::<FILE_RENAME_INFO>();
        let handle = self.handle.as_ref().unwrap().as_raw_handle();
        if fs::read_dir(&self.path)?.count() != self.created.len() {
            return Err(io::ErrorKind::InvalidData.into());
        }
        self.verified.clear();
        // SAFETY: usize storage is pointer-aligned, zeroed and large enough
        // for the header, the full UTF-16 path and a trailing zero.
        let ok = unsafe {
            (*raw).FileNameLength = bytes as u32;
            std::ptr::copy_nonoverlapping(
                name.as_ptr().cast::<u8>(),
                raw.cast::<u8>().add(offset),
                bytes,
            );
            SetFileInformationByHandle(handle, FileRenameInfo, raw.cast(), size as u32)
        };
        if ok == 0 {
            return Err(io::Error::last_os_error());
        }
        self.path.clear();
        Ok(())
    }
}

impl Drop for Stage {
    fn drop(&mut self) {
        if !self.path.as_os_str().is_empty() {
            self.verified.clear();
            for file in &self.created {
                let _ = fs::remove_file(file);
            }
            self.handle.take();
            let _ = fs::remove_dir(&self.path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use sha2::{Digest, Sha256};

    struct Scratch(PathBuf);
    impl Scratch {
        fn new() -> Self {
            let mut nonce = [0; 16];
            SystemRandom::new().fill(&mut nonce).unwrap();
            let folder = std::env::temp_dir()
                .join(format!("Orbit 内核 {:032x}", u128::from_le_bytes(nonce)));
            fs::create_dir(&folder).unwrap();
            Self(folder)
        }
        fn source(&self) -> PathBuf {
            let source = self.0.join("EasyTier 解压目录");
            fs::create_dir(&source).unwrap();
            for (name, _) in PINNED {
                fs::write(source.join(name), b"inert fixture").unwrap();
            }
            source
        }
    }
    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn copy_only_verified_files_and_never_replace() {
        let scratch = Scratch::new();
        let source = scratch.source();
        let app = &scratch.0;
        let path = source.to_str().unwrap();
        fs::write(source.join("extra.ini"), b"unrelated").unwrap();
        assert_eq!(probe(app).unwrap(), "missing");
        assert_eq!(install(app, path, &PINNED), Err("core_integrity"));
        assert_eq!(fs::read_dir(app).unwrap().count(), 1);

        let hash = format!("{:x}", Sha256::digest(b"inert fixture"));
        let fixtures = PINNED.map(|(name, _)| (name, hash.as_str()));
        install(app, path, &fixtures).unwrap();
        let target = app.join("core");
        assert_eq!(fs::read_dir(&target).unwrap().count(), 3);
        for (name, _) in PINNED {
            assert_eq!(fs::read(target.join(name)).unwrap(), b"inert fixture");
        }
        // Production status always uses the real pins, even in this test.
        assert_eq!(probe(app).unwrap(), "invalid");
        fs::write(target.join("Packet.dll"), b"keep").unwrap();
        assert_eq!(install(app, path, &fixtures), Err(EXISTS));
        assert_eq!(fs::read(target.join("Packet.dll")).unwrap(), b"keep");
        assert_eq!(fs::read_dir(app).unwrap().count(), 2);
    }

    #[test]
    fn downloaded_bytes_use_the_same_pins_and_cleanup_as_manual_import() {
        let scratch = Scratch::new();
        let app = &scratch.0;
        let fixture = [b"inert".as_slice(); 3];
        let hash = format!("{:x}", Sha256::digest(b"inert"));
        let pins = PINNED.map(|(name, _)| (name, hash.as_str()));
        let mut corrupted = fixture;
        corrupted[2] = b"bad";
        assert_eq!(publish(app, corrupted, &pins), Err(WRITE));
        assert_eq!(fs::read_dir(app).unwrap().count(), 0);
        publish(app, fixture, &pins).unwrap();
        assert_eq!(publish(app, fixture, &pins), Err(EXISTS));
        assert_eq!(fs::read_dir(app.join("core")).unwrap().count(), 3);
    }

    #[test]
    fn refuse_nonlocal_aliases_and_missing_files() {
        for input in [
            "",
            ".",
            r"C:relative",
            r"C:\dir\..\source",
            r"C:\dir.\source",
            r"\\host\share",
            r"\\?\C:\source",
            r"\\.\pipe\input",
            r"C:\dir:stream",
            "C:\\nul\0x",
        ] {
            assert_eq!(local_path(input), Err(SOURCE));
        }
        assert!(local_path(r"C:\").is_ok());
        let scratch = Scratch::new();
        let source = scratch.source();
        let path = source.to_str().unwrap();
        let root = source.ancestors().last().unwrap();
        assert!(lock_tree(root).is_ok());
        let hash = format!("{:x}", Sha256::digest(b"inert fixture"));
        let fixtures = PINNED.map(|(name, _)| (name, hash.as_str()));
        fs::remove_file(source.join("wintun.dll")).unwrap();
        assert_eq!(install(&scratch.0, path, &fixtures), Err(SOURCE));
        fs::hard_link(source.join("Packet.dll"), source.join("wintun.dll")).unwrap();
        assert_eq!(install(&scratch.0, path, &fixtures), Err(SOURCE));
        assert_eq!(probe(&scratch.0).unwrap(), "missing");
    }

    #[test]
    fn cleanup_failed_verification_and_lost_publish_race() {
        let scratch = Scratch::new();
        let app = &scratch.0;
        let name = PINNED[0].0;
        let source = app.join("input");
        fs::write(&source, b"inert").unwrap();
        {
            let mut stage = Stage::create(app).unwrap();
            assert!(stage
                .copy(name, &mut File::open(&source).unwrap(), PINNED[0].1)
                .is_err());
        }
        assert_eq!(fs::read_dir(app).unwrap().count(), 1);
        let target = app.join("core");
        let mut stage = Stage::create(app).unwrap();
        stage
            .copy(
                name,
                &mut File::open(&source).unwrap(),
                &format!("{:x}", Sha256::digest(b"inert")),
            )
            .unwrap();
        fs::create_dir(&target).unwrap();
        assert!(stage.commit(&target).is_err());
        assert_eq!(fs::read_dir(&target).unwrap().count(), 0);
        assert_eq!(fs::read_dir(app).unwrap().count(), 2);
    }
}
