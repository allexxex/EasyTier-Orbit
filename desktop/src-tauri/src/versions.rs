//! Per-user, per-application runtime selection. The original core/ folder is
//! never rewritten. A selected build is a directory of three locked images,
//! not a path or a digest supplied by the renderer.
use crate::{
    catalog,
    engine::{self, PINNED},
    runtime,
};
use ring::rand::{SecureRandom, SystemRandom};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{self, Read, Write},
    os::windows::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
    },
    path::{Path, PathBuf},
    ptr::{null, null_mut},
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
};
use windows_sys::Win32::{
    Foundation::LocalFree,
    Security::Cryptography::{
        CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    },
    Storage::FileSystem::{
        MoveFileExW, FILE_ATTRIBUTE_REPARSE_POINT, FILE_FLAG_OPEN_REPARSE_POINT, FILE_SHARE_READ,
        MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH,
    },
};

type Result<T> = std::result::Result<T, String>;
const INVALID: &str = "core_integrity";
const WRITE: &str = "core_write";
const SOURCE: &str = "core_source";
const OLD: &str = "builtin";
const BUNDLED: &str = "bundled";
// Upstream full Windows development build, exact commit 2a1d058095a2dc265343efb611beaace529c5f2d.
pub(crate) const BUNDLED_VERSION: &str = "2.7.2-nightly.20261228";
pub(crate) const BUNDLED_CORE: &str = "5fe795afff7cca714dd34e853f218ae20bcd1c25cd41a047aaf74b9c32c42e09";
pub(crate) const BUNDLED_TUN: &str = "e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce";
const MAX_BUILDS: usize = 32;
static STORE: Mutex<()> = Mutex::new(());
static CHANGED: AtomicBool = AtomicBool::new(false);
pub fn changed() -> bool {
    CHANGED.swap(false, Ordering::AcqRel)
}

fn nonce() -> Result<String> {
    let mut token = [0; 16];
    SystemRandom::new().fill(&mut token).map_err(|_| WRITE)?;
    Ok(format!("{:032x}", u128::from_le_bytes(token)))
}
fn hex(s: &str, n: usize) -> bool {
    s.len() == n
        && s.bytes()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Build {
    id: String,
    version: String,
    hashes: [String; 3],
}
impl Build {
    fn builtin() -> Self {
        Self {
            id: OLD.into(),
            version: "2.7.2".into(),
            hashes: PINNED.map(|(_, hash)| hash.into()),
        }
    }
    fn bundled() -> Self {
        Self {
            id: BUNDLED.into(),
            version: BUNDLED_VERSION.into(),
            hashes: [BUNDLED_CORE.into(), String::new(), BUNDLED_TUN.into()],
        }
    }
    fn pins(&self) -> Vec<(&str, &str)> {
        PINNED
            .iter()
            .zip(&self.hashes)
            .filter(|(_, hash)| !hash.is_empty())
            .map(|((name, _), hash)| (*name, hash.as_str()))
            .collect()
    }
    fn summary(&self) -> Value {
        json!({"id":self.id,"version":self.version,"custom":self.version=="custom","digest":self.hashes[0]})
    }
}
#[derive(Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Index {
    active: Option<String>,
    previous: Option<String>,
    rollback: bool,
    builds: Vec<Build>,
}
impl Index {
    fn get(&self, id: &str) -> Option<Build> {
        if id == OLD {
            return Some(Build::builtin());
        }
        if id == BUNDLED {
            return Some(Build::bundled());
        }
        self.builds.iter().find(|b| b.id == id).cloned()
    }
    fn validate(&self) -> Result<()> {
        if self.builds.len() > MAX_BUILDS
            || self.builds.iter().enumerate().any(|(i, b)| {
                !hex(&b.id, 32)
                    || self.builds[..i].iter().any(|other| other.id == b.id)
                    || !hex(&b.hashes[0], 64)
                    || !hex(&b.hashes[2], 64)
                    || !(hex(&b.hashes[1], 64)
                        || (b.hashes[1].is_empty() && no_packet_version(&b.version)))
                    || (b.version != "custom" && !official_version(&b.version))
            })
            || [&self.active, &self.previous]
                .into_iter()
                .flatten()
                .any(|id| self.get(id).is_none())
            || (self.active.is_some() && self.previous == self.active)
        {
            return Err(INVALID.into());
        }
        Ok(())
    }
}
pub fn official_version(s: &str) -> bool {
    s == "2.6.4"
        || (s.len() <= 16
            && semver::Version::parse(s).is_ok_and(|v| {
                v.major == 2
                    && v.minor == 7
                    && v.patch >= 2
                    && v.pre.is_empty()
                    && v.build.is_empty()
            }))
}

