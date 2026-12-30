use super::*;

const ID: &str = "123e4567-e89b-12d3-a456-426614174000";
const OTHER: &str = "123e4567-e89b-12d3-a456-426614174001";
const OWN: &str = "orb-986c0dc956d";
const IP: Ipv4Addr = Ipv4Addr::new(10, 84, 7, 1);
const NEIGHBOR: Ipv4Addr = Ipv4Addr::new(10, 84, 7, 2);
const OUTSIDE: Ipv4Addr = Ipv4Addr::new(10, 84, 12, 1);

fn target(ip: Ipv4Addr, instance: &str) -> RoomTarget {
    RoomTarget {
        virtual_ip: ip,
        instance_id: instance.into(),
    }
}

#[test]
fn room_networks_and_active_interfaces() {
    let a = || target(IP, ID);
    let b = || target(NEIGHBOR, OTHER);
    let c = || target(OUTSIDE, OTHER);
    let normal = Snapshot::fixture(&[(OWN, IP, 24), ("et_1", OUTSIDE, 24)]);
    assert_eq!(matches(&[a()], &normal), (1, false));
    assert_eq!(
        matches(&[a()], &Snapshot::fixture(&[("et_1", OUTSIDE, 16)])),
        (0, true)
    );
    assert_eq!(matches(&[a(), b()], &Snapshot::default()), (0, true));
    let mine = Snapshot::fixture(&[(OWN, IP, 24)]);
    assert_eq!(matches(&[a(), a()], &mine), (1, true));
    assert_eq!(matches(&[a(), target(IP, OTHER)], &mine), (1, true));
    let other = device_name(OTHER);
    let duplicate = Snapshot::fixture(&[(OWN, IP, 24), (&other, IP, 24)]);
    assert_eq!(matches(&[a(), target(IP, OTHER)], &duplicate), (2, true));
    assert_eq!(matches(&[a()], &duplicate), (1, true));
    assert_eq!(matches(&[a(), c()], &mine), (1, false));
}

#[test]
fn only_the_expected_preferred_address_and_prefix_count() {
    assert_eq!(device_name(ID), OWN);
    let mut local = Snapshot::fixture(&[("ORB-986C0DC956D", IP, 24)]);
    assert!(local.owns(IP, ID));
    assert!(!local.owns(IP, OTHER));
    assert_eq!(local.conflict(IP, OTHER), Some("ip"));
    local.adapters.get_mut(&0).unwrap().addresses[0].preferred = false;
    assert!(!local.owns(IP, ID));
    assert_eq!(local.conflict(IP, ID), None);
    local.adapters.get_mut(&0).unwrap().addresses[0].duplicate = true;
    assert_eq!(local.conflict(IP, ID), Some("ip"));
    let wrong = Snapshot::fixture(&[(OWN, IP, 32)]);
    assert!(!wrong.owns(IP, ID));
    assert_eq!(wrong.conflict(IP, ID), None);
    assert_eq!(
        Snapshot::fixture(&[(OWN, OUTSIDE, 24)]).conflict(IP, ID),
        Some("interface")
    );
    assert_eq!(
        Snapshot::fixture(&[(OWN, Ipv4Addr::new(169, 254, 1, 2), 16)]).conflict(IP, ID),
        None
    );
}

#[test]
fn unrelated_routes_and_own_routes_do_not_block_another_room() {
    let mut local = Snapshot::fixture(&[(OWN, IP, 24), ("VPN", OUTSIDE, 24)]);
    local.adapters.get_mut(&0).unwrap().routes = vec![(IP, 24), (IP, 32)];
    local.adapters.get_mut(&1).unwrap().routes = vec![(OUTSIDE, 32)];
    assert_eq!(local.conflict(IP, ID), None);
    for prefix in [24, 25, 32] {
        local.adapters.get_mut(&1).unwrap().routes = vec![(NEIGHBOR, prefix)];
        assert_eq!(local.conflict(IP, ID), Some("route"));
        assert_eq!(local.conflict_adapter(IP, ID).as_deref(), Some("VPN"));
        assert_eq!(local.conflict(Ipv4Addr::new(10, 84, 8, 1), OTHER), None);
    }
}

