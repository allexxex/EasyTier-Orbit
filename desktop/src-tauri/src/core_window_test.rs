//! Offline harness for the production Vue bundle and native verifier.
//! The folder picker and tray menu are simulated. No device, network,
//! credential store, updater, real tray or startup commands are registered.
use crate::{runtime, shell};
use std::sync::atomic::{AtomicU32, Ordering};
use std::{env, path::PathBuf, time::Duration};
use tauri::{AppHandle, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

#[tauri::command]
async fn core_status(window: WebviewWindow) -> Result<serde_json::Value, String> {
    shell::core_status(window).await
}

#[tauri::command]
async fn import_core(window: WebviewWindow) -> Result<Option<String>, String> {
    if shell::core_status(window).await?["status"] != "missing" {
        return Err("core_exists".into());
    }
    let path = env::var("ORBIT_TEST_CORE").map_err(|_| "core_source")?;
    tauri::async_runtime::spawn_blocking(move || runtime::import(&path).map(Some))
        .await
        .map_err(|_| "core_write")?
}

#[tauri::command]
fn service_mode() -> serde_json::Value {
    serde_json::json!({"installed": false, "running": false, "enabled": false, "origins": []})
}

// Exercise the real Tauri event bridge without putting an icon in the host tray.
static REVISION: AtomicU32 = AtomicU32::new(0);

#[tauri::command]
fn tray_profiles(generation: u32, rows: Vec<crate::tray::Row>) {
    if rows.len() == 2 {
        REVISION.store(generation, Ordering::SeqCst);
    }
}

#[tauri::command]
fn pick_from_tray(app: AppHandle) -> bool {
    let revision = REVISION.load(Ordering::SeqCst);
    revision != 0 && crate::tray::target(&app, &format!("pick:{revision}:1"))
}

#[tauri::command]
fn finish(app: AppHandle, passed: bool) {
    app.exit(if passed { 0 } else { 1 });
}

#[test]
#[ignore = "run tests/core-window.ps1 with the original extracted 2.7.2 files"]
fn native_import() {
    let exe = env::current_exe().unwrap();
    let dir = exe.parent().unwrap();
    assert_eq!(dir.parent(), Some(env::temp_dir().as_path()));
    assert!(dir
        .file_name()
        .unwrap()
        .to_string_lossy()
        .starts_with("orbit-core-test-"));
    assert_eq!(dir.read_dir().unwrap().count(), 1);
    assert_eq!(runtime::status().unwrap(), "missing");
    let data: PathBuf = dir.join("webview");
    let mut ctx = tauri::generate_context!();
    ctx.config_mut().app.windows.clear();
    ctx.config_mut().identifier = "io.etorbit.coretest".into();
    let app = tauri::Builder::default()
        .any_thread()
        .invoke_handler(tauri::generate_handler![
            core_status,
            import_core,
            service_mode,
            tray_profiles,
            pick_from_tray,
            finish
        ])
        .setup(move |app| {
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_secs(38));
                handle.exit(2);
            });
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .inner_size(810., 568.)
                .visible(false)
                .skip_taskbar(true)
                .focused(false)
                .data_directory(data)
                .initialization_script(include_str!("../../tests/core-window.js"))
                .build()?;
            Ok(())
        })
        .build(ctx)
        .unwrap();
    assert_eq!(app.run_return(|_, _| {}), 0);
    assert_eq!(runtime::status().unwrap(), "ready");
    assert_eq!(dir.join("core").read_dir().unwrap().count(), 3);
    assert_eq!(
        runtime::import(&env::var("ORBIT_TEST_CORE").unwrap()).unwrap_err(),
        "core_exists"
    );
    println!("[Orbit] PASS WebView2 portable first run, pinned import, non-overwrite and tray event delivery");
}
