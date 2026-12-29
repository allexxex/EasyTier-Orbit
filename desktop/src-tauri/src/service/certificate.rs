//! Native trust management. An explicit confirmation is conditional on
//! both the observed server certificate and the current local trust state.
use super::{host, http, Result, Service};
use crate::tls;
use serde_json::{json, Value};

fn status(base: &str, fingerprint: &str, trusted: bool) -> Value {
    json!({"base": base, "fingerprint": fingerprint, "trusted": trusted})
}

impl Service {
    pub async fn certificate(&self, raw: &str, action: &str, fingerprint: &str) -> Result<Value> {
        let base = http::origin(raw)?;
        let address = tls::address(&base).ok_or("invalid_server")?;
        let saved = self.vault.lock().await.pin(&base)?;
        let current = saved.as_deref();
        let new = match action {
            "status" => {
                return Ok(status(
                    &base,
                    current.unwrap_or_default(),
                    current.is_some(),
                ))
            }
            "probe" => {
                let (seen, ca) = tls::discover(address).await?;
                if current.is_some_and(|old| old != seen) {
                    return Err("certificate_changed".into());
                }
                return Ok(status(&base, &seen, ca || current.is_some()));
            }
            "trust" if tls::valid_pin(fingerprint) => {
                if current.is_some() || tls::discover(address).await?.0 != fingerprint {
                    return Err("certificate_changed".into());
                }
                Some(fingerprint)
            }
            "forget" if tls::valid_pin(fingerprint) => {
                if current != Some(fingerprint) {
                    return Err("certificate_changed".into());
                }
                None
            }
            _ => return Err("invalid_request".into()),
        };

        // Never hold the global migration lease during a network handshake.
        // Serialize trust changes with service transitions and API requests.
        // Queue behind a short poll from another origin, but don't leave
        // every server waiting if a network operation hangs.
        let _lease =
            tokio::time::timeout(std::time::Duration::from_secs(3), self.migration.write())
                .await
                .map_err(|_| "certificate_busy")?;
        if self.vault.lock().await.pin(&base)? != saved {
            return Err("certificate_changed".into());
        }
        self.devices.lock().await.disconnect(&base).await;
        self.clear_admin(&base).await;
        host::route(&base, None)?;
        self.vault.lock().await.change_pin(&base, current, new)?;
        Ok(status(&base, new.unwrap_or_default(), new.is_some()))
    }
}

#[cfg(test)]
mod loopback;

#[cfg(test)]
mod tests {
    use super::*;
    use crate::service::{identity::Identity, Status};

    #[tokio::test]
    async fn exact_ip_trust_is_scoped_offline_and_forgetting_retires_only_its_identity() {
        let service = Service::default();
        let first = "https://192.0.2.1";
        let other = "https://192.0.2.1:8443";
        let pin = "a".repeat(64);
        let changed = "b".repeat(64);
        let id = Identity {
            device_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa".into(),
            token: "b".repeat(64),
            config_server: format!("wss://192.0.2.1/{}", "c".repeat(30)),
        };
        let mut vault = service.vault.lock().await;
        vault.store(first, None, &id).unwrap();
        vault.change_pin(first, None, Some(&pin)).unwrap();
        assert!(vault.read(first, None).unwrap().is_none());
        assert!(vault.change_pin(first, Some(&pin), Some(&changed)).is_err());
        assert!(vault.change_pin(first, None, Some(&changed)).is_err());
        vault.store(first, Some(&pin), &id).unwrap();
        assert!(vault.read(first, None).unwrap().is_none());
        assert!(vault.read(first, Some(&changed)).unwrap().is_none());
        assert!(vault.read(first, Some(&pin)).unwrap().is_some());
        drop(vault);
        let state = service
            .certificate("HTTPS://192.0.2.1:443/", "status", "")
            .await
            .unwrap();
        assert_eq!(state, status(first, &pin, true));
        assert_eq!(
            service.certificate(other, "status", "").await.unwrap(),
            status(other, "", false)
        );
        assert_eq!(
            service
                .certificate(first, "forget", &changed)
                .await
                .unwrap_err(),
            "certificate_changed"
        );
        let mut devices = service.devices.lock().await;
        let a = devices.acquire(first, "register").unwrap();
        let b = devices.acquire(other, "register").unwrap();
        a.state.lock().await.status = Status::Online;
        b.state.lock().await.status = Status::Online;
        drop(devices);
        let lease = service.migration.read().await;
        let pending = service.certificate(first, "forget", &pin);
        let release = async {
            assert!(!*a.stop.borrow());
            assert!(
                service.migration.try_read().is_err(),
                "writer must have queued"
            );
            drop(lease);
        };
        let (result, ()) = tokio::join!(biased; pending, release);
        assert_eq!(result.unwrap(), status(first, "", false));
        assert!(*a.stop.borrow());
        assert!(!*b.stop.borrow());
        let vault = service.vault.lock().await;
        assert!(vault.pin(first).unwrap().is_none());
        assert!(vault.read(first, Some(&pin)).unwrap().is_none());
    }

    #[tokio::test]
    async fn queued_change_rechecks_the_saved_fingerprint_before_disconnecting() {
        let service = Service::default();
        let base = "https://192.0.2.1:8443";
        let first = "a".repeat(64);
        let replacement = "b".repeat(64);
        service
            .vault
            .lock()
            .await
            .change_pin(base, None, Some(&first))
            .unwrap();
        let slot = service
            .devices
            .lock()
            .await
            .acquire(base, "register")
            .unwrap();
        let lease = service.migration.read().await;
        let pending = service.certificate(base, "forget", &first);
        let replace = async {
            let mut vault = service.vault.lock().await;
            vault.change_pin(base, Some(&first), None).unwrap();
            vault.change_pin(base, None, Some(&replacement)).unwrap();
            drop(lease);
        };
        let (result, ()) = tokio::join!(biased; pending, replace);
        assert_eq!(result.unwrap_err(), "certificate_changed");
        assert!(!*slot.stop.borrow());
        assert_eq!(
            service.vault.lock().await.pin(base).unwrap(),
            Some(replacement)
        );
    }

    #[tokio::test]
    async fn no_pin_override_for_hostnames_http_or_invalid_fingerprint() {
        let service = Service::default();
        for base in [
            "https://example.test",
            "http://127.0.0.1",
            "https://192.0.2.1/x",
        ] {
            assert_eq!(
                service.certificate(base, "probe", "").await.unwrap_err(),
                "invalid_server"
            );
        }
        let base = "https://[2001:db8::1]:8443";
        assert_eq!(
            service.certificate(base, "status", "").await.unwrap(),
            status(base, "", false)
        );
        for pin in ["", "abcd", &"a".repeat(65), &"g".repeat(64)] {
            assert_eq!(
                service.certificate(base, "trust", pin).await.unwrap_err(),
                "invalid_request"
            );
            assert!(tls::pinned_config(pin).is_err());
        }
    }
}
