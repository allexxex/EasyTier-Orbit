//! The public Lite and portable builds share one verified ZIP. A server
//! profile can never select the repository, artifact name or signing key.
use super::{hex, payload, Result, Status, INSTALL, INVALID, NETWORK, VERSION};
use reqwest::{header, redirect::Policy, Client, Url};
use ring::signature::{UnparsedPublicKey, ED25519};
use semver::Version;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    sync::{
        atomic::{AtomicU8, Ordering},
        Arc,
    },
    time::Duration,
};
use tokio::sync::Mutex;

const API: &str = "https://api.github.com/repos/allexxex/EasyTier-Orbit/releases?per_page=20";
const BASE: &str = "https://github.com/allexxex/EasyTier-Orbit/releases/download/";
const KEY: &str = "d7a8920e5090bb19bd521d91fc4fdda6aa3c2cef8b0f54edb452abfe83cdad3b";
const MANIFEST: &str = "windows-update.json";
const MAX_ZIP: usize = 96 * 1024 * 1024;

// A Tauri exit request can terminate a blocking worker before its rollback
// completes. Only the winning side (file transaction or quit) may proceed.
const RUNNING: u8 = 0;
const SWAPPING: u8 = 1;
const EXITING: u8 = 2;
static LIFECYCLE: AtomicU8 = AtomicU8::new(RUNNING);

struct Swap<'a>(&'a AtomicU8);

impl<'a> Swap<'a> {
    fn begin(state: &'a AtomicU8) -> Result<Self> {
        state
            .compare_exchange(RUNNING, SWAPPING, Ordering::AcqRel, Ordering::Acquire)
            .map_err(|_| "update_busy")?;
        Ok(Self(state))
    }

    fn complete(self) {
        self.0.store(EXITING, Ordering::Release);
    }
}

impl Drop for Swap<'_> {
    fn drop(&mut self) {
        // Leave the process available for another try after a failed update.
        let _ = self
            .0
            .compare_exchange(SWAPPING, RUNNING, Ordering::AcqRel, Ordering::Acquire);
    }
}

fn may_exit(state: &AtomicU8) -> bool {
    !matches!(
        state.compare_exchange(RUNNING, EXITING, Ordering::AcqRel, Ordering::Acquire),
        Err(SWAPPING)
    )
}

pub(crate) fn request_exit() -> bool {
    may_exit(&LIFECYCLE)
}

