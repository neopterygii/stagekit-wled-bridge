"""Exercise the real HTTP parser over scripted streams."""

import io
import socket
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from protocol import wled_api


class Probe:
    def __init__(self):
        self.now = 10.0
        self.body = b'{"wifi":{"rssi":-51,"signal":83},"leds":{"fps":59},"live":true}'
        self.status = b"200 OK"
        self.cut = 0
        self.fail = None
        self.connections = []
        self.resolves = 0

    def resolve(self, *args, **kwargs):
        self.resolves += 1
        self.now += 0.002
        if self.fail == "resolve":
            raise socket.gaierror()
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("", 80))]

    def socket(self, *args):
        sock = Mock()
        self.connections.append(sock)

        def connect(addr):
            self.now += 0.004
            if self.fail == "connect":
                raise TimeoutError()

        def makefile(*args, **kwargs):
            self.now += 0.010
            if self.fail == "reply":
                raise TimeoutError()
            length = str(len(self.body) + self.cut).encode()
            headers = b"HTTP/1.1 " + self.status + b"\r\nContent-Length: " + length + b"\r\n\r\n"
            stream = io.BytesIO(headers + self.body)

            def read(size=-1):
                self.now += 0.600
                if self.fail == "body":
                    raise TimeoutError()
                return io.BytesIO.read(stream, size)

            stream.read = read
            return stream

        sock.connect.side_effect = connect
        sock.makefile.side_effect = makefile
        return sock


@pytest.fixture
def probe(monkeypatch):
    p = Probe()
    monkeypatch.setattr(wled_api, "time", SimpleNamespace(monotonic=lambda: p.now))
    monkeypatch.setattr(socket, "getaddrinfo", p.resolve)
    monkeypatch.setattr(socket, "socket", p.socket)
    return p


def test_slow_body_on_one_new_connection_per_sample(probe, monkeypatch):
    monkeypatch.setenv("http_proxy", "invalid")
    api = wled_api.WLEDApi("")
    wifi = api.fetch_wifi_info()
    assert wifi == api.wifi_info == {"rssi": -51, "signal": 83, "channel": 0, "bssid": ""}
    assert api.reachable
    info = api.device_info
    assert info["http_ms"] == 616.0
    assert info["resolve_ms"] == 2.0
    assert info["tcp_ms"] == 4.0
    assert info["started_mono"] == 10.0
    assert info["ended_mono"] == pytest.approx(10.616)
    assert info["failed_phase"] is None
    assert (info["live"], info["rssi"], info["fps"]) == (True, -51, 59)
    api.fetch_wifi_info()
    assert api.device_info is not info
    assert probe.resolves == len(probe.connections) == 2
    for sock in probe.connections:
        sock.settimeout.assert_called_once_with(3)
        sock.connect.assert_called_once()
        sock.setsockopt.assert_not_called()
        assert sock.sendall.call_args_list[0].args[0].startswith(b"GET /json/info HTTP/")
        sock.close.assert_called_once()


@pytest.mark.parametrize("failure,phase", [
    ("resolve", "resolve"), ("connect", "connect"), ("reply", "reply"),
    ("status", "reply"), ("body", "body"), ("truncated", "body"),
    ("invalid", "decode"), ("list", "decode"), ("encoding", "decode"),
])
def test_failed_sample(probe, failure, phase):
    api = wled_api.WLEDApi("")
    api.fetch_wifi_info()
    previous = api.device_info
    probe.fail = failure
    if failure == "status":
        probe.status = b"503 Busy"
    if failure == "truncated":
        probe.cut = 1
    if failure in ("invalid", "list", "encoding"):
        probe.body = {"invalid": b"{", "list": b"[]", "encoding": b"\xff"}[failure]
    assert api.fetch_wifi_info() == api.wifi_info == {}
    assert not api.reachable
    info = api.device_info
    assert info is not previous
    assert info["failed_phase"] == phase
    assert info["error"]
    assert info["http_ms"] is None
    assert info["started_mono"] == pytest.approx(10.616)
    assert info["ended_mono"] == probe.now
    assert info["resolve_ms"] == 2.0
    assert info["tcp_ms"] == (None if phase == "resolve" else 4.0)
    assert info.get("live") is None
    for sock in probe.connections:
        sock.close.assert_called_once()


@pytest.mark.parametrize("body", [b'{"uptime":42}', b'{"wifi":null,"leds":[1],"uptime":42}'])
def test_ethernet_and_bad_optional_fields(probe, body):
    probe.body = body
    api = wled_api.WLEDApi("")
    assert api.fetch_wifi_info() == {"rssi": 0, "signal": 0, "channel": 0, "bssid": ""}
    assert api.reachable
    assert api.device_info["uptime"] == 42
    assert api.device_info["rssi"] is api.device_info["fps"] is None


def test_loopback_one_connection_per_sample():
    clients = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            clients.append(self.client_address)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    loopback = socket.inet_ntoa(socket.INADDR_LOOPBACK.to_bytes(4, "big"))
    with HTTPServer((loopback, 0), Handler) as server, ThreadPoolExecutor(1) as pool:
        server.timeout = 2
        api = wled_api.WLEDApi(f"{loopback}:{server.server_port}")
        for i in (1, 2):
            served = pool.submit(server.handle_request)
            api.fetch_wifi_info()
            served.result(timeout=4)
            assert api.reachable
            assert len(set(clients)) == i
