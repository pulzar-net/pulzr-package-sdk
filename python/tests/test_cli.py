"""pulzr-pkg's checks, as the platform makes them."""

import json
import pathlib

from pulzr_pkg import cli

EXAMPLE = json.loads((pathlib.Path(__file__).parents[2] / 'examples' / 'beacon-gateway' / 'gateway.json').read_text())
A = 'exbg-aabbccfffeddeeff'


def test_an_answer_is_checked_as_the_platform_checks_it():
    good = {'protocol': [{'adapter': A, 'key': 'gw:aabbccfffeddeeff', 'kind': 'cmd/res',
                          'body': {'v': 1, 'id': '10000042', 'status': 'sent'}}],
            'publish': [{'topic': 'example/down/AABBCCDDEEFF', 'payload': 'aGk='}]}
    assert cli.check_gateway_answer(EXAMPLE, good) == []
    bad = {'protocol': [{'adapter': 'other-1', 'key': 'nope', 'kind': 'up', 'body': {'v': 1}},
                        {'adapter': A, 'key': 'gw:x', 'kind': 'shout', 'body': {}}],
           'publish': [{'topic': 'elsewhere/x', 'payload': ''}]}
    problems = cli.check_gateway_answer(EXAMPLE, bad)
    assert any('not as exbg-' in p for p in problems)
    assert any('not a device key' in p for p in problems)
    assert any("'shout'" in p for p in problems)
    assert any('may not publish on elsewhere/x' in p for p in problems)
    assert any(p.startswith('nope up:') for p in problems), 'the body against the schema'


def test_expect_contains():
    assert cli._matches({'a': [{'b': 1}]}, {'a': [{'b': 1, 'c': 2}], 'd': 3})
    assert not cli._matches({'a': [{'b': 1}]}, {'a': [{'b': 1}, {'b': 2}]})
    assert cli._topic_matches('a/+/c', 'a/b/c') and not cli._topic_matches('a/+', 'a/b/c')


def test_a_carrier_answer_is_checked_as_the_connectivity_service_checks_it():
    assert cli.check_carrier_answer({'ok': {'iccid': '8988000000000000001'}}) == []
    assert cli.check_carrier_answer({'error': {'message': 'no such SIM', 'status': 404}}) == []
    assert cli.check_carrier_answer({}) and cli.check_carrier_answer({'ok': 1, 'error': {}})
    assert any('400 to 599' in p for p in cli.check_carrier_answer({'error': {'message': 'x', 'status': 200}}))
    assert cli.check_carrier_answer({'ok': None, 'invalidate': 'https://x'})


def test_the_carrier_template_is_a_valid_manifest():
    import jsonschema
    template = pathlib.Path(cli.TEMPLATES) / 'carrier' / 'driver.json'
    manifest = json.loads(template.read_text().replace('{{name}}', 'acme-carrier'))
    v = jsonschema.Draft202012Validator(cli._load('carrier.schema.json'), registry=cli._registry())
    assert [e.message for e in v.iter_errors(manifest)] == []
    del manifest['driver']['credentials']
    assert any('credentials' in e.message for e in v.iter_errors(manifest)), 'a carrier signs in as its organization'


def test_commands_are_checked_as_the_platform_checks_them():
    commands = json.loads((pathlib.Path(__file__).parents[2] / 'examples' / 'beacon-gateway' / 'commands.json').read_text())
    assert cli.check_commands(EXAMPLE, commands) == []
    message = commands['commands']['ble.message']
    without = {k: v for k, v in message.items() if k != 'protocols'}
    assert any('protocols' in p for p in cli.check_commands(EXAMPLE, {'schema': 1, 'commands': {'ble.message': without}}))
    undeclared = {**EXAMPLE, 'management': {**EXAMPLE['management'], 'capabilities': ['reboot']}}
    assert cli.check_commands(undeclared, commands) == ['ble.message is for ble.message, which gateway.json does not declare']


def test_a_photo_is_checked_and_released(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    webp = b'RIFF\x10\x00\x00\x00WEBPVP8L' + b'\x00' * 8
    (tmp_path / 'kg01.webp').write_bytes(webp)
    (tmp_path / 'kg02.webp').write_bytes(b'\x89PNG\r\n\x1a\n' + b'\x00' * 8)
    (tmp_path / 'kg03.png').write_bytes(b'GIF89a')
    (tmp_path / 'big.webp').write_bytes(webp + b'\x00' * cli.PHOTO_MAX)
    assert cli.check_photo('kg01.webp') == []
    assert cli.check_photo('missing.webp') == ['names the photo missing.webp, which is not here']
    assert cli.check_photo('kg02.webp') == ['kg02.webp is a PNG image named .webp']
    assert cli.check_photo('kg03.png') == ['kg03.png is not a WebP or PNG image']
    assert cli.check_photo('big.webp') == [f'big.webp is larger than {cli.PHOTO_MAX // 1024} KiB']
    photo = {'credit': 'Example', 'license': 'Used with attribution'}
    manifest = {**EXAMPLE, 'photo': {**photo, 'file': 'kg01.webp'},
                'models': [{'id': 'a', 'label': 'A', 'photo': {**photo, 'file': 'kg01.webp'}},
                           {'id': 'b', 'label': 'B', 'photo': {**photo, 'file': 'kg03.png'}}]}
    assert cli._photos(manifest) == ['kg01.webp', 'kg03.png']
    assert cli._photos(EXAMPLE) == []