pub(crate) fn no_packet_version(s: &str) -> bool {
    official_version(s)
        && semver::Version::parse(s).is_ok_and(|v| (v.major, v.minor, v.patch) > (2, 7, 2))
}

// Bind approval records to the Windows user and the installation directory.
// A portable ZIP cannot import a pre-approved custom binary by shipping JSON.
fn protect(mut data: Vec<u8>, mut context: Vec<u8>, encrypt: bool) -> Result<Vec<u8>> {
    let src = CRYPT_INTEGER_BLOB {
        cbData: data.len() as u32,
        pbData: data.as_mut_ptr(),
    };
    let entropy = CRYPT_INTEGER_BLOB {
        cbData: context.len() as u32,
        pbData: context.as_mut_ptr(),
    };
    let mut out = CRYPT_INTEGER_BLOB::default();
    // Both inputs remain live; DPAPI allocates the returned blob with LocalAlloc.
    unsafe {
        let success = if encrypt {
            CryptProtectData(
                &src,
                null(),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
        } else {
            CryptUnprotectData(
                &src,
                null_mut(),
                &entropy,
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out,
            )
        };
        if success == 0 || out.pbData.is_null() {
            return Err(if encrypt { WRITE } else { INVALID }.into());
        }
        let value = std::slice::from_raw_parts(out.pbData, out.cbData as usize).to_vec();
        LocalFree(out.pbData.cast());
        Ok(value)
    }
}
fn read_plain(path: &Path, limit: u64) -> io::Result<Vec<u8>> {
    let file = File::options()
        .read(true)
        .share_mode(FILE_SHARE_READ)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(path)?;
    let meta = file.metadata()?;
    if !meta.is_file()
        || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
        || meta.len() > limit
        || meta.len() == 0
    {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let mut bytes = Vec::with_capacity(meta.len() as usize);
    file.take(limit + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 != meta.len() {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(bytes)
}

pub struct Image {
    pub id: String,
    pub path: PathBuf,
    pub locks: Vec<File>,
}
struct Store<'a> {
    base: &'a Path,
    root: PathBuf,
    scope: Vec<u8>,
}
impl<'a> Store<'a> {
    fn new(base: &'a Path) -> Result<Self> {
        if !base.is_absolute() {
            return Err(INVALID.into());
        }
        // Windows may return a verbatim disk path for the same executable.
        let raw = base.to_str().ok_or(INVALID)?.replace('/', "\\");
        let canonical = raw.strip_prefix(r"\\?\").unwrap_or(&raw).to_lowercase();
        let scope = Sha256::digest(canonical.as_bytes());
        let user = std::env::var_os("LOCALAPPDATA").ok_or(WRITE)?;
        let root = PathBuf::from(user)
            .join("EasyTier Orbit")
            .join("Kernels")
            .join(format!("{scope:x}"));
        if !root.is_absolute() {
            return Err(WRITE.into());
        }
        Ok(Self {
            base,
            root,
            scope: scope.to_vec(),
        })
    }
    fn parents(&self, create: bool) -> Result<Vec<File>> {
        let mut handles = Vec::new();
        let parent = self.root.ancestors().nth(3).ok_or(WRITE)?;
        handles.extend(runtime::lock_tree(parent).map_err(|_| WRITE)?);
        for dir in self
            .root
            .ancestors()
            .take(3)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
        {
            if create && !dir.exists() {
                fs::create_dir(dir).map_err(|_| WRITE)?;
            }
            handles.extend(runtime::lock_tree(dir).map_err(|_| INVALID)?);
        }
        Ok(handles)
    }
    fn read(&self) -> Result<Index> {
        let result = self.read_checked();
        if result.as_ref().is_err_and(|s| s == INVALID) {
            // An unreadable index is never authority to execute any downloaded
            // or custom binary. Continue with the pinned baseline only. Keep
            // the original bytes for recovery before the next explicit save.
            return Ok(Index {
                rollback: true,
                ..Index::default()
            });
        }
        result
    }
    fn read_checked(&self) -> Result<Index> {
        let path = self.root.join("selected.dat");
        match fs::symlink_metadata(&self.root) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Index::default()),
            Err(_) => return Err(INVALID.into()),
            _ => (),
        }
        let _lock = self.parents(false)?;
        let cipher = match read_plain(&path, 65536) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Index::default()),
            Err(_) => return Err(INVALID.into()),
            Ok(b) => b,
        };
        let index: Index = serde_json::from_slice(&protect(cipher, self.scope.clone(), false)?)
            .map_err(|_| INVALID)?;
        index.validate()?;
        Ok(index)
    }
    fn save(&self, index: &Index) -> Result<()> {
        index.validate()?;
        let _lock = self.parents(true)?;
        let bytes = protect(
            serde_json::to_vec(index).map_err(|_| WRITE)?,
            self.scope.clone(),
            true,
        )?;
        let dest = self.root.join("selected.dat");
        if self.read_checked().is_err() {
            let meta = fs::symlink_metadata(&dest).map_err(|_| WRITE)?;
            if !meta.is_file() || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                return Err(WRITE.into());
            }
            let backup = self.root.join(format!("selected-{}.invalid", nonce()?));
            fs::rename(&dest, &backup).map_err(|_| WRITE)?;
        }
        let temp = self.root.join(format!(".{}.tmp", nonce()?));
        let mut handle = File::options()
            .write(true)
            .create_new(true)
            .share_mode(0)
            .open(&temp)
            .map_err(|_| WRITE)?;
        let result = handle.write_all(&bytes).and_then(|_| handle.sync_all());
        drop(handle);
        let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<_>>();
        // A crash leaves the previous complete selection or the next one.
        if result.is_err()
            || unsafe {
                MoveFileExW(
                    wide(&temp).as_ptr(),
                    wide(&dest).as_ptr(),
                    MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
                )
            } == 0
        {
            let _ = fs::remove_file(temp);
            return Err(WRITE.into());
        }
        Ok(())
    }
    fn verify(&self, b: &Build) -> Result<Image> {
        let path = if b.id == OLD {
            self.base.to_path_buf()
        } else if b.id == BUNDLED {
            self.base.parent().ok_or(INVALID)?.join("bundled-core")
        } else {
            self.root.join(&b.id)
        };
        let mut locks = runtime::lock_tree(&path).map_err(|_| INVALID)?;
        if b.id != OLD && fs::read_dir(&path).map_err(|_| INVALID)?.count() != b.pins().len() {
            return Err(INVALID.into());
        }
        locks.extend(engine::verify_pins(&path, &b.pins()).map_err(|_| INVALID)?);
        Ok(Image {
            id: b.id.clone(),
            path,
            locks,
        })
    }
    fn baseline(&self) -> Result<Image> {
        if let Some(bundle) = self.base.parent().map(|p| p.join("bundled-core")) {
            if bundle.exists() {
                return self.verify(&Build::bundled());
            }
        }
        self.verify(&Build::builtin()).map_err(|_| {
            if !self.base.exists() {
                "core_missing".into()
            } else {
                INVALID.into()
            }
        })
    }
    fn recover(&self, idx: &mut Index, failed: &str) -> Result<Image> {
        if idx.active.as_deref() != Some(failed) {
            return Err(INVALID.into());
        }
        let previous = idx
            .previous
            .as_deref()
            .and_then(|id| idx.get(id))
            .and_then(|b| self.verify(&b).ok());
        let good = match previous {
            Some(image) => image,
            None if failed == BUNDLED => self.verify(&Build::builtin())?,
            None if failed != OLD => self.baseline()?,
            None => return Err(INVALID.into()),
        };
        idx.active = Some(good.id.clone());
        idx.previous = None;
        idx.rollback = true;
        self.save(idx)?;
        CHANGED.store(true, Ordering::Release);
        Ok(good)
    }
    fn current(&self, idx: &mut Index) -> Result<Image> {
        let Some(id) = idx.active.clone() else {
            return self.baseline();
        };
        let b = idx.get(&id).ok_or(INVALID)?;
        self.verify(&b).or_else(|_| self.recover(idx, &id))
    }
    fn describe(&self, idx: &mut Index) -> Value {
        let current = self.current(idx);
        let status = match &current {
            Ok(_) => "ready",
            Err(e) if e == "core_missing" && idx.active.is_none() => "missing",
            _ => "invalid",
        };
        let mut items = Vec::new();
        if self.verify(&Build::bundled()).is_ok() {
            items.push(Build::bundled().summary());
        }
        if self.verify(&Build::builtin()).is_ok() {
            items.push(Build::builtin().summary());
        }
        items.extend(idx.builds.iter().map(Build::summary));
        json!({"status":status,"active":current.ok().map(|i|i.id),"previous":idx.previous,
               "installed":items,"rollback":idx.rollback})
    }
    fn activate(&self, idx: &mut Index, b: Build, files: Option<[Vec<u8>; 3]>) -> Result<Value> {
        let old = self.current(idx).ok().map(|i| i.id);
        if old.as_ref() == Some(&b.id) {
            return Ok(self.describe(idx));
        }
        let fresh = files.is_some();
        if let Some(files) = files {
            if idx.builds.len() >= MAX_BUILDS {
                return Err("core_limit".into());
            }
            let _lock = self.parents(true)?;
            runtime::publish_at(
                &self.root,
                &self.root.join(&b.id),
                files
                    .iter()
                    .enumerate()
                    .filter(|(i, _)| !b.hashes[*i].is_empty())
                    .map(|(_, v)| v.as_slice()),
                &b.pins(),
            )?;
        }
        let outcome = (|| {
            let checked = self.verify(&b)?;
            // No actual user network, machine identifier or credentials are used for this probe.
            if engine::probe_version(&checked.path).is_err() {
                if old.is_some() {
                    idx.rollback = true;
                    self.save(idx)?;
                    return Err("core_rollback".into());
                }
                return Err("core_start".into());
            }
            if idx.get(&b.id).is_none() {
                idx.builds.push(b.clone())
            }
            idx.active = Some(b.id.clone());
            idx.previous = old;
            idx.rollback = false;
            self.save(idx)?;
            Ok(self.describe(idx))
        })();
        if fresh && outcome.is_err() {
            self.clean(&b)
        }
        outcome
    }
}

