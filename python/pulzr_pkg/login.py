"""Login recipes: what the platform refuses in an integration's `login`
beyond its schema, and in a module's answer to a login step. The platform's
host (pulzr-codec's package-host, `login.rs`) says the same, word for word.
"""

import re

MAX_STEPS = 16
MAX_REQUESTS = 8
MAX_PROMPT = 64
METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
FUNCS = ('md5hex:', 'sha1hex:', 'sha256hex:', 'b64:', 'urlenc:', 'json:',
         'latin1:', 'utf8:', 'md5:', 'hex:', 'alnum:')
KINDS = ('form', 'wasm', 'telnet', 'http', 'inject')
MAX_RULES = 16
_IDENT = re.compile(r'[a-z_][a-z0-9_]{0,63}')
# A cookie name, with * and ? as wildcards.
_COOKIE_GLOB = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z?-]{1,128}")


class Refused(Exception):
    pass


def ident(s):
    return _IDENT.fullmatch(s) is not None


def des_key(k):
    """A des-ecb key: 8 printable ASCII characters, none of them : { or }."""
    return len(k) == 8 and all('!' <= c <= '~' and c not in ':{}' for c in k)


def is_path(p):
    return (isinstance(p, str) and p.startswith('/') and not p.startswith('//')
            and not any(c in p for c in '\r\n\\'))


def _expr_credentials(s, vars_out=None):
    """The credentials a placeholder's inside names, or raises Refused; the
    captured values it uses go in `vars_out`."""
    s = s.strip()
    if s.startswith('basic:'):
        u, sep, p = s[len('basic:'):].partition(':')
        if sep and ident(u) and ident(p):
            return [u, p]
    if s.startswith('des-ecb:'):
        rest = s[len('des-ecb:'):]
        if not des_key(rest[:8]) or rest[8:9] != ':':
            raise Refused('des-ecb takes an 8-character key: des-ecb:<key>:')
        return _expr_credentials(rest[9:], vars_out)
    for f in FUNCS:
        if s.startswith(f):
            return _expr_credentials(s[len(f):], vars_out)
    out, rest, terms = [], s, 0
    while rest:
        if rest.startswith("'"):
            end = rest.find("'", 1)
            if end < 0:
                raise Refused("a literal without its closing '")
            rest = rest[end + 1:].lstrip()
            terms += 1
            continue
        word, _, rest = rest.partition(' ')
        rest = rest.lstrip()
        if word.startswith('credential.') and ident(word[len('credential.'):]):
            out.append(word[len('credential.'):])
        elif word.startswith('var.') and ident(word[len('var.'):]):
            if vars_out is not None:
                vars_out.append(word[len('var.'):])
        else:
            raise Refused(f'{{{{{s}}}}} is not a placeholder')
        terms += 1
    if not terms:
        raise Refused('an empty placeholder')
    return out


def credentials_in(t, vars_out=None):
    out, rest = [], t
    while '{{' in rest:
        after = rest[rest.index('{{') + 2:]
        if '}}' not in after:
            raise Refused(f'{t}: a placeholder without its }}}}')
        out += _expr_credentials(after[:after.index('}}')], vars_out)
        rest = after[after.index('}}') + 2:]
    return out


def vars_in(t):
    """The captured values a template uses."""
    out = []
    credentials_in(t, out)
    return out


def _uses_known_vars(at, step, known, whence):
    """That every {{var.x}} in a step's templates is in `known`, so a rotation
    or a logout never fails halfway on one."""
    parts = [('path', step.get('path') or '')]
    parts += [('a header', h) for h in (step.get('headers') or {}).values()]
    if step.get('body') is not None:
        parts.append(('body', step['body']))
    for what, t in parts:
        for v in vars_in(t):
            if v not in known:
                raise Refused(f'{at}: {what} uses var {v}, which {whence}')


NEW_PASSWORD = 'new_password'


