//! Independent Windows core updates. The renderer selects a version from a
//! server-side snapshot. No download URL, digest or archive path comes from IPC.
use flate2::{Crc, Decompress, FlushDecompress, Status};
use reqwest::{header, redirect::Policy, Client, StatusCode, Url};
use ring::signature::{UnparsedPublicKey, ED25519};
use semver::Version;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const API: &str = "https://api.github.com/repos/EasyTier/EasyTier/releases?per_page=20";
const BASE: &str = "https://github.com/EasyTier/EasyTier/releases/download/";
const CDN: &str =
    "https://release-assets.githubusercontent.com/github-production-release-asset/698328708/";
const ROOT: &str = "easytier-windows-x86_64/";
const FILES: [&str; 3] = ["easytier-core.exe", "Packet.dll", "wintun.dll"];
const MAX_LIST: usize = 4 * 1024 * 1024;
const MAX_ZIP: usize = 96 * 1024 * 1024;
const INVALID: &str = "core_download_invalid";
const NETWORK: &str = "core_download_network";
type Result<T> = std::result::Result<T, String>;

#[derive(Debug, Clone, Serialize)]
pub struct Release {
    pub version: String,
    pub digest: String,
    pub size: u64,
    pub compatible: bool,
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
    browser_download_url: String,
    digest: Option<String>,
    size: u64,
}

fn stable(raw: &str) -> Option<Version> {
    let v = Version::parse(raw).ok()?;
    (v.pre.is_empty() && v.build.is_empty() && v.to_string() == raw).then_some(v)
}

fn compatible(v: &Version) -> bool {
    matches!((v.major, v.minor, v.patch), (2, 6, 4) | (2, 7, 2..))
}

fn filename(version: &str) -> String {
    format!("easytier-windows-x86_64-v{version}.zip")
}

fn asset_url(version: &str) -> String {
    format!("{BASE}v{version}/{}", filename(version))
}

fn valid_asset(r: &Release) -> bool {
    // Do not accept a repack of either verified baseline. Newer compatible
    // versions must have GitHub's SHA-256, obtained directly over HTTPS.
    let digest = match r.version.as_str() {
        "2.6.4" => "27af91e270e554709b048bd32327fefd2dfce5062ae1e8701af7550c6f525f84",
        "2.7.2" => "db80fa6721df18cd2a11df9a9ee5061fc39d6ce2ffca005f213eb2b5d9c8bc95",
        _ => &r.digest,
    };
    r.digest == digest
        && digest.len() == 64
        && digest
            .bytes()
            .all(|b| matches!(b,b'0'..=b'9' | b'a'..=b'f'))
        && (1..=MAX_ZIP as u64).contains(&r.size)
}

pub(crate) fn parse(bytes: &[u8]) -> Result<Vec<Release>> {
    if bytes.len() > MAX_LIST {
        return Err(INVALID.into());
    }
    let rows: Vec<Row> = serde_json::from_slice(bytes).map_err(|_| INVALID)?;
    let mut releases = BTreeMap::new();
    for row in rows {
        if row.draft || row.prerelease {
            continue;
        }
        let Some(v) = row.tag_name.strip_prefix('v').and_then(stable) else {
            continue;
        };
        let version = v.to_string();
        let name = filename(&version);
        let mut matching = row.assets.into_iter().filter(|a| a.name == name);
        let Some(asset) = matching.next() else {
            continue;
        };
        let Some(digest) = asset
            .digest
            .as_deref()
            .and_then(|s| s.strip_prefix("sha256:"))
        else {
            // Old releases predate GitHub's digest field.
            continue;
        };
        if matching.next().is_some()
            || asset.state != "uploaded"
            || asset.browser_download_url != asset_url(&version)
        {
            return Err(INVALID.into());
        }
        let entry = Release {
            version,
            digest: digest.to_owned(),
            size: asset.size,
            compatible: compatible(&v),
        };
        if !valid_asset(&entry) || releases.insert(v, entry).is_some() {
            return Err(INVALID.into());
        }
    }
    if releases.is_empty() {
        return Err(INVALID.into());
    }
    Ok(releases.into_values().rev().collect())
}

