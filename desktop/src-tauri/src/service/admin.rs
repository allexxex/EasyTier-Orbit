//! The desktop UI has no bearer token. Every authenticated
//! command is bound to the origin selected by an explicit successful login.
use super::http::{hex, origin, uuid};
use super::{Result, Service};
use serde_json::{json, Value};
use std::{net::Ipv4Addr, time::Duration};

#[derive(Default)]
pub(super) struct Console {
    revision: u64,
    grant: Option<Grant>,
}

struct Grant {
    connection: super::http::Connection,
    token: String,
    scope: String,
    remember: bool,
    device_origin: Option<String>,
    room_policy: RoomPolicy,
}

// Bind the advertised pool to this authenticated grant. A webview cannot
// supply its own pool and use room creation to query arbitrary local routes.
enum RoomPolicy {
    Unread,
    Legacy,
    Avoid(String),
}

impl RoomPolicy {
    fn from_settings(settings: &Value) -> Result<Self> {
        match settings.get("subnet_avoidance") {
            None | Some(Value::Bool(false)) => Ok(Self::Legacy),
            Some(Value::Bool(true)) => {
                let pool = settings["subnet_pool"].as_str().ok_or("invalid_response")?;
                pool_bounds(pool).ok_or("invalid_response")?;
                Ok(Self::Avoid(pool.to_owned()))
            }
            _ => Err("invalid_response".into()),
        }
    }
}

fn pool_bounds(pool: &str) -> Option<(u32, u32)> {
    let (address, prefix) = pool.split_once('/')?;
    let address = address.parse::<Ipv4Addr>().ok()?;
    let bits = prefix.parse::<u8>().ok()?;
    if !(8..=24).contains(&bits) || bits.to_string() != prefix || !address.is_private() {
        return None;
    }
    let first = u32::from(address);
    let mask = u32::MAX << (32 - bits);
    let last = first | !mask;
    (first & mask == first && Ipv4Addr::from(last).is_private()).then_some((first, last))
}

// Clip occupied networks to the hub's private pool and coalesce /24 offsets.
// Only these inclusive offsets, never names, host IPs or raw routes, are sent.
fn avoidance(pool: &str, networks: &[(Ipv4Addr, u8)]) -> Result<Value> {
    let (base, last) = pool_bounds(pool).ok_or("invalid_response")?;
    let mut ranges = Vec::new();
    for &(ip, bits) in networks {
        if bits == 0 {
            continue;
        }
        if bits > 32 {
            return Err("network_check_failed".into());
        }
        let mask = u32::MAX << (32 - bits);
        let lo = (u32::from(ip) & mask).max(base);
        let hi = (u32::from(ip) | !mask).min(last);
        if lo <= hi {
            ranges.push(((lo - base) >> 8, (hi - base) >> 8));
        }
    }
    ranges.sort_unstable();
    let mut merged: Vec<(u32, u32)> = Vec::new();
    for (start, end) in ranges {
        if let Some((_, previous)) = merged.last_mut() {
            if start <= *previous + 1 {
                *previous = (*previous).max(end);
                continue;
            }
        }
        merged.push((start, end));
        if merged.len() > 512 {
            return Err("network_check_failed".into());
        }
    }
    Ok(json!({"pool": pool, "ranges": merged}))
}

fn allowed(method: &str, path: &str) -> bool {
    let parts: Vec<_> = path.split('/').collect();
    match (method, parts.as_slice()) {
        (
            "GET",
            ["check" | "rooms" | "devices" | "settings" | "audit" | "relay-networks" | "session"],
        )
        | (
            "POST",
            ["login" | "logout" | "rooms" | "password" | "device-password" | "remembered" | "forget"],
        )
        | ("PATCH", ["settings"]) => true,
        ("GET" | "PATCH" | "DELETE", ["rooms", room]) => uuid(room),
        ("PATCH", ["devices", id]) => uuid(id),
        ("PUT" | "DELETE", ["rooms", room, "members", id]) => uuid(room) && uuid(id),
        _ => false,
    }
}

fn denied() -> Value {
    json!({"status":401,"data":{"error":"unauthorized"}})
}