pub fn resolve(base: &Path) -> Result<Image> {
    if cfg!(feature = "installed") {
        return engine::verify_pins(base, &PINNED)
            .map(|locks| Image {
                id: OLD.into(),
                path: base.to_owned(),
                locks,
            })
            .map_err(|e| {
                if e.kind() == io::ErrorKind::NotFound {
                    "core_missing".into()
                } else {
                    INVALID.into()
                }
            });
    }
    let _guard = STORE.lock().map_err(|_| WRITE)?;
    let store = Store::new(base)?;
    let mut idx = store.read()?;
    store.current(&mut idx)
}
pub fn failed(base: &Path, id: &str) -> Result<Image> {
    if cfg!(feature = "installed") {
        return Err("core_start".into());
    }
    let _guard = STORE.lock().map_err(|_| WRITE)?;
    let store = Store::new(base)?;
    let mut idx = store.read()?;
    if idx.active.is_none() && id == BUNDLED {
        let image = store.verify(&Build::builtin()).map_err(|_| "core_start")?;
        idx.active = Some(OLD.into());
        idx.rollback = true;
        store.save(&idx)?;
        CHANGED.store(true, Ordering::Release);
        return Ok(image);
    }
    if idx.active.as_deref() != Some(id) {
        return Err("core_start".into());
    }
    store.recover(&mut idx, id)
}
pub fn status() -> Result<Value> {
    let path = runtime::app_dir()?.join("core");
    if cfg!(feature = "installed") {
        return Ok(json!(runtime::status()?));
    }
    let _guard = STORE.lock().map_err(|_| WRITE)?;
    let store = Store::new(&path)?;
    let mut index = store.read()?;
    Ok(store.describe(&mut index))
}
pub fn select(base: &Path, id: &str, rollback: bool) -> Result<Value> {
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    let _guard = STORE.lock().map_err(|_| WRITE)?;
    let store = Store::new(base)?;
    let mut idx = store.read()?;
    if rollback && idx.previous.as_deref() != Some(id) {
        return Err("core_protected".into());
    }
    let b = idx.get(id).ok_or(INVALID)?;
    store.activate(&mut idx, b, None)
}

