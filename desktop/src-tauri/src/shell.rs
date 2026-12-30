//! Windows shell for EasyTier Orbit. Only the packaged UI talks to these commands.
use crate::service::Service;
use serde_json::Value;
use std::{
    env, io,
    net::Ipv4Addr,
    path::{Path, PathBuf},
    time::Duration,
};
use tauri::{
    menu::MenuBuilder,
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager, RunEvent, State, Url, WebviewWindow, WindowEvent,
};
use tauri_plugin_clipboard_manager::ClipboardExt;
use winreg::{
    enums::{HKEY_CURRENT_USER, KEY_QUERY_VALUE, KEY_SET_VALUE},
    RegKey,
};

static IMPORTING: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

const MAIN: &str = "main";
const START_ARG: &str = "--orbit-autostart";
const START_NAME: &str = "EasyTierOrbit";
const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";

struct Session {
    service: Service,
    core: PathBuf,
}

impl Session {
    async fn disconnect(&self) {
        let _ = self
            .service
            .device(&self.core, String::new(), "disconnect".into(), Value::Null)
            .await;
    }
}

fn local_origin(url: &Url) -> bool {
    if !url.username().is_empty() || url.password().is_some() {
        return false;
    }
    match (url.scheme(), url.host_str(), url.port()) {
        ("http" | "https", Some("tauri.localhost"), None) => true,
        ("http", Some("127.0.0.1"), Some(5177)) => cfg!(debug_assertions),
        _ => false,
    }
}

fn check_view(window: &WebviewWindow) -> Result<(), String> {
    if window.label() == MAIN && window.url().is_ok_and(|url| local_origin(&url)) {
        Ok(())
    } else {
        Err("forbidden".into())
    }
}

#[tauri::command]
pub(crate) async fn core_status(window: WebviewWindow) -> Result<Value, String> {
    check_view(&window)?;
    tauri::async_runtime::spawn_blocking(crate::versions::status)
        .await
        .map_err(|_| "core_check")?
}

#[tauri::command]
async fn core_versions(
    window: WebviewWindow,
    session: State<'_, Session>,
    manager: State<'_, crate::versions::Manager>,
    action: String,
    id: String,
) -> Result<Value, String> {
    use crate::{catalog, versions};
    check_view(&window)?;
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    if id.len() > 64 {
        return Err("invalid_request".into());
    }
    if action == "list" && id.is_empty() {
        let mut releases = manager.releases.try_lock().map_err(|_| "core_busy")?;
        *releases = catalog::fetch().await?;
        return Ok(serde_json::json!(*releases));
    }
    let guard = IMPORTING.try_lock().map_err(|_| "core_busy")?;
    if action == "cancel" {
        let mut pending = manager.preview.lock().await;
        if pending.as_ref().is_some_and(|p| p.matches(&id)) {
            *pending = None
        }
        return Ok(Value::Null);
    }
    drop(session.service.core_change().await?);
    if action == "preview" && id.is_empty() {
        *manager.preview.lock().await = None;
        let owner = window.hwnd().map_err(|_| "picker_failed")?.0 as isize;
        let preview = tauri::async_runtime::spawn_blocking(move || {
            crate::picker::pick(owner)?
                .map(versions::Preview::open)
                .transpose()
        })
        .await
        .map_err(|_| "core_source")??;
        let view = preview
            .as_ref()
            .map(versions::Preview::view)
            .unwrap_or(Value::Null);
        *manager.preview.lock().await = preview;
        return Ok(view);
    }
    let bytes = if matches!(action.as_str(), "download" | "auto_download") {
        let release = manager
            .releases
            .lock()
            .await
            .iter()
            .find(|r| r.version == id && r.compatible)
            .cloned()
            .ok_or("core_incompatible")?;
        Some(catalog::download(&release).await?)
    } else {
        None
    };
    let preview = if action == "import" {
        manager.preview.lock().await.take()
    } else {
        None
    };
    // Do not hold a server lock over a download or the folder picker.
    let lease = session.service.core_change().await?;
    let base = session.core.clone();
    tauri::async_runtime::spawn_blocking(move || {
        // Cancellation of the IPC future must not unlock a running activation.
        let _lease = lease;
        let _guard = guard;
        match action.as_str() {
            "download" => versions::install(&base, &id, bytes.ok_or("core_download_invalid")?),
            "auto_download" => {
                versions::install_auto(&base, &id, bytes.ok_or("core_download_invalid")?)
            }
            "import" => preview.ok_or("core_custom_changed")?.confirm(&base, &id),
            "select" => versions::select(&base, &id, false),
            "rollback" => versions::select(&base, &id, true),
            "remove" => versions::remove(&base, &id),
            _ => Err("invalid_request".into()),
        }
    })
    .await
    .map_err(|_| "core_write")?
}

