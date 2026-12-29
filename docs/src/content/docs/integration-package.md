---
title: "Build an integration"
description: "An integration connects the platform to a system a site already has, a hub, a controller or a vendor's cloud, and says how to sign in to a device's own web UI."
---

An integration connects the platform to a system a site already has: a hub,
a controller, a vendor's cloud. It does two things, and may do either alone:

- **operations** the platform asks of it (a status, a reboot), answered by an
  extension module like a carrier driver's ([abi.md](/pulzr-package-sdk/abi.html));
- **login recipes**: how to sign in to the device's own web UI, so a
  technician reaches it through the platform without ever seeing its
  password.

```bash
pulzr-pkg new integration acme-hub
cd acme-hub
pulzr-pkg build && pulzr-pkg validate && pulzr-pkg test
```

The worked example is
[`examples/hub-integration`](https://github.com/pulzar-net/pulzr-package-sdk/tree/main/examples/hub-integration):
a made-up hub with two operations through its vendor's cloud, a form login
for its own web UI and a challenge-response login for its admin UI.

## The manifest, `integration.json`

Checked against [`schema/integration.schema.json`](https://github.com/pulzar-net/pulzr-package-sdk/blob/main/python/pulzr_pkg/schema/integration.schema.json).

| Key | |
|---|---|
| `schema` | `1` |
| `id`, `name`, `version`, `vendor` | the catalog's id, the name shown, the release (its tag is `v<version>`), whose system it is |
| `description`, `homepage`, `logo`, `logoDark` | shown in the catalog, as a carrier driver's |
| `runs` | `site` when the module talks to gear on the site's network, `cloud` when it talks to a vendor's cloud |
| `devices` | how the platform recognizes the devices it is for, among what discovery found: a `vendor`, a `model`, `oui` prefixes, `mdns` services, or what the device's web server says (`http.title`, `http.server`); any one entry matching is a match |
| `credentials` | a JSON Schema object: the fields a technician fills in (`writeOnly` or `format: password` marks a secret). Operations and recipes name them; the module never holds one |
| `config` | a JSON Schema object: the install's settings, not secret, handed to every operation |
| `operations` | what the platform may ask of the module, by name, each with a `title`; `mutates: true` for one that changes the system (the platform asks the technician first, and audits it) |
| `login` | the login recipes, one per web server the device has |
| `module` | the module object, as a carrier driver's `driver`, without `credentials` (the manifest's are its own) |

An integration has a `module`, a `login`, or both. One with recipes alone has
nothing to build or test: `pulzr-pkg validate` checks it, and its release is
the manifest.

## Operations

As a carrier driver's: each is one event, arriving as
[`Event::Other`](https://github.com/pulzar-net/pulzr-package-sdk/blob/main/guest/src/lib.rs),
and [`integration::Call::from_event`](https://docs.rs/pulzr-package/latest/pulzr_package/integration/)
reads it.

```json
{"op": "status", "args": {}, "config": {"hub": "AB12CD34"}, "now": 1795619000}
```

```json
{"ok": <result>}
{"error": {"message": "...", "status": 404}}
```

`integration::ok` and `integration::error` write them. An operation the
manifest does not declare never reaches the module; one it declares and does
not implement answers 501. `pz.http` reaches only `module.http.hosts`, with
credentials filled in by the platform as `{{credential.<name>}}`.

## Login recipes

A recipe says how to get a session from a device's web server: the cookies
and headers the platform then sends on every request it forwards there. The
platform runs it when a session is needed, keeps the session on its side,
and runs it again when an answer shows the session is gone. The technician's
browser never sees the credentials, and the module never sees them at all.

The credentials marked secret (`writeOnly` or `format: password`) are kept out
of what a login hands on: a session holding one is refused, a module reading
a device's answer sees `[credential]` where one was echoed, and a step's path
may not hold one. The same goes for what a template made of them that reads
them back (every function but a digest: `basic:`, `b64:`, `hex:`, `des-ecb:`, ...). An unmarked one,
such as a user name, may appear in a session or a page. A manifest that marks
none has every credential secret.
`pulzr-pkg validate` warns of an unmarked one whose name reads as a secret
(`api_key`, `token`, `pin`, a password) when another is marked, as it would
then be taken as public.

```json
{
  "id": "web",
  "match": {"scheme": "http", "port": 80},
  "credentials": ["username", "password"],
  "form": {"steps": [...], "session": {"cookies": true}},
  "check": {"path": "/api/whoami", "status": [200]},
  "expired": {"status": [401], "location": "/login"}
}
```

| Key | |
|---|---|
| `id` | the recipe's name, unique in the manifest |
| `match` | which of the device's web servers it is for (`scheme`, `port`, `path`): a filter; the platform picks the origin, and how its certificate is checked, per device |
| `credentials` | the fields of the manifest's `credentials` it uses; it is given no other |
| `form`, `wasm`, `telnet`, `http` or `inject` | how to sign in: declared HTTP steps, the module one step at a time, a telnet console's prompts, the device's own HTTP challenge, or the login put into every request |
| `check` | a request that shows the session works (not for telnet) |
| `expired` | how a forwarded answer shows the session is gone: a `status`, a redirect to a `location`, or text in the `body`; without it, a 401 |
| `rotate` | how the device takes a new password (form recipes only): `steps`, run in a signed-in session with its captured values and `{{credential.new_password}}`, and the `password` to make (`length` 12 to 64, default 24; `symbols`). The platform makes the password, runs the steps, then signs in afresh with it and runs `check` to prove it took, putting the old one back if not. A recipe with `rotate` needs a `check`: a device that answers 200 to any password would prove nothing. Each `{{var.x}}` a rotate step uses must be captured by a form step or an earlier rotate step, so a rotation never fails halfway on one; a manifest may not declare `new_password` |
| `logout` | the request that ends a session, sent as the platform closes it: `method`, `path`, `headers`, `body`, from values a form step captured (`{{var.x}}`), never a credential (not for telnet) |

The platform signs in to Basic and Digest auth by itself: a device whose
whole login is one of those needs no recipe, or an `http` one where it
should answer whichever of the two the device asks for.

### Form recipes

Up to 16 steps, each a request on the device, by path:

```json
{
  "method": "POST",
  "path": "/login",
  "headers": {"content-type": "application/x-www-form-urlencoded"},
  "body": "user={{urlenc:credential.username}}&pass={{urlenc:credential.password}}&csrf={{urlenc:var.csrf}}",
  "capture": {"csrf": {"from": "body", "after": "name=\"csrf\" value=\"", "before": "\""}},
  "expect": {"status": [302], "cookie": "SID", "not_body": "Wrong password"}
}
```

- `headers` and `body` are templates. `{{credential.<name>}}` is a credential
  the recipe names, `{{var.<name>}}` a value an earlier step captured.
  `{{basic:<user>:<password>}}` is a Basic `Authorization` value. Before space-separated
  terms, a function applies, and they nest: `{{md5hex:credential.username ':' var.realm ':' credential.password}}`.
  See [Template functions](#template-functions).
  A `path` and the session's headers may not hold a credential.
- `capture` names values from the response: `from` `body` between `after` and
  `before`, `json` at a JSON `pointer`, `header` or `cookie` by `name`, or the
  redirect's `location` (whole, or between `after` and `before`).
- `expect` fails the login unless the response has one of the `status`es, sets
  the `cookie`, holds the `body` text and not the `not_body` text.
- A 5xx that a step or the `check` did not expect is the device failing, not
  the login refused: the platform keeps the login and says the device failed.
- Cookies the device sets are sent on the steps after, as a browser would;
  `session.cookies` (default `true`) keeps them as the session, and
  `session.headers` adds headers (from captured values) to every request.

### Wasm recipes

A device whose login a form cannot say, such as a challenge to hash or a
signed request, gets `"wasm": {}`, and the module answers each step.
The platform sends a `login` event:

```json
{"event": "login", "recipe": "admin", "origin": "https://10.0.0.5:8443",
 "credentials": ["username", "password"],
 "step": 0, "responses": []}
```

It never holds a credential, only the names of those the recipe names. A
request names one as a placeholder in its headers or body, in the form
recipes' template language, and the platform fills it in on the way to the
device: a challenge's answer is
`{{sha256hex:'<nonce>' ':' credential.password}}`. A credential may not go in
a request's path, and one the device echoes is replaced before the module
reads the response.

and the module answers with requests to make on the device (up to 8, whose
responses come in the next step's `responses`), the session to keep, or why
signing in failed:

```json
{"login": {"requests": [{"method": "GET", "path": "/auth/challenge"}]}}
{"login": {"session": {"cookies": [{"name": "SID", "value": "..."}], "headers": {"x-auth-token": "..."}}}}
{"login": {"error": "the hub refused the user or password"}}
```

`integration::Call::Login` reads the event. `LoginStep::credential` gives a
credential's placeholder, `integration::literal` quotes what the device sent
for use inside one (refusing what a literal cannot hold), and
`LoginStep::requests`, `LoginStep::session` (`&["*"]` keeps every cookie the
device set) and `LoginStep::fail` write the answers. The platform runs each
login in an instance of its own as well, made for it and dropped after it:
there `pz.http`, `pz.state` and `pz.log` answer nothing, its requests go only
to the device, and an error is scrubbed of the credentials before anyone sees
it. A login has at most 16 steps.

### Telnet recipes

A device's console over telnet: the user at its login prompt, the password at
its password prompt, then optionally text that shows it worked or failed.

```json
{
  "id": "console",
  "match": {"scheme": "telnet", "port": 23},
  "credentials": ["username", "password"],
  "telnet": {"user": "{{credential.username}}", "password": "{{credential.password}}",
             "success": "hub>", "failure": "Login incorrect"}
}
```

`login_prompt` (default `login:` or `user name:`), `password_prompt` (default
`password:`), `success` and `failure` are literal text of up to 64
characters, matched case-insensitively at the end of what the device sent:
never a pattern, so a package cannot hand the platform a slow one. `user`
and `password` are templates, as a form's body. The platform runs the
session itself and keeps it; a telnet recipe has no `check` or `expired`.

### HTTP recipes

A device that asks for Basic or Digest auth, and which of the two is its own
business, gets `"http": {}`:

```json
{"id": "camera", "credentials": ["username", "password"], "http": {}}
```

The platform sends each request as it is and answers the challenge of the
first 401 (Digest when the device offers it, else Basic), then answers ahead
on the requests after, as a browser does. A second 401 to an answered
challenge is the login refused, unless it says only that the nonce is
`stale`. The recipe names `password`, and `username` if the device asks for
one. It may have a `check`; it has no `expired`, `logout` or `rotate`.

### Inject recipes

A device whose pages keep no session and send the login with every request,
as some cameras' do, gets `inject`: the page signs in with stand-ins, and
the platform puts the login in on the way to the device, so the browser never
holds it.

```json
{
  "id": "camera",
  "credentials": ["username", "password"],
  "inject": {
    "autofill": {"fields": {"#username": "pulzr", "#password": "pulzr-saved"}, "submit": "#b_login"},
    "body": [{"between": ["<passwd>", "</passwd>"], "value": "{{hex:des-ecb:WebLogin:latin1:credential.password}}"}],
    "query": [{"path": "/cgi-bin/getuid", "params": {"password": "{{alnum:credential.password}}"}}],
    "cookies": [{"name": "ipc_*_password", "value": "{{hex:md5:latin1:credential.password}}"}],
    "answers": [{"path": "/getUserConfigPwdEntrypt", "between": ["Username=\"", "\""], "username": "pulzr"}],
    "refused": ["passwordError", "passwordLock"]
  }
}
```

| Key | |
|---|---|
| `autofill` | the stand-ins to fill the page in with, by selector, and the button to press: literal text, never a credential. The platform's page script does it; the forwarder ignores it |
| `body` | in a request body (up to 1 MiB), what is between each pair of markers becomes the value |
| `query` | on that path (slashes at either end aside), each named parameter is set: its first occurrence takes the value and later ones go, and one the request lacks is added at the end |
| `cookies` | each cookie the page sends whose name matches (`*` and `?` as wildcards) takes the value, percent-encoded; none is added |
| `answers` | in the device's answers on that path, the stored username between the markers reads as the stand-in, for a page that looks for the name it signed in with among the device's accounts. Needs the recipe to name `username` |
| `refused` | a short 200 whose whole body (white space aside) is one of these is the login refused |

At least one of `body`, `query` and `cookies` carries the login. An inject
recipe has no `check`, `expired`, `logout` or `rotate`: there is no session
to check or end.

### Template functions

Each applies to what follows it, and they nest, the outermost last. Text
becomes bytes as UTF-8 unless `latin1:` says otherwise, and bytes left at
the end read as Latin-1.

| Function | |
|---|---|
| `md5hex:`, `sha1hex:`, `sha256hex:` | the digest, as lowercase hex |
| `b64:` | base64 |
| `urlenc:` | percent-encoded, all but `A-Z a-z 0-9 - . _ ~` |
| `json:` | escaped for inside a JSON string, quotes not included: `{"pass": "{{json:credential.password}}"}` holds any password |
| `latin1:` | text as Latin-1 bytes; a character past U+00FF becomes `?` |
| `utf8:` | text as UTF-8 bytes |
| `md5:` | the MD5 digest, as bytes |
| `hex:` | bytes as lowercase hex |
| `alnum:` | only `A-Z a-z 0-9` kept |
| `des-ecb:<key>:` | DES-ECB with an 8-character key (printable ASCII, no `:`, `{` or `}`), zero-padded to whole blocks; nothing for nothing |

**DES protects nothing.** It is there because some devices' pages send the
password that way; the key is in the page for anyone to read.

A digest does not give a secret back; every other function's output from a
secret is kept out of sessions as the secret is.

## Testing

`pulzr-pkg test` runs `tests/*.jsonl` through the platform's host and checks
each answer as the platform does: an operation's as a carrier's, a login
step's as above. A test of a wasm recipe sends the `login` event itself,
with the responses a device would give:

```json
{"name": "it asks for the challenge first", "event": {"event": "login", "recipe": "admin", "origin": "https://10.0.0.5:8443", "credentials": ["username", "password"], "step": 0, "responses": []}, "expect": {"login": {"requests": [{"method": "GET", "path": "/auth/challenge"}]}}}
```

`pulzr-pkg validate` checks the recipes as the platform does: their schema,
that a template names only the credentials its recipe names, that a recipe
names only credentials the manifest declares, and that captures say where
they come from. Requests in tests reach the real network for the declared
hosts, so keep the operations' tests to their shapes, as a carrier driver's.

## Releases

A `v<version>` tag, annotated with its release notes, releases
`integration.json` (with `module.sha256` filled in), the module and the logos.
