//! Per-origin decisions are synchronized with the hub, which owns the list
//! of configurations for each core. Never kill the shared job to pause a room.
use super::{http, Identity, Result};
use crate::inspection::{self, Snapshot};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    net::Ipv4Addr,
    sync::{Arc, Mutex, Weak},
};

const PATH: &str = "api/network-guard";

#[derive(Default)]
pub(super) struct Reservations(Mutex<HashMap<u32, Weak<()>>>);

// Ownership expires automatically when a server disconnects or its task is
// cancelled. No network lock is held while waiting for an HTTP reply.
#[derive(Default)]
pub(super) struct Checked {
    claims: HashMap<u32, Arc<()>>,
    legacy: HashSet<String>,
}

#[derive(Deserialize)]
struct Target {
    instance_id: String,
    virtual_ip: Ipv4Addr,
    network_allowed: Option<bool>,
}

struct Hold {
    reason: &'static str,
    adapter: Option<String>,
}

#[derive(Default)]
struct Plan {
    holds: BTreeMap<String, Hold>,
    updates: Vec<Value>,
    next: HashMap<u32, Arc<()>>,
}

impl Reservations {
    fn plan(
        &self,
        checked: &Checked,
        targets: &[Target],
        local: Option<&Snapshot>,
        active: Option<bool>,
    ) -> Result<Plan> {
        let mut seen = HashSet::new();
        if targets.len() > 1024
            || targets.iter().any(|t| {
                !http::uuid(&t.instance_id)
                    || !seen.insert(&t.instance_id)
                    || !t.virtual_ip.is_private()
                    || (active.is_some() && t.network_allowed.is_none())
            })
        {
            return Err("invalid_response".into());
        }
        let mut plan = Plan::default();
        let mut claims = self.0.lock().map_err(|_| "core_check")?;
        claims.retain(|_, owner| owner.strong_count() > 0);
        for target in targets {
            let ip = target.virtual_ip;
            let id = target.instance_id.as_str();
            let net = ip.to_bits() >> 8;
            let held = claims.get(&net).and_then(Weak::upgrade);
            let other = plan.next.contains_key(&net)
                || held.as_ref().is_some_and(|owner| {
                    !checked
                        .claims
                        .get(&net)
                        .is_some_and(|mine| Arc::ptr_eq(mine, owner))
                });
            let reason = match local {
                None => Some("unverified"),
                Some(_) if other => Some("other_room"),
                Some(s) => s.conflict(ip, id),
            };
            if let Some(reason) = reason {
                let adapter = local.and_then(|s| s.conflict_adapter(ip, id));
                plan.holds.insert(id.to_owned(), Hold { reason, adapter });
            } else {
                let owner = held.unwrap_or_default();
                claims.insert(net, Arc::downgrade(&owner));
                plan.next.insert(net, owner);
            }
            let allowed = reason.is_none();
            if active == Some(false) || target.network_allowed != Some(allowed) {
                plan.updates
                    .push(json!({"instance_id":id,"virtual_ip":ip,"allowed":allowed}));
            }
        }
        Ok(plan)
    }

