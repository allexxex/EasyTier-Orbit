//! Explicit, one-shot download for Windows x86_64 portable Orbit.
//! No URL, path, version or digest is accepted from the webview.
use crate::{engine::PINNED, runtime};
use flate2::read::DeflateDecoder;
use reqwest::{header, redirect::Policy, Client, StatusCode, Url};
use sha2::{Digest, Sha256};
use std::{io::Read, time::Duration};
use tokio::sync::Mutex;

const URL: &str = "https://github.com/EasyTier/EasyTier/releases/download/v2.7.2/easytier-windows-x86_64-v2.7.2.zip";
const DATA_HOST: &str = "release-assets.githubusercontent.com";
const REPO_PATH: &str = "/github-production-release-asset/698328708/";
// GitHub release asset 928039885. Check both the entire asset and the three
// extracted file pins. A repacked archive is deliberately rejected.
const BYTES: usize = 42_236_689;
const DIGEST: &str = "db80fa6721df18cd2a11df9a9ee5061fc39d6ce2ffca005f213eb2b5d9c8bc95";
const NETWORK: &str = "core_download_network";
const INVALID: &str = "core_download_invalid";
static BUSY: Mutex<()> = Mutex::const_new(());

fn redirect(location: &str) -> Result<Url, &'static str> {
    let url = Url::parse(location).map_err(|_| INVALID)?;
    if url.scheme() != "https"
        || url.host_str() != Some(DATA_HOST)
        || url.port().is_some()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
        || url.as_str() != location
    {
        return Err(INVALID);
    }
    let asset = url.path().strip_prefix(REPO_PATH).ok_or(INVALID)?;
    if asset.is_empty() || !asset.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-') {
        return Err(INVALID);
    }
    Ok(url)
}

async fn fetch() -> Result<Vec<u8>, &'static str> {
    let client = Client::builder()
        .https_only(true)
        .referer(false)
        .redirect(Policy::none())
        .connect_timeout(Duration::from_secs(12))
        .read_timeout(Duration::from_secs(30))
        .user_agent(concat!("EasyTier-Orbit/", env!("CARGO_PKG_VERSION")))
        .build()
        .map_err(|_| NETWORK)?;
    // Only the fixed URL can redirect, and only once. Never include signed
    // CDN URLs, response bodies or local paths in UI errors.
    let request = |url: Url| client.get(url).header(header::ACCEPT_ENCODING, "identity");
    let mut resp = request(Url::parse(URL).map_err(|_| INVALID)?)
        .send()
        .await
        .map_err(|_| NETWORK)?;
    if resp.status().is_redirection() {
        let destination = redirect(
            resp.headers()
                .get(header::LOCATION)
                .ok_or(INVALID)?
                .to_str()
                .map_err(|_| INVALID)?,
        )?;
        resp = request(destination).send().await.map_err(|_| NETWORK)?;
    }
    if resp.status().is_redirection() {
        return Err(INVALID);
    }
    if resp.status() != StatusCode::OK {
        return Err(NETWORK);
    }
    if resp.content_length().is_some_and(|n| n != BYTES as u64) {
        return Err(INVALID);
    }
    let mut body = Vec::with_capacity(BYTES);
    while let Some(chunk) = resp.chunk().await.map_err(|_| NETWORK)? {
        if chunk.len() > BYTES - body.len() {
            return Err(INVALID);
        }
        body.extend_from_slice(&chunk);
    }
    if body.len() != BYTES {
        return Err(INVALID);
    }
    Ok(body)
}

// Only read these three local records in the exact, digest-pinned ZIP. No
// archive name ever becomes an output path. Extra executables are skipped.
struct Record {
    offset: usize,
    packed: usize,
    size: usize,
}
const RECORDS: [Record; 3] = [
    Record {
        offset: 28_627_735,
        packed: 10_531_557,
        size: 23_733_760,
    },
    Record {
        offset: 39_159_391,
        packed: 116_599,
        size: 220_032,
    },
    Record {
        offset: 42_039_184,
        packed: 196_533,
        size: 427_552,
    },
];

fn read_record(zip: &[u8], record: &Record, pin: (&str, &str)) -> Result<Vec<u8>, &'static str> {
    let segment = zip.get(record.offset..).ok_or(INVALID)?;
    let header = segment.get(..30).ok_or(INVALID)?;
    let u16_at = |i: usize| u16::from_le_bytes([header[i], header[i + 1]]) as usize;
    let u32_at = |i: usize| {
        u32::from_le_bytes([header[i], header[i + 1], header[i + 2], header[i + 3]]) as usize
    };
    let name = format!("easytier-windows-x86_64/{}", pin.0);
    if &header[..4] != b"PK\x03\x04"
        || u16_at(6) != 0
        || u16_at(8) != 8
        || u32_at(18) != record.packed
        || u32_at(22) != record.size
        || u16_at(26) != name.len()
        || segment.get(30..30 + name.len()) != Some(name.as_bytes())
    {
        return Err(INVALID);
    }
    let start = 30 + name.len() + u16_at(28);
    let packed = segment.get(start..start + record.packed).ok_or(INVALID)?;
    let mut decoder = DeflateDecoder::new(packed).take(record.size as u64 + 1);
    let mut expanded = Vec::with_capacity(record.size + 1);
    decoder.read_to_end(&mut expanded).map_err(|_| INVALID)?;
    if expanded.len() != record.size
        || decoder.get_ref().total_in() != record.packed as u64
        || format!("{:x}", Sha256::digest(&expanded)) != pin.1
    {
        return Err(INVALID);
    }
    Ok(expanded)
}

