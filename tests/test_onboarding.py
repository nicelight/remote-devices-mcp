import json
from pathlib import Path

import pytest

from core import onboarding as ob


def test_urls_reject_plain_http_and_credentials():
    for value in ['http://gateway.example', 'https://user:secret@example.com', 'https://example.com/mcp?token=secret']:
        with pytest.raises(ob.OnboardingError):
            ob.gateway_url(value)
    assert ob.gateway_url('http://127.0.0.1:8080', True) == 'http://127.0.0.1:8080'
    assert ob.gateway_url('gateway.example') == 'https://gateway.example'


def test_pair_receipt_and_resume_do_not_create_second_device(tmp_path, monkeypatch):
    calls = []
    credentials = {'status': 'approved', 'username': 'phone-2', 'token': 'device-secret', 'link_key': 'lk_private'}
    def request(base, path, **kwargs):
        calls.append((path, kwargs))
        if path.endswith('/pair'):
            return {'pair_code': 'ABCD-EFGH', 'device_secret': 'poll-secret', 'expires_in': 600}
        assert kwargs['headers'] == {'X-Pair-Secret': 'poll-secret'}
        return credentials
    monkeypatch.setattr(ob, 'request_json', request)
    lines = []
    config = ob.pair('https://gateway.example', tmp_path, 'phone', open_browser=False, announce=lines.append)
    assert config['MESH_USER'] == 'phone-2'
    assert 'device-secret' not in '\n'.join(lines)
    assert 'poll-secret' not in '\n'.join(lines)
    assert 'lk_private' not in '\n'.join(lines)
    assert (tmp_path / 'agent.env').stat().st_mode & 0o777 == 0o600
    assert '/mcp?user=phone-2&token=lk_private' in (tmp_path / 'chatgpt-url.txt').read_text()
    again = ob.pair('https://gateway.example', tmp_path, 'new-name', open_browser=False, announce=lines.append)
    assert again == config and len(calls) == 2
    with pytest.raises(ob.OnboardingError, match='different Gateway'):
        ob.pair('https://other.example', tmp_path, 'phone', open_browser=False)


def test_pending_pair_resumes_without_new_code(tmp_path, monkeypatch):
    ob.private_write(tmp_path/'onboarding.pending.json', json.dumps({'gateway':'https://gw.example',
        'pair_code':'ABCD-EFGH','device_secret':'poll','expires_at':ob.time.time()+600}))
    seen = []
    def request(base,path,**kwargs):
        seen.append(path)
        return {'status':'approved','username':'same','token':'tok','link_key':'lk_123'}
    monkeypatch.setattr(ob,'request_json', request)
    ob.pair('https://gw.example',tmp_path,'ignored',open_browser=False)
    assert seen == ['/v1/devices/pair/ABCD-EFGH']


def test_doctor_rejects_http_success_without_real_agent_reply(monkeypatch):
    monkeypatch.setattr(ob, 'request_json', lambda *a, **kw: {'status': 'healthy'})
    with pytest.raises(ob.OnboardingError, match='actual MCP'):
        ob.verify_device('https://gw.example', {'MESH_USER':'node','MESH_TOKEN':'tok'}, timeout=0)


def test_doctor_uses_device_header_and_correct_node(monkeypatch):
    def request(base, path, **kwargs):
        assert path == '/mcp?user=one'
        assert kwargs['headers']['Authorization'] == 'Bearer device-token'
        assert kwargs['data']['params']['name'] == 'mesh_status'
        return {'result': {'isError': False, 'content':[{'type':'text','text':'[NODE REACHABLE] hostname: actual-host'}]}}
    monkeypatch.setattr(ob,'request_json',request)
    assert 'actual-host' in ob.verify_device('https://gw.example',{'MESH_USER':'one','MESH_TOKEN':'device-token'})


