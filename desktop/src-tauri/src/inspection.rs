//! Read-only checks. The local view may identify the conflicting adapter.
//! Self-check reports and diagnostic exports contain only counts and verdicts.
mod win32;

use crate::service::Service;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    mem::size_of,
    net::Ipv4Addr,
    ptr,
};
use windows_sys::Win32::{
    Foundation::CloseHandle,
    Security::{GetTokenInformation, TokenElevation, TOKEN_ELEVATION, TOKEN_QUERY},
    System::Threading::{GetCurrentProcess, OpenProcessToken},
};

#[derive(Serialize)]
pub struct Report {
    core: String,
    elevated: Option<bool>,
    expected: usize,
    matched: Option<usize>,
    overlap: Option<bool>,
    endpoint: String,
}

pub(crate) fn elevated() -> Option<bool> {
    let mut token = ptr::null_mut();
    let mut info = TOKEN_ELEVATION::default();
    let mut size = 0;
    // Query the current token only. No privilege or token is modified.
    unsafe {
        if OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) == 0 {
            return None;
        }
        let ok = GetTokenInformation(
            token,
            TokenElevation,
            (&mut info as *mut TOKEN_ELEVATION).cast(),
            size_of::<TOKEN_ELEVATION>() as u32,
            &mut size,
        );
        CloseHandle(token);
        (ok != 0).then_some(info.TokenIsElevated != 0)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RoomTarget {
    virtual_ip: Ipv4Addr,
    instance_id: String,
}

#[derive(Default)]
pub(crate) struct Snapshot {
    // The two IP Helper tables share stable interface LUIDs.
    adapters: BTreeMap<u64, Adapter>,
}

#[derive(Default)]
struct Adapter {
    name: String,
    addresses: Vec<Address>,
    routes: Vec<(Ipv4Addr, u8)>,
}

struct Address {
    ip: Ipv4Addr,
    prefix: u8,
    preferred: bool,
    duplicate: bool,
}

// Must match backend/internal/rooms/webhook.go. An arbitrary orb-* adapter
// (including one created by another server) is not this room's interface.
fn device_name(instance_id: &str) -> String {
    let hash = format!("{:x}", Sha256::digest(instance_id.as_bytes()));
    format!("orb-{}", &hash[..11])
}

fn overlaps(ip: Ipv4Addr, other: Ipv4Addr, prefix: u8) -> bool {
    prefix != 0 && (ip.to_bits() ^ other.to_bits()).leading_zeros() >= u32::from(prefix.min(24))
}

impl Snapshot {
    pub(crate) fn owns(&self, ip: Ipv4Addr, instance_id: &str) -> bool {
        let name = device_name(instance_id);
        self.adapters.values().any(|a| {
            a.name.eq_ignore_ascii_case(&name)
                && a.addresses.iter().any(|addr| {
                    addr.ip == ip && addr.prefix == 24 && addr.preferred && !addr.duplicate
                })
        })
    }

    fn collision(&self, ip: Ipv4Addr, instance_id: &str) -> Option<(&'static str, &str)> {
        let name = device_name(instance_id);
        let mut subnet = None;
        let mut route = None;
        let mut interface = None;
        for a in self.adapters.values() {
            let own = a.name.eq_ignore_ascii_case(&name);
            for addr in &a.addresses {
                if addr.ip == ip && (!own || addr.duplicate) {
                    return Some(("ip", &a.name));
                }
                if own {
                    // A newly created interface may briefly have only APIPA.
                    // A different configured IPv4 on this exact name is unsafe.
                    if addr.ip != ip && !addr.ip.is_link_local() {
                        interface = Some(("interface", a.name.as_str()));
                    }
                } else if overlaps(ip, addr.ip, addr.prefix) {
                    subnet = Some(("subnet", a.name.as_str()));
                }
            }
            if !own
                && a.routes
                    .iter()
                    .any(|&(other, bits)| overlaps(ip, other, bits))
            {
                route = Some(("route", a.name.as_str()));
            }
        }
        interface.or(subnet).or(route)
    }

    pub(crate) fn conflict(&self, ip: Ipv4Addr, instance_id: &str) -> Option<&'static str> {
        self.collision(ip, instance_id).map(|(reason, _)| reason)
    }

    pub(crate) fn conflict_adapter(&self, ip: Ipv4Addr, instance_id: &str) -> Option<String> {
        let (_, alias) = self.collision(ip, instance_id)?;
        // This label is for the local view only. Omit controls, bidirectional
        // overrides and unbounded strings even if supplied by a device driver.
        let label: String = alias
            .chars()
            .filter(|c| {
                !c.is_control() && !matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
            })
            .take(64)
            .collect();
        (!label.trim().is_empty()).then(|| label.trim().to_owned())
    }

    #[cfg(test)]
    pub(crate) fn fixture(entries: &[(&str, Ipv4Addr, u8)]) -> Self {
        let mut local = Self::default();
        for (index, &(name, ip, prefix)) in entries.iter().enumerate() {
            local.adapters.insert(
                index as u64,
                Adapter {
                    name: name.into(),
                    addresses: vec![Address {
                        ip,
                        prefix,
                        preferred: true,
                        duplicate: false,
                    }],
                    routes: vec![],
                },
            );
        }
        local
    }
}

