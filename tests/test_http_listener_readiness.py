"""HTTP listener readiness must match what the platform can actually serve (AF_UNIX absent on Windows)."""

import socket
from types import SimpleNamespace

from ucagent.interfaces.server.api_cmd.server import ControlApiServer
from ucagent.runtime import services


class _AliveThread:
    def is_alive(self):
        return True


class _Owner:
    sock = "/tmp/ucagent_test.sock"


def test_unix_socket_enabled_requires_af_unix(monkeypatch):
    assert services.unix_socket_enabled(_Owner()) == hasattr(socket, "AF_UNIX")
    monkeypatch.delattr(socket, "AF_UNIX", raising=False)
    assert services.unix_socket_enabled(_Owner()) is False
    assert services.unix_socket_enabled(SimpleNamespace(sock=None)) is False


def test_cmd_server_ready_without_af_unix(monkeypatch):
    """A TCP-only command service is ready even though an auto socket path was configured."""
    monkeypatch.delattr(socket, "AF_UNIX", raising=False)
    server = object.__new__(ControlApiServer)
    server._running = True
    server._stop_requested = False
    server.tcp = True
    server._tcp_server = SimpleNamespace(started=True)
    server._tcp_thread = _AliveThread()
    server.sock = "/tmp/ucagent_cmd_test.sock"
    server._sock_server = None
    server._sock_thread = None
    server.host = "127.0.0.1"
    server.port = 12345
    assert server.is_ready is True
    assert server.url() == "http://127.0.0.1:12345"
