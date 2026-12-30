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
    #[serde(
        default,
        deserialize_with = "optional_metric",
        skip_serializing_if = "Option::is_none"
    )]
    connection: Option<String>,
    #[serde(
        default,
        deserialize_with = "optional_metric",
        skip_serializing_if = "Option::is_none"
    )]
    relay_index: Option<u16>,
    #[serde(
        default,
        deserialize_with = "optional_metric",
        skip_serializing_if = "Option::is_none"
    )]
    link_latency_ms: Option<f64>,
}

// A malformed optional observation must not tear down a valid connection.
fn optional_metric<'de, D, T>(deserializer: D) -> std::result::Result<Option<T>, D::Error>
where
    D: serde::Deserializer<'de>,
    T: serde::de::DeserializeOwned,
{
    Ok(serde_json::from_value(Value::deserialize(deserializer)?).ok())
}

#[derive(Deserialize, Serialize)]
struct Room {
    #[serde(skip_serializing)]
    device_id: String,
    room_id: String,
    instance_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    network_allowed: Option<bool>,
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
        room.latency_ms = room.latency_ms.filter(|ms| (0.0..=60_000.0).contains(ms));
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
                if member.is_self
                    || member.virtual_ip.is_empty()
                    || !member.online
                    || room.status != "running"
                    || !matches!(member.connection.as_deref(), Some("direct" | "relay"))
                {
                    member.connection = None;
                    member.link_latency_ms = None;
                }
                member.link_latency_ms = member
                    .link_latency_ms
                    .filter(|ms| (0.0..=60_000.0).contains(ms));
                member.relay_index = member.relay_index.filter(|i| {
                    member.connection.as_deref() == Some("relay") && (1..=16).contains(i)
                });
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

    #[test]
    fn only_report_observed_routes_for_visible_remote_members() {
        let id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
        let mut raw = json!({"device_id":id,"status":"approved","rooms":[{
            "room_id":id,"device_id":id,"instance_id":id,"name":"Example","type":"game","enabled":true,
            "room_enabled":true,"online_members":2,"virtual_ip":"10.0.0.1","status":"running","role":"member",
            "joined_via":"code","cover":"forest","config_version":1,
            "members":[{"hostname":"Player","role":"member","online":true,"self":false,
                "virtual_ip":"10.0.0.2","connection":"relay","relay_index":2,"link_latency_ms":8.2,
                "tunnel":"private","peer_id":"private"}]
        }]});
        let member =
            |v: &Value| snapshot(v.clone(), id, "local").unwrap()["rooms"][0]["members"][0].clone();
        let item = member(&raw);
        assert_eq!(item["connection"], "relay");
        assert_eq!(item["relay_index"], 2);
        assert_eq!(item["link_latency_ms"], 8.2);
        assert!(!item.to_string().contains("private"));
        for (key, value) in [
            ("self", json!(true)),
            ("online", json!(false)),
            ("role", json!("observer")),
            ("virtual_ip", json!("")),
            ("connection", json!("private")),
            ("connection", json!({"value":42})),
        ] {
            let mut copy = raw.clone();
            copy["rooms"][0]["members"][0][key] = value;
            let item = member(&copy);
            for field in ["connection", "relay_index", "link_latency_ms"] {
                assert!(item.get(field).is_none());
            }
        }
        raw["rooms"][0]["members"][0]["connection"] = json!("direct");
        raw["rooms"][0]["members"][0]["link_latency_ms"] = json!(-1);
        let item = member(&raw);
        assert_eq!(item["connection"], "direct");
        assert!(item.get("relay_index").is_none() && item.get("link_latency_ms").is_none());
    }
}