def _check_steps(steps, prefix, names, extra=None):
    """A form's or a rotation's steps; `extra` is a credential the platform
    gives them besides those the recipe names."""
    def named(t, what):
        for c in credentials_in(t):
            if c not in names and c != extra:
                raise Refused(f'{what} uses credential {c}, which the recipe does not name')

    def no_credential(t, what):
        if credentials_in(t):
            raise Refused(f'{what} may not hold a credential')

    for i, s in enumerate(steps):
        at = f'{prefix}step {i}'
        method = s.get('method', 'GET')
        if method not in METHODS:
            raise Refused(f'{at}: {method} is not a method a recipe uses')
        if not is_path(s.get('path')):
            raise Refused(f'{at}: path is a path on the device, starting with /')
        no_credential(s['path'], f'{at}: path')
        for v in (s.get('headers') or {}).values():
            named(v, f'{at}: a header')
        if s.get('body') is not None:
            named(s['body'], f'{at}: body')
        for name, c in (s.get('capture') or {}).items():
            if not ident(name):
                raise Refused(f'{at}: {name!r} is not a capture\'s name')
            frm = c.get('from')
            ok = {'body': 'after' in c and 'before' in c, 'json': 'pointer' in c,
                  'header': 'name' in c, 'cookie': 'name' in c,
                  'location': ('after' in c) == ('before' in c)}.get(frm, False)
            if not ok:
                raise Refused(f'{at}: capture {name}: body takes after and before, json a pointer, '
                              'header and cookie a name, location after and before or neither')


def _form_captures(form):
    return {name for s in ((form or {}).get('steps') or []) for name in (s.get('capture') or {})}


def check_recipe(r):
    """Raises Refused with what the platform refuses in one recipe."""
    if not ident(str(r.get('id', '')).replace('-', '_')):
        raise Refused(f'{r.get("id")!r} is not a recipe id')
    if sum(k in r for k in KINDS) != 1:
        raise Refused('a recipe is a form, a wasm, a telnet, an http or an inject one, exactly one')
    names = r.get('credentials') or []

    def named(t, what):
        for c in credentials_in(t):
            if c not in names:
                raise Refused(f'{what} uses credential {c}, which the recipe does not name')

    def no_credential(t, what):
        if credentials_in(t):
            raise Refused(f'{what} may not hold a credential')

    telnet = r.get('telnet')
    if telnet is not None:
        named(telnet.get('user', ''), 'telnet: user')
        named(telnet.get('password', ''), 'telnet: password')
        for what in ('login_prompt', 'password_prompt', 'success', 'failure'):
            p = telnet.get(what)
            if p is not None and (not str(p).strip() or len(str(p)) > MAX_PROMPT):
                raise Refused(f'telnet: {what} is 1 to {MAX_PROMPT} characters')
        if 'check' in r or 'expired' in r:
            raise Refused("a telnet recipe has no check or expired: those are HTTP's")
    form = r.get('form')
    if form is not None:
        steps = form.get('steps') or []
        if not 1 <= len(steps) <= MAX_STEPS:
            raise Refused(f'a form has 1 to {MAX_STEPS} steps')
        _check_steps(steps, '', names)
        for v in ((form.get('session') or {}).get('headers') or {}).values():
            no_credential(v, 'a session header')
    if 'http' in r:
        if 'password' not in names or set(names) - {'username', 'password'}:
            raise Refused('an http recipe names password, and username if the device asks for one')
        if any(k in r for k in ('expired', 'logout', 'rotate')):
            raise Refused('an http recipe answers each challenge: it has no expired, logout or rotate')
    if 'inject' in r:
        if any(k in r for k in ('check', 'expired', 'logout', 'rotate')):
            raise Refused('an inject recipe carries the login in each request: '
                          'it has no check, expired, logout or rotate')
        check_inject(r['inject'], named, no_credential, 'username' in names)
    check = r.get('check')
    if check is not None:
        if not is_path(check.get('path')):
            raise Refused('check: path is a path on the device, starting with /')
        no_credential(check['path'], 'check: path')
    if NEW_PASSWORD in names:
        raise Refused(f"{NEW_PASSWORD} is the platform's to make, not a credential a recipe names")
    rotate = r.get('rotate')
    if rotate is not None:
        if form is None:
            raise Refused('rotate is for form recipes only')
        if check is None:
            raise Refused('rotate needs a check: it proves the new password')
        steps = rotate.get('steps') or []
        if not 1 <= len(steps) <= MAX_STEPS:
            raise Refused(f'rotate has 1 to {MAX_STEPS} steps')
        _check_steps(steps, 'rotate: ', names, NEW_PASSWORD)
        known = _form_captures(form)
        for i, st in enumerate(steps):
            _uses_known_vars(f'rotate: step {i}', st, known, 'no step before it captures')
            known |= set(st.get('capture') or {})
        length = (rotate.get('password') or {}).get('length', 24)
        if not isinstance(length, int) or isinstance(length, bool) or not 12 <= length <= 64:
            raise Refused('rotate: password.length is 12 to 64')
    logout = r.get('logout')
    if logout is not None:
        if telnet is not None:
            raise Refused('a telnet recipe has no logout: closing its session ends it')
        method = logout.get('method', 'GET')
        if method not in METHODS:
            raise Refused(f'logout: {method} is not a method a recipe uses')
        if not is_path(logout.get('path')):
            raise Refused('logout: path is a path on the device, starting with /')
        no_credential(logout['path'], 'logout: path')
        for v in (logout.get('headers') or {}).values():
            no_credential(v, 'logout: a header')
        if logout.get('body') is not None:
            no_credential(logout['body'], 'logout: body')
        _uses_known_vars('logout', logout, _form_captures(form), 'no form step captures')


