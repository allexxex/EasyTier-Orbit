//! Only run inside an expendable no-NIC Windows guest, on read-only fixture media.
//! This test actually launches the selected executables. Never run it on a workstation.
use crate::{catalog, download, engine::Engine, runtime, versions};
use std::{
    env, fs,
    path::{Path, PathBuf},
    time::Duration,
};

fn media(name: &str) -> Vec<u8> {
    let path = PathBuf::from(env::var_os(name).unwrap());
    assert!(path.is_absolute() && path.parent().unwrap().parent().is_none());
    assert!(!path.starts_with(r"C:\"));
    fs::read(path).unwrap()
}
fn current() -> String {
    let data = versions::status().unwrap();
    assert_eq!(data["status"], "ready");
    data["active"].as_str().unwrap().to_owned()
}
fn run(engine: &mut Engine, base: &Path) {
    engine
        .ensure(
            base,
            "ffffffff-ffff-4a4a-a0a0-000000000001",
            "orbit-guest",
            "tcp://127.0.0.1:35599/lab",
            "",
        )
        .unwrap();
}
#[test]
#[ignore = "only the dedicated disconnected Windows test guest may run this"]
fn isolated_versions() {
    assert_eq!(env::var("ORBIT_VERSION_TEST_VM").unwrap(), "1");
    assert_eq!(env::var("COMPUTERNAME").unwrap(), "ORBIT-VM-06");
    let dir = runtime::app_dir().unwrap();
    assert_eq!(dir, Path::new(r"C:\OrbitLiteLab\versions"));
    let base = dir.join("core");
    assert!(!base.exists());
    assert_eq!(versions::status().unwrap()["status"], "missing");
    let primary = download::unpack(&media("ORBIT_TEST_CORE_ZIP")).unwrap();
    let release = catalog::Release {
        version: "2.6.4".into(),
        compatible: true,
        size: 32657720,
        digest: "27af91e270e554709b048bd32327fefd2dfce5062ae1e8701af7550c6f525f84".into(),
    };
    let mut bytes = media("ORBIT_TEST_SECOND_ZIP");
    let second = catalog::unpack(&bytes, &release).unwrap();
    bytes[45] ^= 1;
    assert!(catalog::unpack(&bytes, &release).is_err());
    drop(bytes);
    println!("[Orbit] PASS archive_hashes");
    versions::install(&base, "2.6.4", second.clone()).unwrap();
    let first = current();
    assert!(!base.exists());
    assert!(versions::remove(&base, &first).is_err());
    let initial = versions::resolve(&base).unwrap();
    let cache = initial.path.parent().unwrap().to_owned();
    let broken = initial.path.join("Packet.dll");
    drop(initial);
    fs::write(&broken, b"damaged first install").unwrap();
    assert_eq!(versions::status().unwrap()["status"], "invalid");
    versions::install(&base, "2.6.4", second.clone()).unwrap();
    let repaired = current();
    assert_ne!(first, repaired);
    versions::remove(&base, &first).unwrap();
    assert_eq!(fs::read(&broken).unwrap(), b"damaged first install");
    fs::write(cache.join(&repaired).join("Packet.dll"), b"damaged").unwrap();
    versions::remove(&base, &repaired).unwrap();
    assert_eq!(versions::status().unwrap()["status"], "missing");
    println!("[Orbit] PASS no_baseline_repair_and_cleanup");
    runtime::import_download(primary).unwrap();
    let original = current();
    assert_eq!(original, "builtin");
    crate::engine::probe_version(&base).unwrap();
    println!("[Orbit] PASS builtin_probe");
    let mut engine = Engine::default();
    versions::install(&base, "2.6.4", second).unwrap();
    let alternate = current();
    assert_ne!(alternate, original);
    assert_eq!(versions::status().unwrap()["previous"], original);
    run(&mut engine, &base);
    std::thread::sleep(Duration::from_millis(650));
    run(&mut engine, &base);
    assert_eq!(current(), alternate);
    engine.stop();
    println!("[Orbit] PASS official_switch");
    assert!(versions::remove(&base, &alternate).is_err());
    assert!(versions::remove(&base, &original).is_err());
    assert!(versions::select(&base, &alternate, true).is_err());
    versions::select(&base, &original, true).unwrap();
    assert!(versions::remove(&base, &alternate).is_err());
    assert_eq!(current(), original);
    versions::select(&base, &alternate, false).unwrap();
    assert_eq!(current(), alternate);
    versions::select(&base, &original, false).unwrap();
    println!("[Orbit] PASS manual_rollback_and_reselect");

    let custom = dir.join("selected");
    fs::create_dir(&custom).unwrap();
    for (name, _) in crate::engine::PINNED {
        fs::copy(base.join(name), custom.join(name)).unwrap();
    }
    let preview = versions::Preview::open(custom.clone()).unwrap();
    let ticket = preview.view()["id"].as_str().unwrap().to_owned();
    assert_eq!(current(), original);
    let fake = media("ORBIT_TEST_FAIL_EXE");
    fs::write(custom.join("easytier-core.exe"), &fake).unwrap();
    assert_eq!(
        preview.confirm(&base, &ticket).unwrap_err(),
        "core_custom_changed"
    );
    assert_eq!(current(), original);
    println!("[Orbit] PASS preview_mutation_rejected");

    let preview = versions::Preview::open(custom.clone()).unwrap();
    let ticket = preview.view()["id"].as_str().unwrap().to_owned();
    let data = preview.confirm(&base, &ticket).unwrap();
    assert_eq!(
        data["installed"].as_array().unwrap().last().unwrap()["custom"],
        true
    );
    assert_ne!(current(), original);
    // The test fixture passes --version and exits immediately on a real launch.
    // The previous engine must take over this same call, on loopback only.
    run(&mut engine, &base);
    std::thread::sleep(Duration::from_millis(500));
    run(&mut engine, &base);
    assert_eq!(current(), original);
    assert_eq!(versions::status().unwrap()["rollback"], true);
    engine.stop();
    println!("[Orbit] PASS custom_first_launch_automatic_rollback");

    versions::select(&base, &alternate, false).unwrap();
    let selected = versions::resolve(&base).unwrap();
    let file = selected.path.join("Packet.dll");
    assert!(fs::write(&file, b"locked").is_err());
    drop(selected);
    fs::write(file, b"damaged").unwrap();
    assert_eq!(current(), original);
    assert_eq!(versions::status().unwrap()["rollback"], true);
    assert!(!versions::status().unwrap()["previous"].is_string());
    assert!(versions::select(&base, &alternate, false).is_err());
    assert_eq!(current(), original);
    println!("[Orbit] PASS tampered_dll_automatic_rollback");
    versions::remove(&base, &alternate).unwrap();
    assert!(versions::select(&base, &alternate, false).is_err());
    assert_eq!(current(), original);
    println!("[Orbit] PASS protected_cache_cleanup");
    versions::install(
        &base,
        "2.6.4",
        catalog::unpack(&media("ORBIT_TEST_SECOND_ZIP"), &release).unwrap(),
    )
    .unwrap();
    assert_ne!(current(), original);
    let index = cache.join("selected.dat");
    let mut cipher = fs::read(&index).unwrap();
    let pos = cipher.len() / 2;
    cipher[pos] ^= 1;
    fs::write(&index, &cipher).unwrap();
    assert_eq!(current(), original);
    assert_eq!(versions::status().unwrap()["rollback"], true);
    versions::select(&base, &alternate, false).unwrap_err();
    assert_eq!(fs::read(index).unwrap(), cipher);
    println!("[Orbit] PASS damaged_approval_index_uses_only_baseline");
    versions::install(
        &base,
        "2.6.4",
        catalog::unpack(&media("ORBIT_TEST_SECOND_ZIP"), &release).unwrap(),
    )
    .unwrap();
    assert!(fs::read_dir(&cache).unwrap().flatten().any(|p| p
        .path()
        .extension()
        .is_some_and(|s| s == "invalid")
        && fs::read(p.path()).unwrap() == cipher));
    versions::select(&base, &original, true).unwrap();
    Engine::preflight(&base).unwrap();
    println!("[Orbit] PASS original_still_verified");
    // The disconnected installer harness subsequently drives the actual UI.
    // Seed only its user cache, with the two independently pinned releases.
    if env::var("ORBIT_TEST_LITE_UI").as_deref() == Ok("1") {
        let app =
            PathBuf::from(env::var_os("LOCALAPPDATA").unwrap()).join(r"Programs\EasyTier Orbit");
        assert!(app.join("easytier-orbit.exe").is_file());
        let target = app.join("core");
        assert!(!target.exists());
        versions::install(
            &target,
            "2.7.2",
            download::unpack(&media("ORBIT_TEST_CORE_ZIP")).unwrap(),
        )
        .unwrap();
        let state = versions::install(
            &target,
            "2.6.4",
            catalog::unpack(&media("ORBIT_TEST_SECOND_ZIP"), &release).unwrap(),
        )
        .unwrap();
        assert_eq!(state["installed"].as_array().unwrap().len(), 2);
        assert_eq!(state["previous"], state["installed"][0]["id"]);
        assert!(!target.exists());
        println!("[Orbit] PASS verified_two_version_ui_fixture");
    }
}
