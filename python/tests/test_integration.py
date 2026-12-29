"""Integration packages: the manifest, its login recipes and a module's answers,
checked as the platform checks them."""

import copy
import json
import pathlib

import jsonschema

from pulzr_pkg import cli, login

EXAMPLE = json.loads((pathlib.Path(__file__).parents[2] / 'examples' / 'hub-integration' /
                      'integration.json').read_text())


def errors(manifest):
    v = jsonschema.Draft202012Validator(cli._load('integration.schema.json'), registry=cli._registry())
    return [e.message for e in v.iter_errors(manifest)]


def test_the_example_and_the_template_are_valid():
    assert errors(EXAMPLE) == []
    assert login.check_recipes(EXAMPLE) == []
    template = pathlib.Path(cli.TEMPLATES) / 'integration' / 'integration.json'
    manifest = json.loads(template.read_text().replace('{{name}}', 'acme-hub'))
    assert errors(manifest) == []
    assert login.check_recipes(manifest) == []


def test_an_integration_has_a_module_or_a_login():
    m = copy.deepcopy(EXAMPLE)
    del m['module']
    assert errors(m) == [], 'login recipes alone'
    assert login.check_recipes(m) == ['login/1: a wasm recipe needs the module']
    del m['login']
    assert errors(m)


def test_a_module_takes_the_manifest_s_credentials():
    m = copy.deepcopy(EXAMPLE)
    m['module']['credentials'] = m['credentials']
    assert errors(m)


def test_a_recipe_is_a_form_or_a_wasm_one():
    m = copy.deepcopy(EXAMPLE)
    m['login'][1]['form'] = m['login'][0]['form']
    assert errors(m)
    assert login.check_recipes(m) == ['login/1: a recipe is a form, a wasm, a telnet, an http or an inject one, exactly one']


def test_a_recipe_uses_only_the_credentials_it_names():
    m = copy.deepcopy(EXAMPLE)
    m['login'][0]['credentials'] = ['username']
    assert login.check_recipes(m) == [
        'login/0: step 1: body uses credential password, which the recipe does not name']
    m = copy.deepcopy(EXAMPLE)
    m['login'][0]['credentials'].append('pin')
    assert login.check_recipes(m) == ['login/0: names credential pin, which credentials does not declare']


def test_a_credential_never_goes_in_a_path_or_a_session_header():
    m = copy.deepcopy(EXAMPLE)
    m['login'][0]['form']['steps'][0]['path'] = '/login?u={{credential.username}}'
    assert login.check_recipes(m) == ['login/0: step 0: path may not hold a credential']
    m = copy.deepcopy(EXAMPLE)
    m['login'][0]['form']['session'] = {'headers': {'authorization': '{{basic:username:password}}'}}
    assert login.check_recipes(m) == ['login/0: a session header may not hold a credential']


def test_placeholders():
    assert login.credentials_in('a={{urlenc:credential.username}}&b={{var.csrf}}') == ['username']
    assert login.credentials_in("{{md5hex:credential.u ':' var.realm ':' credential.p}}") == ['u', 'p']
    assert login.credentials_in('{{basic:u:p}}') == ['u', 'p']
    for bad in ('{{credential.Bad}}', '{{nope}}', '{{}}', '{{var.x', "{{'open}}"):
        try:
            login.credentials_in(bad)
        except login.Refused:
            continue
        raise AssertionError(bad)


def test_a_second_recipe_by_one_id():
    m = copy.deepcopy(EXAMPLE)
    m['login'][1]['id'] = 'web'
    assert login.check_recipes(m) == ['login/1: a second recipe web']


def test_a_capture_says_where_from():
    m = copy.deepcopy(EXAMPLE)
    del m['login'][0]['form']['steps'][0]['capture']['csrf']['before']
    assert errors(m)
    assert login.check_recipes(m)[0].startswith('login/0: step 0: capture csrf: body takes after and before')


