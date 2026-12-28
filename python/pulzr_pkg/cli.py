"""pulzr-pkg: make, build, check and test a Pulzr extension module.

    pulzr-pkg new gateway my-gateway     a gateway support package to start from
    pulzr-pkg new carrier my-carrier     a carrier driver to start from
    pulzr-pkg new integration my-hub     an integration to start from
    pulzr-pkg build                      cargo build for wasm32, the module into dist/, its sha256 into the manifest
    pulzr-pkg validate                   the manifest, its files and photos, the module's digest, imports, exports and limits
    pulzr-pkg test                       tests/*.jsonl through the platform's own host
    pulzr-pkg assets                     the files a release must carry, one per line

Run in the package's directory. The manifest is `gateway.json` for a gateway
package, `driver.json` for a carrier driver, `integration.json` for an
integration (`--manifest` for another).
"""

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys

import jsonschema

import pulzr_host

from . import login

HERE = pathlib.Path(__file__).resolve().parent
SCHEMA = HERE / 'schema'
TEMPLATES = HERE / 'templates'
KINDS = {'gateway.json': ('gateway', 'adapter'), 'driver.json': ('carrier', 'driver'),
         'integration.json': ('integration', 'module')}
PROTOCOL_KINDS = {'up': 'up', 'state': 'state', 'settings': 'settings', 'event': 'event', 'cmd/res': 'cmdResult'}


class Failed(Exception):
    pass


def _load(name):
    return json.loads((SCHEMA / name).read_text())


def _registry():
    """Every schema here by its $id, so one may refer to another."""
    from referencing import Registry, Resource
    resources = [Resource.from_contents(json.loads(f.read_text())) for f in sorted(SCHEMA.glob('*.json'))]
    return Registry().with_resources((r.id(), r) for r in resources)


def _logos(manifest):
    return [manifest[k] for k in ('logo', 'logoDark') if manifest.get(k)]


# What the platform takes as a gateway's photo (pulzr-protocol GATEWAY.md, `photo`).
PHOTO_MAX = 256 * 1024


def _photos(manifest):
    """The photo files a gateway package names, the package's then its models', each once."""
    found = [(manifest.get('photo') or {}).get('file')]
    found += [((m or {}).get('photo') or {}).get('file') for m in manifest.get('models') or ()
              if isinstance(m, dict)]
    return list(dict.fromkeys(f for f in found if isinstance(f, str) and f))


