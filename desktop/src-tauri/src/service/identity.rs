//! Device registrations are scoped to one canonical device API origin.
//! Remembered admin passwords use a separate OS credential namespace; bearer sessions are never persisted.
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

fn target(base: &str, pin: Option<&str>) -> String {
    let mut hash = Sha256::new();
    hash.update(base.as_bytes());
    // Keep old CA-validated registrations separate. Losing a pin can never
    // expose an existing pinned registration to a CA-trusted replacement.
    if let Some(pin) = pin {
        hash.update([0]);
        hash.update(pin.as_bytes());
    }
    format!("EasyTierOrbit/device/v1/{:x}", hash.finalize())
}

fn certificate(base: &str) -> String {
    format!(
        "EasyTierOrbit/certificate/v1/{:x}",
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
    fn load(&self, key: &str) -> Result<Option<Vec<u8>>> {
        #[cfg(test)]
        return Ok(self.fake.get(key).cloned());
        #[cfg(not(test))]
        windows::read(key)
    }

    fn write(&mut self, key: &str, bytes: &mut [u8]) -> Result<()> {
        #[cfg(test)]
        {
            self.fake.insert(key.to_owned(), bytes.to_vec());
            Ok(())
        }
        #[cfg(not(test))]
        windows::write(key, bytes)
    }

    fn delete(&mut self, key: &str) -> Result<()> {
        #[cfg(test)]
        {
            self.fake.remove(key);
            Ok(())
        }
        #[cfg(not(test))]
        windows::delete(key)
    }

    pub fn pin(&self, base: &str) -> Result<Option<String>> {
        if crate::tls::address(base).is_none() {
            return Ok(None);
        }
        let Some(bytes) = self
            .load(&certificate(base))
            .map_err(|_| "certificate_storage")?
        else {
            return Ok(None);
        };
        String::from_utf8(bytes)
            .ok()
            .filter(|pin| crate::tls::valid_pin(pin))
            .map(Some)
            .ok_or_else(|| "certificate_storage".into())
    }

    pub fn change_pin(&mut self, base: &str, old: Option<&str>, new: Option<&str>) -> Result<()> {
        if crate::tls::address(base).is_none()
            || self.pin(base)?.as_deref() != old
            || new.is_some_and(|pin| !crate::tls::valid_pin(pin))
            || old.is_some() == new.is_some()
        {
            return Err("certificate_changed".into());
        }
        // Remove both identities before touching trust. If deletion fails
        // the previous trust remains in force, never a silent downgrade.
        self.delete(&target(base, None))?;
        self.delete(&target(base, old.or(new)))?;
        let key = certificate(base);
        match new {
            Some(pin) => self.write(&key, &mut pin.as_bytes().to_vec()),
            None => self.delete(&key),
        }
        .map_err(|_| "certificate_storage".into())
    }

    // This namespace is separate from device registration and TLS trust.
    pub fn admin_scope(
        &self,
        admin: &str,
        device: &str,
        owner: bool,
    ) -> Result<(String, Option<String>)> {
        let admin_pin = self.pin(admin)?;
        let (device_id, device_pin) = if owner {
            (None, None)
        } else {
            let pin = self.pin(device)?;
            let id = self
                .read(device, pin.as_deref())?
                .ok_or("admin_device_required")?;
            (Some(id.device_id), pin)
        };
        let mut hash = Sha256::new();
        for part in [
            admin,
            admin_pin.as_deref().unwrap_or(""),
            if owner { "owner" } else { device },
            device_pin.as_deref().unwrap_or(""),
            device_id.as_deref().unwrap_or(""),
        ] {
            hash.update(part.as_bytes());
            hash.update([0]);
        }
        Ok((
            format!("EasyTierOrbit/admin/v1/{:x}", hash.finalize()),
            device_id,
        ))
    }

    pub fn admin_password(&self, key: &str) -> Result<Option<String>> {
        let Some(mut bytes) = self.load(key)? else {
            return Ok(None);
        };
        let result = String::from_utf8(bytes.clone())
            .ok()
            .filter(|v| !v.is_empty() && v.len() <= 72)
            .ok_or_else(|| STORAGE.to_owned());
        bytes.fill(0);
        result.map(Some)
    }

    pub fn save_admin_password(&mut self, key: &str, password: Option<&str>) -> Result<()> {
        match password {
            Some(value) if !value.is_empty() && value.len() <= 72 => {
                let mut bytes = value.as_bytes().to_vec();
                let result = self.write(key, &mut bytes);
                bytes.fill(0);
                result
            }
            Some(_) => Err(STORAGE.into()),
            None => self.delete(key),
        }
    }

    pub fn read(&self, base: &str, pin: Option<&str>) -> Result<Option<Identity>> {
        let Some(mut bytes) = self.load(&target(base, pin))? else {
            return Ok(None);
        };
        let value = serde_json::from_slice::<Identity>(&bytes);
        bytes.fill(0);
        match value {
            Ok(id) if id.valid_for(base) => Ok(Some(id)),
            _ => Err(STORAGE.into()),
        }
    }

    pub fn store(&mut self, base: &str, pin: Option<&str>, id: &Identity) -> Result<()> {
        if !id.valid_for(base) {
            return Err("invalid_response".into());
        }
        let mut bytes = serde_json::to_vec(id).map_err(|_| STORAGE)?;
        let result = self.write(&target(base, pin), &mut bytes);
        bytes.fill(0);
        result
    }
}

#[cfg(not(test))]
mod windows {
    use super::{Result, STORAGE};
    use windows_sys::Win32::Foundation::{GetLastError, ERROR_NOT_FOUND};
    use windows_sys::Win32::Security::Credentials::{
        CredDeleteW, CredFree, CredReadW, CredWriteW, CREDENTIALW, CRED_PERSIST_LOCAL_MACHINE,
        CRED_TYPE_GENERIC,
    };

    fn wide(value: &str) -> Vec<u16> {
        value.encode_utf16().chain([0]).collect()
    }

    pub fn delete(key: &str) -> Result<()> {
        let name = wide(key);
        // SAFETY: name is a live, NUL-terminated target as for CredReadW.
        if unsafe { CredDeleteW(name.as_ptr(), CRED_TYPE_GENERIC, 0) } == 0
            && unsafe { GetLastError() } != ERROR_NOT_FOUND
        {
            return Err(STORAGE.into());
        }
        Ok(())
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
        vault.store(first, None, &id).unwrap();
        assert_eq!(
            vault.read(first, None).unwrap().unwrap().device_id,
            id.device_id
        );
        assert!(vault.read(second, None).unwrap().is_none());
        assert!(Vault::default().read(first, None).unwrap().is_none());
        id.config_server = "udp://127.0.0.1:99/anonymous".into();
        assert!(vault.store(first, None, &id).is_err());
        vault.fake.insert(target(second, None), b"bad".to_vec());
        assert!(vault.read(second, None).is_err());
    }
}

#[cfg(test)]
mod remembered_admin_tests {
    use super::*;
    #[test]
    fn remembered_password_is_separate_for_every_origin_device_and_owner() {
        let mut vault = Vault::default();
        let dev = "https://device.example.test";
        let admin = "https://admin.example.test";
        let id = Identity {
            device_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa".into(),
            token: "a".repeat(64),
            config_server: format!("wss://device.example.test/{}", "b".repeat(30)),
        };
        vault.store(dev, None, &id).unwrap();
        let (scope, _) = vault.admin_scope(admin, dev, false).unwrap();
        let (owner, _) = vault.admin_scope(admin, dev, true).unwrap();
        let (other, _) = vault
            .admin_scope("https://other.example.test", dev, false)
            .unwrap();
        assert_ne!(scope, owner);
        assert_ne!(scope, other);
        vault
            .save_admin_password(&scope, Some("testing-only-123"))
            .unwrap();
        assert_eq!(
            vault.admin_password(&scope).unwrap().as_deref(),
            Some("testing-only-123")
        );
        for key in [owner, other] {
            assert!(vault.admin_password(&key).unwrap().is_none());
        }
        vault.save_admin_password(&scope, None).unwrap();
        assert!(vault.admin_password(&scope).unwrap().is_none());
    }
}
