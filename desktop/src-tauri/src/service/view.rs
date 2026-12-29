//! Only typed view fields may cross the device IPC boundary. In particular
//! a future server extension cannot accidentally expose an entire raw room.
use super::{http::uuid, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::net::Ipv4Addr;

#[derive(Deserialize)]
struct Account {
    device_id: String,
    status: String,
    rooms: Vec<Room>,
}

#[derive(Deserialize, Serialize)]
struct Member {
    hostname: String,
    role: String,
    #[serde(default)]
    virtual_ip: String,
    online: bool,
    #[serde(rename = "self")]
    is_self: bool,
}

#[derive(Deserialize, Serialize)]
struct Room {
    #[serde(skip_serializing)]
    device_id: String,
    room_id: String,
    instance_id: String,
    name: String,
    r#type: String,
    cover: String,
    enabled: bool,
    room_enabled: bool,
    status: String,
    virtual_ip: Ipv4Addr,
    role: String,
    joined_via: String,
    online_members: u32,
    latency_ms: Option<f64>,
    config_version: u64,
    expires_at: Option<String>,
    peers: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    members: Option<Vec<Member>>,
}

pub(super) fn snapshot(body: Value, id: &str, hostname: &str) -> Result<Value> {
    let mut account: Account = serde_json::from_value(body).map_err(|_| "invalid_response")?;
    let status = if account.rooms.is_empty() {
        "pending"
    } else {
        "approved"
    };
    if account.device_id != id || account.status != status {
        return Err("invalid_response".into());
    }
    for room in &mut account.rooms {
        if room.device_id != id || !uuid(&room.room_id) || !uuid(&room.instance_id) {
            return Err("invalid_response".into());
        }
        room.peers = room.peers.filter(|n| *n >= 0);
        room.latency_ms = room.latency_ms.filter(|ms| *ms >= 0.);
        if room.r#type != "game" || !room.room_enabled || !room.enabled || room.role == "observer" {
            room.members = None;
        } else if let Some(members) = &mut room.members {
            // An empty string is a deliberate privacy mask. Never replace it
            // with a guessed address or infer an IP from a member's position.
            for member in members {
                if member.virtual_ip.parse::<Ipv4Addr>().is_err()
                    || (!member.is_self && matches!(member.role.as_str(), "admin" | "observer"))
                {
                    member.virtual_ip.clear();
                }
            }
        }
    }
    Ok(json!({"device_id":id, "hostname":hostname, "status":status, "rooms":account.rooms}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn drop_unexpected_properties_and_protect_isolated_roster() {
        let id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
        let mut raw = json!({"device_id":id,"token":"private","status":"approved","rooms":[{
            "room_id":id,"device_id":id,"instance_id":id,"name":"Example","type":"game","enabled":true,
            "room_enabled":true,"online_members":1,"virtual_ip":"10.0.0.1","status":"waiting","role":"member",
            "joined_via":"code","peers":-1,"cover":"forest","config_version":1,"network_secret":"private",
            "members":[{"hostname":"Player","role":"member","online":true,"self":true,
                "virtual_ip":"10.0.0.1","device_id":"private"}]
        }]});
        let out = snapshot(raw.clone(), id, "local").unwrap();
        assert!(!out.to_string().contains("private"));
        assert_eq!(out["rooms"][0]["members"][0]["self"], true);
        assert!(out["rooms"][0]["peers"].is_null());
        for role in ["observer", "admin"] {
            raw["rooms"][0]["members"][0]["role"] = json!(role);
            raw["rooms"][0]["members"][0]["self"] = json!(false);
            assert_eq!(
                snapshot(raw.clone(), id, "local").unwrap()["rooms"][0]["members"][0]["virtual_ip"],
                ""
            );
        }
        raw["rooms"][0]["members"][0]["virtual_ip"] = json!("");
        assert!(snapshot(raw.clone(), id, "local").is_ok());
        raw["rooms"][0]["type"] = json!("isolated");
        assert!(snapshot(raw.clone(), id, "local").unwrap()["rooms"][0]
            .get("members")
            .is_none());
        raw["rooms"][0].as_object_mut().unwrap().remove("members");
        assert!(snapshot(raw.clone(), id, "local").is_ok());
        assert!(snapshot(raw, "other", "local").is_err());
    }
}