def photo_type(body):
    """image/webp or image/png by the file's own bytes, else None."""
    if body[:4] == b'RIFF' and body[8:12] == b'WEBP':
        return 'image/webp'
    if body[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    return None


def check_photo(name):
    """What the platform would refuse in a photo file the manifest names."""
    path = pathlib.Path(name)
    if not path.is_file():
        return [f'names the photo {name}, which is not here']
    body = path.read_bytes()
    out = []
    if len(body) > PHOTO_MAX:
        out.append(f'{name} is larger than {PHOTO_MAX // 1024} KiB')
    kind = photo_type(body)
    if kind is None:
        out.append(f'{name} is not a WebP or PNG image')
    elif kind.split('/')[1] != path.suffix.lower().lstrip('.'):
        out.append(f'{name} is a {kind.split("/")[1].upper()} image named {path.suffix}')
    return out


def manifest_path(args):
    if args.manifest:
        return pathlib.Path(args.manifest)
    for name in KINDS:
        if pathlib.Path(name).exists():
            return pathlib.Path(name)
    raise Failed('no gateway.json, driver.json or integration.json here (--manifest names another)')


def kind_of(path, manifest, module=True):
    """The kind and its module's key. An integration may have no module (login
    recipes alone): its key is then None, unless `module` says one is needed."""
    kind, key = KINDS.get(path.name, ('other', None))
    if kind == 'integration' and 'module' not in manifest and not module:
        return kind, None
    if key is None:
        key = next((k for k, v in manifest.items() if isinstance(v, dict) and v.get('runtime') == 'wasm'), None)
    if key is None or not isinstance(manifest.get(key), dict):
        raise Failed(f'{path}: no module object (adapter, driver, module, or one with "runtime": "wasm")')
    return kind, key


# -- new -------------------------------------------------------------------------------

def cmd_new(args):
    source = TEMPLATES / args.kind
    target = pathlib.Path(args.name)
    if target.exists():
        raise Failed(f'{target} already exists')
    crate = target.name.replace('_', '-')
    shutil.copytree(source, target)
    for f in list(target.rglob('*')):
        if f.is_file():
            text = f.read_text()
            f.write_text(text.replace('{{name}}', crate).replace('{{crate}}', crate.replace('-', '_')))
            # Kept as .tmpl in the SDK, so cargo never reads a template's
            # `{{name}}` as a package name.
            if f.suffix == '.tmpl':
                f.rename(f.with_suffix(''))
    what = {'gateway': 'package', 'carrier': 'driver', 'integration': 'integration'}[args.kind]
    print(f'{target}: a {args.kind} {what}. '
          f'Next: cd {target} && pulzr-pkg build && pulzr-pkg test')


# -- build -----------------------------------------------------------------------------

def cmd_build(args):
    path = manifest_path(args)
    manifest = json.loads(path.read_text())
    _kind, key = kind_of(path, manifest, module=False)
    if key is None:
        print(f'{path}: no module to build')
        return
    run = ['cargo', 'build', '--release', '--target', 'wasm32-unknown-unknown']
    print('$', ' '.join(run))
    subprocess.run(run, check=True)
    meta = json.loads(subprocess.run(['cargo', 'metadata', '--format-version', '1', '--no-deps'],
                                     check=True, capture_output=True, text=True).stdout)
    here = pathlib.Path.cwd().resolve()
    package = next((p for p in meta['packages'] if pathlib.Path(p['manifest_path']).parent.resolve() == here), None)
    if package is None:
        raise Failed('no Cargo package in this directory')
    built = pathlib.Path(meta['target_directory']) / 'wasm32-unknown-unknown' / 'release' / \
        (package['name'].replace('-', '_') + '.wasm')
    module = manifest[key]
    dist = pathlib.Path('dist')
    dist.mkdir(exist_ok=True)
    shutil.copyfile(built, dist / module['module'])
    digest = hashlib.sha256((dist / module['module']).read_bytes()).hexdigest()
    if module.get('sha256') != digest:
        module['sha256'] = digest
        path.write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'dist/{module["module"]}: {(dist / module["module"]).stat().st_size} octets, sha256 {digest}')


# -- validate ----------------------------------------------------------------------------

def validate(path):
    """The loaded module and the manifest, or raises Failed with every reason."""
    manifest = json.loads(path.read_text())
    kind, key = kind_of(path, manifest, module=False)
    problems = []
    if kind == 'gateway':
        schema = _load('gateway.schema.json')
        v = jsonschema.Draft202012Validator({**schema, '$ref': '#/$defs/manifest'})
    elif kind in ('carrier', 'integration'):
        v = jsonschema.Draft202012Validator(_load(f'{kind}.schema.json'), registry=_registry())
    else:
        schema = _load('extension.schema.json')
        v = jsonschema.Draft202012Validator({**schema, '$ref': '#/$defs/module'})
    target = manifest if kind in ('gateway', 'carrier', 'integration') else manifest[key]
    problems += [f'{path}: {"/".join(map(str, e.absolute_path)) or "(top)"}: {e.message}'
                 for e in v.iter_errors(target)]
    if kind == 'integration':
        problems += [f'{path}: {p}' for p in login.check_recipes(manifest)]
    for w in login.credential_warnings(manifest, key):
        print(f'{path}: warning: {w}', file=sys.stderr)
    if key is None:
        if problems:
            raise Failed('\n'.join(problems))
        return None, manifest, kind, key
    module = manifest[key]
    if kind == 'gateway' and 'http' in (module.get('imports') or ()):
        problems.append(f'{path}: a gateway package may not import http (EXTENSIONS.md)')
    if kind in ('carrier', 'integration'):
        for f in _logos(manifest):
            if not pathlib.Path(f).is_file():
                problems.append(f'{path}: names the logo {f}, which is not here')
    if kind == 'gateway':
        for f in ('settings', 'state', 'commands'):
            name = (manifest.get('management') or {}).get(f)
            if name and not pathlib.Path(name).exists():
                problems.append(f'{path}: management.{f} names {name}, which is not here')
            elif name and f == 'commands':
                problems += [f'{name}: {p}' for p in check_commands(manifest, json.loads(pathlib.Path(name).read_text()))]
        for name in _photos(manifest):
            problems += [f'{path}: {p}' for p in check_photo(name)]
    wasm_path = pathlib.Path('dist') / module.get('module', '')
    loaded = None
    if not wasm_path.is_file():
        problems.append(f'{wasm_path}: missing (pulzr-pkg build)')
    else:
        wasm = wasm_path.read_bytes()
        if hashlib.sha256(wasm).hexdigest() != module.get('sha256'):
            problems.append(f'{wasm_path} does not match {key}.sha256 (pulzr-pkg build writes it)')
        try:
            loaded = pulzr_host.Host().load(wasm, module, name=manifest.get('id', path.stem))
        except pulzr_host.LoadError as e:
            problems.append(str(e))
    fuel = (module.get('limits') or {}).get('fuel')
    if fuel and fuel > pulzr_host.MAX_FUEL:
        problems.append(f'{key}.limits.fuel {fuel} is past the platform\'s {pulzr_host.MAX_FUEL}; '
                        'calls get the platform\'s')
    if problems:
        raise Failed('\n'.join(problems))
    return loaded, manifest, kind, key


