use super::*;
use crate::service::Service;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpListener,
};

const A: &str = "123e4567-e89b-12d3-a456-426614174000";
const B: &str = "123e4567-e89b-12d3-a456-426614174001";
const IP: Ipv4Addr = Ipv4Addr::new(10, 84, 7, 1);
const OTHER: Ipv4Addr = Ipv4Addr::new(10, 84, 8, 1);

fn target(id: &str, ip: Ipv4Addr, allowed: bool) -> Target {
    Target {
        instance_id: id.into(),
        virtual_ip: ip,
        network_allowed: Some(allowed),
    }
}

fn room(instance: &str, ip: Ipv4Addr) -> Value {
    json!({"instance_id":instance,"room_id":instance,"virtual_ip":ip,
        "enabled":true,"room_enabled":true,"status":"running","network_allowed":true,
        "latency_ms": 4, "peers":3,"members":[{"connection":"relay","link_latency_ms":4}]})
}

#[test]
fn simultaneous_origins_reserve_before_tun_and_release_on_disconnect() {
    let registry = Reservations::default();
    let free = Snapshot::default();
    let first = registry
        .plan(
            &Checked::default(),
            &[target(A, IP, false)],
            Some(&free),
            Some(true),
        )
        .unwrap();
    let second = Checked::default();
    let try_second = || {
        registry
            .plan(&second, &[target(B, IP, true)], Some(&free), Some(true))
            .unwrap()
    };
    assert_eq!(try_second().holds[B].reason, "other_room");
    let owner = Checked {
        claims: first.next,
        ..Default::default()
    };
    assert!(registry
        .plan(&owner, &[target(A, IP, true)], Some(&free), Some(true))
        .unwrap()
        .updates
        .is_empty());
    assert_eq!(try_second().holds[B].reason, "other_room");
    drop(owner);
    assert!(try_second().holds.is_empty());
}

#[test]
fn failed_enumeration_blocks_and_recovery_only_updates_changed_instances() {
    let guard = Reservations::default();
    let state = Checked::default();
    let targets = [target(A, IP, true), target(B, OTHER, false)];
    let result = guard.plan(&state, &targets, None, Some(true)).unwrap();
    assert_eq!(result.holds.len(), 2);
    assert!(result.next.is_empty());
    assert_eq!(
        result.updates,
        [json!({"instance_id":A,"virtual_ip":IP,"allowed":false})]
    );
    let recovered = guard
        .plan(&state, &targets, Some(&Snapshot::default()), Some(true))
        .unwrap();
    assert_eq!(
        recovered.updates,
        [json!({"instance_id":B,"virtual_ip":OTHER,"allowed":true})]
    );
    assert!(guard
        .plan(
            &state,
            &[target(A, IP, true), target(A, OTHER, true)],
            None,
            Some(true)
        )
        .is_err());
}

fn identity() -> Identity {
    Identity {
        device_id: A.into(),
        token: "b".repeat(64),
        config_server: String::new(),
    }
}

async fn fixture() -> (TcpListener, http::Connection) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}", listener.local_addr().unwrap());
    (
        listener,
        Service::default().connection(&base, None).unwrap(),
    )
}

// A real loopback HTTP exchange. Check exactly which fields leave the device.
async fn exchange(
    listener: &TcpListener,
    method: &str,
    path: &str,
    token: &str,
    reply: Value,
) -> Value {
    let (mut socket, peer) = listener.accept().await.unwrap();
    assert!(peer.ip().is_loopback());
    let mut bytes = vec![];
    let (start, length) = loop {
        let mut block = [0; 2048];
        let n = socket.read(&mut block).await.unwrap();
        assert!(n != 0 && bytes.len() < 8192);
        bytes.extend_from_slice(&block[..n]);
        if let Some(end) = bytes.windows(4).position(|w| w == b"\r\n\r\n") {
            let header = std::str::from_utf8(&bytes[..end]).unwrap();
            assert_eq!(
                header.lines().next().unwrap(),
                format!("{method} /{path} HTTP/1.1")
            );
            assert!(header
                .lines()
                .any(|line| line == format!("authorization: Bearer {token}")));
            let length = header
                .lines()
                .find_map(|line| line.strip_prefix("content-length: "))
                .unwrap_or("0")
                .parse::<usize>()
                .unwrap();
            break (end + 4, length);
        }
    };
    assert!(length < 8192);
    let received = bytes.len();
    bytes.resize(start + length, 0);
    socket.read_exact(&mut bytes[received..]).await.unwrap();
    let payload = reply.to_string();
    socket.write_all(format!("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",payload.len(),payload).as_bytes()).await.unwrap();
    if length == 0 {
        Value::Null
    } else {
        serde_json::from_slice(&bytes[start..]).unwrap()
    }
}

