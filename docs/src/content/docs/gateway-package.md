---
title: "Build a gateway package"
description: "A gateway support package brings another company's gateway onto the Pulzr platform: its owner adopts it like any gateway, its devices' readings arrive like any device's, and the console manages it thr"
---

A gateway support package brings another company's gateway onto the Pulzr
platform: its owner adopts it like any gateway, its devices' readings arrive
like any device's, and the console manages it through the capabilities the
package declares. The package is a repository you own; the platform installs
a release of it into an organization, and runs its adapter, a WebAssembly
module, in its sandbox. Adding a gateway type needs no platform release.

The worked example is [`examples/beacon-gateway`](https://github.com/pulzar-net/pulzr-package-sdk/tree/main/examples/beacon-gateway),
a made-up beacon gateway that speaks JSON over MQTT.

## Start

```bash
pipx install pulzr-pkg
rustup target add wasm32-unknown-unknown
pulzr-pkg new gateway acme-gateway
cd acme-gateway
pulzr-pkg build && pulzr-pkg test
```

| File | |
|---|---|
| `gateway.json` | the manifest: the gateway, how it is adopted, its broker topics, its management capabilities, and the adapter module |
| `commands.json` | the intents the adapter answers |
| `settings.schema.json`, `state.schema.json` | the gateway's settings and facts, as JSON Schema, when it declares those capabilities |
| `src/lib.rs` | the adapter |
| `tests/*.jsonl` | events and the answers they must get, run by `pulzr-pkg test` |
| `.github/workflows/release.yml` | builds, checks and tests every push; releases a tag |

## The manifest

What each key means is the platform's gateway package specification; the ones
you set first:

- `broker.gateway`: the topics the gateway's own login may publish and
  subscribe to, each naming the gateway (`{mac}`, `{eui}` or `{identity}`), so
  one gateway is never granted another's.
- `broker.adapter`: what the adapter hears (`subscribe`) and may send
  (`publish`). These are the vendor messages your module gets and gives.
- `adapter.prefix`: the name the adapter speaks as, `<prefix>-<gateway EUI>`,
  unique across packages.
- `adapter.limits`: fuel and memory per call ([abi.md](/pulzr-package-sdk/abi.html)).
- `adapter.imports`: `log`, `now`, `state`; never `http` (a gateway's traffic is
  answered in line with every other gateway's).
- `photo`: how the console pictures the gateway, a file beside the manifest:
  `{"file": "photo.webp", "credit": "Maker", "license": "Used with attribution; cut out and resized", "source": "https://..."}`.
  WebP or PNG, at most 256 KiB, the device cut out of its background so it
  stands on a light or dark page. A model may carry its own `photo`, used for
  gateways of that model instead. `pulzr-pkg validate` checks each file is
  there and is what its name says.

## Events and answers

Your module gets one event per call ([`Event`](https://github.com/pulzar-net/pulzr-package-sdk/blob/main/guest/src/lib.rs)):

- `message`: a vendor message on one of `broker.adapter`'s subscriptions, with
  its topic, payload and the time it was received.
- `intent`: a protocol v1 intent for one of your gateways or a device behind
  one, with its `id`, `name` and `params` (secret params opened for this
  call), its `expires` and the time now.
- `tick`: about every ten seconds.

and answers with ([`Answer`](https://github.com/pulzar-net/pulzr-package-sdk/blob/main/guest/src/lib.rs)):

- `protocol`: protocol v1 messages: `up` for a device's reading or frame,
  `state` and `settings` for the gateway itself (`gw:<EUI>`), `event`, and
  `cmd/res` for each intent: `sent` when it went to the gateway, then
  `delivered`, `ok`, `refused` or `failed` as the gateway answers.
- `publish`: vendor messages, on topics `broker.adapter` lets you publish on.
- `log`: lines for the platform's log.

**Matching without memory.** Carry the intent's `id` through the vendor's
correlation field (`correlation::seq_for_id` for an integer one), and read it
back from the vendor's answer (`correlation::id_for_seq`): your module then
keeps nothing about what is in flight, and losing its instance loses nothing.

**What the platform enforces**, whatever the module says: a vendor message
goes only to the instance of the organization whose gateway its topic names;
`protocol` messages are taken only for that organization's gateways, checked
against the protocol's schema; `publish` messages go only to those gateways'
own topics. `pulzr-pkg test` checks the same, so what passes there passes in
the platform.

## Bluetooth for device codecs

A device's codec can set the device up over Bluetooth, in rounds that go to an
executor: the person's phone, or a gateway that heard the device recently. A
gateway is one when its package declares a Bluetooth capability. The platform
matches it against what the device's package says its codec uses, and knows no
vendor.

| Capability | The gateway | The codec's package uses |
|---|---|---|
| `ble.message` | connects to a device it hears, signs in, frames and delivers one whole message in the device's own protocol, and answers with the device's answer | `ble.message:<protocol>` |
| `ble.gatt` | runs raw GATT operations: `ble.scan`, `ble.write`, `ble.read`, `ble.notify`, `ble.close` | `ble.gatt` |

Declare the capability in `management.capabilities`, and give the command that
does it that `capability` in `commands.json`. A `ble.message` command also lists
its `protocols` (required there, allowed nowhere else) and goes to the device's
key (`device: "ble"`):

```json
"ble.message": {"capability": "ble.message", "protocols": ["exbeacon"], "device": "ble",
                "label": "Message to a beacon",
                "params": {"type": "object", "required": ["protocol", "body"], "properties": {
                  "protocol": {"enum": ["exbeacon"]},
                  "body": {"type": "object"},
                  "password": {"type": "string", "secret": true}}}}
```

The intent's params are the protocol's (`bleMessage`, `bleScan` … `bleClose` in
`protocol.schema.json`):

| Intent | Params | Answer |
|---|---|---|
| `ble.message` | `protocol`, `body` (the message, in the protocol's own shape), `password` (the device's sign-in, sealed until it is sent) | `ok` with `{answer}`, the device's answer. `failed undeliverable` when this gateway cannot find or reach the device: the platform hands the round to the next gateway that heard it, then to the phone. `failed error` otherwise; `refused invalid` for a protocol it does not speak |
| `ble.scan` | `services`, `name`, `timeout_ms` (at most 15 000) | `ok` with `{devices: [{id, name, rssi, adv}]}` |
| `ble.write` | `id`, `service`, `char`, `b64`, `response` | `ok` |
| `ble.read` | `id`, `service`, `char` | `ok` with `{b64}` |
| `ble.notify` | `id`, `service`, `char`, `count`, `until_b64`, `timeout_ms` | `ok` with `{frames_b64}` |
| `ble.close` | `id` | `ok` |

The example's `ble.message` relays an `exbeacon` message through the gateway
and carries the beacon's MAC back in the answer, so the result lands on the
beacon's key with nothing remembered. `pulzr-pkg validate` checks
`commands.json` as the platform does: its schema, and that every command's
capability is declared.

## How the console shows the state

The gateway's page reads `state.schema.json` for every fact it shows: a field's
`title` is its label, and the top level's fields come first, then `diag`'s.
Three more keys decide how a value reads:

| Key | On | Effect |
|---|---|---|
| `unit` | a number | after the value: `C` as °C, `%`, `dBm`, `dB`, `V`. `s` reads as a duration (`21d 4h`) |
| `format: "unix-time"` | a number | seconds since 1970, shown as a date and time |
| `properties` | an object | its fields side by side, each under its own `title` and `unit`, instead of JSON |

`x-overview` puts a field at the top of the page beside Status and Backhaul,
and out of the Details list:

| Value | On | Effect |
|---|---|---|
| `tile` | a field | a tile of its own: the firmware, the temperature |
| `tile` | an object | a tile whose value is its fields marked `value` and whose line under it is its fields marked `meta`, each with its title: `LTE · AT&T` over `RSRP -78 dBm · SINR 9 dB` |
| `uptime` | seconds | the page's Uptime |

```json
"cellular": {"type": "object", "title": "Cellular", "x-overview": "tile", "properties": {
  "type": {"type": "string", "title": "Network", "x-overview": "value"},
  "rsrp": {"type": "integer", "title": "RSRP", "unit": "dBm", "x-overview": "meta"}}}
```

## Test

Each line of a `tests/*.jsonl` file is one call:

```json
{"name": "a reboot is sent with the id as its seq",
 "event": {"event": "intent", "adapter": "exbg-aabbccfffeddeeff", "key": "gw:aabbccfffeddeeff",
           "id": "10000042", "name": "reboot", "params": {}, "expires": null, "now": 1795000000.0},
 "expect": {"publish": [{"topic": "example/down/AABBCCDDEEFF", "payload": "eyJjbWQiOiJyZWJvb3QiLCJzZXEiOjEwMDAwMDQyfQ=="}],
            "protocol": [{"adapter": "exbg-aabbccfffeddeeff", "key": "gw:aabbccfffeddeeff", "kind": "cmd/res",
                          "body": {"v": 1, "id": "10000042", "status": "sent"}}]}}
```

`expect` is the whole answer; `expect_contains` only what it must include.
`install` names the instance (a new name is a fresh one, as after a restart).
Every answer is also checked as the platform would check it.

## Release

Tag the manifest's version with the release notes as the tag's message
(`git tag -a v1.0.0 --cleanup=whitespace -F notes.md`) and push: the workflow builds the module,
writes its `sha256` into the manifest, checks and tests it, and releases the
manifest, `commands.json`, the schemas, the photos and the module. Pulzr staff add the
release to the platform's catalog by its tag, through the Pulzr GitHub App
installed on your repository (it reads releases, nothing else); an
organization's admin then installs it.