def test_expired_pair_creates_fresh_request(tmp_path, monkeypatch):
    ob.private_write(tmp_path/'onboarding.pending.json', json.dumps({'gateway':'https://gw.example',
        'pair_code':'expired','device_secret':'old-secret','expires_at':0}))
    calls = []
    def request(base, path, **kwargs):
        calls.append(path)
        if path.endswith('/pair'):
            return {'pair_code':'ABCD-EFGH','device_secret':'new-secret','expires_in':600}
        assert kwargs['headers']['X-Pair-Secret'] == 'new-secret'
        return {'status':'approved','username':'phone','token':'new-token','link_key':'lk_new'}
    monkeypatch.setattr(ob, 'request_json', request)
    config = ob.pair('https://gw.example', tmp_path, 'phone', open_browser=False)
    assert config['MESH_USER'] == 'phone'
    assert calls == ['/v1/devices/pair', '/v1/devices/pair/ABCD-EFGH']
    assert not (tmp_path/'onboarding.pending.json').exists()


def test_cli_uses_current_hostname_for_new_client(tmp_path, monkeypatch):
    monkeypatch.setattr(ob.socket, 'gethostname', lambda: 'current-test-host')
    seen = []
    def fake_pair(base, root, name, **kwargs):
        seen.append((base, root, name))
        return {}
    monkeypatch.setattr(ob, 'pair', fake_pair)
    assert ob.main(['pair', '--config-dir', str(tmp_path), '--no-browser']) == 0
    assert seen == [(ob.domain.public_base_url(), str(tmp_path), 'current-test-host')]


def test_reinstall_retains_identity_gateway_and_custom_settings(tmp_path, monkeypatch):
    original = ('MESH_PUBLIC_URL=https://saved.example\nMESH_USER=original-host\n'
                'MESH_TOKEN=device-secret\nMESH_LINK_KEY=lk_private\n'
                'MESH_READ_ONLY=1\nMESH_WORKSPACE=/custom/workspace\n')
    ob.private_write(tmp_path / 'agent.env', original)
    monkeypatch.setattr(ob.socket, 'gethostname', lambda: 'renamed-host')
    monkeypatch.setenv('MESH_PUBLIC_URL', 'https://ambient.example')
    def no_registration(*args, **kwargs):
        pytest.fail('Reinstallation must not register another client')
    monkeypatch.setattr(ob, 'request_json', no_registration)
    assert ob.main(['pair', '--config-dir', str(tmp_path), '--no-browser']) == 0
    assert (tmp_path / 'agent.env').read_text() == original
    assert ob.main(['pair', '--config-dir', str(tmp_path), '--gateway', 'https://different.example', '--no-browser']) == 1
    assert (tmp_path / 'agent.env').read_text() == original


def test_link_refuses_rotated_connector_even_when_device_token_works(tmp_path, monkeypatch, capsys):
    ob.save_config(tmp_path, {'MESH_PUBLIC_URL': 'https://gw.example', 'MESH_USER': 'host',
                             'MESH_TOKEN': 'test-device', 'MESH_LINK_KEY': 'lk_stale'})

    def request(base, path, **kwargs):
        assert path == '/mcp?user=host&token=lk_stale' and 'Authorization' not in kwargs['headers']
        raise ob.OnboardingError('Unauthorized', 401)

    monkeypatch.setattr(ob, 'request_json', request)
    assert ob.main(['link', '--config-dir', str(tmp_path)]) == 1
    output = capsys.readouterr()
    assert '/account' in output.err
    assert 'lk_stale' not in output.out + output.err


def test_verify_install_rejects_reachable_wrong_version(monkeypatch):
    config = {'MESH_USER': 'test', 'MESH_LINK_KEY': 'lk_test'}
    monkeypatch.setattr(ob, 'request_json', lambda *a, **kw: {
        'result': {'content': [{'text': '[NODE REACHABLE]\nnode_version: wrong'}]}})
    with pytest.raises(ob.OnboardingError, match='installed version'):
        ob.verify_device('https://gw.example', config, timeout=0, connector=True, expected_version='new')