fn redirect(raw: &str) -> Result<Url> {
    let url = Url::parse(raw).map_err(|_| INVALID)?;
    let token = raw
        .strip_prefix(CDN)
        .and_then(|s| s.split('?').next())
        .ok_or(INVALID)?;
    if url.as_str() != raw
        || url.fragment().is_some()
        || token.is_empty()
        || !token.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-')
    {
        return Err(INVALID.into());
    }
    Ok(url)
}

async fn get(url: &str, exact_size: Option<usize>) -> Result<Vec<u8>> {
    let client = Client::builder()
        .https_only(true)
        .redirect(Policy::none())
        .referer(false)
        .user_agent(concat!("EasyTier-Orbit/", env!("CARGO_PKG_VERSION")))
        .connect_timeout(Duration::from_secs(12))
        .read_timeout(Duration::from_secs(30))
        .build()
        .map_err(|_| NETWORK)?;
    let request = |u: Url| client.get(u).header(header::ACCEPT_ENCODING, "identity");
    let mut response = request(Url::parse(url).map_err(|_| INVALID)?)
        .send()
        .await
        .map_err(|_| NETWORK)?;
    // GitHub's asset URL can redirect once, only into this repository's CDN
    // namespace. The catalog endpoint must never redirect.
    if exact_size.is_some() && url.starts_with(BASE) && response.status().is_redirection() {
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
    if response.status().is_redirection() {
        return Err(INVALID.into());
    }
    if response.status() != StatusCode::OK {
        return Err(NETWORK.into());
    }
    let bound = exact_size.unwrap_or(MAX_LIST);
    if response
        .content_length()
        .is_some_and(|n| n > bound as u64 || exact_size.is_some() && n != bound as u64)
    {
        return Err(INVALID.into());
    }
    let mut bytes = Vec::with_capacity(bound);
    while let Some(chunk) = response.chunk().await.map_err(|_| NETWORK)? {
        if chunk.len() > bound - bytes.len() {
            return Err(INVALID.into());
        }
        bytes.extend_from_slice(&chunk);
    }
    if exact_size.is_some_and(|n| bytes.len() != n) {
        return Err(INVALID.into());
    }
    Ok(bytes)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SignedFeed {
    payload: String,
    signature: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MirrorPayload {
    product: String,
    expires: u64,
    releases: Vec<MirrorRelease>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MirrorRelease {
    version: String,
    digest: String,
    size: u64,
}
struct Mirror {
    feed: Url,
    key: [u8; 32],
}
fn hex_bytes<const N: usize>(s: &str) -> Result<[u8; N]> {
    if s.len() != N * 2
        || !s
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    {
        return Err(INVALID.into());
    }
    let mut out = [0; N];
    for (i, b) in out.iter_mut().enumerate() {
        *b = u8::from_str_radix(&s[i * 2..i * 2 + 2], 16).map_err(|_| INVALID)?;
    }
    Ok(out)
}
impl Mirror {
    fn new(raw: &str, key: &str) -> Result<Self> {
        let url = Url::parse(raw).map_err(|_| INVALID)?;
        if url.as_str() != raw
            || url.scheme() != "https"
            || url.host_str().is_none()
            || !url.username().is_empty()
            || url.password().is_some()
            || url.query().is_some()
            || url.fragment().is_some()
            || !url.path().ends_with("/latest.json")
        {
            return Err(INVALID.into());
        }
        Ok(Self {
            feed: url,
            key: hex_bytes(key)?,
        })
    }
    fn configured() -> Result<Option<Self>> {
        match (
            option_env!("ORBIT_CORE_FEED"),
            option_env!("ORBIT_CORE_KEY"),
        ) {
            (None, None) => Ok(None),
            (Some(raw), Some(key)) => Self::new(raw, key).map(Some),
            _ => Err(INVALID.into()),
        }
    }
    fn verify(&self, data: &[u8], now: u64) -> Result<Vec<Release>> {
        if data.len() > 65536 {
            return Err(INVALID.into());
        }
        let signed: SignedFeed = serde_json::from_slice(data).map_err(|_| INVALID)?;
        let sig = hex_bytes::<64>(&signed.signature)?;
        UnparsedPublicKey::new(&ED25519, self.key)
            .verify(signed.payload.as_bytes(), &sig)
            .map_err(|_| INVALID)?;
        let p: MirrorPayload = serde_json::from_str(&signed.payload).map_err(|_| INVALID)?;
        if p.product != "easytier-orbit-core-windows-x64"
            || p.expires <= now
            || p.expires - now > 31 * 86400
            || p.releases.len() > 32
        {
            return Err(INVALID.into());
        }
        let mut results = BTreeMap::new();
        for r in p.releases {
            let v = stable(&r.version).ok_or(INVALID)?;
            if !crate::versions::no_packet_version(&r.version) {
                return Err(INVALID.into());
            }
            let release = Release {
                version: r.version,
                digest: r.digest,
                size: r.size,
                compatible: true,
            };
            if !valid_asset(&release) || results.insert(v, release).is_some() {
                return Err(INVALID.into());
            }
        }
        Ok(results.into_values().rev().collect())
    }
    fn asset(&self, version: &str) -> Result<Url> {
        self.feed
            .join(&filename(version))
            .map_err(|_| INVALID.into())
    }
    async fn list(&self) -> Result<Vec<Release>> {
        let bytes = tokio::time::timeout(Duration::from_secs(35), get(self.feed.as_str(), None))
            .await
            .map_err(|_| NETWORK)??;
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| INVALID)?
            .as_secs();
        self.verify(&bytes, now)
    }
}
pub async fn fetch() -> Result<Vec<Release>> {
    if let Some(mirror) = Mirror::configured()? {
        match mirror.list().await {
            Ok(r) => return Ok(r),
            Err(e) if e == NETWORK => {}
            Err(e) => return Err(e),
        }
    }
    let data = tokio::time::timeout(Duration::from_secs(35), get(API, None))
        .await
        .map_err(|_| NETWORK)??;
    parse(&data)
}

fn check_choice(r: &Release) -> Result<()> {
    if !r.compatible || !stable(&r.version).is_some_and(|v| compatible(&v)) || !valid_asset(r) {
        return Err(INVALID.into());
    }
    Ok(())
}

pub async fn download(release: &Release) -> Result<[Vec<u8>; 3]> {
    check_choice(release)?;
    let release = release.clone();
    let mut cached = None;
    if crate::versions::no_packet_version(&release.version) {
        if let Some(mirror) = Mirror::configured()? {
            let url = mirror.asset(&release.version)?;
            match tokio::time::timeout(
                Duration::from_secs(150),
                get(url.as_str(), Some(release.size as usize)),
            )
            .await
            {
                Ok(Ok(data)) => cached = Some(data),
                Ok(Err(e)) if e != NETWORK => return Err(e),
                _ => {}
            }
        }
    }
    let bytes = match cached {
        Some(data) => data,
        None => tokio::time::timeout(
            Duration::from_secs(150),
            get(&asset_url(&release.version), Some(release.size as usize)),
        )
        .await
        .map_err(|_| NETWORK)??,
    };
    tokio::task::spawn_blocking(move || unpack(&bytes, &release))
        .await
        .map_err(|_| INVALID)?
}

// Narrow ZIP32 reader for the official zip(1) layout. All slices start with a
// checked fixed-length header. No member name ever becomes a filesystem path.
fn take<'a>(src: &mut &'a [u8], n: usize) -> Result<&'a [u8]> {
    let (head, tail) = src.split_at_checked(n).ok_or(INVALID)?;
    *src = tail;
    Ok(head)
}
fn word(h: &[u8], i: usize) -> usize {
    u16::from_le_bytes([h[i], h[i + 1]]) as usize
}
fn dword(h: &[u8], i: usize) -> usize {
    u32::from_le_bytes([h[i], h[i + 1], h[i + 2], h[i + 3]]) as usize
}

fn decode(input: &[u8], central: &[u8], index: usize) -> Result<Vec<u8>> {
    let size = dword(central, 24);
    let max = if index == 0 {
        64 * 1024 * 1024
    } else {
        4 * 1024 * 1024
    };
    if !(64..=max).contains(&size) {
        return Err(INVALID.into());
    }
    let mut bytes = Vec::with_capacity(size + 1);
    let mut decoder = Decompress::new(false);
    if decoder
        .decompress_vec(input, &mut bytes, FlushDecompress::Finish)
        .map_err(|_| INVALID)?
        != Status::StreamEnd
        || bytes.len() != size
        || decoder.total_in() != input.len() as u64
    {
        return Err(INVALID.into());
    }
    let mut crc = Crc::new();
    crc.update(&bytes);
    let pe = bytes
        .get(dword(&bytes, 60)..)
        .and_then(|s| s.get(..26))
        .ok_or(INVALID)?;
    if crc.sum() as usize != dword(central, 16)
        || &bytes[..2] != b"MZ"
        || &pe[..4] != b"PE\0\0"
        || word(pe, 4) != 0x8664
        || word(pe, 24) != 0x20b
        || (word(pe, 22) & 0x2000 != 0) != (index != 0)
    {
        return Err(INVALID.into());
    }
    Ok(bytes)
}

// Shared bounded ZIP32 structural checks for both release formats. The
// caller maps byte-string names to its own fixed list of allowed files.
pub(crate) fn visit_zip(
    bytes: &[u8],
    mut visit: impl FnMut(&[u8], &[u8], &[u8]) -> Result<()>,
) -> Result<()> {
    if bytes.len() < 22 {
        return Err(INVALID.into());
    }
    let (body, end) = bytes.split_at(bytes.len() - 22);
    let entries = word(end, 10);
    if &end[..8] != b"PK\x05\x06\0\0\0\0"
        || word(end, 20) != 0
        || word(end, 8) != entries
        || !(3..=128).contains(&entries)
    {
        return Err(INVALID.into());
    }
    let (mut local, mut directory) = body.split_at_checked(dword(end, 16)).ok_or(INVALID)?;
    if directory.len() != dword(end, 12) {
        return Err(INVALID.into());
    }
    for _ in 0..entries {
        let h = take(&mut directory, 46)?;
        let offset = dword(end, 16) - local.len();
        let l = take(&mut local, 30)?;
        // Contiguous records in central-directory order. No encryption,
        // deferred sizes, multi-disk entries, links, or ZIP64 sentinels.
        if &h[..4] != b"PK\x01\x02"
            || &l[..4] != b"PK\x03\x04"
            || h[6..30] != l[4..28]
            || word(h, 8) & !0x800 != 0
            || word(h, 34) != 0
            || dword(h, 42) != offset
        {
            return Err(INVALID.into());
        }
        let name = take(&mut directory, word(h, 28))?;
        take(&mut directory, word(h, 30) + word(h, 32))?;
        if take(&mut local, word(l, 26))? != name {
            return Err(INVALID.into());
        }
        take(&mut local, word(l, 28))?;
        let packed = take(&mut local, dword(h, 20))?;
        visit(name, packed, h)?;
    }
    if !directory.is_empty() || !local.is_empty() {
        return Err(INVALID.into());
    }
    Ok(())
}

pub(crate) fn unpack(bytes: &[u8], release: &Release) -> Result<[Vec<u8>; 3]> {
    check_choice(release)?;
    if bytes.len() as u64 != release.size
        || bytes.len() < 22
        || format!("{:x}", Sha256::digest(bytes)) != release.digest
    {
        return Err(INVALID.into());
    }
    let mut out = [Vec::new(), Vec::new(), Vec::new()];
    visit_zip(bytes, |name, packed, h| {
        let leaf = name.strip_prefix(ROOT.as_bytes()).ok_or(INVALID)?;
        if leaf.is_empty() && packed.is_empty() && dword(h, 24) == 0 {
            return Ok(());
        }
        if !leaf
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(b))
            || leaf.ends_with(b".")
            || !matches!(word(h, 40) & 0xf000, 0 | 0x8000)
            || word(h, 38) & 0x410 != 0
        {
            return Err(INVALID.into());
        }
        let Some(i) = FILES
            .iter()
            .position(|f| leaf.eq_ignore_ascii_case(f.as_bytes()))
        else {
            return Ok(());
        };
        if leaf != FILES[i].as_bytes() || !out[i].is_empty() || word(h, 10) != 8 {
            return Err(INVALID.into());
        }
        out[i] = decode(packed, h, i)?;
        Ok(())
    })?;
    if out[0].is_empty()
        || out[2].is_empty()
        || (out[1].is_empty() && !crate::versions::no_packet_version(&release.version))
    {
        return Err(INVALID.into());
    }
    Ok(out)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use serde_json::json;
    use std::{fs, io::Write, path::PathBuf};

    #[test]
    fn signed_mirror_requires_correct_signature_and_fresh_stable_metadata() {
        use ring::{
            rand::SystemRandom,
            signature::{Ed25519KeyPair, KeyPair},
        };
        fn hex(bytes: &[u8]) -> String {
            bytes
                .iter()
                .map(|b| format!("{:02x}", b))
                .collect::<Vec<_>>()
                .join("")
        }
        let rng = SystemRandom::new();
        let key = Ed25519KeyPair::generate_pkcs8(&rng).unwrap();
        let key = Ed25519KeyPair::from_pkcs8(key.as_ref()).unwrap();
        let pubkey = hex(key.public_key().as_ref());
        let feed = Mirror::new("https://example.com/core/latest.json", &pubkey).unwrap();
        assert!(Mirror::new("http://example.com/core/latest.json", &pubkey).is_err());
        assert!(Mirror::new("https://example.com/core/latest.json?other=true", &pubkey).is_err());
        let signed = |payload: serde_json::Value| {
            let payload = payload.to_string();
            let signature = hex(key.sign(payload.as_bytes()).as_ref());
            serde_json::to_vec(&json!({"payload":payload,"signature":signature})).unwrap()
        };
        let now = 1000;
        let payload = json!({"product":"easytier-orbit-core-windows-x64","expires":now+1000,
            "releases":[{"version":"2.7.3","digest":"a".repeat(64),"size":4096}]});
        let data = signed(payload.clone());
        assert_eq!(feed.verify(&data, now).unwrap()[0].version, "2.7.3");
        assert_eq!(
            feed.asset("2.7.3").unwrap().as_str(),
            "https://example.com/core/easytier-windows-x86_64-v2.7.3.zip"
        );
        assert!(feed.verify(&data, now + 1000).is_err());
        let mut tampered: serde_json::Value = serde_json::from_slice(&data).unwrap();
        tampered["payload"] = json!(payload.to_string().replace("4096", "4097"));
        assert!(feed
            .verify(&serde_json::to_vec(&tampered).unwrap(), now)
            .is_err());
        let mut old = payload.clone();
        old["releases"][0]["version"] = json!("2.7.2");
        assert!(feed.verify(&signed(old), now).is_err());
        let mut future = payload.clone();
        future["expires"] = json!(now + 32 * 86400);
        assert!(feed.verify(&signed(future), now).is_err());
    }

    fn row(v: &str) -> serde_json::Value {
        json!({"tag_name":format!("v{v}"),"draft":false,"prerelease":false,
            "assets":[{"name":filename(v),"size":4096,"state":"uploaded","digest":format!("sha256:{}","a".repeat(64)),"browser_download_url":asset_url(v)}]})
    }

    #[test]
    fn official_stable_numeric_order_and_manual_compatibility() {
        let mut pre = row("2.7.11");
        pre["prerelease"] = json!(true);
        let mut draft = row("3.0.0");
        draft["draft"] = json!(true);
        let body = json!([
            pre,
            draft,
            row("nightly"),
            row("2.7.12-rc.1"),
            row("2.7.12+build"),
            row("2.7.3"),
            row("2.7.10"),
            row("2.8.0")
        ]);
        let releases = parse(body.to_string().as_bytes()).unwrap();
        assert_eq!(
            releases
                .iter()
                .map(|r| (r.version.as_str(), r.compatible))
                .collect::<Vec<_>>(),
            [("2.8.0", false), ("2.7.10", true), ("2.7.3", true)]
        );
        let mut unsafe_release = releases[0].clone();
        unsafe_release.compatible = true;
        assert!(check_choice(&unsafe_release).is_err());
    }

    #[test]
    fn malformed_manifests_and_overridden_pins_are_blocked() {
        for (field, value) in [
            (
                "browser_download_url",
                json!("https://other.example.test/asset"),
            ),
            ("name", json!("other.zip")),
            ("state", json!("pending")),
            ("size", json!(0)),
            ("size", json!(MAX_ZIP + 1)),
            ("digest", json!(null)),
            ("digest", json!("sha256:bogus")),
        ] {
            let mut r = row("2.7.3");
            r["assets"][0][field] = value;
            assert!(parse(json!([r]).to_string().as_bytes()).is_err());
        }
        for rows in [
            json!([row("2.7.2")]),
            json!([row("2.6.4")]),
            json!([row("2.7.4"), row("2.7.4")]),
        ] {
            assert!(parse(rows.to_string().as_bytes()).is_err());
        }
        assert!(parse(&vec![b' '; MAX_LIST + 1]).is_err());
    }

    #[test]
    fn only_the_exact_repository_cdn_can_redirect() {
        let good = format!("{CDN}aa0b-0123?example=1");
        assert!(redirect(&good).is_ok());
        for bad in [
            good.replace("https:", "http:"),
            good.replace("698328708", "11"),
            good.replace(".com/", ".com.example.test/"),
            good.replace("aa0b-", "../"),
            good.replace("aa0b-", "%2e%2e/"),
            good.replace("https://", "https://user@"),
            format!("{good}#frag"),
        ] {
            assert!(redirect(&bad).is_err());
        }
    }

    fn mock_zip(names: &[&str]) -> Vec<u8> {
        fixture_zip(ROOT, names)
    }
    pub(crate) fn fixture_zip(root: &str, names: &[&str]) -> Vec<u8> {
        let mut local = Vec::new();
        let mut central = Vec::new();
        for &leaf in names {
            let mut pe = [0u8; 128];
            pe[..2].copy_from_slice(b"MZ");
            pe[60] = 64;
            pe[64..70].copy_from_slice(b"PE\0\0\x64\x86");
            if leaf.ends_with(".dll") {
                pe[87] = 0x20;
            }
            pe[88..90].copy_from_slice(b"\x0b\x02");
            let mut crc = Crc::new();
            crc.update(&pe);
            let mut writer =
                flate2::write::DeflateEncoder::new(Vec::new(), flate2::Compression::default());
            writer.write_all(&pe).unwrap();
            let data = writer.finish().unwrap();
            let name = format!("{root}{leaf}");
            let mut h = [0; 30];
            h[..4].copy_from_slice(b"PK\x03\x04");
            h[8] = 8;
            h[14..18].copy_from_slice(&crc.sum().to_le_bytes());
            h[18..22].copy_from_slice(&(data.len() as u32).to_le_bytes());
            h[22] = 128;
            h[26] = name.len() as u8;
            let mut c = [0; 46];
            c[..4].copy_from_slice(b"PK\x01\x02");
            c[6..30].copy_from_slice(&h[4..28]);
            c[42..46].copy_from_slice(&(local.len() as u32).to_le_bytes());
            local.extend_from_slice(&h);
            local.extend_from_slice(name.as_bytes());
            local.extend_from_slice(&data);
            central.extend_from_slice(&c);
            central.extend_from_slice(name.as_bytes());
        }
        let mut end = [0u8; 22];
        end[..4].copy_from_slice(b"PK\x05\x06");
        end[8] = names.len() as u8;
        end[10] = end[8];
        end[12..16].copy_from_slice(&(central.len() as u32).to_le_bytes());
        end[16..20].copy_from_slice(&(local.len() as u32).to_le_bytes());
        local.extend_from_slice(&central);
        local.extend_from_slice(&end);
        local
    }

    #[test]
    fn strict_members_bounds_crc_and_whole_archive_integrity() {
        fn metadata(data: &[u8]) -> Release {
            Release {
                version: "2.7.3".into(),
                size: data.len() as u64,
                digest: format!("{:x}", Sha256::digest(data)),
                compatible: true,
            }
        }
        let blob = mock_zip(&FILES);
        assert_eq!(
            unpack(&blob, &metadata(&blob)).unwrap().map(|b| b.len()),
            [128; 3]
        );
        for name in ["../bad", "other/file", "wintun.dll", "PACKET.DLL"] {
            let mut members = FILES.to_vec();
            members.push(name);
            let zip = mock_zip(&members);
            assert!(unpack(&zip, &metadata(&zip)).is_err());
        }
        let central = dword(&blob, blob.len() - 6);
        for (i, j) in [(6, 8), (8, 10), (14, 16), (22, 24), (26, 28)] {
            let mut zip = blob.clone();
            zip[i] ^= 1;
            zip[central + j] ^= 1;
            assert!(unpack(&zip, &metadata(&zip)).is_err());
        }
        for n in [0, 21, 30, central, blob.len() - 1] {
            assert!(unpack(&blob[..n], &metadata(&blob[..n])).is_err());
        }
        let mut corrupted = blob.clone();
        corrupted[0] ^= 1;
        assert!(unpack(&corrupted, &metadata(&blob)).is_err());
    }

    #[test]
    #[ignore = "set ORBIT_TEST_CATALOG_DIR to the verified API/2.6.4 fixture directory and ORBIT_TEST_CORE_ZIP to the official 2.7.2 ZIP"]
    fn offline_official_archives() {
        let dir = PathBuf::from(std::env::var_os("ORBIT_TEST_CATALOG_DIR").unwrap());
        let releases = parse(&fs::read(dir.join("releases.json")).unwrap()).unwrap();
        for (version, path, pin) in [
            (
                "2.6.4",
                dir.join("windows-2.6.4.zip"),
                "da7eb2d24b5416f3d3407636949e964a0750e3f9dc53a828cb6799a57ead445d",
            ),
            (
                "2.7.2",
                PathBuf::from(std::env::var_os("ORBIT_TEST_CORE_ZIP").unwrap()),
                "e0b4c1fdb1041e179235451ad6433d691e4b2978e87e8c762db48cb7baa747a9",
            ),
        ] {
            let entry = releases.iter().find(|e| e.version == version).unwrap();
            let data = fs::read(path).unwrap();
            let files = unpack(&data, entry).unwrap();
            assert_eq!(
                files.map(|f| format!("{:x}", Sha256::digest(f))),
                [
                    pin,
                    "c7c03a87eac7243ccbe331554624b18803010b740e311fc8cfddb573096eacac",
                    "e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce"
                ]
            );
        }
    }
}
