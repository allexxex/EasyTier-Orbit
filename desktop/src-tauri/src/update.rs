//! Separate trust domain for releases. No server profile, IPC payload, runtime
//! environment variable or remote redirect can choose an installer or a key.
mod payload;
mod public;
pub(crate) use payload::previous_bundles;
pub use payload::{probe, wait_for_previous};
pub(crate) use public::request_exit;
use reqwest::{redirect::Policy, Client, Url};
use ring::signature::{UnparsedPublicKey, ED25519};
use semver::Version;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    os::windows::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    process::Command,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tokio::sync::Mutex;
use windows_sys::Win32::Storage::FileSystem::{
    FILE_ATTRIBUTE_REPARSE_POINT, FILE_FLAG_OPEN_REPARSE_POINT, FILE_SHARE_READ,
};
use winreg::{enums::HKEY_LOCAL_MACHINE, RegKey};

type Result<T> = std::result::Result<T, &'static str>;
const INVALID: &str = "update_invalid";
const NETWORK: &str = "update_network";
const INSTALL: &str = "update_install";
const LIMIT: u64 = 768 * 1024 * 1024;
const VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Serialize)]
pub struct Status {
    configured: bool,
    github: bool,
    version: Option<String>,
    bytes: u64,
    ready: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    release: String,
    signature: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Release {
    product: String,
    version: String,
    bytes: u64,
    sha256: String,
    expires: u64,
}
struct Channel {
    feed: Url,
    key: [u8; 32],
}

fn hex<const N: usize>(s: &str) -> Result<[u8; N]> {
    if s.len() != N * 2 || !s.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(INVALID);
    }
    let mut value = [0; N];
    for (i, byte) in value.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&s[2 * i..2 * i + 2], 16).map_err(|_| INVALID)?;
    }
    Ok(value)
}
fn now() -> Result<u64> {
    Ok(SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| INVALID)?
        .as_secs())
}
impl Channel {
    fn parse(raw: &str, key: &str) -> Result<Self> {
        let feed = Url::parse(raw).map_err(|_| INVALID)?;
        if feed.scheme() != "https"
            || feed.host_str().is_none()
            || feed.as_str() != raw
            || !feed.username().is_empty()
            || feed.password().is_some()
            || feed.query().is_some()
            || feed.fragment().is_some()
            || !feed.path().ends_with("/latest.json")
        {
            return Err(INVALID);
        }
        Ok(Self {
            feed,
            key: hex(key)?,
        })
    }
    fn configured() -> Option<Self> {
        if !cfg!(feature = "installed") {
            return None;
        }
        Self::parse(
            option_env!("ORBIT_UPDATE_FEED")?,
            option_env!("ORBIT_UPDATE_KEY")?,
        )
        .ok()
    }
    fn verify(&self, data: &[u8], clock: u64) -> Result<Option<Release>> {
        if data.len() > 8192 {
            return Err(INVALID);
        }
        let envelope: Envelope = serde_json::from_slice(data).map_err(|_| INVALID)?;
        let sig = hex::<64>(&envelope.signature)?;
        UnparsedPublicKey::new(&ED25519, self.key)
            .verify(envelope.release.as_bytes(), &sig)
            .map_err(|_| INVALID)?;
        let r: Release = serde_json::from_str(&envelope.release).map_err(|_| INVALID)?;
        let v = Version::parse(&r.version).map_err(|_| INVALID)?;
        if r.product != "easytier-orbit-windows-x64"
            || !v.pre.is_empty()
            || !v.build.is_empty()
            || v.major > 65535
            || v.minor > 65535
            || v.patch > 65535
            || r.bytes == 0
            || r.bytes > LIMIT
            || r.expires <= clock
            || r.expires - clock > 31 * 86400
        {
            return Err(INVALID);
        }
        hex::<32>(&r.sha256)?;
        Ok((v > Version::parse(VERSION).map_err(|_| INVALID)?).then_some(r))
    }
    async fn check(&self, client: &Client) -> Result<Option<Release>> {
        let mut resp = client
            .get(self.feed.clone())
            .timeout(Duration::from_secs(12))
            .send()
            .await
            .map_err(|_| NETWORK)?;
        if resp.status() != 200 {
            return Err(NETWORK);
        }
        let mut data = Vec::new();
        while let Some(block) = resp.chunk().await.map_err(|_| NETWORK)? {
            if data.len() + block.len() > 8192 {
                return Err(INVALID);
            }
            data.extend_from_slice(&block);
        }
        self.verify(&data, now()?)
    }
}

