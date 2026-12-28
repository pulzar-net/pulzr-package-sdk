//! Integration packages: a connector to a system a site already has (a hub,
//! a controller, a vendor's cloud), and how to sign in to a device's own web
//! UI. Two events reach an integration's module, both as [`Event::Other`]:
//!
//! - an operation, `{"op", "args", "config", "now"}`, answered with
//!   [`ok`] or [`error`], as a carrier driver's are;
//! - a `login` step for a recipe of kind `wasm`, answered with the next
//!   requests to make on the device ([`LoginStep::requests`]), the session to
//!   keep ([`LoginStep::session`]) or why signing in failed.
//!
//! A login step never carries a credential: the module names one in a
//! request's headers or body as a placeholder ([`LoginStep::credential`],
//! hashed or encoded with the template functions, `{{sha256hex:'nonce' ':'
//! credential.password}}`), and the platform fills it in on the way to the
//! device, replacing any the device echoes before the module reads it. The
//! platform also runs each login in an instance of its own, dropped after
//! it: `pz.http`, `pz.state` and `pz.log` answer nothing there, and its
//! requests go only to the device, by path.
//!
//! ```no_run
//! use pulzr_package::integration::{self, Call, LoginStep};
//! use pulzr_package::{export, json, Answer, Event, Package};
//!
//! #[derive(Default)]
//! struct Hub;
//!
//! impl Package for Hub {
//!     fn handle(&mut self, event: Event) -> Answer {
//!         match Call::from_event(&event) {
//!             Some(Call::Op { op, .. }) if op == "ping" => integration::ok(json!("pong")),
//!             Some(Call::Login(step)) if step.step == 0 => step.requests([LoginStep::get("/challenge")]),
//!             Some(Call::Login(step)) => step.session(&[], [("x-token", "t".to_string())]),
//!             _ => integration::error("not implemented", 501),
//!         }
//!     }
//! }
//!
//! export!(Hub);
//! ```

use crate::{json, Answer, Event, Map, Value};

/// One call to an integration's module.
#[derive(Debug, Clone, PartialEq)]
pub enum Call {
    Op {
        op: String,
        args: Value,
        config: Value,
        now: f64,
    },
    Login(LoginStep),
}

impl Call {
    /// The call an event is, or None for another kind's event.
    pub fn from_event(event: &Event) -> Option<Call> {
        let Event::Other(v) = event else {
            return None;
        };
        if let Some(op) = v.get("op").and_then(Value::as_str) {
            return Some(Call::Op {
                op: op.to_string(),
                args: v.get("args").cloned().unwrap_or(Value::Null),
                config: v.get("config").cloned().unwrap_or(Value::Null),
                now: v.get("now").and_then(Value::as_f64).unwrap_or(0.0),
            });
        }
        if v.get("event").and_then(Value::as_str) == Some("login") {
            return Some(Call::Login(LoginStep::from_value(v)));
        }
        None
    }
}

/// An operation's result.
pub fn ok(result: Value) -> Answer {
    let mut a = Answer::default();
    a.extra.insert("ok".into(), result);
    a
}

/// An operation refused or failed, with the status the caller gets (400 to
/// 599). An answer, not a failure: it never rests the module.
pub fn error(message: impl Into<String>, status: u16) -> Answer {
    let mut a = Answer::default();
    a.extra.insert(
        "error".into(),
        json!({"message": message.into(), "status": status}),
    );
    a
}

/// A response the device gave a login request.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct LoginResponse {
    pub status: u16,
    /// Lower-case names; repeated headers joined with `, `.
    pub headers: Map<String, Value>,
    pub body: String,
}

impl LoginResponse {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .get(&name.to_ascii_lowercase())
            .and_then(Value::as_str)
    }

    pub fn json(&self) -> Option<Value> {
        crate::serde_json::from_str(&self.body).ok()
    }
}

/// A request for the platform to make on the device.
#[derive(Debug, Clone, PartialEq)]
pub struct LoginRequest {
    pub method: String,
    /// A path on the device, starting with `/`.
    pub path: String,
    pub headers: Map<String, Value>,
    pub body: Option<String>,
}

impl LoginRequest {
    pub fn header(mut self, name: &str, value: impl Into<String>) -> LoginRequest {
        self.headers
            .insert(name.into(), Value::String(value.into()));
        self
    }

    fn to_value(&self) -> Value {
        let mut m = Map::new();
        m.insert("method".into(), json!(self.method));
        m.insert("path".into(), json!(self.path));
        if !self.headers.is_empty() {
            m.insert("headers".into(), Value::Object(self.headers.clone()));
        }
        if let Some(b) = &self.body {
            m.insert("body".into(), json!(b));
        }
        Value::Object(m)
    }
}

/// One step of a `wasm` login recipe.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct LoginStep {
    /// The recipe's `id`.
    pub recipe: String,
    /// The device's origin, `https://10.0.0.5`.
    pub origin: String,
    /// The names of the credentials the recipe names; never their values.
    pub credentials: Vec<String>,
    /// 0 first; each step answers the requests the step before asked for.
    pub step: u32,
    /// The device's responses to the last step's requests, in their order.
    pub responses: Vec<LoginResponse>,
}

