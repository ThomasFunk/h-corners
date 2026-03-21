import json
import socket
import threading
from types import SimpleNamespace

from hcorners import HCornersApp, NsdClient


class _StubNsdClient:
    def __init__(self, result):
        self.result = result
        self.messages = []

    def send_message(self, message):
        self.messages.append(message)
        return self.result


def _build_app_for_trigger_tests(*, nsd_enabled, fallback_to_local, nsd_client):
    app = HCornersApp.__new__(HCornersApp)
    app.nsd_enabled = nsd_enabled
    app.nsd_fallback_to_local = fallback_to_local
    app.nsd_relay_action = 'hotcorner.trigger'
    app.nsd_client = nsd_client

    app.local_calls = []

    def _record_local(area):
        app.local_calls.append(area.name)

    app._execute_local_command = _record_local
    return app


def test_nsd_client_send_message_success(tmp_path):
    socket_path = str(tmp_path / 'nsd.sock')
    received = []
    ready = threading.Event()

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(socket_path)
    server.listen(1)

    def _server_worker():
        ready.set()
        conn, _ = server.accept()
        with conn:
            data = conn.recv(4096)
            received.append(data)

    worker = threading.Thread(target=_server_worker, daemon=True)
    worker.start()
    ready.wait(timeout=1.0)

    client = NsdClient(socket_path, timeout=1.0)
    ok = client.send_message({'type': 'command', 'payload': {'corner': 'top_left'}})

    worker.join(timeout=1.0)
    server.close()

    assert ok is True
    assert received, 'server should receive exactly one message payload'

    payload_text = received[0].decode('utf-8').strip()
    parsed = json.loads(payload_text)
    assert parsed['type'] == 'command'
    assert parsed['payload']['corner'] == 'top_left'


def test_nsd_client_send_message_missing_socket_returns_false(tmp_path):
    missing_socket = str(tmp_path / 'does-not-exist.sock')
    client = NsdClient(missing_socket, timeout=0.05)

    ok = client.send_message({'hello': 'world'})

    assert ok is False


def test_handle_corner_trigger_relays_without_local_fallback_on_success():
    stub_client = _StubNsdClient(result=True)
    app = _build_app_for_trigger_tests(
        nsd_enabled=True,
        fallback_to_local=True,
        nsd_client=stub_client,
    )
    area = SimpleNamespace(name='TopLeft', command='echo local')
    payload = {'corner': 'top_left', 'name': 'TopLeft'}

    app._handle_corner_trigger(area, payload)

    assert len(stub_client.messages) == 1
    assert stub_client.messages[0]['src'] == 'h-corners'
    assert stub_client.messages[0]['action'] == 'hotcorner.trigger'
    assert app.local_calls == []


def test_handle_corner_trigger_uses_local_fallback_when_relay_fails():
    stub_client = _StubNsdClient(result=False)
    app = _build_app_for_trigger_tests(
        nsd_enabled=True,
        fallback_to_local=True,
        nsd_client=stub_client,
    )
    area = SimpleNamespace(name='TopRight', command='echo local')

    app._handle_corner_trigger(area, {'corner': 'top_right'})

    assert len(stub_client.messages) == 1
    assert app.local_calls == ['TopRight']


def test_handle_corner_trigger_skips_local_when_relay_fails_and_fallback_disabled():
    stub_client = _StubNsdClient(result=False)
    app = _build_app_for_trigger_tests(
        nsd_enabled=True,
        fallback_to_local=False,
        nsd_client=stub_client,
    )
    area = SimpleNamespace(name='BottomLeft', command='echo local')

    app._handle_corner_trigger(area, {'corner': 'bottom_left'})

    assert len(stub_client.messages) == 1
    assert app.local_calls == []


def test_handle_corner_trigger_uses_local_when_nsd_disabled():
    app = _build_app_for_trigger_tests(
        nsd_enabled=False,
        fallback_to_local=True,
        nsd_client=None,
    )
    area = SimpleNamespace(name='BottomRight', command='echo local')

    app._handle_corner_trigger(area, {'corner': 'bottom_right'})

    assert app.local_calls == ['BottomRight']
