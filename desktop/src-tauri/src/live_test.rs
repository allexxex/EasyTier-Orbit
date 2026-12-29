//! Run only through tests/live.mjs. Each lab owns a separate backend, admin
//! and two pre-existing members. The test build uses an in-memory vault.
use crate::service::Service;
use serde_json::{json, Value};
use std::{env, path::Path, time::Duration};
use tokio::time::{sleep, timeout};

type Check<T = ()> = Result<T, &'static str>;

struct Trial<'a> {
    app: &'a Service,
    console: String,
    gateway: String,
}

fn address(key: &str) -> Check<String> {
    let text = env::var(key).map_err(|_| "missing fixture")?;
    let port = text
        .strip_prefix("http://127.0.0.1:")
        .ok_or("loopback required")?;
    let number = port.parse::<u16>().map_err(|_| "invalid port")?;
    require(number >= 1024 && number.to_string() == port)?;
    Ok(text)
}

fn temporary(key: &str) -> Check<String> {
    let text = env::var(key).map_err(|_| "missing fixture")?;
    require(text.len() == 48 && text.bytes().all(|b| b.is_ascii_hexdigit()))?;
    Ok(text)
}

fn require(ok: bool) -> Check {
    ok.then_some(()).ok_or("condition not met")
}

fn pass(stage: &'static str) {
    println!("[ORBIT] PASS {stage}");
}

fn text<'a>(object: &'a Value, key: &str) -> Check<&'a str> {
    object[key]
        .as_str()
        .filter(|v| !v.is_empty())
        .ok_or("field missing")
}

fn list(value: &Value) -> Check<&[Value]> {
    value.as_array().map(Vec::as_slice).ok_or("list missing")
}

fn room<'a>(snapshot: &'a Value, id: &str) -> Check<&'a Value> {
    list(&snapshot["rooms"])?
        .iter()
        .find(|r| r["room_id"] == id)
        .ok_or("missing room")
}

fn roster(r: &Value) -> Check {
    let members = list(&r["members"])?;
    require(members.len() == 3 && r["online_members"] == 3)?;
    require(members.iter().filter(|m| m["self"] == true).count() == 1)?;
    for member in members {
        let label = text(member, "hostname")?;
        require(member["online"] == true && !label.starts_with("live-"))?;
        require(member.get("device_id").is_none() && member.get("instance_id").is_none())?;
        if member["self"] == true {
            require(member["virtual_ip"] == r["virtual_ip"])?;
        }
    }
    Ok(())
}