def test_a_login_answer_is_checked_as_the_platform_checks_it():
    check = cli.check_integration_answer
    step = {'event': 'login', 'recipe': 'admin', 'step': 0}
    assert check(step, {'login': {'requests': [{'method': 'GET', 'path': '/auth'}]}}) == []
    assert check(step, {'login': {'session': {'cookies': True}}}) == []
    assert check(step, {'login': {'session': {'cookies': [{'name': 'SID', 'value': 'x'}], 'headers': {'x': 'y'}}}}) == []
    assert check(step, {'login': {'error': 'no'}}) == []
    assert check(step, {'ok': 1}) == ['a login answer is {"login": {...}}']
    assert check(step, {'login': {'error': 'x', 'session': {}}}) == [
        'login has exactly one of requests, session and error']
    assert check(step, {'login': {'requests': []}}) == ['login.requests is 1 to 8 requests']
    assert check(step, {'login': {'requests': [{'path': 'https://elsewhere/'}]}}) == [
        'a login request is a path on the device, starting with /']
    assert check(step, {'login': {'requests': [{'method': 'TRACE', 'path': '/'}]}}) == [
        'TRACE is not a request a login makes']
    assert check(step, {'login': {'session': {'cookies': 'SID'}}}) == [
        'session.cookies is true or [{name, value, path?}]']


def test_an_operation_s_answer_is_a_carrier_s_shape():
    op = {'op': 'status', 'args': {}, 'config': {}, 'now': 0.0}
    assert cli.check_integration_answer(op, {'ok': {'online': True}}) == []
    assert cli.check_integration_answer(op, {}) == ['an integration answer has exactly one of ok and error']


def test_a_telnet_recipe():
    m = copy.deepcopy(EXAMPLE)
    console = next(r for r in m['login'] if 'telnet' in r)
    console['check'] = {'path': '/'}
    assert login.check_recipes(m) == ["login/2: a telnet recipe has no check or expired: those are HTTP's"]
    del console['check']
    console['telnet']['password'] = '{{credential.pin}}'
    assert login.check_recipes(m) == [
        'login/2: telnet: password uses credential pin, which the recipe does not name']
    console['telnet']['password'] = '{{credential.password}}'
    console['telnet']['login_prompt'] = 'x' * 65
    assert errors(m) and login.check_recipes(m) == ['login/2: telnet: login_prompt is 1 to 64 characters']


def test_login_answers_as_the_shared_table_has_them():
    table = json.loads((pathlib.Path(__file__).parent / 'login_answers.json').read_text())
    for case in table['cases']:
        assert login.check_answer(case['answer']) == case['refused'], case['answer']


def test_login_recipes_as_the_shared_table_has_them():
    table = json.loads((pathlib.Path(__file__).parent / 'login_recipes.json').read_text())
    for case in table['recipes']:
        try:
            login.check_recipe(case['recipe'])
            refused = None
        except login.Refused as e:
            refused = str(e)
        assert refused == case['refused'], case['about']
    for case in table['templates']:
        assert login.credentials_in(case['template']) in (['password'], ['username']), case['about']


def test_http_and_inject_recipes_in_a_manifest():
    table = json.loads((pathlib.Path(__file__).parent / 'login_recipes.json').read_text())
    m = copy.deepcopy(EXAMPLE)
    for case in table['recipes']:
        if case['refused'] is None and ('http' in case['recipe'] or 'inject' in case['recipe']):
            m['login'] = [case['recipe']]
            assert errors(m) == [] and login.check_recipes(m) == [], case['about']
    m['login'] = [{'id': 'camera', 'credentials': ['password'], 'http': {'digest': True}}]
    assert errors(m)
    m['login'] = [{'id': 'camera', 'credentials': ['password'], 'inject': {'body': [{'between': ['<p>'], 'value': 'x'}]}}]
    assert errors(m)


def test_a_secret_looking_credential_left_unmarked_is_warned_of():
    assert [n for n in ('password', 'api_key', 'apiKey', 'pin_code', 'access-token', 'clientSecret', 'passwd')
            if not login.looks_secret(n)] == []
    assert [n for n in ('username', 'keyboard_layout', 'host', 'spinner', 'account_id')
            if login.looks_secret(n)] == []
    assert login.credential_warnings(EXAMPLE) == []
    m = copy.deepcopy(EXAMPLE)
    del m['credentials']['properties']['api_key']['writeOnly']
    assert login.credential_warnings(m) == [
        'credentials.properties.api_key looks secret but is not marked writeOnly or format: password, '
        'so it is taken as public']
    # Marking none leaves every one secret: nothing to warn of.
    for prop in m['credentials']['properties'].values():
        prop.pop('writeOnly', None)
        prop.pop('format', None)
    assert login.credential_warnings(m) == []
    carrier = {'driver': {'credentials': {'type': 'object', 'properties': {
        'token': {'type': 'string'}, 'pin': {'type': 'string', 'format': 'password'}}}}}
    assert login.credential_warnings(carrier, 'driver') == [
        'driver.credentials.properties.token looks secret but is not marked writeOnly or format: password, '
        'so it is taken as public']