def check_commands(manifest, commands):
    """What the platform would refuse in commands.json: its schema, and a command for a
    capability gateway.json does not declare."""
    v = jsonschema.Draft202012Validator({**_load('gateway.schema.json'), '$ref': '#/$defs/commands'})
    out = [f'{"/".join(map(str, e.absolute_path)) or "(top)"}: {e.message}' for e in v.iter_errors(commands)]
    declared = set((manifest.get('management') or {}).get('capabilities') or ())
    for name, command in ((commands or {}).get('commands') or {}).items():
        capability = command.get('capability') if isinstance(command, dict) else None
        if capability is not None and capability not in declared:
            out.append(f'{name} is for {capability}, which gateway.json does not declare')
    return out


def cmd_validate(args):
    _loaded, manifest, kind, _key = validate(manifest_path(args))
    print(f'{manifest.get("id", "module")} {manifest.get("version", "")}: a valid {kind} module')


# -- test --------------------------------------------------------------------------------

def _matches(want, got):
    """`got` holds everything `want` says (lists in order, objects by key)."""
    if isinstance(want, dict):
        return isinstance(got, dict) and all(k in got and _matches(v, got[k]) for k, v in want.items())
    if isinstance(want, list):
        return isinstance(got, list) and len(want) == len(got) and all(_matches(a, b) for a, b in zip(want, got))
    return want == got


def check_gateway_answer(manifest, answer):
    """What the platform would refuse in a gateway package's answer."""
    out = []
    protocol = _load('protocol.schema.json')
    prefix = manifest['adapter']['prefix']
    for m in answer.get('protocol') or []:
        definition = PROTOCOL_KINDS.get(m.get('kind'))
        if definition is None:
            out.append(f'protocol kind {m.get("kind")!r} is not one')
            continue
        if not str(m.get('adapter', '')).startswith(f'{prefix}-'):
            out.append(f'speaks as {m.get("adapter")}, not as {prefix}-')
        v = jsonschema.Draft202012Validator({**protocol, '$ref': f'#/$defs/{definition}'})
        out += [f'{m.get("key")} {m.get("kind")}: {e.message}' for e in v.iter_errors(m.get('body'))]
        key = jsonschema.Draft202012Validator({**protocol, '$ref': '#/$defs/deviceKey'})
        if not key.is_valid(m.get('key')):
            out.append(f'{m.get("key")!r} is not a device key')
    grants = [g['topic'] for g in (manifest.get('broker') or {}).get('adapter') or [] if g['allow'] == 'publish']
    for p in answer.get('publish') or []:
        if not any(_topic_matches(f, p.get('topic', '')) for f in grants):
            out.append(f'may not publish on {p.get("topic")}')
    return out


def check_carrier_answer(answer):
    """What the connectivity service would refuse in a carrier driver's answer."""
    out = []
    if ('ok' in answer) == ('error' in answer):
        out.append('a carrier answer has exactly one of ok and error')
    error = answer.get('error')
    if error is not None:
        if not isinstance(error, dict) or not isinstance(error.get('message'), str):
            out.append('error is {"message": text, "status": 400 to 599}')
        elif not isinstance(error.get('status'), int) or not 400 <= error['status'] < 600:
            out.append(f'error status {error.get("status")!r} is not 400 to 599 (the caller would get 502)')
    stale = answer.get('invalidate')
    if stale is not None and not (isinstance(stale, list) and all(isinstance(u, str) for u in stale)):
        out.append('invalidate is a list of URLs')
    return out