impl LoginStep {
    fn from_value(v: &Value) -> LoginStep {
        let s = |k: &str| {
            v.get(k)
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string()
        };
        LoginStep {
            recipe: s("recipe"),
            origin: s("origin"),
            credentials: v
                .get("credentials")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(|c| c.as_str().map(str::to_string))
                .collect(),
            step: v.get("step").and_then(Value::as_u64).unwrap_or(0) as u32,
            responses: v
                .get("responses")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
                .map(|r| LoginResponse {
                    status: r.get("status").and_then(Value::as_u64).unwrap_or(0) as u16,
                    headers: r
                        .get("headers")
                        .and_then(Value::as_object)
                        .cloned()
                        .unwrap_or_default(),
                    body: r
                        .get("body")
                        .and_then(Value::as_str)
                        .unwrap_or_default()
                        .to_string(),
                })
                .collect(),
        }
    }

    /// The placeholder for a credential the recipe names, `{{credential.<name>}}`,
    /// for a request's headers or body: the platform fills it in.
    pub fn credential(&self, name: &str) -> Option<String> {
        self.credentials
            .iter()
            .any(|c| c == name)
            .then(|| format!("{{{{credential.{name}}}}}"))
    }

    pub fn get(path: impl Into<String>) -> LoginRequest {
        LoginRequest {
            method: "GET".into(),
            path: path.into(),
            headers: Map::new(),
            body: None,
        }
    }

    pub fn post(path: impl Into<String>, body: impl Into<String>) -> LoginRequest {
        LoginRequest {
            method: "POST".into(),
            path: path.into(),
            headers: Map::new(),
            body: Some(body.into()),
        }
    }

    /// Ask for these requests (at most 8); their responses come in the next step.
    pub fn requests(&self, requests: impl IntoIterator<Item = LoginRequest>) -> Answer {
        let reqs: Vec<Value> = requests.into_iter().map(|r| r.to_value()).collect();
        login(json!({"requests": reqs}))
    }

    /// Signed in: the session to keep, as cookies the device gave (by name:
    /// every cookie the login's responses set, with `cookies` of `["*"]`) and
    /// headers to send on every request. It may not hold a credential.
    pub fn session<'a>(
        &self,
        cookies: &[&str],
        headers: impl IntoIterator<Item = (&'a str, String)>,
    ) -> Answer {
        let headers: Map<String, Value> = headers
            .into_iter()
            .map(|(k, v)| (k.to_string(), Value::String(v)))
            .collect();
        let mut session = Map::new();
        if cookies == ["*"] {
            session.insert("cookies".into(), Value::Bool(true));
        } else if !cookies.is_empty() {
            let mut found = Vec::new();
            for name in cookies {
                if let Some(value) = self.cookie(name) {
                    found.push(json!({"name": name, "value": value}));
                }
            }
            session.insert("cookies".into(), Value::Array(found));
        }
        if !headers.is_empty() {
            session.insert("headers".into(), Value::Object(headers));
        }
        login(json!({ "session": session }))
    }

    /// Signing in failed: said without the credentials.
    pub fn fail(&self, why: impl Into<String>) -> Answer {
        login(json!({"error": why.into()}))
    }

    /// The value of a cookie the last step's responses set.
    pub fn cookie(&self, name: &str) -> Option<String> {
        self.responses.iter().rev().find_map(|r| {
            r.header("set-cookie")?.split(", ").find_map(|c| {
                let (n, v) = c.split(';').next()?.split_once('=')?;
                (n.trim() == name).then(|| v.trim().to_string())
            })
        })
    }
}

/// `text` as a template's literal term, `'text'`, for a value the device gave
/// (a nonce) inside a placeholder: None when it holds a `'` or braces, which a
/// literal cannot.
pub fn literal(text: &str) -> Option<String> {
    (!text.contains(['\'', '{', '}'])).then(|| format!("'{text}'"))
}

fn login(body: Value) -> Answer {
    let mut a = Answer::default();
    a.extra.insert("login".into(), body);
    a
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn calls_are_read_and_answers_written() {
        let op =
            Event::from_value(json!({"op": "status", "args": {"id": 1}, "config": {}, "now": 5.0}));
        assert!(
            matches!(Call::from_event(&op), Some(Call::Op { ref op, now, .. }) if op == "status" && now == 5.0)
        );
        let login = Event::from_value(
            json!({"event": "login", "recipe": "api", "origin": "https://d",
            "credentials": ["password"], "step": 1,
            "responses": [{"status": 200, "headers": {"set-cookie": "sid=abc; Path=/"}, "body": "{\"nonce\": \"n\"}"}]}),
        );
        let Some(Call::Login(step)) = Call::from_event(&login) else {
            panic!()
        };
        assert_eq!(
            (step.step, step.credential("password")),
            (1, Some("{{credential.password}}".to_string()))
        );
        assert_eq!(step.credential("pin"), None);
        assert_eq!(literal("n0nce").as_deref(), Some("'n0nce'"));
        assert_eq!(literal("it's"), None);
        assert_eq!(step.responses[0].json().unwrap()["nonce"], "n");
        assert_eq!(step.cookie("sid").as_deref(), Some("abc"));
        assert_eq!(
            crate::serde_json::to_value(
                step.requests(
                    [LoginStep::post("/login", "x").header("content-type", "text/plain")]
                )
            )
            .unwrap(),
            json!({"login": {"requests": [{"method": "POST", "path": "/login", "headers": {"content-type": "text/plain"}, "body": "x"}]}})
        );
        assert_eq!(
            crate::serde_json::to_value(step.session(&["sid"], [("x-token", "t".to_string())]))
                .unwrap(),
            json!({"login": {"session": {"cookies": [{"name": "sid", "value": "abc"}], "headers": {"x-token": "t"}}}})
        );
        assert_eq!(
            crate::serde_json::to_value(error("no such hub", 404)).unwrap(),
            json!({"error": {"message": "no such hub", "status": 404}})
        );
        assert!(Call::from_event(&Event::Tick { now: 1.0 }).is_none());
    }
}