    pub(super) async fn check_desktop(
        &self,
        checked: &mut Checked,
        connection: &http::Connection,
        id: &Identity,
        active: Option<bool>,
        data: &mut Value,
        snapshot: Option<&Snapshot>,
    ) -> Result<Option<String>> {
        let rooms = data["rooms"].as_array_mut().ok_or("invalid_response")?;
        // The typed snapshot strips all untrusted server-provided reason and
        // adapter fields. Those labels are created only below and stay local.
        let targets: Vec<Target> = rooms
            .iter()
            .filter(|room| enabled(room))
            .map(|room| Target::deserialize(room).map_err(|_| "invalid_response"))
            .collect::<std::result::Result<_, _>>()?;
        let mut plan = self.plan(checked, &targets, snapshot, active)?;
        let scope = if let Some(already_active) = active {
            if !already_active || !plan.updates.is_empty() {
                update(connection, &id.token, &plan.updates).await?;
            }
            checked.legacy.clear();
            Some(scoped_key(&id.token))
        } else {
            // Pre-0.11.7 hubs cannot suppress one instance separately. Use
            // their existing device-only switch. Never turn it back on
            // implicitly: the user may have intentionally disabled it.
            // A legacy room that we already switched off can still explain
            // the original conflict, but must never reserve a /24.
            for room in rooms
                .iter()
                .filter(|r| r["enabled"] == false && r["room_enabled"] == true)
            {
                let instance = room["instance_id"].as_str().ok_or("invalid_response")?;
                if !checked.legacy.contains(instance) {
                    continue;
                }
                let ip =
                    Ipv4Addr::deserialize(&room["virtual_ip"]).map_err(|_| "invalid_response")?;
                let hold = if let Some(s) = snapshot {
                    s.conflict(ip, instance).map(|reason| Hold {
                        reason,
                        adapter: s.conflict_adapter(ip, instance),
                    })
                } else {
                    Some(Hold {
                        reason: "unverified",
                        adapter: None,
                    })
                };
                if let Some(hold) = hold {
                    plan.holds.insert(instance.into(), hold);
                }
            }
            checked.legacy.retain(|i| plan.holds.contains_key(i));
            for room in rooms.iter_mut().filter(|r| enabled(r)) {
                let instance = room["instance_id"].as_str().ok_or("invalid_response")?;
                if plan.holds.contains_key(instance) {
                    connection
                        .change(
                            id,
                            "toggle",
                            &json!({"room_id":room["room_id"],"enabled":false}),
                        )
                        .await?;
                    checked.legacy.insert(instance.to_owned());
                    room["enabled"] = json!(false);
                }
            }
            None
        };
        for room in rooms {
            let instance = room["instance_id"].as_str().ok_or("invalid_response")?;
            if let Some(hold) = plan.holds.get(instance) {
                if active.is_none() {
                    room["legacy_paused"] = json!(true);
                }
                show_hold(room, hold);
            } else if room["status"] == "network_pending" && enabled(room) {
                inspection::mark_room(room, "waiting");
            }
            room.as_object_mut().unwrap().remove("network_allowed");
        }
        checked.claims = plan.next;
        inspection::verify_room_interfaces(data, snapshot);
        Ok(scope)
    }

    // The installed service remains responsible for checking assignments
    // when the desktop is closed. Its scoped view contains no roster or ACL.
    pub(super) async fn check_service(
        &self,
        checked: &mut Checked,
        connection: &http::Connection,
        device: &str,
        key: &str,
    ) -> Result<()> {
        let reply = connection
            .request("GET", PATH, Some(key), Value::Null)
            .await?
            .device_result()?;
        if reply["device_id"] != device {
            return Err("invalid_response".into());
        }
        let targets: Vec<Target> =
            serde_json::from_value(reply["rooms"].clone()).map_err(|_| "invalid_response")?;
        let snapshot = read_local().await;
        let plan = self.plan(checked, &targets, snapshot.as_ref(), Some(true))?;
        if !plan.updates.is_empty() {
            update(connection, key, &plan.updates).await?;
        }
        checked.claims = plan.next;
        Ok(())
    }
}

fn enabled(room: &Value) -> bool {
    room["enabled"] == true && room["room_enabled"] == true && room["status"] != "disabled"
}

fn scoped_key(token: &str) -> String {
    format!(
        "{:x}",
        Sha256::digest(format!("orbit-network-guard-v1:{token}"))
    )
}

pub(super) async fn read_local() -> Option<Snapshot> {
    tokio::task::spawn_blocking(inspection::snapshot)
        .await
        .ok()
        .flatten()
}

async fn update(connection: &http::Connection, key: &str, updates: &[Value]) -> Result<()> {
    let reply = connection
        .request("PUT", PATH, Some(key), json!({"rooms":updates}))
        .await?
        .device_result()?;
    if reply["accepted"] != true {
        return Err("invalid_response".into());
    }
    Ok(())
}

fn show_hold(room: &mut Value, hold: &Hold) {
    if hold.reason == "unverified" {
        inspection::mark_room(room, "network_unverified");
    } else {
        inspection::mark_room(room, "network_conflict");
        room["conflict_reason"] = json!(hold.reason);
        if let Some(label) = &hold.adapter {
            room["conflict_adapter"] = json!(label);
        }
    }
}

#[cfg(test)]
mod tests;