// Reject potential future sensitive fields before projecting the backend's
// management DTOs to the packaged console. These fields have no UI use.
fn scrub(value: &mut Value) {
    match value {
        Value::Array(items) => items.iter_mut().for_each(scrub),
        Value::Object(object) => {
            object.retain(|key, _| {
                let k = key.to_ascii_lowercase();
                !(k == "token"
                    || k == "password"
                    || k.ends_with("_token")
                    || k.ends_with("_password")
                    || k.ends_with("_hash")
                    || k.ends_with("_secret")
                    || k.ends_with("private_key")
                    || matches!(k.as_str(), "authorization" | "secret" | "credential"))
            });
            object.values_mut().for_each(scrub);
        }
        _ => {}
    }
}

impl Service {
    // Drop local access immediately. A delayed response from a retired login
    // can never unlock the native session again.
    async fn retire(&self) -> u64 {
        let (revision, previous) = {
            let mut console = self.console.lock().await;
            console.revision = console.revision.wrapping_add(1);
            (console.revision, console.grant.take())
        };
        if let Some(grant) = previous {
            self.revoke_later(grant);
        }
        revision
    }

    fn revoke_later(&self, grant: Grant) {
        tokio::spawn(async move {
            let _ = tokio::time::timeout(
                Duration::from_secs(3),
                grant.connection.request(
                    "POST",
                    "api/admin/logout",
                    Some(&grant.token),
                    Value::Null,
                ),
            )
            .await;
        });
    }

    pub(super) async fn clear_admin(&self, base: &str) {
        let mut console = self.console.lock().await;
        if console
            .grant
            .as_ref()
            .is_some_and(|g| g.connection.base == base || g.device_origin.as_deref() == Some(base))
        {
            console.revision = console.revision.wrapping_add(1);
            if let Some(grant) = console.grant.take() {
                // The grant owns its original, immutable TLS policy. Never
                // send this logout bearer using a newly accepted certificate.
                self.revoke_later(grant);
            }
        }
    }

    pub async fn lock(&self) {
        self.retire().await;
    }

    async fn admin_scope(&self, base: &str, body: &Value) -> Result<(String, Option<String>)> {
        let owner = body["owner"]
            .as_bool()
            .unwrap_or(body["device_origin"].as_str().is_none());
        let device = if owner {
            String::new()
        } else {
            origin(
                body["device_origin"]
                    .as_str()
                    .ok_or("admin_device_required")?,
            )?
        };
        self.vault.lock().await.admin_scope(base, &device, owner)
    }

