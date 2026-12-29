//! Native folder selection only. The importer validates the returned path and files.
use std::{ffi::OsString, os::windows::ffi::OsStringExt, path::PathBuf};
use windows::{
    core::{w, HRESULT, PWSTR},
    Win32::{
        Foundation::{ERROR_CANCELLED, E_POINTER, HWND, RPC_E_CHANGED_MODE},
        System::Com::{
            CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, CLSCTX_INPROC_SERVER,
            COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE,
        },
        UI::Shell::{
            FileOpenDialog, IFileOpenDialog, FOS_DONTADDTORECENT, FOS_FORCEFILESYSTEM,
            FOS_NOCHANGEDIR, FOS_NODEREFERENCELINKS, FOS_PATHMUSTEXIST, FOS_PICKFOLDERS,
            SIGDN_FILESYSPATH,
        },
    },
};

const FAILED: &str = "picker_failed";

struct Apartment;
impl Drop for Apartment {
    fn drop(&mut self) {
        // Both S_OK and S_FALSE from CoInitializeEx must be balanced on this thread.
        unsafe { CoUninitialize() }
    }
}

struct DisplayName(PWSTR);
impl Drop for DisplayName {
    fn drop(&mut self) {
        unsafe { CoTaskMemFree(Some(self.0.as_ptr().cast())) }
    }
}

fn show(owner: isize) -> windows::core::Result<Option<PathBuf>> {
    // All shell objects and the returned name are released before the STA guard.
    unsafe {
        CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE).ok()?;
        let _apartment = Apartment;
        let dialog: IFileOpenDialog =
            CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER)?;
        dialog.SetOptions(
            dialog.GetOptions()?
                | FOS_PICKFOLDERS
                | FOS_FORCEFILESYSTEM
                | FOS_PATHMUSTEXIST
                | FOS_NOCHANGEDIR
                | FOS_NODEREFERENCELINKS
                | FOS_DONTADDTORECENT,
        )?;
        dialog.SetTitle(w!("选择包含 easytier-core.exe 的文件夹"))?;
        if let Err(error) = dialog.Show(Some(HWND(owner as *mut _))) {
            if error.code() == HRESULT::from_win32(ERROR_CANCELLED.0) {
                return Ok(None);
            }
            return Err(error);
        }
        let item = dialog.GetResult()?;
        let name = DisplayName(item.GetDisplayName(SIGDN_FILESYSPATH)?);
        if name.0.is_null() {
            return Err(E_POINTER.into());
        }
        Ok(Some(PathBuf::from(OsString::from_wide(name.0.as_wide()))))
    }
}

pub fn pick(owner: isize) -> Result<Option<PathBuf>, String> {
    if owner == 0 {
        return Err(FAILED.into());
    }
    match show(owner) {
        // A reused blocking worker may already belong to a multithreaded apartment.
        Err(e) if e.code() == RPC_E_CHANGED_MODE => std::thread::Builder::new()
            .spawn(move || show(owner).map_err(|_| FAILED.to_owned()))
            .map_err(|_| FAILED)?
            .join()
            .map_err(|_| FAILED)?,
        result => result.map_err(|_| FAILED.to_owned()),
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn missing_owner_never_opens_a_dialog() {
        assert_eq!(super::pick(0), Err("picker_failed".to_owned()));
    }
}
