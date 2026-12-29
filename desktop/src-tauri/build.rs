fn main() {
    // Shipping clients create Windows TUN adapters. The packaging build opts
    // in to an elevation manifest; release test harnesses must stay runnable.
    println!("cargo:rerun-if-env-changed=ORBIT_RELEASE_ELEVATED");
    println!("cargo:rerun-if-env-changed=ORBIT_CORE_FEED");
    println!("cargo:rerun-if-env-changed=ORBIT_CORE_KEY");
    let elevated = cfg!(feature = "installed")
        || std::env::var("ORBIT_RELEASE_ELEVATED").as_deref() == Ok("1");
    if elevated && std::env::var("PROFILE").as_deref() == Ok("release") {
        println!("cargo:rerun-if-changed=installed.manifest");
        let win =
            tauri_build::WindowsAttributes::new().app_manifest(include_str!("installed.manifest"));
        tauri_build::try_build(tauri_build::Attributes::new().windows_attributes(win))
            .expect("Windows installer manifest");
    } else {
        tauri_build::build();
    }
}