#[derive(Deserialize)]
struct Row {
    tag_name: String,
    draft: bool,
    prerelease: bool,
    assets: Vec<Asset>,
}
#[derive(Deserialize)]
struct Asset {
    name: String,
    state: String,
    size: u64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    payload: String,
    signature: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Release {
    product: String,
    version: String,
    channel: String,
    archive: String,
    bytes: usize,
    sha256: String,
}
pub(super) struct Candidate {
    release: Release,
    policy: String,
    zip: Option<Arc<Vec<u8>>>,
}

fn version(raw: &str) -> Option<Version> {
    let v = Version::parse(raw).ok()?;
    (v.pre.is_empty()
        && v.build.is_empty()
        && v.to_string() == raw
        && [v.major, v.minor, v.patch].into_iter().all(|x| x <= 65535))
    .then_some(v)
}

fn archive(v: &Version) -> String {
    format!("EasyTier-Orbit-{v}-win-x64.zip")
}

fn latest(body: &[u8], preview: bool) -> Result<Option<(Version, &'static str)>> {
    let rows: Vec<Row> = serde_json::from_slice(body).map_err(|_| INVALID)?;
    if rows.len() > 20 {
        return Err(INVALID);
    }
    let current = version(VERSION).ok_or(INVALID)?;
    let mut best = None;
    for row in rows {
        if row.draft || (row.prerelease && !preview) {
            continue;
        }
        let Some(v) = row.tag_name.strip_prefix('v').and_then(version) else {
            continue;
        };
        if v <= current || !row.assets.iter().any(|a| a.name == MANIFEST) {
            continue;
        }
        for (name, max) in [(MANIFEST.to_owned(), 8192), (archive(&v), MAX_ZIP as u64)] {
            let mut assets = row.assets.iter().filter(|a| a.name == name);
            let asset = assets.next().ok_or(INVALID)?;
            if assets.next().is_some()
                || asset.state != "uploaded"
                || !(1..=max).contains(&asset.size)
            {
                return Err(INVALID);
            }
        }
        if best.as_ref().is_none_or(|(b, _)| v > *b) {
            best = Some((v, if row.prerelease { "preview" } else { "stable" }));
        }
    }
    Ok(best)
}

fn verify(data: &[u8], wanted: &Version, channel: &str, key: &[u8; 32]) -> Result<Release> {
    if data.len() > 8192 || wanted <= &version(VERSION).ok_or(INVALID)? {
        return Err(INVALID);
    }
    let envelope: Envelope = serde_json::from_slice(data).map_err(|_| INVALID)?;
    let signature = hex::<64>(&envelope.signature)?;
    UnparsedPublicKey::new(&ED25519, key)
        .verify(envelope.payload.as_bytes(), &signature)
        .map_err(|_| INVALID)?;
    let release: Release = serde_json::from_str(&envelope.payload).map_err(|_| INVALID)?;
    if release.product != "easytier-orbit-windows-x64"
        || release.version != wanted.to_string()
        || release.channel != channel
        || !matches!(channel, "stable" | "preview")
        || release.archive != archive(wanted)
        || !(1..=MAX_ZIP).contains(&release.bytes)
    {
        return Err(INVALID);
    }
    hex::<32>(&release.sha256)?;
    Ok(release)
}

fn redirect(location: &str) -> Result<Url> {
    let u = Url::parse(location).map_err(|_| INVALID)?;
    if u.as_str() != location
        || u.scheme() != "https"
        || !matches!(
            u.host_str(),
            Some("release-assets.githubusercontent.com" | "objects.githubusercontent.com")
        )
        || !u.username().is_empty()
        || u.password().is_some()
        || u.port().is_some()
        || u.fragment().is_some()
    {
        return Err(INVALID);
    }
    let token = u
        .path()
        .strip_prefix("/github-production-release-asset/1515903772/")
        .or_else(|| {
            u.path()
                .strip_prefix("/github-production-release-asset-2e65be/1515903772/")
        })
        .ok_or(INVALID)?;
    if token.is_empty() || !token.bytes().all(|c| c.is_ascii_hexdigit() || c == b'-') {
        return Err(INVALID);
    }
    Ok(u)
}

async fn get(url: &str, max: usize) -> Result<Vec<u8>> {
    let client = Client::builder()
        .https_only(true)
        .redirect(Policy::none())
        .user_agent(concat!("EasyTier-Orbit/", env!("CARGO_PKG_VERSION")))
        .referer(false)
        .connect_timeout(Duration::from_secs(12))
        .timeout(Duration::from_secs(if max > 4 * 1024 * 1024 {
            300
        } else {
            45
        }))
        .build()
        .map_err(|_| NETWORK)?;
    let request = |u: Url| client.get(u).header(header::ACCEPT_ENCODING, "identity");
    let mut response = request(Url::parse(url).map_err(|_| INVALID)?)
        .send()
        .await
        .map_err(|_| NETWORK)?;
    if url.starts_with(BASE) && response.status().is_redirection() {
        let location = response
            .headers()
            .get(header::LOCATION)
            .ok_or(INVALID)?
            .to_str()
            .map_err(|_| INVALID)?;
        response = request(redirect(location)?)
            .send()
            .await
            .map_err(|_| NETWORK)?;
    }
    if response.status() != 200 {
        return Err(NETWORK);
    }
    if response.content_length().is_some_and(|n| n > max as u64) {
        return Err(INVALID);
    }
    let mut data = Vec::new();
    while let Some(block) = response.chunk().await.map_err(|_| NETWORK)? {
        if block.len() > max - data.len() {
            return Err(INVALID);
        }
        data.extend_from_slice(&block);
    }
    Ok(data)
}

fn check_zip(data: &[u8], r: &Release) -> Result<()> {
    if data.len() != r.bytes || Sha256::digest(data)[..] != hex::<32>(&r.sha256)? {
        return Err(INVALID);
    }
    Ok(())
}

pub(super) async fn run(
    lock: &Mutex<Option<Candidate>>,
    action: &str,
    policy: &str,
    lease: Option<(super::InstallLease, tauri::AppHandle)>,
) -> Result<Status> {
    if !matches!(policy, "stable" | "preview") {
        return Err(INVALID);
    }
    let mut state = lock.try_lock().map_err(|_| "update_busy")?;
    if state.as_ref().is_some_and(|s| s.policy != policy) {
        *state = None;
    }
    match action {
        "status" => {}
        "check" => {
            let previous = state.take();
            if let Some((v, channel)) =
                latest(&get(API, 4 * 1024 * 1024).await?, policy == "preview")?
            {
                let manifest = get(&format!("{BASE}v{v}/{MANIFEST}"), 8192).await?;
                let release = verify(&manifest, &v, channel, &hex(KEY)?)?;
                let zip = previous
                    .filter(|p| {
                        p.release.version == release.version
                            && p.release.sha256 == release.sha256
                            && p.release.bytes == release.bytes
                    })
                    .and_then(|p| p.zip);
                *state = Some(Candidate {
                    release,
                    policy: policy.to_owned(),
                    zip,
                });
            }
        }
        "download" => {
            let c = state.as_mut().ok_or(INVALID)?;
            let r = &c.release;
            let zip = get(&format!("{BASE}v{}/{}", r.version, r.archive), r.bytes).await?;
            check_zip(&zip, r)?;
            c.zip = Some(Arc::new(zip));
        }
        "install" => {
            let c = state.as_ref().ok_or(INVALID)?;
            let zip = c.zip.clone().ok_or(INVALID)?;
            check_zip(&zip, &c.release)?;
            let v = c.release.version.clone();
            let (guard, app) = lease.ok_or(INSTALL)?;
            tokio::task::spawn_blocking(move || {
                // Keep both leases in this worker even if the initiating IPC is cancelled.
                let swap = Swap::begin(&LIFECYCLE)?;
                payload::install(&zip, &v)?;
                // No new connections or imports between commit and process exit.
                // The Tauri exit handler closes the session without acquiring either lease.
                static EXIT_GUARD: std::sync::OnceLock<super::InstallLease> =
                    std::sync::OnceLock::new();
                let _ = EXIT_GUARD.set(guard);
                swap.complete();
                // A closed WebView cannot cancel the hand-off to the new process.
                app.exit(0);
                Ok::<_, &'static str>(())
            })
            .await
            .map_err(|_| INSTALL)??;
        }
        _ => return Err(INVALID),
    }
    let next = state.as_ref();
    Ok(Status {
        configured: true,
        github: true,
        version: next.map(|c| c.release.version.clone()),
        ready: next.is_some_and(|c| c.zip.is_some()),
        bytes: next.map_or(0, |c| c.release.bytes as u64),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use ring::signature::{Ed25519KeyPair, KeyPair};
    use serde_json::json;

    #[test]
    fn quits_and_replacement_cannot_overlap() {
        let failed = AtomicU8::new(RUNNING);
        let swap = Swap::begin(&failed).unwrap();
        assert!(!may_exit(&failed));
        assert!(Swap::begin(&failed).is_err());
        drop(swap);
        assert!(may_exit(&failed));
        assert!(Swap::begin(&failed).is_err());

        let success = AtomicU8::new(RUNNING);
        Swap::begin(&success).unwrap().complete();
        assert!(may_exit(&success));
        assert!(may_exit(&success));
        assert!(Swap::begin(&success).is_err());
    }
    #[test]
    fn catalog_is_numeric_scoped_and_requires_both_assets() {
        let row = |v: &str, pre: bool| json!({"tag_name":format!("v{v}"),"draft":false,"prerelease":pre,"assets":[{"name":MANIFEST,"state":"uploaded","size":512},{"name":format!("EasyTier-Orbit-{v}-win-x64.zip"),"state":"uploaded","size":321}]});
        let mut list = vec![
            row("9.2.0", false),
            row("9.12.0", true),
            row(VERSION, false),
        ];
        let serialize = |rows: &Vec<_>| serde_json::to_vec(rows).unwrap();
        assert_eq!(
            latest(&serialize(&list), false)
                .unwrap()
                .unwrap()
                .0
                .to_string(),
            "9.2.0"
        );
        assert_eq!(
            latest(&serialize(&list), true)
                .unwrap()
                .unwrap()
                .0
                .to_string(),
            "9.12.0"
        );
        list[1]["assets"][1]["state"] = json!("pending");
        assert!(latest(&serialize(&list), true).is_err());
        list[1]["draft"] = json!(true);
        assert!(latest(&serialize(&list), true).is_ok());
        let base="https://release-assets.githubusercontent.com/github-production-release-asset/1515903772/ab-01?x=abc";
        assert!(redirect(base).is_ok());
        assert!(redirect(&base.replace("/1515903772/", "/1/")).is_err());
        assert!(redirect(&base.replace("https:", "http:")).is_err());
        assert!(redirect(&base.replace(".com/", ".com.fake/")).is_err());
    }

    #[test]
    fn signature_binds_product_channel_version_zip_and_hash() {
        let pair = Ed25519KeyPair::from_seed_unchecked(&[29; 32]).unwrap();
        let key = pair.public_key().as_ref().try_into().unwrap();
        let v = version("9.1.0").unwrap();
        let make = |name: &str| {
            let payload=json!({"product":"easytier-orbit-windows-x64","version":v.to_string(),"channel":"preview","archive":name,"bytes":3,"sha256":format!("{:x}",Sha256::digest(b"abc"))}).to_string();
            let signature = pair
                .sign(payload.as_bytes())
                .as_ref()
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect::<String>();
            serde_json::to_vec(&json!({"payload":payload,"signature":signature})).unwrap()
        };
        let good = make(&archive(&v));
        let r = verify(&good, &v, "preview", &key).unwrap();
        check_zip(b"abc", &r).unwrap();
        assert!(check_zip(b"abd", &r).is_err());
        assert!(verify(&good, &v, "stable", &key).is_err());
        assert!(verify(&good, &v, "preview", &hex(KEY).unwrap()).is_err());
        assert!(verify(&good, &version("9.1.1").unwrap(), "preview", &key).is_err());
        assert!(verify(&make("../oops.exe"), &v, "preview", &key).is_err());
        assert!(verify(&good, &version(VERSION).unwrap(), "preview", &key).is_err());
    }
}