#[test]
fn exact_ip_beats_route_or_subnet_and_names_are_bounded_local_labels() {
    let foreign = format!("  VPN\n\u{202e}{}", "a".repeat(100));
    let mut local = Snapshot::fixture(&[(OWN, IP, 24), ("LAN", NEIGHBOR, 24), (&foreign, IP, 32)]);
    local.adapters.get_mut(&1).unwrap().routes = vec![(IP, 24)];
    assert_eq!(local.conflict(IP, ID), Some("ip"));
    let name = local.conflict_adapter(IP, ID).unwrap();
    assert!(name.starts_with("VPNa") && name.len() <= 64);
    local.adapters.remove(&2);
    assert_eq!(local.conflict(IP, ID), Some("subnet"));
}

fn running(ip: Ipv4Addr, instance: &str) -> Value {
    json!({
        "status":"running","virtual_ip":ip,"instance_id":instance,"latency_ms":12,"peers":1,
        "members":[{"connection":"relay","relay_index":1,"link_latency_ms":12}]
    })
}

#[test]
fn absent_or_wrong_prefix_does_not_claim_connected() {
    let mut data = json!({"rooms":[
        running(IP, ID), running(OUTSIDE, OTHER),
        {"status":"ip_mismatch", "virtual_ip":"10.72.3.1"}
    ]});
    let local = Snapshot::fixture(&[(OWN, IP, 32), (&device_name(OTHER), OUTSIDE, 24)]);
    verify_room_interfaces(&mut data, Some(&local));
    let first = &data["rooms"][0];
    assert_eq!(first["status"], "ip_unassigned");
    assert!(first["latency_ms"].is_null());
    assert!(first["members"][0].get("connection").is_none());
    assert_eq!(data["rooms"][1]["status"], "running");
    assert_eq!(data["rooms"][2]["status"], "ip_mismatch");
}

#[test]
fn foreign_address_cannot_mask_missing_tun_or_break_a_healthy_sibling() {
    let mut data = json!({"rooms":[running(IP, ID), running(OUTSIDE, OTHER)]});
    let local = Snapshot::fixture(&[("et_1", IP, 24), (&device_name(OTHER), OUTSIDE, 24)]);
    verify_room_interfaces(&mut data, Some(&local));
    let first = &data["rooms"][0];
    assert_eq!(first["status"], "network_conflict");
    assert_eq!(first["conflict_reason"], "ip");
    assert_eq!(first["conflict_adapter"], "et_1");
    assert!(first["peers"].is_null());
    assert_eq!(first["members"][0], json!({}));
    assert_eq!(data["rooms"][1], running(OUTSIDE, OTHER));
    assert_eq!(matches(&[target(IP, ID)], &local), (0, true));
}

#[test]
fn failed_enumeration_never_confirms_connectivity() {
    let mut data = json!({"rooms":[running(IP, ID), {"status":"disabled"}]});
    verify_room_interfaces(&mut data, None);
    assert_eq!(data["rooms"][0]["status"], "network_unverified");
    assert!(data["rooms"][0]["latency_ms"].is_null());
    assert_eq!(data["rooms"][0]["members"][0], json!({}));
    assert_eq!(data["rooms"][1]["status"], "disabled");
}

#[tokio::test]
async fn offline_check_is_read_only_and_returns_only_verdicts() {
    let v = inspect(&Service::default(), None, vec![]).await.unwrap();
    assert_eq!(v.endpoint, "skipped");
    assert_eq!(v.expected, 0);
    assert!(v.elevated.is_some());
    assert_eq!(v.matched, Some(0));
    assert_eq!(v.overlap, Some(false));
    assert_eq!(
        serde_json::to_value(&v).unwrap().as_object().unwrap().len(),
        6
    );
}