pub(crate) fn unpack(bytes: &[u8]) -> Result<[Vec<u8>; 3], &'static str> {
    if bytes.len() != BYTES || format!("{:x}", Sha256::digest(bytes)) != DIGEST {
        return Err(INVALID);
    }
    Ok([
        read_record(bytes, &RECORDS[0], PINNED[0])?,
        read_record(bytes, &RECORDS[1], PINNED[1])?,
        read_record(bytes, &RECORDS[2], PINNED[2])?,
    ])
}

pub async fn download(service: &crate::service::Service) -> Result<String, String> {
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    let _guard = BUSY.try_lock().map_err(|_| "core_busy")?;
    drop(service.core_change().await?);
    match tokio::task::spawn_blocking(runtime::status)
        .await
        .map_err(|_| "core_write")??
        .as_str()
    {
        "missing" => {}
        "ready" => return Ok("ready".into()),
        _ => return Err("core_exists".into()),
    }
    let bytes = tokio::time::timeout(Duration::from_secs(150), fetch())
        .await
        .map_err(|_| NETWORK)??;
    let lease = service.core_change().await?;
    tokio::task::spawn_blocking(move || {
        let _lease = lease;
        let files = unpack(&bytes)?;
        drop(bytes);
        runtime::import_download(files)
    })
    .await
    .map_err(|_| "core_write")?
}

#[cfg(test)]
mod tests {
    use super::*;
    use flate2::{write::DeflateEncoder, Compression};
    use std::io::Write;

    #[test]
    fn reject_wrong_host_repository_protocol_and_credentials() {
        let cdn = format!("https://{DATA_HOST}{REPO_PATH}a1b2-c3d4?sig=test");
        assert_eq!(redirect(&cdn).unwrap().host_str(), Some(DATA_HOST));
        for bad in [
            cdn.replace("https:", "http:"),
            cdn.replace(
                DATA_HOST,
                "release-assets.githubusercontent.com.example.test",
            ),
            cdn.replace(DATA_HOST, "github.com"),
            cdn.replace(DATA_HOST, "user@release-assets.githubusercontent.com"),
            cdn.replace(DATA_HOST, "release-assets.githubusercontent.com:4443"),
            cdn.replace("698328708", "9999"),
            cdn.replace("a1b2-c3d4", "../other"),
            format!("{cdn}#fragment"),
            URL.to_owned(),
        ] {
            assert_eq!(redirect(&bad), Err(INVALID));
        }
    }

    #[test]
    fn fixed_record_name_digest_and_inflation_limit() {
        let pin = (PINNED[0].0, format!("{:x}", Sha256::digest(b"fixture")));
        let name = format!("easytier-windows-x86_64/{}", pin.0);
        let mut encoder = DeflateEncoder::new(Vec::new(), Compression::default());
        encoder.write_all(b"fixture").unwrap();
        let packed = encoder.finish().unwrap();
        let mut data = vec![0u8; 30];
        data[..4].copy_from_slice(b"PK\x03\x04");
        data[8] = 8;
        data[18..22].copy_from_slice(&(packed.len() as u32).to_le_bytes());
        data[22] = 7;
        data[26] = name.len() as u8;
        data.extend_from_slice(name.as_bytes());
        data.extend_from_slice(&packed);
        let entry = Record {
            offset: 0,
            packed: packed.len(),
            size: 7,
        };
        let pin = (pin.0, pin.1.as_str());
        assert_eq!(read_record(&data, &entry, pin).unwrap(), b"fixture");
        assert_eq!(read_record(&data, &entry, PINNED[0]), Err(INVALID));
        assert_eq!(unpack(&data), Err(INVALID));
        for end in [0, 29, 30, 31, data.len() - 1] {
            assert_eq!(read_record(&data[..end], &entry, pin), Err(INVALID));
        }
        let mut attack = data.clone();
        attack[30..33].copy_from_slice(b"../");
        assert_eq!(read_record(&attack, &entry, pin), Err(INVALID));
        data[22] = 3;
        assert_eq!(
            read_record(&data, &Record { size: 3, ..entry }, pin),
            Err(INVALID)
        );
    }

    #[test]
    #[ignore = "set ORBIT_TEST_CORE_ZIP to the unmodified official v2.7.2 Windows x86_64 ZIP"]
    fn offline_official_archive() {
        let path = std::env::var_os("ORBIT_TEST_CORE_ZIP").unwrap();
        let mut bytes = std::fs::read(path).unwrap();
        let result = unpack(&bytes).unwrap();
        assert_eq!(result.each_ref().map(Vec::len), RECORDS.map(|r| r.size));
        bytes[0] ^= 1;
        assert_eq!(unpack(&bytes).unwrap_err(), INVALID);
    }
}