impl Trial<'_> {
    async fn admin(&self, method: &str, path: &str, body: Value, status: u16) -> Check<Value> {
        let response = self
            .app
            .admin(self.console.clone(), path.into(), method.into(), body)
            .await
            .map_err(|_| "admin transport")?;
        require(response["status"] == status)?;
        Ok(response["data"].clone())
    }

    async fn get(&self, path: &str) -> Check<Value> {
        self.admin("GET", path, Value::Null, 200).await
    }

    async fn device(&self, action: &str, body: Value) -> Result<Value, String> {
        let runtime = Path::new(env!("CARGO_MANIFEST_DIR")).join("core");
        self.app
            .device(&runtime, self.gateway.clone(), action.into(), body)
            .await
    }

    async fn error(&self, action: &str, body: Value, expected: &str) -> Check {
        require(self.device(action, body).await.err().as_deref() == Some(expected))
    }

    async fn state(&self, action: &str, body: Value) -> Check<Value> {
        self.device(action, body)
            .await
            .map_err(|_| "device command")
    }

    async fn until(&self, ready: impl Fn(&Value) -> bool) -> Check<Value> {
        timeout(Duration::from_secs(75), async {
            loop {
                let snapshot = self.state("refresh", Value::Null).await?;
                if ready(&snapshot) {
                    return Ok(snapshot);
                }
                sleep(Duration::from_millis(650)).await;
            }
        })
        .await
        .map_err(|_| "device state timeout")?
    }

    async fn settled(&self, path: &str) -> Check {
        timeout(Duration::from_secs(50), async {
            while self.get(path).await?["pending_revocations"] != 0 {
                sleep(Duration::from_millis(650)).await;
            }
            Ok(())
        })
        .await
        .map_err(|_| "revocation timeout")?
    }

    async fn gate(&self, command: &str) -> Check {
        let key = temporary("ORBIT_LAB_GATE_KEY")?;
        let client = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(2))
            .build()
            .map_err(|_| "gate client")?;
        for _ in 0..40 {
            let response = client
                .post(format!("{}/trial/{command}", self.gateway))
                .header("X-Orbit-Trial", &key)
                .send()
                .await
                .map_err(|_| "gate unavailable")?;
            match response.status().as_u16() {
                204 => return Ok(()),
                202 if command == "pending" => sleep(Duration::from_millis(50)).await,
                _ => return Err("unexpected gate phase"),
            }
        }
        Err("no pending refresh")
    }

    async fn second_server(&self, first: &Value, admin: &str) -> Check {
        let other = Trial {
            app: self.app,
            console: address("ORBIT_LAB_SECOND_CONSOLE")?,
            gateway: address("ORBIT_LAB_SECOND_GATEWAY")?,
        };
        let login = temporary("ORBIT_LAB_SECOND_LOGIN")?;
        require(login != admin && other.gateway != self.gateway && other.console != self.console)?;
        // The two device sessions share the same application. Unlocking the
        // second console retires the previous grant without retiring its core.
        other
            .admin("POST", "login", json!({"password":login}), 200)
            .await?;
        self.admin("GET", "devices", Value::Null, 401).await?;
        let settings = other.get("settings").await?;
        require(settings["lab"] == true && settings["registration_password_required"] == false)?;
        require(other.state("resume", Value::Null).await?.is_null())?;
        let registered = other.state("register", Value::Null).await?;
        let id = text(&registered, "device_id")?;
        require(id != text(first, "device_id")? && registered["status"] == "pending")?;
        let rooms = other.get("rooms").await?;
        let target = text(&rooms[0], "id")?;
        require(room(first, target).is_err())?;
        other
            .admin(
                "PUT",
                &format!("rooms/{target}/members/{id}"),
                json!({"role":"member"}),
                202,
            )
            .await?;
        let online = |snapshot: &Value| {
            snapshot["device_id"] == id
                && list(&snapshot["rooms"]).is_ok_and(|r| r.len() == 1)
                && room(snapshot, target)
                    .is_ok_and(|r| r["status"] == "running" && r["online_members"] == 3)
        };
        let connected = other.until(online).await?;
        let check_first = |snapshot: &Value| -> Check {
            require(
                snapshot["device_id"] == first["device_id"] && list(&snapshot["rooms"])?.len() == 2,
            )?;
            for r in list(&first["rooms"])? {
                let current = room(snapshot, text(r, "room_id")?)?;
                require(
                    current["status"] == "running"
                        && current["instance_id"] == r["instance_id"]
                        && current["virtual_ip"] == r["virtual_ip"],
                )?;
            }
            Ok(())
        };
        let (one, two) = tokio::join!(
            self.state("refresh", Value::Null),
            other.state("refresh", Value::Null)
        );
        check_first(&one?)?;
        require(online(&two?))?;
        pass("two_servers_three_running_rooms");

        // Do not release the second request until another origin has
        // completed two real refreshes. A global client lock fails this test.
        other.gate("hold").await?;
        let (blocked, independent) =
            tokio::join!(other.error("refresh", Value::Null, "server_error"), async {
                other.gate("pending").await?;
                for _ in 0..2 {
                    check_first(&self.state("refresh", Value::Null).await?)?;
                }
                other.gate("reject").await
            });
        independent?;
        blocked?;
        pass("second_pending_first_two_rooms_refresh");
        other.error("refresh", Value::Null, "server_error").await?;
        check_first(&self.state("refresh", Value::Null).await?)?;
        other.gate("restore").await?;
        let restored = other.until(online).await?;
        for field in ["virtual_ip", "instance_id"] {
            require(room(&restored, target)?[field] == room(&connected, target)?[field])?;
        }
        check_first(&self.state("refresh", Value::Null).await?)?;
        pass("second_api_recovers_same_identity_and_three_instances");

        other.state("disconnect", Value::Null).await?;
        other.error("refresh", Value::Null, "not_connected").await?;
        check_first(&self.state("refresh", Value::Null).await?)?;
        other.state("resume", Value::Null).await?;
        let after = other.until(online).await?;
        require(room(&after, target)?["virtual_ip"] == room(&connected, target)?["virtual_ip"])?;
        other.state("disconnect", Value::Null).await?;
        pass("disconnect_and_resume_one_server");
        self.admin("POST", "login", json!({"password":admin}), 200)
            .await?;
        other.admin("GET", "devices", Value::Null, 401).await?;
        require(list(&self.get("devices").await?)?.len() == 3)?;
        pass("admin_switch_locks_previous_server");
        Ok(())
    }

    async fn exercise(&self) -> Check {
        let admin = temporary("ORBIT_LAB_LOGIN")?;
        let gate = temporary("ORBIT_LAB_REGISTER")?;
        let password = temporary("ORBIT_LAB_ROOM")?;
        require(admin != gate && password != gate && admin != password)?;
        require(self.console != self.gateway)?;
        let wrong = self
            .app
            .admin(
                self.gateway.clone(),
                "check".into(),
                "GET".into(),
                Value::Null,
            )
            .await;
        require(wrong.err().as_deref() == Some("wrong_admin_server"))?;
        let wrong = self
            .app
            .device(
                Path::new(""),
                self.console.clone(),
                "register".into(),
                Value::Null,
            )
            .await;
        require(wrong.err().as_deref() == Some("wrong_device_server"))?;
        require(self.get("check").await?["service"] == "admin")?;
        self.admin("GET", "devices", Value::Null, 401).await?;
        pass("separate_origins");

        let login = self
            .admin("POST", "login", json!({"password":admin}), 200)
            .await?;
        require(login == json!({"authenticated":true}))?;
        let settings = self.get("settings").await?;
        require(settings["lab"] == true && settings["registration_password_required"] == false)?;
        require(text(&settings, "config_server")?.starts_with("udp://127.0.0.1:"))?;
        let peers = list(&settings["peers"])?;
        require(
            peers.len() == 2
                && peers.iter().all(|p| {
                    p.as_str().is_some_and(|s| {
                        s.starts_with("tcp://127.0.0.1:") || s.starts_with("udp://127.0.0.1:")
                    })
                }),
        )?;
        let rooms = self.get("rooms").await?;
        require(list(&rooms)?.len() == 2 && list(&self.get("devices").await?)?.len() == 2)?;
        let a = text(&rooms[0], "id")?;
        let b = text(&rooms[1], "id")?;
        let code = text(&rooms[0], "room_code")?;
        let path = format!("rooms/{a}");
        require(
            a != b
                && list(&rooms[0]["members"])?.len() == 2
                && list(&rooms[1]["members"])?.len() == 2,
        )?;
        pass("admin_login_disposable_lab");

        let settings = self
            .admin(
                "PATCH",
                "settings",
                json!({"registration_password":gate}),
                200,
            )
            .await?;
        require(
            settings["registration_password_required"] == true
                && !settings.to_string().contains(&gate),
        )?;
        self.error("join", Value::Null, "not_connected").await?;
        self.error("register", Value::Null, "registration_password_required")
            .await?;
        self.error(
            "register",
            json!({"registration_password":"wrong-fixture"}),
            "invalid_registration_password",
        )
        .await?;
        require(list(&self.get("devices").await?)?.len() == 2)?;
        pass("registration_failures_created_no_device");

        let registered = self
            .state("register", json!({"registration_password":gate}))
            .await?;
        let id = text(&registered, "device_id")?;
        require(registered["status"] == "pending" && list(&registered["rooms"])?.is_empty())?;
        let retry = self
            .state("register", json!({"replace_invalid":true}))
            .await?;
        require(retry["device_id"] == id && retry["status"] == "pending")?;
        timeout(Duration::from_secs(40), async {
            loop {
                let devices = self.get("devices").await?;
                let devices = list(&devices)?;
                if devices.len() == 3
                    && devices
                        .iter()
                        .any(|d| d["id"] == id && d["online"] == true && d["status"] == "pending")
                {
                    return Ok::<(), &'static str>(());
                }
                sleep(Duration::from_millis(600)).await;
            }
        })
        .await
        .map_err(|_| "pending core not online")??;
        pass("registered_core_pending_online");

        self.admin("PATCH", &path, json!({"password":password}), 200)
            .await?;
        let join = json!({"room_code":code,"password":password});
        self.error(
            "join",
            json!({"room_code":code,"password":"wrong-fixture"}),
            "forbidden",
        )
        .await?;
        let joined = self.state("join", join.clone()).await?;
        require(room(&joined, a)?["joined_via"] == "code")?;
        self.admin(
            "PUT",
            &format!("rooms/{b}/members/{id}"),
            json!({"role":"member"}),
            202,
        )
        .await?;
        let both = |v: &Value| {
            room(v, a).is_ok_and(|r| r["status"] == "running" && r["online_members"] == 3)
                && room(v, b).is_ok_and(|r| r["status"] == "running" && r["online_members"] == 3)
        };
        let pair = self.until(both).await?;
        let first = room(&pair, a)?;
        let second = room(&pair, b)?;
        require(first["virtual_ip"] != second["virtual_ip"] && second["joined_via"] == "drag")?;
        require(first["instance_id"] != second["instance_id"] && pair["status"] == "approved")?;
        pass("self_join_and_admin_assignment_running");
        roster(first)?;
        roster(second)?;
        pass("two_private_rosters");

        self.second_server(&pair, &admin).await?;

        self.state("toggle", json!({"room_id":a,"enabled":false}))
            .await?;
        self.settled(&path).await?;
        let off = self
            .until(|s| {
                room(s, a).is_ok_and(|r| {
                    r["status"] == "disabled" && !r["enabled"].as_bool().unwrap_or(true)
                }) && room(s, b).is_ok_and(|r| r["status"] == "running")
            })
            .await?;
        require(room(&off, a)?.get("members").is_none())?;
        self.state("toggle", json!({"room_id":a,"enabled":true}))
            .await?;
        let resumed = self.until(both).await?;
        require(room(&resumed, a)?["virtual_ip"] == first["virtual_ip"])?;
        pass("toggle_and_resume_preserve_ip");

        self.admin("DELETE", &format!("{path}/members/{id}"), Value::Null, 202)
            .await?;
        self.settled(&path).await?;
        self.error("join", join.clone(), "forbidden").await?;
        let remaining = |v: &Value| {
            list(&v["rooms"]).is_ok_and(|r| r.len() == 1)
                && room(v, b).is_ok_and(|r| {
                    r["status"] == "running" && r["virtual_ip"] == second["virtual_ip"]
                })
        };
        self.until(remaining).await?;
        pass("kick_denies_rejoin_other_room_running");

        require(self.state("disconnect", Value::Null).await?.is_null())?;
        self.error("join", join, "not_connected").await?;
        let resumed = self.state("resume", Value::Null).await?;
        require(resumed["device_id"] == id && list(&self.get("devices").await?)?.len() == 3)?;
        self.until(remaining).await?;
        pass("reconnect_same_device_without_password");

        self.admin(
            "PATCH",
            &format!("devices/{id}"),
            json!({"blocked":true}),
            200,
        )
        .await?;
        let blocked = self.state("refresh", Value::Null).await?;
        require(blocked["status"] == "blocked" && list(&blocked["rooms"])?.is_empty())?;
        let retry = self
            .state("register", json!({"replace_invalid":true}))
            .await?;
        require(retry["device_id"] == id && retry["status"] == "blocked")?;
        self.error(
            "toggle",
            json!({"room_id":b,"enabled":true}),
            "not_connected",
        )
        .await?;
        pass("blocked_no_rooms");
        self.admin("POST", "logout", Value::Null, 204).await?;
        self.admin("GET", "devices", Value::Null, 401).await?;
        pass("logout_locked");
        Ok(())
    }
}

#[tokio::test]
#[ignore = "dedicated local lab via node tests/live.mjs only"]
async fn isolated_orbit() -> Check {
    let service = Service::default();
    let trial = Trial {
        app: &service,
        console: address("ORBIT_LAB_CONSOLE")?,
        gateway: address("ORBIT_LAB_GATEWAY")?,
    };
    let outcome = trial.exercise().await;
    trial.app.lock().await;
    service
        .device(
            Path::new(""),
            String::new(),
            "disconnect".into(),
            Value::Null,
        )
        .await
        .map_err(|_| "disconnect")?;
    trial.error("refresh", Value::Null, "not_connected").await?;
    outcome?;
    pass("native_cleanup");
    Ok(())
}