fn plain_directory(path: &Path) -> bool {
    fs::symlink_metadata(path)
        .is_ok_and(|m| m.is_dir() && m.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0)
}
// Keep privileged setup away from user-writable download folders and from
// the installation tree that will be exchanged during the upgrade.
fn staging() -> Result<PathBuf> {
    let root: String = RegKey::predef(HKEY_LOCAL_MACHINE)
        .open_subkey(r"SOFTWARE\Microsoft\Windows\CurrentVersion")
        .and_then(|k| k.get_value("ProgramFilesDir"))
        .map_err(|_| INSTALL)?;
    let root = PathBuf::from(root);
    let app = root.join("EasyTier Orbit");
    if !root.is_absolute()
        || !plain_directory(&root)
        || !plain_directory(&app)
        || std::env::current_exe().map_err(|_| INSTALL)? != app.join("easytier-orbit.exe")
    {
        return Err(INSTALL);
    }
    let stage = root.join("EasyTier Orbit Updates");
    match fs::create_dir(&stage) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
        Err(_) => return Err(INSTALL),
    }
    if !plain_directory(&stage) {
        return Err(INSTALL);
    }
    Ok(stage)
}

impl Release {
    fn setup(&self) -> String {
        format!("EasyTier-Orbit-{}-Setup-x64.exe", self.version)
    }
    fn locked(&self, path: &Path) -> Result<File> {
        let mut file = OpenOptions::new()
            .read(true)
            .share_mode(FILE_SHARE_READ)
            .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
            .open(path)
            .map_err(|_| INSTALL)?;
        let meta = file.metadata().map_err(|_| INSTALL)?;
        if !meta.is_file()
            || meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
            || meta.len() != self.bytes
        {
            return Err(INVALID);
        }
        let mut hash = Sha256::new();
        let mut buf = [0u8; 65536];
        loop {
            let n = file.read(&mut buf).map_err(|_| INSTALL)?;
            if n == 0 {
                break;
            }
            hash.update(&buf[..n]);
        }
        if hash.finalize()[..] != hex::<32>(&self.sha256)? {
            return Err(INVALID);
        }
        Ok(file)
    }
    async fn fetch(&self, client: &Client, channel: &Channel) -> Result<()> {
        if self.expires <= now()? {
            return Err(INVALID);
        }
        let dir = staging()?;
        let path = dir.join(self.setup());
        if path.try_exists().map_err(|_| INSTALL)? {
            self.locked(&path)?;
            return Ok(());
        }
        let url = channel.feed.join(&self.setup()).map_err(|_| INVALID)?;
        let mut resp = client.get(url).send().await.map_err(|_| NETWORK)?;
        if resp.status() != 200 {
            return Err(NETWORK);
        }
        if resp.content_length().is_some_and(|n| n != self.bytes) {
            return Err(INVALID);
        }
        let temp = path.with_extension(format!("{}.part", std::process::id()));
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .share_mode(0)
            .open(&temp)
            .map_err(|_| INSTALL)?;
        let result = async {
            let mut hash = Sha256::new();
            let mut total = 0u64;
            while let Some(block) = resp.chunk().await.map_err(|_| NETWORK)? {
                total += block.len() as u64;
                if total > self.bytes {
                    return Err(INVALID);
                }
                hash.update(&block);
                file.write_all(&block).map_err(|_| INSTALL)?;
            }
            if total != self.bytes
                || hash.finalize()[..] != hex::<32>(&self.sha256)?
                || self.expires <= now()?
            {
                return Err(INVALID);
            }
            file.sync_all().map_err(|_| INSTALL)?;
            drop(file);
            fs::rename(&temp, &path).map_err(|_| INSTALL)
        }
        .await;
        if result.is_err() {
            let _ = fs::remove_file(&temp);
        }
        result
    }
    fn install(&self) -> Result<()> {
        if self.expires <= now()? {
            return Err(INVALID);
        }
        let dir = staging()?;
        let path = dir.join(self.setup());
        let _locked = self.locked(&path)?;
        Command::new(&path)
            .current_dir(dir)
            .arg("/ORBITUPDATE")
            .spawn()
            .map_err(|_| INSTALL)?;
        Ok(())
    }
}

type InstallLease = (
    tokio::sync::MutexGuard<'static, ()>,
    tokio::sync::OwnedRwLockWriteGuard<()>,
);

