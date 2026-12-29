//! The desktop UI has no bearer token. Every authenticated
//! command is bound to the origin selected by an explicit successful login.
use super::http::{hex, origin, uuid};
use super::{Result, Service};
use serde_json::{json, Value};
use std::time::Duration;

#[derive(Default)]
pub(super) struct Console {
    revision: u64,
    grant: Option<Grant>,
}

struct Grant {
    base: String,
    token: String,
}

fn allowed(method: &str, path: &str) -> bool {
    let parts: Vec<_> = path.split('/').collect();
    match (method, parts.as_slice()) {
        ("GET", ["check" | "rooms" | "devices" | "settings" | "audit" | "relay-networks"])
        | ("POST", ["login" | "logout" | "rooms"])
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
        if let Ok(client) = self.client() {
            tokio::spawn(async move {
                let _ = client
                    .post(format!("{}/api/admin/logout", grant.base))
                    .timeout(Duration::from_secs(3))
                    .bearer_auth(grant.token)
                    .send()
                    .await;
            });
        }
    }

    pub async fn lock(&self) {
        self.retire().await;
    }

    pub async fn admin(
        &self,
        base: String,
        path: String,
        method: String,
        body: Value,
    ) -> Result<Value> {
        let base = origin(&base)?;
        if !allowed(&method, &path) {
            return Err("invalid_request".into());
        }
        if path == "check" {
            self.health(&base, "admin").await?;
            return Ok(json!({"status":200, "data":{"service":"admin","status":"ok"}}));
        }
        let (revision, bearer) = if path == "login" {
            let revision = self.retire().await;
            self.health(&base, "admin").await?;
            if self.console.lock().await.revision != revision {
                return Ok(denied());
            }
            (revision, None)
        } else {
            let mut console = self.console.lock().await;
            let Some(grant) = console.grant.as_ref().filter(|g| g.base == base) else {
                return Ok(denied());
            };
            let token = grant.token.clone();
            if path == "logout" {
                console.grant = None;
                console.revision = console.revision.wrapping_add(1);
            }
            (console.revision, Some(token))
        };
        let body = match method.as_str() {
            "GET" | "DELETE" => Value::Null,
            _ if path == "logout" => Value::Null,
            _ if path == "login" => {
                json!({"password":body["password"].as_str().ok_or("invalid_request")?})
            }
            _ => body,
        };
        let mut reply = self
            .request(
                &base,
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
            let grant = Grant { base, token };
            if console.revision != revision {
                self.revoke_later(grant);
                return Ok(denied());
            }
            console.grant = Some(grant);
            return Ok(json!({"status":200,"data":{"authenticated":true}}));
        }
        if console.revision != revision {
            return Ok(denied());
        }
        if reply.status == 401 {
            console.grant = None;
            console.revision = console.revision.wrapping_add(1);
        }
        scrub(&mut reply.data);
        Ok(json!({"status":reply.status,"data":reply.data}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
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
