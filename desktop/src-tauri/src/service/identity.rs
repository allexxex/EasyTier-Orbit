//! Device registrations are scoped to one canonical device API origin.
//! Passwords and administrator sessions are never written to this store.
use super::{http, Result};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

#[derive(Deserialize, Serialize)]
pub(super) struct Identity {
    pub device_id: String,
    pub token: String,
    pub config_server: String,
}

impl Identity {
    pub fn valid_for(&self, base: &str) -> bool {
        http::uuid(&self.device_id)
            && http::hex(&self.token, 64)
            && http::valid_config(base, &self.config_server)
    }
}

fn target(base: &str) -> String {
    format!(
        "EasyTierOrbit/device/v1/{:x}",
        Sha256::digest(base.as_bytes())
    )
}

#[derive(Default)]
pub(super) struct Vault {
    #[cfg(test)]
    fake: std::collections::HashMap<String, Vec<u8>>,
}

const STORAGE: &str = "credential_store";

impl Vault {
    pub fn read(&self, base: &str) -> Result<Option<Identity>> {
        let key = target(base);
        #[cfg(test)]
        let bytes = self.fake.get(&key).cloned();
        #[cfg(not(test))]
        let bytes = windows::read(&key)?;
        let Some(mut bytes) = bytes else {
            return Ok(None);
        };
        let value = serde_json::from_slice::<Identity>(&bytes);
        bytes.fill(0);
        match value {
            Ok(id) if id.valid_for(base) => Ok(Some(id)),
            _ => Err(STORAGE.into()),
        }
    }

    pub fn store(&mut self, base: &str, id: &Identity) -> Result<()> {
        if !id.valid_for(base) {
            return Err("invalid_response".into());
        }
        let mut bytes = serde_json::to_vec(id).map_err(|_| STORAGE)?;
        let key = target(base);
        #[cfg(test)]
        let result = {
            self.fake.insert(key, bytes.clone());
            Ok(())
        };
        #[cfg(not(test))]
        let result = windows::write(&key, &mut bytes);
        bytes.fill(0);
        result
    }
}

#[cfg(not(test))]
mod windows {
    use super::{Result, STORAGE};
    use windows_sys::Win32::Foundation::{GetLastError, ERROR_NOT_FOUND};
    use windows_sys::Win32::Security::Credentials::{
        CredFree, CredReadW, CredWriteW, CREDENTIALW, CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC,
    };

    fn wide(value: &str) -> Vec<u16> {
        value.encode_utf16().chain([0]).collect()
    }

    pub fn read(key: &str) -> Result<Option<Vec<u8>>> {
        let name = wide(key);
        let mut raw = std::ptr::null_mut();
        // SAFETY: the target is NUL-terminated; the output slot is local.
        if unsafe { CredReadW(name.as_ptr(), CRED_TYPE_GENERIC, 0, &mut raw) } == 0 {
            return if unsafe { GetLastError() } == ERROR_NOT_FOUND {
                Ok(None)
            } else {
                Err(STORAGE.into())
            };
        }
        // SAFETY: the OS owns the result until the matching CredFree call.
        let cred = unsafe { &*raw };
        let size = cred.CredentialBlobSize as usize;
        let result = if (1..=2560).contains(&size) && !cred.CredentialBlob.is_null() {
            let bytes = unsafe { std::slice::from_raw_parts(cred.CredentialBlob, size) };
            Ok(Some(bytes.to_vec()))
        } else {
            Err(STORAGE.into())
        };
        unsafe { CredFree(raw.cast()) };
        result
    }

    pub fn write(key: &str, bytes: &mut [u8]) -> Result<()> {
        if !(1..=2560).contains(&bytes.len()) {
            return Err(STORAGE.into());
        }
        let mut name = wide(key);
        let mut user = wide("EasyTier Orbit");
        let record = CREDENTIALW {
            TargetName: name.as_mut_ptr(),
            UserName: user.as_mut_ptr(),
            Type: CRED_TYPE_GENERIC,
            Persist: CRED_PERSIST_LOCAL_MACHINE,
            CredentialBlobSize: bytes.len() as u32,
            CredentialBlob: bytes.as_mut_ptr(),
            ..Default::default()
        };
        // SAFETY: all three caller-owned buffers live through the synchronous call.
        if unsafe { CredWriteW(&record, 0) } == 0 {
            return Err(STORAGE.into());
        }
        Ok(())
    }
}

pub(super) fn hostname() -> String {
    use windows_sys::Win32::System::WindowsProgramming::GetComputerNameW;
    let mut buffer = [0u16; 256];
    let mut size = buffer.len() as u32;
    // SAFETY: the size parameter is the number of UTF-16 units in the buffer.
    if unsafe { GetComputerNameW(buffer.as_mut_ptr(), &mut size) } != 0 && (1..=100).contains(&size)
    {
        return String::from_utf16_lossy(&buffer[..size as usize]);
    }
    "Orbit-PC".into()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn separate_devices_and_strict_local_records() {
        let first = "https://first.example";
        let second = "https://second.example";
        let mut vault = Vault::default();
        let mut id = Identity {
            device_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa".into(),
            token: "b".repeat(64),
            config_server: format!("wss://conf.example/{}", "c".repeat(30)),
        };
        vault.store(first, &id).unwrap();
        assert_eq!(vault.read(first).unwrap().unwrap().device_id, id.device_id);
        assert!(vault.read(second).unwrap().is_none());
        assert!(Vault::default().read(first).unwrap().is_none());
        id.config_server = "udp://127.0.0.1:99/anonymous".into();
        assert!(vault.store(first, &id).is_err());
        vault.fake.insert(target(second), b"bad".to_vec());
        assert!(vault.read(second).is_err());
    }
}