// A path never crosses the webview boundary. Only the folder picked by the
// user in this operation can be used, and only one picker may be open.
#[tauri::command]
async fn import_core(
    window: WebviewWindow,
    session: State<'_, Session>,
) -> Result<Option<String>, String> {
    check_view(&window)?;
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    let guard = IMPORTING.try_lock().map_err(|_| "core_busy")?;
    drop(session.service.core_change().await?);
    let owner = window.hwnd().map_err(|_| "picker_failed")?.0 as isize;
    let path = tauri::async_runtime::spawn_blocking(move || crate::picker::pick(owner))
        .await
        .map_err(|_| "picker_failed")??;
    let Some(path) = path else { return Ok(None) };
    let lease = session.service.core_change().await?;
    tauri::async_runtime::spawn_blocking(move || {
        let _lease = lease;
        let _guard = guard;
        crate::runtime::import(path.to_str().ok_or("core_source")?).map(Some)
    })
    .await
    .map_err(|_| "core_write")?
}

#[tauri::command]
async fn download_core(
    window: WebviewWindow,
    session: State<'_, Session>,
) -> Result<String, String> {
    check_view(&window)?;
    if cfg!(feature = "installed") {
        return Err("core_installed".into());
    }
    let _guard = IMPORTING.try_lock().map_err(|_| "core_busy")?;
    crate::download::download(&session.service).await
}

#[tauri::command]
async fn network_check(
    window: WebviewWindow,
    session: State<'_, Session>,
    base: Option<String>,
    rooms: Vec<crate::inspection::RoomTarget>,
) -> Result<crate::inspection::Report, String> {
    check_view(&window)?;
    crate::inspection::inspect(&session.service, base, rooms).await
}

#[tauri::command]
async fn tray_profiles(
    window: WebviewWindow,
    generation: u32,
    rows: Vec<crate::tray::Row>,
) -> Result<(), String> {
    check_view(&window)?;
    crate::tray::refresh(window.app_handle(), generation, rows)
}

#[tauri::command]
fn copy_invite(window: WebviewWindow, base: String, code: String) -> Result<(), String> {
    check_view(&window)?;
    let link = crate::service::invitation(&base, &code)?;
    window
        .clipboard()
        .write_text(link)
        .map_err(|_| "clipboard".into())
}

// Only this fixed HTTPS destination may be opened, never a caller-supplied URL.
#[tauri::command]
fn core_release(window: WebviewWindow) -> Result<(), String> {
    use windows::{
        core::{w, PCWSTR},
        Win32::UI::{Shell::ShellExecuteW, WindowsAndMessaging::SW_SHOWNORMAL},
    };
    check_view(&window)?;
    let result = unsafe {
        ShellExecuteW(
            Some(window.hwnd().map_err(|_| "core_link")?),
            w!("open"),
            w!("https://github.com/EasyTier/EasyTier/releases/tag/v2.7.2"),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        )
    };
    if result.0 as isize <= 32 {
        return Err("core_link".into());
    }
    Ok(())
}

#[tauri::command]
async fn device(
    window: WebviewWindow,
    session: State<'_, Session>,
    base: String,
    action: String,
    payload: Value,
) -> Result<Value, String> {
    check_view(&window)?;
    let result = session
        .service
        .device(&session.core, base, action, payload)
        .await;
    if crate::versions::changed() {
        let _ = window.emit("core-changed", ());
    }
    result
}

#[tauri::command]
async fn server_certificate(
    window: WebviewWindow,
    session: State<'_, Session>,
    base: String,
    action: String,
    fingerprint: String,
) -> Result<Value, String> {
    check_view(&window)?;
    session
        .service
        .certificate(&base, &action, &fingerprint)
        .await
}

#[tauri::command]
async fn admin(
    window: WebviewWindow,
    session: State<'_, Session>,
    base: String,
    path: String,
    method: String,
    body: Value,
) -> Result<Value, String> {
    check_view(&window)?;
    session.service.admin(base, path, method, body).await
}

#[tauri::command]
async fn lock(window: WebviewWindow, session: State<'_, Session>) -> Result<(), String> {
    check_view(&window)?;
    session.service.lock().await;
    Ok(())
}