pub fn remove(base: &Path, id: &str) -> Result<Value> {
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    let _guard = STORE.lock().map_err(|_| WRITE)?;
    let store = Store::new(base)?;
    let mut idx = store.read()?;
    if id == OLD || id == BUNDLED || idx.previous.as_deref() == Some(id) {
        return Err("core_protected".into());
    }
    if idx.active.as_deref() == Some(id) {
        // A first install can have neither a previous build nor a baseline.
        // Only release its slot if the active files really failed verification.
        if store.current(&mut idx).is_ok() || idx.previous.is_some() {
            return Err("core_protected".into());
        }
        idx.active = None;
    }
    let build = idx.get(id).ok_or(INVALID)?;
    idx.builds.retain(|b| b.id != id);
    store.save(&idx)?;
    store.clean(&build);
    Ok(store.describe(&mut idx))
}

impl Store<'_> {
    // Only the three images this application wrote may be deleted. Preserve
    // unknown or edited files and never follow links or recurse.
    fn clean(&self, b: &Build) {
        if b.id == OLD || b.id == BUNDLED || !hex(&b.id, 32) {
            return;
        }
        let path = self.root.join(&b.id);
        let Ok(parents) = runtime::lock_tree(&path) else {
            return;
        };
        for (name, digest) in b.pins() {
            let file = path.join(name);
            if engine::verified_file(&file, digest).is_ok() {
                let _ = fs::remove_file(file);
            }
        }
        drop(parents);
        let _ = fs::remove_dir(path);
    }
}