def check_inject(rules, named, no_credential, has_username):
    """An inject recipe's rules, beyond the schema."""
    autofill = rules.get('autofill')
    if autofill is not None:
        for v in list((autofill.get('fields') or {}).values()) + [autofill.get('submit') or '']:
            if '{{' in v:
                raise Refused('inject: autofill fills in stand-ins, never a credential')
    for i, rule in enumerate(rules.get('body') or []):
        named(rule['value'], f'inject: body {i}: value')
    for i, rule in enumerate(rules.get('query') or []):
        if not is_path(rule.get('path')):
            raise Refused(f'inject: query {i}: path is a path on the device, starting with /')
        no_credential(rule['path'], f'inject: query {i}: path')
        for name, value in rule['params'].items():
            named(value, f'inject: query {i}: {name}')
    for i, rule in enumerate(rules.get('cookies') or []):
        if not _COOKIE_GLOB.fullmatch(rule['name']):
            raise Refused(f'inject: cookies {i}: name is a cookie name, with * and ? as wildcards')
        named(rule['value'], f'inject: cookies {i}: value')
    for i, rule in enumerate(rules.get('answers') or []):
        if not is_path(rule.get('path')):
            raise Refused(f'inject: answers {i}: path is a path on the device, starting with /')
        if '{{' in rule['username']:
            raise Refused(f'inject: answers {i}: username is a stand-in, never a credential')
    if rules.get('answers') and not has_username:
        raise Refused('inject: answers need the recipe to name username')
    if not any(rules.get(k) for k in ('body', 'query', 'cookies')):
        raise Refused('inject needs a body, query or cookies rule, or nothing carries the login')