    pub async fn admin(
        &self,
        base: String,
        path: String,
        method: String,
        body: Value,
    ) -> Result<Value> {
        let _reading = self.migration.read().await;
        let base = origin(&base)?;
        if !allowed(&method, &path) {
            return Err("invalid_request".into());
        }
        if path == "check" {
            self.connect(&base).await?.health("admin").await?;
            return Ok(json!({"status":200, "data":{"service":"admin","status":"ok"}}));
        }
        if matches!(path.as_str(), "remembered" | "forget") {
            let (scope, _) = self.admin_scope(&base, &body).await?;
            let mut vault = self.vault.lock().await;
            if path == "forget" {
                vault.save_admin_password(&scope, None)?;
                return Ok(json!({"status":200,"data":{"remembered":false}}));
            }
            return Ok(
                json!({"status":200,"data":{"remembered":vault.admin_password(&scope)?.is_some()}}),
            );
        }
        let mut login_state = None;
        let mut login_device_origin = None;
        let mut creation_pool = None;
        let (revision, connection, bearer) = if path == "login" {
            let revision = self.retire().await;
            let connection = self.connect(&base).await?;
            connection.health("admin").await?;
            if self.console.lock().await.revision != revision {
                return Ok(denied());
            }
            let (scope, device_id) = self.admin_scope(&base, &body).await?;
            if device_id.is_some() {
                login_device_origin = Some(origin(
                    body["device_origin"].as_str().ok_or("invalid_request")?,
                )?);
            }
            let use_saved = body["use_saved"] == true;
            let secret = if use_saved {
                self.vault
                    .lock()
                    .await
                    .admin_password(&scope)?
                    .ok_or("admin_password_not_saved")?
            } else {
                body["password"]
                    .as_str()
                    .filter(|v| !v.is_empty() && v.len() <= 72)
                    .ok_or("invalid_request")?
                    .to_owned()
            };
            login_state = Some((
                scope,
                device_id,
                secret,
                body["remember"] == true || use_saved,
                use_saved,
            ));
            (revision, connection, None)
        } else {
            let mut console = self.console.lock().await;
            let Some(grant) = console.grant.as_ref().filter(|g| g.connection.base == base) else {
                return Ok(denied());
            };
            if method == "POST" && path == "rooms" {
                let fields = body.as_object().ok_or("invalid_request")?;
                if fields
                    .keys()
                    .any(|k| k.eq_ignore_ascii_case("avoid_subnets"))
                {
                    return Err("invalid_request".into());
                }
                match &grant.room_policy {
                    RoomPolicy::Unread => return Err("subnet_pool_changed".into()),
                    RoomPolicy::Legacy => (),
                    RoomPolicy::Avoid(pool) => creation_pool = Some(pool.clone()),
                }
            }
            let token = grant.token.clone();
            let connection = grant.connection.clone();
            if path == "logout" {
                console.grant = None;
                console.revision = console.revision.wrapping_add(1);
            }
            (console.revision, connection, Some(token))
        };
        let one_time = method == "PATCH"
            && path.starts_with("devices/")
            && (body["admin"] == true || body["reset_admin_password"] == true);
        let replacement = if matches!(path.as_str(), "password" | "device-password") {
            body["new_password"].as_str().map(str::to_owned)
        } else {
            None
        };
        let mut body = match method.as_str() {
            "GET" | "DELETE" => Value::Null,
            _ if path == "logout" => Value::Null,
            _ if path == "login" => {
                let (_, device, secret, _, _) = login_state.as_ref().ok_or("invalid_request")?;
                if let Some(id) = device {
                    json!({"password":secret,"device_id":id})
                } else {
                    json!({"password":secret})
                }
            }
            _ => body,
        };
        if let Some(pool) = creation_pool {
            let networks = tokio::task::spawn_blocking(crate::inspection::occupied_networks)
                .await
                .map_err(|_| "network_check_failed")?
                .ok_or("network_check_failed")?;
            body["avoid_subnets"] = avoidance(&pool, &networks)?;
            if self.console.lock().await.revision != revision {
                return Ok(denied());
            }
        }
        let mut reply = connection
            .request(
                &method,
                &format!("api/admin/{path}"),
                bearer.as_deref(),
                body,
            )
            .await?;
        let mut console = self.console.lock().await;
        if path == "login" && reply.status == 200 {
            let token = reply.data["token"]
                .as_str()
                .filter(|value| hex(value, 64))
                .ok_or("invalid_response")?
                .to_owned();
            let (scope, device, secret, remember, _) =
                login_state.take().ok_or("invalid_request")?;
            let restricted = reply.data["must_change_password"] == true;
            let owner = reply.data["owner"].as_bool().unwrap_or(device.is_none());
            if owner != device.is_none() {
                return Err("invalid_response".into());
            }
            let grant = Grant {
                connection,
                token,
                scope: scope.clone(),
                remember,
                device_origin: login_device_origin,
                room_policy: RoomPolicy::Unread,
            };
            if console.revision != revision {
                self.revoke_later(grant);
                return Ok(denied());
            }
            // Never store an initial password. Save only after the server accepts
            // a regular login or a successful forced password replacement.
            let stored = if !restricted {
                self.vault
                    .lock()
                    .await
                    .save_admin_password(&scope, if remember { Some(&secret) } else { None })
                    .is_ok()
            } else {
                self.vault
                    .lock()
                    .await
                    .save_admin_password(&scope, None)
                    .is_ok()
            };
            console.grant = Some(grant);
            return Ok(
                json!({"status":200,"data":{"authenticated":true,"must_change_password":restricted,"owner":owner,"remembered":!restricted && remember && stored,"storage_warning":!stored}}),
            );
        }
        if console.revision != revision {
            return Ok(denied());
        }
        if path == "settings" && reply.status == 200 {
            if let Some(grant) = console.grant.as_mut() {
                grant.room_policy = RoomPolicy::from_settings(&reply.data)?;
            }
        }
        if path == "login" && reply.status == 401 {
            if let Some((scope, _, _, _, true)) = login_state.take() {
                let _ = self.vault.lock().await.save_admin_password(&scope, None);
            }
        }
        if reply.status == 204 && matches!(path.as_str(), "password" | "device-password") {
            if let Some(grant) = console.grant.take() {
                let mut vault = self.vault.lock().await;
                // The prior password is invalid after the atomic server change.
                let _ = vault.save_admin_password(&grant.scope, None);
                if grant.remember {
                    let _ = vault.save_admin_password(&grant.scope, replacement.as_deref());
                }
            }
            console.revision = console.revision.wrapping_add(1);
        }
        if reply.status == 401 {
            console.grant = None;
            console.revision = console.revision.wrapping_add(1);
        }
        let initial = if one_time && reply.status == 200 {
            reply.data["initial_admin_password"]
                .as_str()
                .filter(|v| hex(v, 32))
                .map(str::to_owned)
        } else {
            None
        };
        scrub(&mut reply.data);
        if let Some(initial) = initial {
            reply.data["initial_admin_password"] = json!(initial);
        }
        Ok(json!({"status":reply.status,"data":reply.data}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn room_avoidance_is_opted_in_by_authenticated_private_pool_settings() {
        assert!(matches!(
            RoomPolicy::from_settings(&json!({"subnet_pool":"10.84.0.0/16"})),
            Ok(RoomPolicy::Legacy)
        ));
        for invalid in [
            "0.0.0.0/0",
            "192.0.2.0/24",
            "192.168.0.0/13",
            "172.16.0.0/11",
            "10.84.1.0/16",
            "10.0.0.0/25",
            "10.0.0.0/08",
            "::/0",
        ] {
            assert!(RoomPolicy::from_settings(
                &json!({"subnet_avoidance":true,"subnet_pool":invalid})
            )
            .is_err());
        }
        assert!(matches!(
            RoomPolicy::from_settings(
                &json!({"subnet_avoidance":true,"subnet_pool":"172.16.0.0/12"})
            ),
            Ok(RoomPolicy::Avoid(pool)) if pool == "172.16.0.0/12"
        ));
    }

    #[test]
    fn only_coalesced_in_pool_offsets_leave_the_computer() {
        let networks = [
            (Ipv4Addr::UNSPECIFIED, 0),
            (Ipv4Addr::new(10, 84, 8, 79), 32),
            (Ipv4Addr::new(10, 84, 10, 5), 24),
            (Ipv4Addr::new(10, 84, 12, 5), 23),
            (Ipv4Addr::new(10, 84, 13, 250), 32),
            (Ipv4Addr::new(10, 84, 14, 5), 27),
            (Ipv4Addr::new(10, 84, 8, 200), 25),
            (Ipv4Addr::new(10, 84, 7, 254), 24),
            (Ipv4Addr::new(192, 168, 1, 6), 24),
        ];
        assert_eq!(
            avoidance("10.84.8.0/21", &networks).unwrap(),
            json!({"pool":"10.84.8.0/21","ranges":[[0,0],[2,2],[4,6]]})
        );
        assert_eq!(
            avoidance("10.84.13.0/24", &networks).unwrap()["ranges"],
            json!([[0, 0]])
        );
        assert_eq!(
            avoidance("172.16.0.0/12", &networks).unwrap()["ranges"],
            json!([])
        );
        assert_eq!(
            avoidance("10.0.0.0/8", &[(Ipv4Addr::new(10, 0, 1, 2), 8)]).unwrap()["ranges"],
            json!([[0, 65535]])
        );
    }

    #[test]
    fn never_truncate_exclusions_when_over_limit() {
        let networks = (0u32..513)
            .map(|i| (Ipv4Addr::from(0x0a000001 + i * 512), 24))
            .collect::<Vec<_>>();
        assert!(avoidance("10.0.0.0/8", &networks[..512]).is_ok());
        assert_eq!(
            avoidance("10.0.0.0/8", &networks).unwrap_err(),
            "network_check_failed"
        );
    }

    #[test]
    fn routes_do_not_allow_paths_or_methods_outside_console() {
        let id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
        assert!(allowed("PUT", &format!("rooms/{id}/members/{id}")));
        assert!(allowed("PATCH", &format!("devices/{id}")));
        assert!(allowed("GET", "audit"));
        for invalid in [
            "../register",
            "/rooms",
            "rooms/",
            "rooms?x",
            "rooms/%2e%2e",
            "rooms/..",
            "http://example",
            "rooms/anything",
            "logout",
        ] {
            assert!(!allowed("GET", invalid), "{invalid}");
        }
        assert!(!allowed("DELETE", "settings"));
        assert!(!allowed("POST", "hub-update"));
        assert!(!allowed("POST", "relay-update"));
        assert!(!allowed("PATCH", &format!("rooms/{id}/members/{id}")));
    }

    #[test]
    fn nested_secrets_are_never_forwarded() {
        let mut item = json!({"registration_password_required":true,"token":"test","rooms":[
            {"room_code":"ABC234","password":"test","network_secret":"test","private_key":"test"}
        ]});
        scrub(&mut item);
        assert_eq!(
            item,
            json!({"registration_password_required":true,"rooms":[{"room_code":"ABC234"}]})
        );
    }
}