#[derive(Default)]
pub struct Updater(
    Mutex<Option<(Release, bool)>>,
    Mutex<Option<public::Candidate>>,
);
impl Updater {
    pub async fn run(
        &self,
        action: &str,
        channel: &str,
        lease: Option<(InstallLease, tauri::AppHandle)>,
    ) -> Result<Status> {
        if !cfg!(feature = "installed") {
            return public::run(&self.1, action, channel, lease).await;
        }
        let channel = Channel::configured();
        let mut state = self.0.try_lock().map_err(|_| "update_busy")?;
        if state
            .as_ref()
            .is_some_and(|(r, _)| now().map_or(true, |t| r.expires <= t))
        {
            *state = None
        }
        if action != "status" {
            let channel = channel.as_ref().ok_or("update_disabled")?;
            let client = Client::builder()
                .https_only(true)
                .no_proxy()
                .redirect(Policy::none())
                .timeout(Duration::from_secs(900))
                .connect_timeout(Duration::from_secs(8))
                .build()
                .map_err(|_| NETWORK)?;
            match action {
                "check" => {
                    let next = channel.check(&client).await?;
                    let ready = matches!((&*state,&next),(Some((old,true)),Some(new)) if old.sha256==new.sha256 && old.version==new.version && old.bytes==new.bytes);
                    *state = next.map(|r| (r, ready));
                }
                "download" => {
                    let (r, ready) = state.as_mut().ok_or(INVALID)?;
                    *ready = false;
                    r.fetch(&client, channel).await?;
                    *ready = true;
                }
                "install" => {
                    let (r, true) = state.as_ref().ok_or(INVALID)? else {
                        return Err(INVALID);
                    };
                    r.install()?;
                }
                _ => return Err(INVALID),
            }
        }
        let next = state.as_ref();
        Ok(Status {
            configured: channel.is_some(),
            github: false,
            version: next.map(|(r, _)| r.version.clone()),
            ready: next.is_some_and(|(_, ready)| *ready),
            bytes: next.map_or(0, |(r, _)| r.bytes),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ring::signature::{Ed25519KeyPair, KeyPair};
    use serde_json::json;
    const URL: &str = "https://updates.example.test/win/latest.json";
    #[test]
    fn channel_has_no_credentials_redirect_input_or_plain_http() {
        for u in [
            "http://example.test/latest.json",
            concat!("https://", "a:b@example.test/latest.json"),
            "https://example.test/latest.json?q",
            "https://example.test/latest.json#frag",
        ] {
            assert!(Channel::parse(u, &"ab".repeat(32)).is_err());
        }
        assert!(Channel::parse(URL, "bad").is_err());
    }
    #[test]
    fn only_signed_fresh_stable_windows_upgrades() {
        // An in-memory test fixture, never used as a release signing identity.
        let test = Ed25519KeyPair::from_seed_unchecked(&[42; 32]).unwrap();
        let channel = Channel {
            feed: Url::parse(URL).unwrap(),
            key: test.public_key().as_ref().try_into().unwrap(),
        };
        let signed = |v: &str, size: u64| {
            let release=json!({"version":v,"product":"easytier-orbit-windows-x64","sha256":"af".repeat(32),"bytes":size,"expires":1010}).to_string();
            let signature = test
                .sign(release.as_bytes())
                .as_ref()
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect::<String>();
            serde_json::to_vec(&json!({"release":release,"signature":signature})).unwrap()
        };
        let good = signed("9.0.0", 100);
        assert!(channel.verify(&good, 1000).unwrap().is_some());
        assert!(channel
            .verify(&signed(VERSION, 100), 1000)
            .unwrap()
            .is_none());
        assert!(channel
            .verify(&signed("0.1.0", 100), 1000)
            .unwrap()
            .is_none());
        for bad in ["1.2.3-beta", "1.2.3+build", "../../x", "1.2.3/other"] {
            assert!(channel.verify(&signed(bad, 100), 1000).is_err())
        }
        assert!(channel.verify(&signed("9.0.0", LIMIT + 1), 1000).is_err());
        assert!(channel.verify(&good, 1010).is_err());
        let mut changed = String::from_utf8(good).unwrap();
        changed = changed.replace("9.0.0", "9.0.1");
        assert!(channel.verify(changed.as_bytes(), 1000).is_err());
    }
    #[test]
    fn cached_file_rechecked_while_locked() {
        let bytes = b"fixture";
        let p = std::env::temp_dir().join(format!(
            "orbit-test-{}-{}.bin",
            std::process::id(),
            now().unwrap()
        ));
        let mut f = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&p)
            .unwrap();
        f.write_all(bytes).unwrap();
        drop(f);
        let r = Release {
            product: String::new(),
            version: "9.0.0".into(),
            bytes: bytes.len() as u64,
            sha256: format!("{:x}", Sha256::digest(bytes)),
            expires: 1,
        };
        let lock = r.locked(&p).unwrap();
        assert!(OpenOptions::new().write(true).open(&p).is_err());
        drop(lock);
        fs::write(&p, b"changed").unwrap();
        assert!(r.locked(&p).is_err());
        fs::remove_file(p).unwrap();
    }
}
