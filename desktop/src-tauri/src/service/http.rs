//! Only this module builds outbound HTTP requests. Never include reqwest
//! errors, response bodies or the caller's input in an IPC error.
use super::{Result, Service};
use crate::tls;
use reqwest::{redirect::Policy, Client, ClientBuilder, Url};
use serde_json::Value;
use std::{net::IpAddr, sync::Arc, time::Duration};

fn loopback(url: &Url) -> bool {
    url.host_str()
        .and_then(|h| h.trim_matches(['[', ']']).parse::<IpAddr>().ok())
        .is_some_and(|ip| ip.is_loopback())
}

fn parse(raw: &str) -> Option<Url> {
    if raw.len() > 1024
        || raw.contains(['@', '?', '#', '\\'])
        || raw.chars().any(|c| c.is_whitespace() || c.is_control())
    {
        return None;
    }
    let (_, authority) = raw.split_once("://")?;
    if authority.starts_with('/') || authority.split('/').next()?.ends_with(':') {
        return None;
    }
    let url = Url::parse(raw).ok()?;
    (url.has_host() && url.port() != Some(0)).then_some(url)
}

pub(super) fn origin(raw: &str) -> Result<String> {
    let raw = raw.trim();
    let url = parse(raw).ok_or("invalid_server")?;
    // Validate the original path, before URL normalization removes dot segments.
    if raw.strip_suffix('/').unwrap_or(raw).matches('/').count() != 2
        || !matches!(url.scheme(), "https" | "http")
    {
        return Err("invalid_server".into());
    }
    if url.scheme() == "http" && !loopback(&url) {
        return Err("insecure_server".into());
    }
    Ok(url.origin().ascii_serialization())
}

pub(super) fn hex(text: &str, size: usize) -> bool {
    text.len() == size && text.bytes().all(|b| b.is_ascii_hexdigit())
}

pub(super) fn uuid(text: &str) -> bool {
    text.len() == 36
        && text.bytes().enumerate().all(|(i, b)| match i {
            8 | 13 | 18 | 23 => b == b'-',
            _ => b.is_ascii_hexdigit(),
        })
}

pub(super) fn valid_config(origin: &str, config: &str) -> bool {
    let Some(url) = parse(config) else {
        return false;
    };
    // The lab backend only issues loopback endpoints. A normal deployment
    // may use a separate WSS host for configuration delivery.
    config.matches('/').count() == 3
        && url
            .path()
            .strip_prefix('/')
            .is_some_and(|value| hex(value, 30))
        && if origin.starts_with("http://") {
            loopback(&url) && matches!(url.scheme(), "tcp" | "udp" | "ws" | "wss")
        } else {
            url.scheme() == "wss"
        }
}

pub(super) struct Reply {
    pub status: u16,
    pub data: Value,
}

impl Reply {
    pub fn device_result(self) -> Result<Value> {
        let code = match (self.status, self.data["error"].as_str()) {
            (200..=299, _) => return Ok(self.data),
            (403, Some("registration_password_required")) => "registration_password_required",
            (403, Some("invalid_registration_password")) => "invalid_registration_password",
            (401, _) => "unauthorized",
            (403, _) => "forbidden",
            (404, _) => "not_found",
            (409, Some("room_full")) => "room_full",
            (409, Some("revocation_pending")) => "revocation_pending",
            (409, _) => "conflict",
            (429, _) => "rate_limited",
            (500..=599, _) => "server_error",
            _ => "invalid_request",
        };
        Err(code.into())
    }
}

fn builder() -> ClientBuilder {
    Client::builder()
        .no_proxy()
        .redirect(Policy::none())
        .connect_timeout(Duration::from_secs(4))
        .timeout(Duration::from_secs(10))
}

// A connection belongs to one canonical origin and trust policy. Keep it
// with the admin grant and across each registration transaction, including
// token retirement, so an old bearer can never follow a trust change.
#[derive(Clone)]
pub(super) struct Connection {
    pub base: String,
    pub pin: Option<String>,
    client: Client,
    verifier: Option<Arc<tls::Verifier>>,
}