pub(crate) fn snapshot() -> Option<Snapshot> {
    win32::read()
}

// Only the creator's allocator consumes these locally. Do not send the raw
// address table or interface identifiers to the hub.
pub(crate) fn occupied_networks() -> Option<Vec<(Ipv4Addr, u8)>> {
    let mut networks = BTreeSet::new();
    for adapter in snapshot()?.adapters.into_values() {
        networks.extend(
            adapter
                .addresses
                .iter()
                .filter(|a| a.prefix > 0)
                .map(|a| (a.ip, a.prefix)),
        );
        networks.extend(adapter.routes);
    }
    Some(networks.into_iter().collect())
}

pub(crate) fn mark_room(room: &mut Value, status: &str) {
    room["status"] = json!(status);
    room["latency_ms"] = Value::Null;
    room["peers"] = Value::Null;
    if let Some(members) = room["members"].as_array_mut() {
        for member in members {
            if let Some(fields) = member.as_object_mut() {
                fields.remove("connection");
                fields.remove("relay_index");
                fields.remove("link_latency_ms");
            }
        }
    }
}

// A logical core address is not proof of a usable Windows interface.
pub(crate) fn verify_room_interfaces(data: &mut Value, local: Option<&Snapshot>) {
    let Some(rooms) = data["rooms"].as_array_mut() else {
        return;
    };
    for room in rooms {
        if room["status"] != "running" {
            continue;
        }
        let ip = room["virtual_ip"]
            .as_str()
            .and_then(|s| s.parse::<Ipv4Addr>().ok());
        let (Some(local), Some(ip), Some(id)) = (local, ip, room["instance_id"].as_str()) else {
            mark_room(room, "network_unverified");
            continue;
        };
        if let Some(reason) = local.conflict(ip, id) {
            let adapter = local.conflict_adapter(ip, id);
            mark_room(room, "network_conflict");
            room["conflict_reason"] = json!(reason);
            if let Some(name) = adapter {
                room["conflict_adapter"] = json!(name);
            }
        } else if !local.owns(ip, id) {
            mark_room(room, "ip_unassigned");
        }
    }
}

fn matches(rooms: &[RoomTarget], local: &Snapshot) -> (usize, bool) {
    let mut matched = BTreeSet::new();
    let mut overlap = false;
    let mut subnets = BTreeSet::new();
    for room in rooms {
        let ip = room.virtual_ip;
        if !subnets.insert(ip.to_bits() >> 8) || local.conflict(ip, &room.instance_id).is_some() {
            overlap = true;
        }
        if local.owns(ip, &room.instance_id) {
            // Identical claims on two servers cannot prove two TUNs exist.
            matched.insert((ip, room.instance_id.as_str()));
        }
    }
    (matched.len(), overlap)
}

pub async fn inspect(
    service: &Service,
    base: Option<String>,
    rooms: Vec<RoomTarget>,
) -> Result<Report, String> {
    if rooms.len() > 1024
        || rooms
            .iter()
            .any(|r| !r.virtual_ip.is_private() || r.instance_id.len() != 36)
    {
        return Err("invalid_request".into());
    }
    let local = tauri::async_runtime::spawn_blocking(move || {
        let result = snapshot().map(|local| matches(&rooms, &local));
        Report {
            core: crate::versions::status()
                .ok()
                .and_then(|data| {
                    data.as_str()
                        .or_else(|| data["status"].as_str())
                        .map(str::to_owned)
                })
                .unwrap_or_else(|| "unknown".to_owned()),
            elevated: elevated(),
            expected: rooms.len(),
            matched: result.map(|x| x.0),
            overlap: result.map(|x| x.1),
            endpoint: "skipped".into(),
        }
    });
    let check = async {
        let Some(url) = base else {
            return "skipped".to_owned();
        };
        match service.check_device(&url).await {
            Ok(()) => "ready".into(),
            Err(key) => key,
        }
    };
    let (local, endpoint) = tokio::join!(local, check);
    let mut result = local.map_err(|_| "core_check")?;
    result.endpoint = endpoint;
    Ok(result)
}

#[cfg(test)]
mod tests;
