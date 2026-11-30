//! The Example Beacon Gateway, a made-up gateway that hears Bluetooth beacons
//! and speaks JSON over MQTT, as a gateway support package.
//!
//! It publishes on `example/up/<MAC>`:
//!
//! - `{"gw": "AABBCCDDEEFF", "alive": true, "fw": "1.4.2"}` about once a minute
//! - `{"gw": "AABBCCDDEEFF", "adverts": [{"mac": "BC5729049964", "rssi": -61, "data": "0201061aff..."}]}`
//!
//! takes commands on `example/down/<MAC>` (`{"cmd": "reboot", "seq": 10000042}`)
//! and answers on `example/answer/<MAC>` (`{"seq": 10000042, "ok": true}`).
//!
//! It also connects to a beacon it hears and delivers one message in the
//! beacon's own protocol, `exbeacon` (`{"cmd": "relay", "seq": ..., "mac":
//! "BC5729049964", "password": "...", "message": {...}}`), answering with the
//! beacon's `mac` and its `answer`, or `"unreachable": true` when it cannot
//! reach it. That makes the gateway an executor for a codec's `ble.message`.
//!
//! The package translates that into protocol v1: each advert an `up` on the
//! beacon's `ble:` key, the alive message the gateway's `state`, a `reboot`
//! intent a command whose `seq` is the intent's `id`, and the answer a
//! `cmd/res` carrying that id home, so nothing is remembered in between.

use pulzr_package::{
    correlation, export, hexs, ids, json, serde_json, v1, Answer, Event, Package, Value,
};

pub const PREFIX: &str = "exbg";

#[derive(Default)]
pub struct BeaconGateway;

impl Package for BeaconGateway {
    fn handle(&mut self, event: Event) -> Answer {
        let mut answer = Answer::default();
        match event {
            Event::Message {
                topic,
                payload,
                received,
            } => {
                let Ok(message) = serde_json::from_slice::<Value>(&payload) else {
                    answer.log_warning(format!("unreadable message on {topic}"));
                    return answer;
                };
                if topic.starts_with("example/up/") {
                    from_gateway(&message, received, &mut answer);
                } else if topic.starts_with("example/answer/") {
                    from_answer(&message, &mut answer);
                }
            }
            Event::Intent {
                adapter,
                key,
                id,
                name,
                params,
                expires,
                now,
            } => {
                intent(
                    &adapter,
                    &key,
                    &id,
                    &name,
                    &params,
                    expires,
                    now,
                    &mut answer,
                );
            }
            _ => {}
        }
        answer
    }
}

fn from_gateway(m: &Value, received: f64, answer: &mut Answer) {
    let Some(gw) = m
        .get("gw")
        .and_then(Value::as_str)
        .and_then(ids::eui_for_mac)
    else {
        return;
    };
    let adapter = ids::adapter(PREFIX, &gw);
    if m.get("alive").and_then(Value::as_bool) == Some(true) {
        let mut state = json!({"v": 1, "online": true, "last_heard": received});
        if let Some(fw) = m.get("fw").and_then(Value::as_str) {
            state["fw"] = fw.into();
        }
        answer.protocol(&adapter, ids::key("gw", &gw), "state", state);
    }
    for advert in m
        .get("adverts")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        let (Some(beacon), Some(bytes)) = (
            advert
                .get("mac")
                .and_then(Value::as_str)
                .and_then(ids::eui_for_mac),
            advert
                .get("data")
                .and_then(Value::as_str)
                .and_then(hexs::decode),
        ) else {
            continue;
        };
        let rx = v1::Rx {
            via: ids::key("gw", &gw),
            ts: received,
            time: "received",
            rssi: advert.get("rssi").and_then(Value::as_i64),
        };
        let key = ids::key("ble", &beacon);
        let up = v1::Up::raw(&key, &bytes, received, rx);
        answer.protocol(
            &adapter,
            key,
            "up",
            serde_json::to_value(&up).unwrap_or(Value::Null),
        );
    }
}