def test_a_logout_from_captured_values_only():
    m = copy.deepcopy(EXAMPLE)
    web = m['login'][0]
    web['logout'] = {'method': 'POST', 'path': '/logout?t={{urlenc:var.csrf}}', 'headers': {'x-csrf': '{{var.csrf}}'}}
    assert errors(m) == [] and login.check_recipes(m) == []
    web['logout']['body'] = 'p={{credential.password}}'
    assert login.check_recipes(m) == ['login/0: logout: body may not hold a credential']
    web['logout'] = {'path': '//evil.com/'}
    assert login.check_recipes(m) == ['login/0: logout: path is a path on the device, starting with /']
    web['logout'] = {'path': '/logout', 'cookies': True}
    assert errors(m)
    console = next(r for r in m['login'] if 'telnet' in r)
    web['logout'] = {'path': '/logout'}
    console['logout'] = {'path': '/logout'}
    assert login.check_recipes(m) == ['login/2: a telnet recipe has no logout: closing its session ends it']


def test_json_is_a_template_function():
    m = copy.deepcopy(EXAMPLE)
    step = m['login'][0]['form']['steps'][-1]
    step['body'] = '{"user": "{{json:credential.username}}", "pass": "{{json:credential.password}}"}'
    assert errors(m) == [] and login.check_recipes(m) == []


def test_a_rotation():
    m = copy.deepcopy(EXAMPLE)
    web = m['login'][0]
    web['rotate'] = {'steps': [{'method': 'POST', 'path': '/password',
                                'body': 'old={{urlenc:credential.password}}&new={{urlenc:credential.new_password}}'
                                        '&csrf={{var.csrf}}'}],
                     'password': {'length': 16, 'symbols': True}}
    assert errors(m) == [] and login.check_recipes(m) == []
    web['rotate']['password']['length'] = 8
    assert errors(m) and login.check_recipes(m) == ['login/0: rotate: password.length is 12 to 64']
    web['rotate']['password']['length'] = 24
    web['rotate']['steps'][0]['path'] = '/p?n={{credential.new_password}}'
    assert login.check_recipes(m) == ['login/0: rotate: step 0: path may not hold a credential']
    web['rotate']['steps'][0]['path'] = '/password'
    web['form']['steps'][-1]['body'] = 'p={{credential.new_password}}'
    assert login.check_recipes(m) == [
        'login/0: step 1: body uses credential new_password, which the recipe does not name']
    del web['check']
    web['form']['steps'][-1]['body'] = 'p={{credential.password}}'
    assert login.check_recipes(m) == ['login/0: rotate needs a check: it proves the new password']
    m = copy.deepcopy(EXAMPLE)
    m['login'][1]['rotate'] = {'steps': [{'path': '/password'}]}
    assert login.check_recipes(m) == ['login/1: rotate is for form recipes only']
    m = copy.deepcopy(EXAMPLE)
    m['login'][0]['credentials'] = ['username', 'password', 'new_password']
    assert login.check_recipes(m) == [
        "login/0: new_password is the platform's to make, not a credential a recipe names"]


def test_a_rotation_and_a_logout_use_only_what_was_captured():
    m = copy.deepcopy(EXAMPLE)
    web = m['login'][0]
    web['rotate'] = {'steps': [{'method': 'POST', 'path': '/password',
                                'body': 'n={{urlenc:credential.new_password}}&t={{var.nope}}'}]}
    assert login.check_recipes(m) == [
        'login/0: rotate: step 0: body uses var nope, which no step before it captures']
    web['rotate']['steps'] = [
        {'path': '/start', 'capture': {'tok': {'from': 'cookie', 'name': 'tok'}}},
        {'method': 'POST', 'path': '/password', 'headers': {'x-tok': '{{var.tok}}'},
         'body': 'n={{urlenc:credential.new_password}}&csrf={{var.csrf}}'}]
    assert login.check_recipes(m) == []
    web['logout'] = {'path': '/logout?t={{var.tok}}'}
    assert login.check_recipes(m) == ['login/0: logout: path uses var tok, which no form step captures']
    web['logout'] = {'path': '/logout?t={{urlenc:var.csrf}}'}
    assert login.check_recipes(m) == []


def test_a_manifest_may_not_declare_new_password():
    m = copy.deepcopy(EXAMPLE)
    m['credentials']['properties']['new_password'] = {'type': 'string'}
    assert login.check_recipes(m) == ["credentials declares new_password, which is the platform's to make"]
