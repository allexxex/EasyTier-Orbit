//! Each canonical device API origin owns one EasyTier core. Each core
//! independently runs the rooms assigned by that server.
mod admin;
mod certificate;
mod guard;
pub(crate) mod host;
mod http;
mod identity;
mod view;

use crate::engine::Engine;
use identity::{hostname, Identity, Vault};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    path::Path,
    sync::{Arc, OnceLock},
};
use tokio::sync::{watch, Mutex};

type Result<T> = std::result::Result<T, String>;

#[derive(Default)]
pub struct Service {
    networks: guard::Reservations,
    migration: Arc<tokio::sync::RwLock<()>>,
    client: OnceLock<Result<reqwest::Client>>,
    devices: Mutex<Devices>,
    vault: Mutex<Vault>,
    console: Mutex<admin::Console>,
}

const MAX_SERVERS: usize = 12;

pub fn invitation(raw: &str, code: &str) -> Result<String> {
    let base = http::origin(raw)?;
    let url = reqwest::Url::parse(&base).map_err(|_| "invalid_server")?;
    if url.scheme() != "https"
        || base.len() > 1024
        || url.host_str().is_none_or(|host| host.ends_with('.'))
        || code.len() != 6
        || !code.bytes().all(|b| b.is_ascii_alphanumeric())
    {
        return Err("invalid_request".into());
    }
    Ok(format!("{base}/invite#{}", code.to_ascii_uppercase()))
}

#[derive(Default)]
struct Devices {
    slots: HashMap<String, Arc<Slot>>,
    // A suspended renderer can deliver an old reconnect timer after tray disconnect.
    paused: bool,
}

struct Slot {
    state: Mutex<Local>,
    stop: watch::Sender<bool>,
}

impl Devices {
    fn acquire(&mut self, base: &str, action: &str) -> Result<Arc<Slot>> {
        if let Some(slot) = self.slots.get(base) {
            return Ok(slot.clone());
        }
        match action {
            "register" => {}
            "resume" if !self.paused => {}
            "resume" | "refresh" | "join" | "toggle" => return Err("not_connected".into()),
            _ => return Err("invalid_request".into()),
        }
        // Requests can be cancelled by the runtime before normal cleanup.
        self.prune();
        if self.slots.len() >= MAX_SERVERS {
            return Err("server_limit".into());
        }
        let slot = Arc::new(Slot {
            state: Mutex::default(),
            stop: watch::channel(false).0,
        });
        self.slots.insert(base.to_owned(), slot.clone());
        Ok(slot)
    }

    fn prune(&mut self) {
        self.slots.retain(|_, slot| {
            Arc::strong_count(slot) != 1
                || !slot
                    .state
                    .try_lock()
                    .is_ok_and(|local| matches!(local.status, Status::Offline))
        });
    }

    async fn disconnect(&mut self, base: &str) {
        let retired: Vec<_> = if base.is_empty() {
            self.paused = true;
            self.slots.drain().map(|(_, slot)| slot).collect()
        } else {
            self.slots.remove(base).into_iter().collect()
        };
        // Cancel every outstanding request first, including work waiting for
        // the per-server lock. Never wait out an HTTP timeout to stop a core.
        for slot in &retired {
            slot.stop.send_replace(true);
        }
        for slot in retired {
            slot.state.lock().await.disconnect();
        }
    }
}

#[derive(Default)]
enum Status {
    #[default]
    Offline,
    Monitoring,
    Online,
}

#[derive(Default)]
struct Local {
    checked: guard::Checked,
    engine: Engine,
    profile: Option<host::Profile>,
    status: Status,
}

impl Local {
    fn disconnect(&mut self) {
        self.checked = guard::Checked::default();
        self.status = Status::Offline;
        self.profile = None;
        self.engine.stop();
    }
}

fn registration(host: &str, required: bool, payload: &Value) -> Result<Value> {
    let mut data = json!({"hostname":host,"platform":"windows"});
    if required {
        let password = payload["registration_password"]
            .as_str()
            .filter(|s| !s.is_empty())
            .ok_or("registration_password_required")?;
        if password.len() > 72 {
            return Err("invalid_registration_password".into());
        }
        data["registration_password"] = json!(password);
    }
    Ok(data)
}

impl Service {
    // An in-flight connection holds a read lease. The write lease also keeps
    // new registrations out while changing the selected executable.
    pub async fn core_change(&self) -> Result<tokio::sync::OwnedRwLockWriteGuard<()>> {
        let lease = self
            .migration
            .clone()
            .try_write_owned()
            .map_err(|_| "core_connected")?;
        let mut devices = self.devices.lock().await;
        devices.prune();
        if !devices.slots.is_empty() {
            return Err("core_connected".into());
        }
        Ok(lease)
    }

