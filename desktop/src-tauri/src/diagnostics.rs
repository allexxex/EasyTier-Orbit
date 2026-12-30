//! Export a typed local snapshot only. Never dump IPC messages, logs or arbitrary strings.
use serde::{Deserialize, Serialize};
use std::{
    fs::OpenOptions,
    io::Write,
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Report {
    version: String,
    core: String,
    service: String,
    servers: Vec<Server>,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Server {
    state: State,
    latency_ms: Option<u16>,
    events: Vec<Event>,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Event {
    state: State,
    age_s: u32,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum State {
    Idle,
    Admin,
    Pending,
    Auth,
    Blocked,
    Offline,
    Core,
    Service,
    Config,
    RelaySlow,
    RelayUnknown,
    RoomOffline,
    NetworkConflict,
    NetworkUnverified,
    Starting,
    Connected,
}

fn sanitize(input: &str) -> Result<Vec<u8>, ()> {
    if input.len() > 16384 {
        return Err(());
    }
    let r: Report = serde_json::from_str(input).map_err(|_| ())?;
    if r.version != env!("CARGO_PKG_VERSION")
        || !(matches!(r.core.as_str(), "custom" | "unknown")
            || r.core == crate::versions::BUNDLED_VERSION
            || crate::versions::official_version(&r.core))
        || !matches!(
            r.service.as_str(),
            "unknown" | "portable" | "off" | "running" | "stopped"
        )
        || r.servers.len() > 12
        || r.servers.iter().any(|s| {
            s.events.len() > 12
                || s.latency_ms.is_some_and(|ms| ms > 60000)
                || s.events.iter().any(|e| e.age_s > 86400)
        })
    {
        return Err(());
    }
    serde_json::to_vec_pretty(&r).map_err(|_| ())
}

pub fn save(dir: &Path, input: &str) -> Result<String, ()> {
    let content = sanitize(input)?;
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| ())?
        .as_millis();
    let path = dir.join(format!("Orbit-Diagnostics-{stamp}.json"));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)
        .map_err(|_| ())?;
    file.write_all(&content)
        .and_then(|_| file.sync_all())
        .map_err(|_| ())?;
    Ok(path.to_string_lossy().into_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn export_refuses_unknown_fields_identifiers_and_unbounded_values() {
        let safe = serde_json::json!({"version":env!("CARGO_PKG_VERSION"),"core":"2.7.2","service":"running",
            "servers":[{"state":"connected","latency_ms":null,"events":[{"state":"auth","age_s":142}]}]});
        let raw = safe.to_string();
        assert!(sanitize(&raw).is_ok());
        for state in ["network_conflict", "network_unverified"] {
            assert!(sanitize(&raw.replace("connected", state)).is_ok());
        }
        for version in ["custom", "unknown", "2.7.3", "2.6.4"] {
            assert!(sanitize(&raw.replace("2.7.2", version)).is_ok());
        }
        for bad in [
            raw.replace("2.7.2", "C:/local-core"),
            raw.replace("2.7.2", "2.7.3+private"),
            raw.replace("connected", "192.0.2.51"),
            raw.replace("142", "90000"),
            raw.replace("\"events\":", "\"password\":\"private\",\"events\":"),
            raw.replace("running", "bad"),
            raw.repeat(1024),
        ] {
            assert!(sanitize(&bad).is_err());
        }
    }
}