#[tokio::test]
async fn desktop_sends_only_guard_decisions_and_keeps_healthy_sibling_running() {
    let (listener, connection) = fixture().await;
    let guard = Reservations::default();
    let mut state = Checked::default();
    let id = identity();
    let mut data = json!({"rooms":[room(A,IP),room(B,OTHER)]});
    let snapshot = Snapshot::fixture(&[("orb-986c0dc956d", IP, 24), ("other VPN", OTHER, 24)]);
    let (result, sent) = tokio::join!(
        guard.check_desktop(
            &mut state,
            &connection,
            &id,
            Some(false),
            &mut data,
            Some(&snapshot)
        ),
        exchange(&listener, "PUT", PATH, &id.token, json!({"accepted":true}))
    );
    let key = result.unwrap().unwrap();
    assert_ne!(key, id.token);
    assert_eq!(
        sent,
        json!({"rooms":[{"instance_id":A,"virtual_ip":IP,"allowed":true},{"instance_id":B,"virtual_ip":OTHER,"allowed":false}]})
    );
    assert_eq!(data["rooms"][0]["status"], "running");
    assert_eq!(data["rooms"][0]["latency_ms"], 4);
    let blocked = &data["rooms"][1];
    assert_eq!(blocked["status"], "network_conflict");
    assert_eq!(blocked["enabled"], true);
    assert_eq!(blocked["conflict_adapter"], "other VPN");
    assert_eq!(blocked["conflict_reason"], "ip");
    assert!(blocked["peers"].is_null() && blocked["latency_ms"].is_null());
    assert!(blocked["members"][0].get("connection").is_none());
    let mut next = json!({"rooms":[room(A,IP),room(B,OTHER)]});
    next["rooms"][1]["status"] = json!("network_pending");
    next["rooms"][1]["network_allowed"] = json!(false);
    let clean = Snapshot::fixture(&[("orb-986c0dc956d", IP, 24)]);
    let (result, sent) = tokio::join!(
        guard.check_desktop(
            &mut state,
            &connection,
            &id,
            Some(true),
            &mut next,
            Some(&clean)
        ),
        exchange(&listener, "PUT", PATH, &id.token, json!({"accepted":true}))
    );
    assert_eq!(result.unwrap().unwrap(), key);
    assert_eq!(
        sent,
        json!({"rooms":[{"instance_id":B,"virtual_ip":OTHER,"allowed":true}]})
    );
    assert_eq!(next["rooms"][1]["status"], "waiting");
}

#[tokio::test]
async fn old_hub_only_switches_off_colliding_member_and_never_reenables_it() {
    let (listener, connection) = fixture().await;
    let guard = Reservations::default();
    let mut state = Checked::default();
    let id = identity();
    let mut data = json!({"rooms":[room(A,IP),room(B,OTHER)]});
    let local = Snapshot::fixture(&[("LAN", IP, 24)]);
    let path = format!("api/my-rooms/{A}");
    let (result, sent) = tokio::join!(
        guard.check_desktop(&mut state, &connection, &id, None, &mut data, Some(&local)),
        exchange(&listener, "PUT", &path, &id.token, json!({"accepted":true}))
    );
    assert!(result.unwrap().is_none());
    assert_eq!(sent, json!({"enabled":false}));
    assert_eq!(data["rooms"][0]["legacy_paused"], true);
    assert_eq!(data["rooms"][1]["enabled"], true);
    let mut next = json!({"rooms":[room(A,IP)]});
    next["rooms"][0]["enabled"] = json!(false);
    next["rooms"][0]["status"] = json!("disabled");
    guard
        .check_desktop(
            &mut state,
            &connection,
            &id,
            None,
            &mut next,
            Some(&Snapshot::default()),
        )
        .await
        .unwrap();
    assert!(state.claims.is_empty());
    assert_eq!(next["rooms"][0]["enabled"], false);
    assert!(next["rooms"][0].get("legacy_paused").is_none());
}

#[tokio::test]
async fn service_checks_only_its_scoped_view_and_rejects_a_different_device() {
    let (listener, connection) = fixture().await;
    let key = scoped_key(&identity().token);
    let guard = Reservations::default();
    let mut state = Checked::default();
    for device in [B, A] {
        let (result, body) = tokio::join!(
            guard.check_service(&mut state, &connection, A, &key),
            exchange(
                &listener,
                "GET",
                PATH,
                &key,
                json!({"device_id":device,"rooms":[]})
            )
        );
        assert!(body.is_null());
        assert_eq!(result.is_ok(), device == A);
    }
}
