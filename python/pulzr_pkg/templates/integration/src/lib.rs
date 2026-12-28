//! {{name}}: an integration. Each operation the platform asks for is
//! `{"op", "args", "config", "now"}`, answered `{"ok": ...}` or `{"error":
//! {"message", "status"}}`. The vendor's API is reached over `pz.http`, only
//! to the hosts integration.json declares, with the install's credentials
//! filled in by the platform and never seen here. The device's web UI is
//! signed in to by the `login` recipes in integration.json; a recipe of kind
//! `wasm` would be answered here, one step at a time (see
//! `pulzr_package::integration`).

use pulzr_package::host::{self, Request};
use pulzr_package::integration::{self, Call};
use pulzr_package::{export, json, Answer, Event, Package};

#[derive(Default)]
pub struct Integration;

impl Package for Integration {
    fn handle(&mut self, event: Event) -> Answer {
        match Call::from_event(&event) {
            // Proves the API key.
            Some(Call::Op { op, .. }) if op == "check" => {
                let request = Request::get("https://api.example.com/v1/me").bearer("api_key");
                match host::http(&request) {
                    Ok(r) if r.status == 200 => integration::ok(json!(true)),
                    Ok(r) => integration::error(format!("the API answered {}", r.status), 403),
                    Err(e) => integration::error(e, 502),
                }
            }
            Some(Call::Op { op, .. }) => integration::error(format!("{op} is not implemented"), 501),
            Some(Call::Login(step)) => step.fail(format!("{} is not a wasm recipe", step.recipe)),
            None => Answer::default(),
        }
    }
}

export!(Integration);