fn virtual_ip(value: &str) -> bool {
    // Rooms issue host addresses on private /24 networks only.
    value
        .parse::<Ipv4Addr>()
        .is_ok_and(|ip| ip.is_private() && (1..=254).contains(&ip.octets()[3]))
}

#[tauri::command]
async fn copy_ip(window: WebviewWindow, ip: String) -> Result<(), String> {
    check_view(&window)?;
    if !virtual_ip(&ip) {
        return Err("invalid_ip".into());
    }
    window
        .clipboard()
        .write_text(ip)
        .map_err(|_| "clipboard".into())
}

fn startup_command(path: &Path) -> io::Result<String> {
    let exe = path.to_str().ok_or(io::ErrorKind::InvalidInput)?;
    if !path.is_absolute() || exe.contains(['"', '\0', '\n', '\r']) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(format!(r#""{exe}" {START_ARG}"#))
}

fn startup_setting(enabled: Option<bool>) -> io::Result<bool> {
    let command = startup_command(&env::current_exe()?)?;
    let user = RegKey::predef(HKEY_CURRENT_USER);
    // Status queries never create a key or request write access.
    let entry = match user
        .open_subkey_with_flags(RUN_KEY, KEY_QUERY_VALUE)
        .and_then(|key| key.get_value::<String, _>(START_NAME))
    {
        Ok(value) => Some(value),
        Err(e) if e.kind() == io::ErrorKind::NotFound => None,
        Err(e) => return Err(e),
    };
    let active = entry.as_ref() == Some(&command);
    match enabled {
        Some(true) if !active => {
            if entry.as_ref().is_some_and(|v| !v.ends_with(START_ARG)) {
                return Err(io::ErrorKind::AlreadyExists.into());
            }
            let (key, _) = user.create_subkey_with_flags(RUN_KEY, KEY_SET_VALUE)?;
            key.set_value(START_NAME, &command)?;
            Ok(true)
        }
        Some(false) if active => {
            user.open_subkey_with_flags(RUN_KEY, KEY_SET_VALUE)?
                .delete_value(START_NAME)?;
            Ok(false)
        }
        _ => Ok(active),
    }
}

#[tauri::command]
async fn orbit_update(
    window: WebviewWindow,
    updater: State<'_, crate::update::Updater>,
    session: State<'_, Session>,
    action: String,
    channel: Option<String>,
) -> Result<crate::update::Status, String> {
    check_view(&window)?;
    let guard = if action == "install" && !cfg!(feature = "installed") {
        let import = IMPORTING.try_lock().map_err(|_| "update_busy")?;
        let disconnected = session
            .service
            .core_change()
            .await
            .map_err(|_| "update_connected")?;
        Some(((import, disconnected), window.app_handle().clone()))
    } else {
        None
    };
    let status = updater
        .run(&action, channel.as_deref().unwrap_or("stable"), guard)
        .await
        .map_err(str::to_owned)?;
    if action == "install" && cfg!(feature = "installed") {
        window.app_handle().exit(0);
    }
    Ok(status)
}

#[tauri::command]
async fn save_diagnostics(window: WebviewWindow, report: String) -> Result<String, String> {
    check_view(&window)?;
    let dest = window
        .app_handle()
        .path()
        .download_dir()
        .map_err(|_| "diagnostics_save")?;
    crate::diagnostics::save(&dest, &report).map_err(|_| "diagnostics_save".into())
}

#[tauri::command]
async fn service_mode(
    window: WebviewWindow,
    session: State<'_, Session>,
    enabled: Option<bool>,
) -> Result<crate::service::host::Status, String> {
    check_view(&window)?;
    session.service.service_mode(&session.core, enabled).await
}

#[tauri::command]
async fn autostart(window: WebviewWindow, enabled: Option<bool>) -> Result<bool, String> {
    check_view(&window)?;
    startup_setting(enabled).map_err(|_| "autostart".into())
}

fn privacy_lock(handle: &AppHandle) {
    let _ = handle.emit_to(MAIN, "private-lock", ());
    let app = handle.clone();
    tauri::async_runtime::spawn(async move {
        app.state::<Session>().service.lock().await;
    });
}

#[tauri::command]
async fn window_action(window: WebviewWindow, action: String) -> Result<(), String> {
    check_view(&window)?;
    let handle = window.app_handle();
    match action.as_str() {
        "min" => {
            privacy_lock(handle);
            window.minimize()
        }
        "max" => {
            if window.is_maximized().map_err(|_| "window")? {
                window.unmaximize()
            } else {
                window.maximize()
            }
        }
        "close" => {
            privacy_lock(handle);
            window.hide()
        }
        "quit" => {
            if !crate::update::request_exit() {
                return Err("update_busy".into());
            }
            handle.exit(0);
            Ok(())
        }
        _ => return Err("invalid_action".into()),
    }
    .map_err(|_| "window".into())
}

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN) {
        let _ = window.show();
        if window.is_minimized().unwrap_or(false) {
            let _ = window.unminimize();
        }
        let _ = window.set_focus();
    }
}