fn pe64(bytes: &[u8], dll: bool) -> bool {
    if bytes.len() < 64 || !bytes.starts_with(b"MZ") {
        return false;
    }
    let pos = u32::from_le_bytes(bytes[60..64].try_into().unwrap()) as usize;
    let Some(header) = bytes.get(pos..pos + 26) else {
        return false;
    };
    header.starts_with(b"PE\0\0\x64\x86")
        && header[24..26] == [0x0b, 2]
        && (header[23] & 0x20 != 0) == dll
}
fn hashes(files: &[Vec<u8>; 3]) -> Result<[String; 3]> {
    if files.iter().enumerate().any(|(i, data)| {
        !(i == 1 && data.is_empty()) && (data.len() > 64 * 1024 * 1024 || !pe64(data, i != 0))
    }) {
        return Err(SOURCE.into());
    }
    Ok(files.each_ref().map(|bytes| {
        if bytes.is_empty() {
            String::new()
        } else {
            format!("{:x}", Sha256::digest(bytes))
        }
    }))
}
pub fn install(base: &Path, version: &str, files: [Vec<u8>; 3]) -> Result<Value> {
    install_checked(base, version, files, false)
}

pub fn install_auto(base: &Path, version: &str, files: [Vec<u8>; 3]) -> Result<Value> {
    install_checked(base, version, files, true)
}

fn install_checked(
    base: &Path,
    version: &str,
    files: [Vec<u8>; 3],
    automatic: bool,
) -> Result<Value> {
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    if version != "custom" && !official_version(version) {
        return Err("core_incompatible".into());
    }
    let hashes = hashes(&files)?;
    if (hashes[1].is_empty() && !no_packet_version(version))
        || (automatic && (!hashes[1].is_empty() || !no_packet_version(version)))
    {
        return Err("core_incompatible".into());
    }
    if version == "2.7.2" && hashes != Build::builtin().hashes {
        return Err("core_download_invalid".into());
    }
    let _guard = STORE.lock().map_err(|_| WRITE)?;
    let store = Store::new(base)?;
    let mut idx = store.read()?;
    if automatic {
        let active = store.current(&mut idx)?;
        let current = idx.get(&active.id).ok_or(INVALID)?;
        let old = semver::Version::parse(&current.version).map_err(|_| "core_incompatible")?;
        let new = semver::Version::parse(version).map_err(|_| "core_incompatible")?;
        if new <= old {
            return Ok(store.describe(&mut idx));
        }
    }
    let existing = idx
        .builds
        .iter()
        .find(|b| b.version == version && b.hashes == hashes && store.verify(b).is_ok())
        .cloned();
    let b = existing.unwrap_or(Build {
        id: nonce()?,
        version: version.into(),
        hashes,
    });
    let new = idx.get(&b.id).is_none();
    store.activate(&mut idx, b, new.then_some(files))
}