    pub async fn check_device(&self, raw: &str) -> Result<()> {
        let _reading = self.migration.read().await;
        let base = http::origin(raw)?;
        self.connect(&base)
            .await?
            .health("device")
            .await
            .map(|_| ())
    }

    pub async fn exit_desktop(&self) {
        // Only close processes owned by the interactive user. Explicit
        // disconnect is the separate operation that retires service jobs.
        self.devices.lock().await.disconnect("").await;
    }

    pub async fn service_mode(
        &self,
        runtime: &Path,
        enabled: Option<bool>,
    ) -> Result<host::Status> {
        let Some(enabled) = enabled else {
            // A status refresh does not move any engines. Do not queue it
            // behind an unrelated server's in-flight HTTP request.
            let _reading = self.migration.read().await;
            return host::status();
        };
        let _migration = self.migration.write().await;
        let state = host::status()?;
        if !state.installed {
            return Err("service_unavailable".into());
        }
        if state.enabled == enabled && (!enabled || state.running) {
            return Ok(state);
        }
        if enabled {
            Engine::preflight(runtime)?;
        }
        let registry = self.devices.lock().await;
        let mut desired = std::collections::BTreeMap::new();
        for (base, slot) in &registry.slots {
            let local = slot.state.lock().await;
            if let Some(profile) = local.profile.clone() {
                desired.insert(base.clone(), profile);
            }
        }
        if enabled {
            // Keep the last desktop handle until the service has acknowledged
            // this exact revision. Installation failure leaves traffic intact.
            host::enable(&desired)?;
            for base in desired.keys() {
                registry.slots[base].state.lock().await.engine.release();
            }
        } else {
            // Only resume registrations authenticated by this desktop.
            // Acquire every job before asking SCM to stop the previous owner.
            if !state.stopped && state.origins.iter().any(|base| !desired.contains_key(base)) {
                return Err(host::PENDING.into());
            }
            let mut acquired = Vec::new();
            let name = hostname();
            for (base, p) in &desired {
                let mut engine = Engine::default();
                p.ensure(&mut engine, runtime, &name, base)?;
                acquired.push((base, engine));
            }
            let removed = host::remove_checked(Some(&desired));
            if removed.is_ok() || host::status()?.stopped {
                for (base, engine) in acquired {
                    registry.slots[base].state.lock().await.engine = engine;
                }
            }
            removed?;
        }
        host::status()
    }

    pub async fn device(
        &self,
        runtime: &Path,
        base: String,
        action: String,
        payload: Value,
    ) -> Result<Value> {
        let _migration = self.migration.read().await;
        if action == "disconnect" && base.is_empty() {
            let mut devices = self.devices.lock().await;
            devices.disconnect("").await;
            host::route("", None)?;
            return Ok(Value::Null);
        }
        let base = http::origin(&base)?;
        if action == "disconnect" {
            let mut devices = self.devices.lock().await;
            devices.disconnect(&base).await;
            host::route(&base, None)?;
            return Ok(Value::Null);
        }

        // The registry lock is never held while talking to a server. A slow
        // origin cannot block room operations on an unrelated one.
        let slot = self.devices.lock().await.acquire(&base, &action)?;
        let mut stop = slot.stop.subscribe();
        let mut local = slot.state.lock().await;
        let was_active = local.profile.is_some();
        let result = tokio::select! {
            biased;
            _ = stop.wait_for(|retired| *retired) => Err("not_connected".into()),
            result = self.apply(&mut local, runtime, &base, &action, payload) => result,
        };
        let cert_failure = matches!(
            result.as_ref().err().map(String::as_str),
            Some(
                "certificate_changed"
                    | "certificate_untrusted"
                    | "ip_gateway"
                    | "certificate_expired"
                    | "certificate_storage"
                    | "config_origin_mismatch"
            )
        );
        if cert_failure {
            local.disconnect();
        }
        let idle = matches!(local.status, Status::Offline);
        if idle
            && (was_active
                || cert_failure
                || matches!(
                    result.as_ref().err().map(String::as_str),
                    Some("unauthorized")
                ))
        {
            host::route(&base, None)?;
        }
        drop(local);
        drop(slot);
        if idle {
            self.devices.lock().await.prune();
        }
        result
    }