fn tray(app: &tauri::App) -> tauri::Result<()> {
    let menu = MenuBuilder::new(app)
        .text("open", "打开 EasyTier Orbit")
        .text("disconnect", "断开所有服务器")
        .separator()
        .text("quit", "退出 EasyTier Orbit")
        .build()?;
    let icon = app
        .default_window_icon()
        .cloned()
        .ok_or_else(|| io::Error::from(io::ErrorKind::NotFound))?;
    TrayIconBuilder::with_id("orbit-tray")
        .icon(icon)
        .tooltip("EasyTier Orbit")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if matches!(
                event,
                TrayIconEvent::Click {
                    button: MouseButton::Left,
                    button_state: MouseButtonState::Up,
                    ..
                }
            ) {
                show_main(tray.app_handle());
            }
        })
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => show_main(app),
            "disconnect" => {
                privacy_lock(app);
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    app.state::<Session>().disconnect().await;
                    let _ = app.emit_to(MAIN, "tray-disconnect", ());
                });
            }
            "quit" => {
                if crate::update::request_exit() {
                    app.exit(0);
                }
            }
            other => {
                if crate::tray::target(app, other) {
                    show_main(app);
                }
            }
        })
        .build(app)?;
    Ok(())
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            show_main(app)
        }))
        .plugin(
            tauri::plugin::Builder::<tauri::Wry>::new("orbit-local")
                .on_navigation(|view, url| view.label() == MAIN && local_origin(url))
                .build(),
        )
        .plugin(tauri_plugin_clipboard_manager::init())
        .manage(crate::update::Updater::default())
        .manage(crate::versions::Manager::default())
        .invoke_handler(tauri::generate_handler![
            device,
            server_certificate,
            admin,
            core_status,
            core_versions,
            import_core,
            download_core,
            network_check,
            tray_profiles,
            copy_invite,
            core_release,
            lock,
            copy_ip,
            orbit_update,
            save_diagnostics,
            service_mode,
            autostart,
            window_action
        ])
        .setup(|app| {
            app.manage(Session {
                service: Service::default(),
                core: crate::runtime::app_dir()?.join("core"),
            });
            tray(app)?;
            if env::args_os().nth(1).is_some_and(|arg| arg == START_ARG) {
                if let Some(main) = app.get_webview_window(MAIN) {
                    main.hide()?;
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() != MAIN {
                return;
            }
            match event {
                WindowEvent::CloseRequested { api, .. } => {
                    privacy_lock(window.app_handle());
                    if window.hide().is_ok() {
                        api.prevent_close();
                    }
                }
                WindowEvent::Resized(_) if window.is_minimized().unwrap_or(false) => {
                    privacy_lock(window.app_handle());
                }
                _ => {}
            }
        })
        .build(tauri::generate_context!())
        .expect("EasyTier Orbit could not start");
    app.run(|app, event| {
        if let RunEvent::ExitRequested { ref api, .. } = event {
            if !crate::update::request_exit() {
                api.prevent_exit();
            }
        }
        if let RunEvent::Exit = event {
            // App::run may exit the process before Rust destructors run.
            // Release all owned cores, with job close as a final fallback.
            if let Some(session) = app.try_state::<Session>() {
                tauri::async_runtime::block_on(async {
                    let _ = tokio::time::timeout(Duration::from_secs(4), async {
                        session.service.lock().await;
                        session.service.exit_desktop().await;
                    })
                    .await;
                });
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tauri::command(rename = "core_status")]
    fn lab_core_status(session: State<'_, Session>) -> Result<&'static str, String> {
        // The network lab uses a separate runtime outside the test executable's folder.
        crate::engine::Engine::preflight(&session.core)?;
        Ok("ready")
    }

    #[tauri::command]
    fn checkpoint(app: AppHandle, stage: String) {
        match stage.as_str() {
            "injected"
            | "landing"
            | "settings"
            | "console_login"
            | "device_pending"
            | "native_admin_devices"
            | "native_room_created"
            | "native_room_assignment"
            | "native_settings_and_audit"
            | "second_connected"
            | "profile_reload"
            | "other_connection_preserved"
            | "admin_locked"
            | "admin_configured"
            | "disconnected" => println!("[ORBIT] PASS {stage}"),
            "pass" => app.exit(0),
            _ => app.exit(1),
        }
    }

    #[test]
    #[ignore = "run via node tests/live.mjs --webview"]
    fn isolated_window() {
        use tauri::{WebviewUrl, WebviewWindowBuilder};
        let mut script = include_str!("../../tests/window.js").to_string();
        for key in [
            "ORBIT_LAB_GATEWAY",
            "ORBIT_LAB_CONSOLE",
            "ORBIT_LAB_LOGIN",
            "ORBIT_LAB_SECOND_GATEWAY",
            "ORBIT_LAB_SECOND_CONSOLE",
        ] {
            let field = env::var(key).expect("temporary lab required");
            if key.ends_with("LOGIN") {
                assert!(field.len() == 48 && field.bytes().all(|c| c.is_ascii_hexdigit()));
            } else {
                assert!(field
                    .strip_prefix("http://127.0.0.1:")
                    .is_some_and(|s| s.parse::<u16>().is_ok_and(|p| p > 1023)));
            }
            script = script.replace(key, &field);
        }
        // WebView2 can keep files open until process exit. The test launcher
        // creates the disposable profile and removes it after Cargo returns.
        let data = PathBuf::from(env::var_os("ORBIT_LAB_PROFILE").expect("temporary profile"));
        assert_eq!(data.parent(), Some(env::temp_dir().as_path()));
        assert!(data
            .file_name()
            .unwrap()
            .to_string_lossy()
            .starts_with("orbit-test-"));
        assert_eq!(data.read_dir().unwrap().count(), 0);
        let mut ctx = tauri::generate_context!();
        ctx.config_mut().app.windows.clear();
        ctx.config_mut().identifier = "io.etorbit.windowtest".into();
        let built = tauri::Builder::default()
            .any_thread()
            .manage(Session {
                service: Service::default(),
                core: Path::new(env!("CARGO_MANIFEST_DIR")).join("core"),
            })
            .invoke_handler(tauri::generate_handler![
                device,
                server_certificate,
                admin,
                lock,
                autostart,
                lab_core_status,
                checkpoint
            ])
            .setup(move |app| {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(Duration::from_secs(55));
                    handle.exit(2);
                });
                WebviewWindowBuilder::new(app, MAIN, WebviewUrl::App("index.html".into()))
                    .inner_size(1010., 696.)
                    .visible(false)
                    .skip_taskbar(true)
                    .focused(false)
                    .data_directory(data)
                    .initialization_script(script)
                    .build()?;
                Ok(())
            })
            .build(ctx)
            .unwrap();
        println!("[ORBIT] PASS webview_created");
        let result = built.run_return(|app, evt| {
            if matches!(evt, RunEvent::Exit) {
                let s = app.state::<Session>();
                tauri::async_runtime::block_on(async {
                    s.service.lock().await;
                    s.disconnect().await;
                });
            }
        });
        assert_eq!(result, 0);
        println!("[ORBIT] PASS native_cleanup");
    }

    #[test]
    fn only_bundled_ui_and_debug_loopback() {
        let allowed = |raw| local_origin(&Url::parse(raw).unwrap());
        assert!(allowed("http://tauri.localhost/index.html"));
        assert_eq!(allowed("http://127.0.0.1:5177/"), cfg!(debug_assertions));
        for url in [
            "http://tauri.localhost:8080/",
            "https://tauri.localhost.example.org/",
            "http://console@tauri.localhost/",
            "http://127.0.0.1:5178/",
            "file:///index.html",
        ] {
            assert!(!allowed(url));
        }
    }

    #[test]
    fn clipboard_only_accepts_virtual_host_addresses() {
        for ip in ["10.0.1.1", "172.16.0.254", "192.168.77.7"] {
            assert!(virtual_ip(ip));
        }
        for ip in [
            "10.0.1.0",
            "192.168.1.255",
            "127.0.0.1",
            "2001:db8::1",
            "8.8.8.8",
            "10.0.1.2\r\n",
        ] {
            assert!(!virtual_ip(ip));
        }
    }

    #[test]
    fn startup_quotes_the_executable_without_accessing_the_registry() {
        let path = Path::new(r"C:\Games & Tools\Orbit\easytier-orbit.exe");
        assert_eq!(
            startup_command(path).unwrap(),
            r#""C:\Games & Tools\Orbit\easytier-orbit.exe" --orbit-autostart"#
        );
        assert!(startup_command(Path::new("orbit.exe")).is_err());
    }
}