pub struct Preview {
    id: String,
    path: PathBuf,
    hashes: [String; 3],
}
fn custom_files(path: &Path) -> Result<[Vec<u8>; 3]> {
    let _lock = runtime::lock_tree(path).map_err(|_| SOURCE)?;
    let mut files = Vec::new();
    for (name, _) in PINNED {
        files.push(read_plain(&path.join(name), 64 * 1024 * 1024).map_err(|_| SOURCE)?);
    }
    files.try_into().map_err(|_| SOURCE.into())
}
impl Preview {
    pub fn matches(&self, id: &str) -> bool {
        self.id == id
    }
    pub fn open(dir: PathBuf) -> Result<Self> {
        runtime::local_path(dir.to_str().ok_or(SOURCE)?)?;
        Ok(Self {
            id: nonce()?,
            hashes: hashes(&custom_files(&dir)?)?,
            path: dir,
        })
    }
    pub fn view(&self) -> Value {
        json!({"id":self.id,"hashes":self.hashes})
    }
    pub fn confirm(self, base: &Path, id: &str) -> Result<Value> {
        if id != self.id {
            return Err("core_custom_changed".into());
        }
        let files = custom_files(&self.path)?;
        if hashes(&files)? != self.hashes {
            return Err("core_custom_changed".into());
        }
        install(base, "custom", files)
    }
}
#[derive(Default)]
pub struct Manager {
    pub releases: tokio::sync::Mutex<Vec<catalog::Release>>,
    pub preview: tokio::sync::Mutex<Option<Preview>>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn installation_scope_uses_one_spelling_for_the_same_windows_path() {
        let regular = Store::new(Path::new(r"C:\Orbit\core")).unwrap();
        let verbatim = Store::new(Path::new(r"\\?\C:\ORBIT\Core")).unwrap();
        let portable = Store::new(Path::new("c:/other/Orbit/core")).unwrap();
        assert_eq!(regular.root, verbatim.root);
        assert_eq!(regular.scope, verbatim.scope);
        assert_ne!(regular.scope, portable.scope);
        assert!(Store::new(Path::new("relative")).is_err());
    }

    #[test]
    fn bundled_preview_has_only_two_pinned_files() {
        let build = Build::bundled();
        assert_eq!(
            build.pins(),
            vec![
                ("easytier-core.exe", BUNDLED_CORE),
                ("wintun.dll", BUNDLED_TUN)
            ]
        );
        assert_eq!(
            Index::default().get(BUNDLED).unwrap().version,
            BUNDLED_VERSION
        );
        assert!(!no_packet_version("2.7.2"));
        assert!(no_packet_version("2.7.3"));
        assert!(!no_packet_version("2.7.3-nightly"));
    }

    #[test]
    fn approval_index_rejects_ambiguous_ids_escape_and_non_stable_versions() {
        let mut b = Build::builtin();
        b.id = "1".repeat(32);
        let mut index = Index {
            active: Some(b.id.clone()),
            previous: Some(OLD.into()),
            builds: vec![b.clone()],
            rollback: false,
        };
        assert!(index.validate().is_ok());
        index.builds.push(b.clone());
        assert!(index.validate().is_err());
        index.builds.pop();
        index.previous = index.active.clone();
        assert!(index.validate().is_err());
        index.previous = Some("2".repeat(32));
        assert!(index.validate().is_err());
        index.previous = None;
        for version in ["2.7.0", "2.7.2-beta", "2.7.3+future", "2.8.0", "latest"] {
            index.builds[0].version = version.into();
            assert!(index.validate().is_err());
        }
        index.builds[0].version = "custom".into();
        assert!(index.validate().is_ok());
        index.builds[0].hashes[0].pop();
        assert!(index.validate().is_err());
        index.builds[0] = b;
        index.builds[0].id = r"..\untrusted".into();
        index.active = Some(index.builds[0].id.clone());
        assert!(index.validate().is_err());
    }
}
