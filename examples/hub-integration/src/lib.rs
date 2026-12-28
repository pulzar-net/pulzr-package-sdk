//! The Example Hub, a made-up home hub, as an integration package.
//!
//! Its operations go to the vendor's cloud, `api.example.com`, with the
//! install's API key filled in by the platform:
//!
//! - `status`: `GET /v1/hubs/<hub>/status`, answered with the cloud's
//!   `{"online", "firmware", "uptime_s"}`;
//! - `reboot`: `POST /v1/hubs/<hub>/reboot`.
//!
//! The hub has two web UIs. Its own (port 80) is a plain form with a CSRF
//! token, so integration.json signs in to it declaratively, and this module
//! never sees that login. The installer's admin UI (port 8443) signs in with a
//! challenge: `GET /auth/challenge` gives `{"nonce"}`, and
//! `POST /auth/answer` with `{"user", "digest"}`, the digest being
//! `sha256hex(nonce ":" password)`, gives `{"token"}`, sent on every request
//! after as `x-auth-token`. That one is the `admin` recipe's, answered here
//! one step at a time.

use pulzr_package::host::{self, Request};
use pulzr_package::integration::{self, Call, LoginStep};
use pulzr_package::{export, json, Answer, Event, Package, Value};
use sha2::{Digest, Sha256};

const API: &str = "https://api.example.com/v1/hubs";

#[derive(Default)]
pub struct Hub;

fn hub_id(config: &Value) -> Option<&str> {
    config.get("hub").and_then(Value::as_str).filter(|h| {
        h.len() == 8
            && h.bytes()
                .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
    })
}

fn op(name: &str, config: &Value) -> Answer {
    if !matches!(name, "status" | "reboot") {
        return integration::error(
            format!("{name} is not an operation of this integration"),
            501,
        );
    }
    let Some(hub) = hub_id(config) else {
        return integration::error("config.hub is the hub's 8-character ID", 400);
    };
    let request = match name {
        "status" => Request::get(format!("{API}/{hub}/status")),
        _ => Request::post_json(format!("{API}/{hub}/reboot"), &json!({})),
    }
    .bearer("api_key");
    match host::http(&request) {
        Ok(r) if r.status == 200 && name == "status" => match r.json() {
            Some(v) => integration::ok(json!({
                "online": v.get("online").and_then(Value::as_bool).unwrap_or(false),
                "firmware": v.get("firmware").cloned().unwrap_or(Value::Null),
                "uptime_s": v.get("uptime_s").cloned().unwrap_or(Value::Null),
            })),
            None => integration::error("the cloud's answer was not JSON", 502),
        },
        Ok(r) if (200..300).contains(&r.status) => integration::ok(json!(true)),
        Ok(r) if r.status == 401 || r.status == 403 => {
            integration::error("the cloud refused the API key", 403)
        }
        Ok(r) if r.status == 404 => integration::error(format!("the cloud has no hub {hub}"), 404),
        Ok(r) if r.status == 0 => integration::error(r.error.unwrap_or_default(), 502),
        Ok(r) => integration::error(format!("the cloud answered {}", r.status), 502),
        Err(e) => integration::error(e, 502),
    }
}

/// `sha256hex(nonce ":" password)`.
pub fn digest(nonce: &str, password: &str) -> String {
    let mut h = Sha256::new();
    h.update(nonce.as_bytes());
    h.update(b":");
    h.update(password.as_bytes());
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

fn admin_login(step: &LoginStep) -> Answer {
    let last = step.responses.first();
    match step.step {
        0 => step.requests([LoginStep::get("/auth/challenge")]),
        1 => {
            let nonce = last
                .filter(|r| r.status == 200)
                .and_then(|r| r.json())
                .and_then(|v| v.get("nonce").and_then(Value::as_str).map(str::to_string));
            let (Some(nonce), Some(user), Some(password)) = (
                nonce,
                step.credential("username"),
                step.credential("password"),
            ) else {
                return step.fail("the hub gave no challenge");
            };
            let body = json!({"user": user, "digest": digest(&nonce, password)});
            step.requests([LoginStep::post("/auth/answer", body.to_string())
                .header("content-type", "application/json")])
        }
        _ => match last.map(|r| (r.status, r.json())) {
            Some((200, Some(v))) => match v.get("token").and_then(Value::as_str) {
                Some(token) => step.session(&[], [("x-auth-token", token.to_string())]),
                None => step.fail("the hub's answer had no token"),
            },
            Some((401 | 403, _)) => step.fail("the hub refused the user or password"),
            Some((status, _)) => step.fail(format!("the hub answered {status}")),
            None => step.fail("the hub did not answer"),
        },
    }
}

impl Package for Hub {
    fn handle(&mut self, event: Event) -> Answer {
        match Call::from_event(&event) {
            Some(Call::Op {
                op: name, config, ..
            }) => op(&name, &config),
            Some(Call::Login(step)) if step.recipe == "admin" => admin_login(&step),
            Some(Call::Login(step)) => step.fail(format!("{} is not a wasm recipe", step.recipe)),
            None => Answer::default(),
        }
    }
}

export!(Hub);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn digest_is_sha256_hex() {
        assert_eq!(
            digest("abc", "hunter2"),
            "ea9930f7c54f78e422daa2640d50032ae1c2921666cfb796049fe430d50139a6"
        );
    }

    #[test]
    fn an_operation_needs_the_hub() {
        let a = op("status", &json!({}));
        assert_eq!(a.extra["error"]["status"], 400);
        let a = op("topup", &json!({"hub": "AB12CD34"}));
        assert_eq!(a.extra["error"]["status"], 501);
    }
}