fn from_answer(m: &Value, answer: &mut Answer) {
    let (Some(mac), Some(seq)) = (
        m.get("gw").and_then(Value::as_str),
        m.get("seq").and_then(Value::as_u64),
    ) else {
        return;
    };
    // A small seq is another sender's command, not ours to answer.
    let (Some(gw), Some(id)) = (ids::eui_for_mac(mac), correlation::id_for_seq(seq)) else {
        return;
    };
    // A relay's answer is on the beacon's key, with the beacon's own answer.
    let beacon = m
        .get("mac")
        .and_then(Value::as_str)
        .and_then(ids::eui_for_mac);
    let key = match &beacon {
        Some(b) => ids::key("ble", b),
        None => ids::key("gw", &gw),
    };
    let result = if m.get("ok").and_then(Value::as_bool) == Some(true) {
        match (&beacon, m.get("answer")) {
            (Some(_), Some(a)) => v1::CmdResult::ok(&id).with_data(json!({"answer": a})),
            _ => v1::CmdResult::ok(&id),
        }
    } else if m.get("unreachable").and_then(Value::as_bool) == Some(true) {
        // Another gateway in range may reach it: the platform tries the next.
        v1::CmdResult::failed(&id, "undeliverable", "This gateway cannot reach the beacon")
    } else {
        v1::CmdResult::failed(
            &id,
            "error",
            m.get("error")
                .and_then(Value::as_str)
                .unwrap_or("The gateway refused it"),
        )
    };
    answer.result(&ids::adapter(PREFIX, &gw), &key, result);
}

#[allow(clippy::too_many_arguments)]
fn intent(
    adapter: &str,
    key: &str,
    id: &str,
    name: &str,
    params: &Value,
    expires: Option<f64>,
    now: f64,
    answer: &mut Answer,
) {
    if expires.is_some_and(|e| e < now) {
        answer.result(
            adapter,
            key,
            v1::CmdResult::failed(id, "expired", "It expired before it was sent"),
        );
        return;
    }
    // The gateway is the adapter's; the intent's key is the gateway or a beacon.
    let gw = adapter
        .strip_prefix(PREFIX)
        .and_then(|s| s.strip_prefix('-'))
        .and_then(ids::mac_for_eui);
    let beacon = key.strip_prefix("ble:").and_then(ids::mac_for_eui);
    let Some(gw) = gw.filter(|_| key.starts_with("gw:") || beacon.is_some()) else {
        answer.result(
            adapter,
            key,
            v1::CmdResult::refused(id, "unknown", format!("No {name} for {key}")),
        );
        return;
    };
    let Some(seq) = correlation::seq_for_id(id) else {
        answer.result(
            adapter,
            key,
            v1::CmdResult::refused(
                id,
                "invalid",
                "The id must be decimal: it is the gateway's seq",
            ),
        );
        return;
    };
    match (name, beacon) {
        ("ble.message", Some(mac)) => {
            if params.get("protocol").and_then(Value::as_str) != Some("exbeacon") {
                answer.result(
                    adapter,
                    key,
                    v1::CmdResult::refused(id, "invalid", "This gateway speaks exbeacon only"),
                );
                return;
            }
            let mut relay = json!({"cmd": "relay", "seq": seq, "mac": mac,
                                   "message": params.get("body").cloned().unwrap_or(Value::Null)});
            if let Some(password) = params.get("password").and_then(Value::as_str) {
                relay["password"] = password.into();
            }
            answer.publish_json(format!("example/down/{gw}"), &relay);
            answer.result(adapter, key, v1::CmdResult::sent(id));
        }
        ("reboot", None) => {
            answer.publish_json(
                format!("example/down/{gw}"),
                &json!({"cmd": "reboot", "seq": seq}),
            );
            answer.result(adapter, key, v1::CmdResult::sent(id));
        }
        _ => {
            answer.result(
                adapter,
                key,
                v1::CmdResult::refused(id, "unknown", format!("The gateway does not know {name}")),
            );
        }
    }
}

export!(BeaconGateway);