    async fn apply(
        &self,
        local: &mut Local,
        runtime: &Path,
        base: &str,
        action: &str,
        payload: Value,
    ) -> Result<Value> {
        let connecting = matches!(action, "register" | "resume");
        if !connecting {
            match action {
                "refresh" if matches!(local.status, Status::Monitoring | Status::Online) => {}
                "join" | "toggle" if matches!(local.status, Status::Online) => {}
                "refresh" | "join" | "toggle" => return Err("not_connected".into()),
                _ => return Err("invalid_request".into()),
            }
        }
        let vault = self.vault.lock().await;
        let pin = vault.pin(base)?;
        let mut saved = match vault.read(base, pin.as_deref()) {
            Ok(id) => id,
            Err(e) => {
                local.disconnect();
                return Err(e);
            }
        };
        drop(vault);
        let replace = action == "register" && payload["replace_invalid"] == true;
        if replace && saved.is_none() {
            return Err("invalid_request".into());
        }
        if action == "resume" && saved.is_none() {
            local.disconnect();
            return Ok(Value::Null);
        }
        if connecting {
            Engine::preflight(runtime)?;
        }
        let connection = self.connection(base, pin)?;
        let required = if connecting {
            connection.health("device").await?
        } else {
            false
        };
        // A deliberate replacement also needs a fresh rejection from this
        // very origin. Do not keep retired origins in memory for this check.
        // Reuse the reply if the old identity is valid or has been blocked.
        let mut checked = None;
        if replace {
            let previous = saved.as_ref().ok_or("invalid_request")?;
            let reply = connection.rooms(previous).await?;
            if reply.status == 401 {
                local.disconnect();
                saved = None;
            } else {
                checked = Some(reply);
            }
        }
        let name = hostname();
        let id = match saved {
            Some(id) => id,
            None if action == "register" => {
                let data = registration(&name, required, &payload)?;
                let reply = connection
                    .request("POST", "api/register", None, data)
                    .await?;
                let id: Identity = serde_json::from_value(reply.device_result()?)
                    .map_err(|_| "invalid_response")?;
                validate_endpoint(base, connection.pin.as_deref(), &id.config_server)?;
                self.vault
                    .lock()
                    .await
                    .store(base, connection.pin.as_deref(), &id)?;
                local.status = Status::Offline;
                id
            }
            None => {
                local.disconnect();
                return Err("not_connected".into());
            }
        };

        validate_endpoint(base, connection.pin.as_deref(), &id.config_server)?;
        let mut denied = false;
        if matches!(action, "join" | "toggle") {
            let changed = connection.change(&id, action, &payload).await;
            match changed.as_ref().err().map(String::as_str) {
                Some("unauthorized") => {
                    local.disconnect();
                    return Err("unauthorized".into());
                }
                // A 403 may be a bad room password or a newly blocked device.
                // Only my-rooms can distinguish those two outcomes.
                Some("forbidden") => denied = true,
                _ => changed?,
            }
        }
        if matches!(local.status, Status::Online) {
            local.status = Status::Monitoring;
        }
        let reply = match checked {
            Some(reply) => reply,
            None => connection.rooms(&id).await?,
        };
        if reply.status == 401 {
            local.disconnect();
            return Err("unauthorized".into());
        }
        if reply.status == 403 {
            local.checked = guard::Checked::default();
            local.engine.stop();
            local.profile = None;
            host::route(base, None)?;
            local.status = Status::Monitoring;
            return Ok(
                json!({"hostname":name,"device_id":id.device_id,"status":"blocked","rooms":[]}),
            );
        }
        let body = reply.device_result()?;
        let guarded = body
            .get("network_guard")
            .map(|v| v.as_bool().ok_or("invalid_response"))
            .transpose()?;
        let mut data = view::snapshot(body, &id.device_id, &name)?;
        // Finish the device-scoped configuration update before starting either
        // the desktop job or the optional Windows service.
        let snapshot = guard::read_local().await;
        let scoped = self
            .networks
            .check_desktop(
                &mut local.checked,
                &connection,
                &id,
                guarded,
                &mut data,
                snapshot.as_ref(),
            )
            .await?;
        let mut profile = host::Profile::new(
            id.device_id,
            id.config_server,
            local.profile.as_ref(),
            connection.pin,
        )?;
        profile.guard = scoped;
        if host::route(base, Some(&mut profile))? {
            local.engine.release();
        } else {
            profile.ensure(&mut local.engine, runtime, &name, base)?;
        }
        local.profile = Some(profile);
        local.status = Status::Online;
        if denied {
            Err("forbidden".into())
        } else {
            Ok(data)
        }
    }
}