def check_recipes(manifest):
    """Every refusal in a manifest's `login`, as text."""
    out, seen = [], set()
    fields = (manifest.get('credentials') or {}).get('properties') or {}
    if NEW_PASSWORD in fields:
        return [f"credentials declares {NEW_PASSWORD}, which is the platform's to make"]
    for i, r in enumerate(manifest.get('login') or []):
        if not isinstance(r, dict):
            continue
        try:
            check_recipe(r)
        except Refused as e:
            return [f'login/{i}: {e}']
        if r['id'] in seen:
            out.append(f'login/{i}: a second recipe {r["id"]}')
        seen.add(r['id'])
        for c in r.get('credentials') or []:
            if c not in fields:
                out.append(f'login/{i}: names credential {c}, which credentials does not declare')
        if 'wasm' in r and not isinstance(manifest.get('module'), dict):
            out.append(f'login/{i}: a wasm recipe needs the module')
    return out


def _strings(v, what):
    if v is None:
        return
    if not isinstance(v, dict):
        raise Refused(f'{what} are an object')
    if not all(isinstance(x, str) for x in v.values()):
        raise Refused(f'{what} are text')


def check_answer(answer):
    """What the platform refuses in a module's answer to a login step, or None."""
    login = answer.get('login')
    if not isinstance(login, dict):
        return 'a login answer is {"login": {...}}'
    if sum(k in login for k in ('requests', 'session', 'error')) != 1:
        return 'login has exactly one of requests, session and error'
    try:
        if 'error' in login:
            return None
        if 'requests' in login:
            reqs = login['requests']
            if not isinstance(reqs, list) or not 1 <= len(reqs) <= MAX_REQUESTS:
                return f'login.requests is 1 to {MAX_REQUESTS} requests'
            for r in reqs:
                if not isinstance(r, dict):
                    return 'a login request is an object'
                method = r.get('method', 'GET')
                if not isinstance(method, str):
                    return "a login request's method is text"
                if method not in METHODS:
                    return f'{method} is not a request a login makes'
                if not is_path(r.get('path')):
                    return 'a login request is a path on the device, starting with /'
                if r.get('body') is not None and not isinstance(r['body'], str):
                    return 'a login request\'s body is text'
                _strings(r.get('headers'), 'a login request\'s headers')
            return None
        session = login['session']
        if not isinstance(session, dict):
            return 'login.session is an object'
        cookies = session.get('cookies')
        if cookies is not None and not isinstance(cookies, bool) and not (
                isinstance(cookies, list) and all(
                    isinstance(c, dict) and isinstance(c.get('name'), str) and isinstance(c.get('value'), str)
                    and isinstance(c.get('path'), (str, type(None))) for c in cookies)):
            return 'session.cookies is true or [{name, value, path?}]'
        _strings(session.get('headers'), 'session.headers')
    except Refused as e:
        return str(e)
    return None


# -- credentials left unmarked ---------------------------------------------------------

SECRET_WORDS = frozenset(('password', 'passphrase', 'passwd', 'secret', 'token', 'key', 'pin'))


def marked_secret(prop):
    """Whether a credentials property is marked secret: writeOnly, or format password."""
    return isinstance(prop, dict) and (prop.get('writeOnly') is True or prop.get('format') == 'password')


def looks_secret(name):
    """Whether a credential's name reads as a secret: a word of it (by _, - or case) is one."""
    words = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(name)).lower().replace('-', '_').split('_')
    return any(w in SECRET_WORDS or w.endswith(('password', 'passphrase', 'secret', 'token')) for w in words)


def credential_warnings(manifest, key=None):
    """Credentials that look secret but are left unmarked where another is marked: the
    platform then takes them as public, shown in sessions and to modules."""
    out = []
    places = [('credentials', manifest.get('credentials'))]
    if key and isinstance(manifest.get(key), dict):
        places.append((f'{key}.credentials', manifest[key].get('credentials')))
    for where, schema in places:
        props = schema.get('properties') if isinstance(schema, dict) else None
        if not isinstance(props, dict) or not any(marked_secret(p) for p in props.values()):
            continue
        out += [f'{where}.properties.{name} looks secret but is not marked writeOnly or format: password, '
                'so it is taken as public' for name, p in props.items() if not marked_secret(p) and looks_secret(name)]
    return out