def check_integration_answer(event, answer):
    """What the platform refuses in an integration's answer: an operation's is a
    carrier's shape, a login step's is login.check_answer's."""
    if 'op' in event:
        return [p.replace('a carrier answer', 'an integration answer') for p in check_carrier_answer(answer)]
    if event.get('event') == 'login':
        why = login.check_answer(answer)
        return [why] if why else []
    return []


def _topic_matches(flt, topic):
    f, t = flt.split('/'), topic.split('/')
    for i, level in enumerate(f):
        if level == '#':
            return True
        if i >= len(t) or level not in ('+', t[i]):
            return False
    return len(f) == len(t)


def cmd_test(args):
    loaded, manifest, kind, _key = validate(manifest_path(args))
    if loaded is None:
        raise Failed('an integration with no module has nothing to test')
    files = sorted(pathlib.Path('tests').glob('*.jsonl'))
    if not files:
        raise Failed('no tests/*.jsonl')
    state = pulzr_host.MemoryState()
    failures = total = 0
    for f in files:
        instances = {}
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if not line.strip() or line.lstrip().startswith('//'):
                continue
            case = json.loads(line)
            install = case.get('install', 'test')
            inst = instances.get(install)
            if inst is None:
                inst = instances[install] = loaded.instance(install, state=state,
                                                            labels={'org': install, 'package': manifest.get('id'),
                                                                    'version': manifest.get('version')},
                                                            credentials=case.get('credentials') or {},
                                                            clock=lambda case=case: case.get('now', 0.0))
            total += 1
            answer = inst.call(case['event'])
            problems = []
            if answer is None:
                problems.append('the module failed (see the log above)')
            else:
                if kind == 'gateway':
                    problems += check_gateway_answer(manifest, answer)
                elif kind == 'carrier':
                    problems += check_carrier_answer(answer)
                elif kind == 'integration':
                    problems += check_integration_answer(case['event'], answer)
                if 'expect' in case and answer != case['expect']:
                    problems.append(f'expected {json.dumps(case["expect"])}\n           got {json.dumps(answer)}')
                if 'expect_contains' in case and not _matches(case['expect_contains'], answer):
                    problems.append(f'expected at least {json.dumps(case["expect_contains"])}\n'
                                    f'           got {json.dumps(answer)}')
            name = case.get('name', f'{f.name}:{n}')
            if problems:
                failures += 1
                print(f'FAIL {name}\n  ' + '\n  '.join(problems))
            elif args.verbose:
                print(f'ok   {name}')
    print(f'{total - failures} of {total} passed')
    if failures:
        raise Failed(f'{failures} failed')


# -- assets ------------------------------------------------------------------------------

def cmd_assets(args):
    path = manifest_path(args)
    manifest = json.loads(path.read_text())
    _kind, key = kind_of(path, manifest, module=False)
    files = [str(path)]
    for f in ('settings', 'state', 'commands'):
        name = (manifest.get('management') or {}).get(f)
        if name:
            files.append(name)
    if _kind in ('carrier', 'integration'):
        files += _logos(manifest)
    if _kind == 'gateway':
        files += _photos(manifest)
    if key is not None:
        files.append(str(pathlib.Path('dist') / manifest[key]['module']))
    print('\n'.join(files))


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pulzr-pkg', description=__doc__.split('\n\n')[0])
    parser.add_argument('--manifest', help='the manifest, if not gateway.json, driver.json or integration.json')
    sub = parser.add_subparsers(dest='command', required=True)
    new = sub.add_parser('new', help='start a package from a template')
    new.add_argument('kind', choices=['gateway', 'carrier', 'integration'])
    new.add_argument('name')
    sub.add_parser('build', help='build the module for wasm32 into dist/ and record its sha256')
    sub.add_parser('validate', help='check the manifest and the module')
    test = sub.add_parser('test', help='run tests/*.jsonl through the platform host')
    test.add_argument('-v', '--verbose', action='store_true')
    sub.add_parser('assets', help='the files a release carries')
    args = parser.parse_args(argv)
    try:
        {'new': cmd_new, 'build': cmd_build, 'validate': cmd_validate, 'test': cmd_test,
         'assets': cmd_assets}[args.command](args)
    except Failed as e:
        print(f'pulzr-pkg: {e}', file=sys.stderr)
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        print(f'pulzr-pkg: {" ".join(e.cmd)} failed', file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