fn validate_endpoint(base: &str, pin: Option<&str>, endpoint: &str) -> Result<()> {
    if pin.is_some_and(|p| !crate::engine::valid_pinned_config(base, endpoint, p)) {
        return Err("config_origin_mismatch".into());
    }
    Ok(())
}

impl http::Connection {
    async fn rooms(&self, id: &Identity) -> Result<http::Reply> {
        self.request("GET", "api/my-rooms?roster=1", Some(&id.token), Value::Null)
            .await
    }

    async fn change(&self, id: &Identity, action: &str, input: &Value) -> Result<()> {
        let reply = if action == "join" {
            let code = input["room_code"]
                .as_str()
                .ok_or("invalid_request")?
                .trim()
                .to_ascii_uppercase();
            let password = input["password"].as_str().ok_or("invalid_request")?;
            if code.len() != 6
                || !code.bytes().all(|c| c.is_ascii_alphanumeric())
                || password.len() > 72
            {
                return Err("forbidden".into());
            }
            self.request(
                "POST",
                "api/join",
                Some(&id.token),
                json!({"room_code":code,"password":password}),
            )
            .await?
        } else {
            let room = input["room_id"]
                .as_str()
                .filter(|s| http::uuid(s))
                .ok_or("invalid_request")?;
            let enabled = input["enabled"].as_bool().ok_or("invalid_request")?;
            self.request(
                "PUT",
                &format!("api/my-rooms/{room}"),
                Some(&id.token),
                json!({"enabled":enabled}),
            )
            .await?
        };
        if reply.device_result()?["accepted"] != true {
            return Err("invalid_response".into());
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn version_switch_must_not_interrupt_active_or_connecting_devices() {
        let service = Service::default();
        let read = service.migration.read().await;
        assert!(matches!(service.core_change().await,Err(e) if e=="core_connected"));
        drop(read);
        let slot = service
            .devices
            .lock()
            .await
            .acquire("https://example.test", "register")
            .unwrap();
        assert!(service.core_change().await.is_err());
        slot.state.lock().await.status = Status::Online;
        drop(slot);
        assert!(service.core_change().await.is_err());
        service.devices.lock().await.disconnect("").await;
        let switch = service.core_change().await.unwrap();
        assert!(service.migration.try_read().is_err());
        drop(switch);
        assert!(service.migration.try_read().is_ok());
    }

    #[test]
    fn invitations_are_https_and_contain_only_an_origin_and_room_code() {
        assert_eq!(
            invitation("https://PLAY.example:443/", "abC123").unwrap(),
            "https://play.example/invite#ABC123"
        );
        for base in [
            "http://127.0.0.1:8190",
            "https://user@play.example",
            "https://play.example.:8443",
            "https://play.example/../",
            "https://play.example?x",
            "https://play.example#y",
        ] {
            assert!(invitation(base, "ABC123").is_err());
        }
        for code in [
            "", "AB-123", "12345", "ABC123?x", "ABC123#x", "ABC12\n", "中文",
        ] {
            assert!(invitation("https://play.example", code).is_err());
        }
    }

    #[tokio::test]
    async fn status_and_unrelated_disconnect_do_not_wait_for_another_server() {
        let service = Service::default();
        let mut registry = service.devices.lock().await;
        let a = registry.acquire("https://a.example", "register").unwrap();
        let b = registry.acquire("https://b.example", "register").unwrap();
        drop(registry);
        let _reader = service.migration.read().await;
        let _pending = a.state.lock().await;
        tokio::time::timeout(std::time::Duration::from_secs(1), async {
            service.service_mode(Path::new(""), None).await.unwrap();
            service
                .device(
                    Path::new(""),
                    "https://b.example".to_owned(),
                    "disconnect".into(),
                    Value::Null,
                )
                .await
                .unwrap();
        })
        .await
        .expect("status read must not queue an exclusive migration");
        assert!(!*a.stop.borrow());
        assert!(*b.stop.borrow());
    }

    #[tokio::test]
    async fn missing_runtime_blocks_registration_without_request_or_identity() {
        let service = Service::default();
        let path = std::env::current_exe().unwrap().with_extension("no-core");
        let base = "https://not-contacted.test";
        let result = service
            .device(&path, base.into(), "register".into(), Value::Null)
            .await;
        assert_eq!(result.unwrap_err(), "core_missing");
        assert!(service.client.get().is_none());
        assert!(service
            .vault
            .lock()
            .await
            .read(base, None)
            .unwrap()
            .is_none());
        assert!(service.devices.lock().await.slots.is_empty());
    }

    #[tokio::test]
    async fn failed_or_empty_starts_do_not_use_server_slots() {
        let service = Service::default();
        for i in 0..MAX_SERVERS * 2 {
            let base = format!("https://server{i}.example");
            assert_eq!(
                service
                    .device(Path::new(""), base, "resume".into(), Value::Null)
                    .await,
                Ok(Value::Null)
            );
        }
        assert!(service.devices.lock().await.slots.is_empty());
    }

    #[tokio::test]
    async fn canonical_disconnect_retires_only_one_server_and_frees_capacity() {
        let service = Service::default();
        let mut slots = Vec::new();
        for i in 0..MAX_SERVERS {
            let base = format!("https://server{i}.example");
            let slot = service
                .devices
                .lock()
                .await
                .acquire(&base, "register")
                .unwrap();
            slot.state.lock().await.status = Status::Online;
            slots.push(slot);
        }
        let extra = "https://extra.example";
        assert_eq!(
            service
                .devices
                .lock()
                .await
                .acquire(extra, "register")
                .err()
                .as_deref(),
            Some("server_limit")
        );
        service
            .device(
                Path::new(""),
                " HTTPS://SERVER0.EXAMPLE:443/ ".to_owned(),
                "disconnect".into(),
                Value::Null,
            )
            .await
            .unwrap();
        assert!(*slots[0].stop.borrow());
        assert!(matches!(
            slots[0].state.lock().await.status,
            Status::Offline
        ));
        assert!(slots[1..].iter().all(|other| !*other.stop.borrow()));
        assert!(service
            .devices
            .lock()
            .await
            .acquire(extra, "register")
            .is_ok());
        service
            .device(
                Path::new(""),
                String::new(),
                "disconnect".into(),
                Value::Null,
            )
            .await
            .unwrap();
        assert!(slots.iter().all(|slot| *slot.stop.borrow()));
        assert!(service.devices.lock().await.slots.is_empty());
        assert_eq!(
            service
                .device(
                    Path::new(""),
                    extra.to_owned(),
                    "resume".into(),
                    Value::Null
                )
                .await,
            Err("not_connected".into())
        );
        assert!(service
            .devices
            .lock()
            .await
            .acquire(extra, "register")
            .is_ok());
    }

    #[tokio::test]
    async fn tray_disconnect_cancels_pending_transitions_before_restart() {
        let service = Service::default();
        let base = "https://offline.example";
        let vault = service.vault.lock().await;
        let pending = service.device(Path::new(""), base.into(), "register".into(), Value::Null);
        let retire = async {
            assert!(service.devices.lock().await.slots.contains_key(base));
            service
                .device(
                    Path::new(""),
                    String::new(),
                    "disconnect".into(),
                    Value::Null,
                )
                .await
        };
        let (request, stop) = tokio::time::timeout(std::time::Duration::from_secs(1), async {
            tokio::join!(biased; pending, retire)
        })
        .await
        .expect("must not wait for the vault");
        drop(vault);
        assert_eq!(stop, Ok(Value::Null));
        assert_eq!(request, Err("not_connected".into()));
    }

    #[tokio::test]
    async fn disconnect_without_an_address_is_idempotent_and_blocks_writes() {
        let service = Service::default();
        for _ in 0..2 {
            let stopped = service
                .device(
                    Path::new(""),
                    String::new(),
                    "disconnect".into(),
                    Value::Null,
                )
                .await;
            assert_eq!(stopped.unwrap(), Value::Null);
        }
        let origin = "https://not-contacted.test";
        for action in ["refresh", "join", "toggle"] {
            let result = service
                .device(Path::new(""), origin.into(), action.into(), Value::Null)
                .await;
            assert_eq!(result.unwrap_err(), "not_connected");
        }
        let reply = service
            .admin(origin.into(), "devices".into(), "GET".into(), Value::Null)
            .await
            .unwrap();
        assert_eq!(reply["status"], 401);
    }

    #[test]
    fn registration_only_sends_password_when_requested() {
        let input = json!({"registration_password":"example","password":"private"});
        assert_eq!(
            registration("pc", false, &input).unwrap(),
            json!({"hostname":"pc","platform":"windows"})
        );
        assert_eq!(
            registration("pc", true, &Value::Null).unwrap_err(),
            "registration_password_required"
        );
        let request = registration("pc", true, &input).unwrap();
        assert_eq!(request["registration_password"], "example");
        assert!(request.get("password").is_none());
    }
}
