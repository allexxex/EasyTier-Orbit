#![cfg_attr(all(not(debug_assertions), not(test)), windows_subsystem = "windows")]

mod catalog;
mod diagnostics;
mod download;
mod engine;
mod inspection;
mod picker;
mod runtime;
mod service;
mod shell;
mod tls;
mod tray;
mod update;
mod versions;

#[cfg(all(test, not(feature = "installed")))]
mod core_versions_test;
#[cfg(all(test, not(feature = "installed")))]
mod core_window_test;
#[cfg(test)]
mod live_test;

fn main() {
    let arg = std::env::args_os().nth(1);
    if !cfg!(feature = "installed") {
        if arg.as_deref() == Some(std::ffi::OsStr::new("--orbit-update-probe")) {
            std::process::exit(if update::probe() { 0 } else { 1 });
        }
        if arg.as_deref() == Some(std::ffi::OsStr::new("--orbit-updated")) {
            if !update::wait_for_previous() {
                std::process::exit(1);
            }
        }
    }
    if arg.as_deref() == Some(std::ffi::OsStr::new("--ip-gateway")) {
        std::process::exit(if engine::run_ip_gateway().is_ok() {
            0
        } else {
            1
        });
    }
    if arg.as_deref() == Some(std::ffi::OsStr::new("--service")) {
        std::process::exit(
            if cfg!(feature = "installed") && service::host::dispatch() {
                0
            } else {
                1
            },
        );
    }
    if arg.as_deref() == Some(std::ffi::OsStr::new("--remove-service")) {
        std::process::exit(
            if cfg!(feature = "installed") && service::host::remove().is_ok() {
                0
            } else {
                1
            },
        );
    }
    #[cfg(feature = "installed")]
    let _desktop = installed_desktop();
    shell::run();
}

#[cfg(feature = "installed")]
fn installed_desktop() -> std::os::windows::io::OwnedHandle {
    use std::os::windows::io::{FromRawHandle, OwnedHandle};
    use windows_sys::Win32::{
        Foundation::{GetLastError, ERROR_FILE_NOT_FOUND},
        System::Threading::{CreateMutexW, OpenMutexW},
    };
    let name: Vec<u16> = r"Local\EasyTierOrbit07Desktop"
        .encode_utf16()
        .chain([0])
        .collect();
    let mutex = unsafe { CreateMutexW(std::ptr::null(), 0, name.as_ptr()) };
    if mutex.is_null() {
        std::process::exit(2)
    }
    // Register our desktop first, then exclude the installation transaction.
    // An installer that starts afterwards will see this desktop's mutex.
    let installer: Vec<u16> = r"Global\EasyTierOrbit07Installing"
        .encode_utf16()
        .chain([0])
        .collect();
    let busy = unsafe { OpenMutexW(0x00100000, 0, installer.as_ptr()) };
    if !busy.is_null() || unsafe { GetLastError() } != ERROR_FILE_NOT_FOUND {
        std::process::exit(3);
    }
    // The installed private runtime is used only by this process. Avoid
    // changing WebView policy, the Windows runtime or the user's PATH.
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let runtime = dir.join("Runtime");
            if runtime.join("msedgewebview2.exe").is_file() {
                std::env::set_var("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", runtime);
            } else {
                std::env::remove_var("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER");
            }
        }
    }
    unsafe { OwnedHandle::from_raw_handle(mutex) }
}