impl Service {
    pub(super) fn connection(&self, base: &str, pin: Option<String>) -> Result<Connection> {
        let (client, verifier) = if tls::address(base).is_some() {
            let (config, verifier) = tls::ip_config(pin.as_deref())?;
            let client = builder()
                .http1_only()
                .pool_max_idle_per_host(0)
                .use_preconfigured_tls(config)
                .build()
                .map_err(|_| "offline")?;
            (client, Some(verifier))
        } else {
            if pin.is_some() {
                return Err("invalid_server".into());
            }
            let client = self
                .client
                .get_or_init(|| builder().build().map_err(|_| "offline".to_owned()))
                .clone()?;
            (client, None)
        };
        Ok(Connection {
            base: base.to_owned(),
            pin,
            client,
            verifier,
        })
    }

    pub(super) async fn connect(&self, base: &str) -> Result<Connection> {
        let pin = self.vault.lock().await.pin(base)?;
        self.connection(base, pin)
    }
}

impl Connection {
    pub(super) async fn request(
        &self,
        method: &str,
        path: &str,
        token: Option<&str>,
        body: Value,
    ) -> Result<Reply> {
        let mut request = self.client.request(
            method.parse().map_err(|_| "invalid_request")?,
            format!("{}/{path}", self.base),
        );
        if let Some(bearer) = token {
            request = request.bearer_auth(bearer);
        }
        if !body.is_null() {
            request = request.json(&body);
        }
        let mut response = request.send().await.map_err(|_| {
            self.verifier
                .as_ref()
                .map_or_else(|| "offline".to_owned(), |v| v.error())
        })?;
        let status = response.status().as_u16();
        let cap = if path == "healthz" { 4096 } else { 16 << 20 };
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| "offline")? {
            if bytes.len() + chunk.len() > cap {
                return Err("invalid_response".into());
            }
            bytes.extend_from_slice(&chunk);
        }
        let data = if status == 204 || !(200..300).contains(&status) {
            // Reverse proxies may return HTML; do not surface it.
            serde_json::from_slice(&bytes).unwrap_or(Value::Null)
        } else {
            serde_json::from_slice(&bytes).map_err(|_| "invalid_response")?
        };
        Ok(Reply { status, data })
    }

    /// Validate the selected service before sending a password, hostname or ticket.
    pub(super) async fn health(&self, role: &str) -> Result<bool> {
        let reply = self.request("GET", "healthz", None, Value::Null).await?;
        if reply.status == 429 {
            return Err("rate_limited".into());
        }
        if reply.status >= 500 {
            return Err("server_error".into());
        }
        if reply.status != 200 || reply.data["status"] != "ok" || reply.data["service"] != role {
            return Err(if role == "device" {
                "wrong_device_server"
            } else {
                "wrong_admin_server"
            }
            .into());
        }
        if role == "device" {
            reply.data["registration_password_required"]
                .as_bool()
                .ok_or_else(|| "invalid_response".into())
        } else {
            Ok(false)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn origin_rejects_paths_credentials_and_nonlocal_cleartext() {
        assert_eq!(
            origin(" HTTPS://EXAMPLE.TEST:443/ ").unwrap(),
            "https://example.test"
        );
        assert_eq!(origin("http://[::1]:123").unwrap(), "http://[::1]:123");
        assert_eq!(
            origin("http://127.0.0.1:3210").unwrap(),
            "http://127.0.0.1:3210"
        );
        for bad in [
            "http://example.test",
            concat!("https://", "a:b@test"),
            "ws://test",
            "https://test:0",
            "https://test//",
            "https://test/a/..",
            "https://test?p",
            "https://test#",
            "https://test\\foo",
            "https:///test",
        ] {
            assert!(origin(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn config_is_one_scoped_token_and_lab_never_leaves_loopback() {
        let endpoint = |s: &str| format!("{s}/{}", "b".repeat(30));
        let lab = "http://127.0.0.1:9001";
        let api = "https://devices.example.test";
        for protocol in ["tcp", "udp", "ws"] {
            let local = endpoint(&format!("{protocol}://127.0.0.1:2000"));
            assert!(valid_config(lab, &local));
            assert!(!valid_config(api, &local));
            assert!(!valid_config(
                lab,
                &endpoint(&format!("{protocol}://other.test"))
            ));
        }
        assert!(valid_config(api, &endpoint("wss://cfg.example.test")));
        assert!(!valid_config(api, &endpoint("wss://cfg.example.test/..")));
        assert!(!valid_config(api, "wss://cfg.example.test/admin"));
        assert!(!valid_config(api, &endpoint("wss://foo@cfg.example.test")));
    }
}
