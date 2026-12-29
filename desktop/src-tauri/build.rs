fn main() {
    // Keep unit tests and development builds runnable without elevation.
    if cfg!(feature = "installed") && std::env::var("PROFILE").as_deref() == Ok("release") {
        println!("cargo:rerun-if-changed=installed.manifest");
        let win =
            tauri_build::WindowsAttributes::new().app_manifest(include_str!("installed.manifest"));
        tauri_build::try_build(tauri_build::Attributes::new().windows_attributes(win))
            .expect("Windows installer manifest");
    } else {
        tauri_build::build();
    }
}
