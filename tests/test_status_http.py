"""The status server's HTTP layer: POST routing and the cross-origin refusal.

The control endpoints have no authentication. Before 2026-11-16 they also
accepted a POST from any web page, because a browser sends a cross-site POST
with a "simple" content type without a preflight. These tests drive the real
server over a loopback socket.

Run: python -m pytest tests/test_status_http.py -v
"""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import status_server  # noqa: E402
from protocol.yarg_packet import CueByte, StrobeSpeed  # noqa: E402
from effects.cue_engine import CueEngine  # noqa: E402
from replay.player import PowerStub, ReplayBridge  # noqa: E402
from main import YARGProtocol  # noqa: E402
from status_server import StatusServer, StatusTracker, _same_origin  # noqa: E402
from test_sender import build_packet  # noqa: E402


class _Settings:
    def snapshot(self):
        return {}


def _serve(coro_fn, **server_kwargs):
    """Start a StatusServer on a free loopback port and run coro_fn(server, port)."""
    async def run():
        server = StatusServer(StatusTracker(), "127.0.0.1", 0, **server_kwargs)
        listener = await asyncio.start_server(
            server._handle_connection, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        try:
            return await coro_fn(server, port)
        finally:
            # Not wait_closed(): it waits for every connection, and an event
            # stream never ends by itself. asyncio.run cancels what is left.
            listener.close()
    return asyncio.run(run())


async def _request(port, method, path, body=None, headers=None, raw_body=None):
    payload = raw_body if raw_body is not None else (
        json.dumps(body).encode() if body is not None else b"")
    lines = [f"{method} {path} HTTP/1.1"]
    hdrs = {"Host": f"127.0.0.1:{port}"}
    hdrs.update(headers or {})
    if payload:
        hdrs["Content-Length"] = str(len(payload))
    lines += [f"{k}: {v}" for k, v in hdrs.items() if v is not None]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + payload)
    await writer.drain()
    data = await asyncio.wait_for(reader.read(), timeout=5.0)
    writer.close()
    head, _, resp_body = data.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    return status, head.decode().lower(), resp_body


def _recording(server):
    """Replace every POST handler with one that records its body."""
    calls = []
    for path in list(server._post_routes):
        server._post_routes[path] = (
            lambda body, _p=path: (calls.append((_p, body)) or (200, "done")))
    return calls


POST_PATHS = ["/api/test", "/api/power", "/api/settings", "/api/capture"]


@pytest.mark.parametrize("enabled", [False, True])
def test_output_history_cached_observations_only(monkeypatch, enabled):
    monkeypatch.setattr(status_server, "OUTPUT_HISTORY", enabled)
    power = Mock()

    async def go(server, port):
        server.tracker.render_thread = Mock()
        server.tracker.render_thread.render_stats.return_value = {
            "ddp": {"priority": {"requested": "off", "state": "off"}}}
        return await _request(port, "GET", "/api/output-history")

    status, head, body = _serve(go, wled_power=power)
    assert status == 200 and "cache-control: no-store" in head
    assert not power.mock_calls
    data = json.loads(body)
    if enabled:
        assert data["enabled"] and data["bins"][-1]["t"] == 0
        assert data["probes"] == []
        assert data["priority"] == {"requested": "off", "state": "off"}
    else:
        assert data == {"enabled": False}


# ── origin check ────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", POST_PATHS)
def test_a_cross_origin_post_is_refused_and_never_reaches_the_handler(path):
    async def go(server, port):
        calls = _recording(server)
        result = await _request(port, "POST", path, {"action": "stop"},
                                headers={"Origin": "http://evil.example"})
        return result, calls
    (status, _head, body), calls = _serve(go)
    assert status == 403
    assert json.loads(body)["status"] == "error"
    assert calls == []


@pytest.mark.parametrize("path", POST_PATHS)
def test_a_same_origin_post_reaches_its_handler(path):
    async def go(server, port):
        calls = _recording(server)
        result = await _request(port, "POST", path, {"action": "x"},
                                headers={"Origin": f"http://127.0.0.1:{port}"})
        return result, calls
    (status, _head, body), calls = _serve(go)
    assert status == 200
    assert json.loads(body) == {"status": "ok", "message": "done"}
    assert calls == [(path, {"action": "x"})]


def test_a_post_with_no_origin_is_accepted():
    # curl, scripts and the party watcher send no Origin.
    async def go(server, port):
        calls = _recording(server)
        result = await _request(port, "POST", "/api/capture", {"action": "stop"})
        return result, calls
    (status, _head, _body), calls = _serve(go)
    assert status == 200
    assert calls == [("/api/capture", {"action": "stop"})]


def test_the_origin_null_of_a_sandboxed_page_is_refused():
    async def go(server, port):
        calls = _recording(server)
        result = await _request(port, "POST", "/api/power", {"action": "off"},
                                headers={"Origin": "null"})
        return result, calls
    (status, _head, _body), calls = _serve(go)
    assert status == 403 and calls == []


def test_a_refused_post_is_logged(caplog):
    async def go(server, port):
        _recording(server)
        return await _request(port, "POST", "/api/test", {"action": "stop"},
                              headers={"Origin": "http://evil.example"})
    with caplog.at_level("WARNING"):
        _serve(go)
    assert any("evil.example" in r.getMessage() for r in caplog.records)


def test_a_cross_origin_get_is_still_served():
    # Reads change nothing, and without CORS headers the page cannot see them.
    async def go(_server, port):
        return await _request(port, "GET", "/api/status",
                              headers={"Origin": "http://evil.example"})
    status, head, _body = _serve(go)
    assert status == 200
    assert "access-control-allow-origin" not in head


@pytest.mark.parametrize("origin, host, allowed", [
    (None, "tower:36180", True),
    ("http://tower:36180", "tower:36180", True),
    ("http://TOWER:36180", "tower:36180", True),
    ("https://tower", "tower", True),
    ("http://tower:36180", "tower:8080", False),
    ("http://tower", "tower:36180", False),
    ("http://evil.example", "tower:36180", False),
    ("http://tower:36180.evil.example", "tower:36180", False),
    ("null", "tower:36180", False),
    ("", "tower:36180", False),
    ("http://tower:36180", None, False),
    ("tower:36180", "tower:36180", False),
])
def test_same_origin(origin, host, allowed):
    assert _same_origin(origin, host) is allowed


# ── bodies and routing ──────────────────────────────────────────────────


@pytest.mark.parametrize("raw", [b"{not json", b"[1, 2]", b'"stop"', b"7"])
def test_a_body_that_is_not_a_json_object_reads_as_empty(raw):
    async def go(server, port):
        calls = _recording(server)
        await _request(port, "POST", "/api/test", raw_body=raw)
        return calls
    assert _serve(go) == [("/api/test", {})]


def test_a_post_with_no_body_reads_as_empty():
    async def go(server, port):
        calls = _recording(server)
        await _request(port, "POST", "/api/power")
        return calls
    assert _serve(go) == [("/api/power", {})]


def test_a_non_object_body_gets_a_json_error_from_the_real_handler():
    # Before the shared body reader, a JSON list reached handlers that call
    # body.get() and the connection closed with a bare 400 text reply.
    async def go(_server, port):
        return await _request(port, "POST", "/api/capture", raw_body=b"[1]")
    status, head, body = _serve(go)
    assert status >= 400
    assert "application/json" in head
    assert json.loads(body)["status"] == "error"


def test_an_error_from_a_handler_keeps_its_status_and_message():
    async def go(server, port):
        server._post_routes["/api/test"] = lambda _b: (409, "busy")
        return await _request(port, "POST", "/api/test", {})
    status, _head, body = _serve(go)
    assert status == 409
    assert json.loads(body) == {"status": "error", "message": "busy"}


def test_http_pattern_stop_rearms_identical_song_packet():
    async def go(server, port):
        protocol = YARGProtocol(server.engine, server.tracker, PowerStub())
        protocol.bind_test_controls(server)
        packet = build_packet(cue=CueByte.VERSE, strobe=StrobeSpeed.SLOW)

        async def post(**body):
            status, _, reply = await _request(port, "POST", "/api/test", body)
            assert json.loads(reply)["status"] == ("ok" if status == 200 else "error")
            return status

        protocol.datagram_received(packet, ())
        server.tracker._last_packet_time = 0
        assert await post(action="pattern", pattern=[]) == 400
        assert await post(action="pattern", pattern="sweep", bpm=500) == 400
        assert server.engine.session == 0 and server.tracker.current_cue == CueByte.VERSE
        assert await post(action="pattern", pattern="sweep") == 200
        assert await post(action="beat_check") == 409
        assert server.engine.session == 1
        assert await post(action="stop") == 200
        assert await post(action="stop") == 200
        protocol.datagram_received(packet, ())
        assert server.engine.session == 2
        assert server.engine.get_effects()["cue"] == server.tracker.current_cue == CueByte.VERSE
        assert server.engine.strobe_byte == StrobeSpeed.SLOW

    _serve(go, engine=CueEngine())


@pytest.mark.parametrize("start_test", [False, True])
def test_delayed_and_duplicate_http_stop_leave_sender_in_control(start_test):
    packet = build_packet(cue=CueByte.CHORUS, strobe=StrobeSpeed.SLOW)

    async def go(server, port):
        protocol = YARGProtocol(server.engine, server.tracker, PowerStub())
        if start_test:
            protocol.bind_test_controls(server)

        async def post(**body):
            status, _, response = await _request(port, "POST", "/api/test", body)
            return status, json.loads(response)

        protocol.datagram_received(packet, ())
        pattern = next(iter(status_server.TEST_PATTERNS))
        if start_test:
            server.tracker._last_packet_time = 0
            assert (await post(action="pattern", pattern=pattern))[0] == 200
            assert server.tracker.test_active
            protocol.datagram_received(packet, ())
            assert server.tracker.test_ended == "yarg"
        assert (await post(action="pattern", pattern=pattern))[0] == 409
        for _ in range(2):
            assert await post(action="stop") == (200, {"status": "ok", "message": "Stopped"})
            assert server.tracker.current_cue == CueByte.CHORUS
            assert server.engine.strobe_byte == StrobeSpeed.SLOW
            assert server.tracker.test_ended == ("yarg" if start_test else "")
            protocol.datagram_received(packet, ())
            assert server.tracker.current_cue == CueByte.CHORUS
            assert server.engine.strobe_byte == StrobeSpeed.SLOW

    _serve(go, engine=CueEngine())


def test_post_to_an_unknown_path_is_404():
    async def go(_server, port):
        return await _request(port, "POST", "/api/nope", {})
    assert _serve(go)[0] == 404


def test_post_to_a_get_only_path_is_404():
    async def go(_server, port):
        return await _request(port, "POST", "/api/status", {})
    assert _serve(go)[0] == 404


def test_get_routes_still_answer():
    async def go(_server, port):
        return [(await _request(port, "GET", p))[0]
                for p in ("/", "/api/status", "/api/settings", "/api/capture", "/api/wled")]
    assert _serve(go, settings=_Settings()) == [200] * 5


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/game-state"), ("HEAD", "/api/game-state"),
    ("GET", "/api/game-state/"), ("GET", "/api/game-state?extra"),
])
def test_game_state_requires_exact_get(method, path):
    async def go(_server, port):
        return await _request(port, method, path)
    assert _serve(go)[0] == 404


def test_game_state_waiting_skips_diagnostics():
    async def go(server, port):
        server.tracker.anomalies = Mock()
        server.tracker.on_snapshot = Mock()
        result = await _request(port, "GET", "/api/game-state")
        server.tracker.anomalies.summary.assert_not_called()
        server.tracker.on_snapshot.assert_not_called()
        server.settings.snapshot.assert_not_called()
        server.capture.snapshot.assert_not_called()
        return result
    status, _, body = _serve(go, settings=Mock(), capture=Mock())
    assert status == 200
    assert json.loads(body) == StatusTracker().snapshot()["game_state"]


@pytest.mark.parametrize("age,failed,state", [
    (0, False, "playing"), (0, True, "playing"), (3, True, "signal_lost"),
])
def test_game_state_matches_status_and_events(monkeypatch, age, failed, state):
    bridge = ReplayBridge(start_time=10)
    monkeypatch.setattr(status_server, "time", SimpleNamespace(monotonic=lambda: bridge.now))
    power = Mock()
    power.power_snapshot.return_value = {"mode": "live", "reachable": True, "wifi": {}}

    async def go(server, port):
        server.tracker = tracker = bridge.tracker
        data = bytearray(build_packet(bpm=float("nan")))
        data[6:8] = bytes([2, 1])
        bridge.feed(bytes(data))
        bridge.advance_to(10 + age)
        tracker.on_render([0] * 4, 0, 90, ddp_sent=True)
        tracker.render_thread = SimpleNamespace(
            failed=failed, render_stats=dict, preview_snapshot=Mock(return_value={"strip": []}))
        small, head, body = await _request(port, "GET", "/api/game-state",
                                           headers={"Origin": "null"})
        assert small == 200 and "content-type: application/json" in head
        assert "cache-control: no-store" in head and "access-control-" not in head
        power.power_snapshot.assert_called_once_with()
        direct = json.loads(body)
        diagnostics = {"signal_path", "controller", "test_ended_age_s"}
        assert diagnostics.isdisjoint(direct)
        assert direct["state"] == state and direct["output_live"] is (not failed)
        assert direct["bpm"] is None
        assert direct["wled"] == {"mode": "live", "reachable": True}
        assert direct == tracker.game_state(wled_power=power)
        tracker.render_thread.preview_snapshot.assert_not_called()

        health, head, body = await _request(port, "GET", "/api/status")
        assert health == (503 if failed else 200)
        assert "cache-control: no-store" not in head
        full = json.loads(body)
        assert full["game_state"] == direct
        assert diagnostics <= full.keys()
        assert "bins" not in full and "probes" not in full
        assert {"settings", "preview", "wled_power", "capture", "version"} <= full.keys()

        reader, writer = await asyncio.open_connection(server.host, port)
        writer.write(b"GET /events HTTP/1.1\r\n\r\n")
        await writer.drain()
        await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5)
        task = asyncio.create_task(tracker.broadcast_loop(wled_power=power))
        try:
            event = await asyncio.wait_for(reader.readline(), timeout=5)
            assert event.startswith(b"data: ")
            pushed = json.loads(event[6:])
            assert pushed["game_state"] == direct
            assert diagnostics <= pushed.keys()
            assert "bins" not in pushed and "probes" not in pushed
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            writer.close()

    _serve(go, wled_power=power, settings=_Settings(), capture=SimpleNamespace(snapshot=dict))


def test_a_bad_content_length_is_a_400():
    async def go(_server, port):
        return await _request(port, "POST", "/api/test",
                              headers={"Content-Length": "lots"})
    assert _serve(go)[0] == 400


def test_the_event_stream_sends_no_cors_header():
    async def go(_server, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"GET /events HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        writer.close()
        return head.decode().lower()
    head = _serve(go)
    assert "text/event-stream" in head
    assert "access-control-allow-origin" not in head


def test_every_post_the_dashboard_makes_has_a_route():
    import re
    posted = set(re.findall(r"fetch\('(/api/\w+)',\s*\{\s*method:\s*'POST'",
                            status_server.STATUS_HTML))
    server = StatusServer(StatusTracker(), "127.0.0.1", 0)
    assert posted and posted <= set(server._post_routes)


def test_beat_check_http_conflicts_and_stop():
    async def go(server, port):
        async def post(action, **fields):
            code, _, reply = await _request(port, "POST", "/api/test", dict(action=action, **fields))
            assert json.loads(reply)["status"] == ("ok" if code == 200 else "error")
            return code

        server.tracker.on_packet()
        assert await post("beat_check") == 409
        server.tracker._last_packet_time = 0
        assert await post("pattern", pattern="verse") == 200
        assert await post("beat_check") == 409
        assert await post("stop") == 200
        assert await post("strobe", level="fast") == 200
        assert await post("beat_check") == 409
        assert await post("stop") == 200
        assert await post("beat_check") == 200
        for action in ("beat_check", "pattern", "bpm", "strobe"):
            assert await post(action, pattern="verse", bpm=90) == 409
        status, _, _ = await _request(port, "POST", "/api/settings", {"effects": {"calibration": True}})
        assert status == 409
        assert await post("stop") == 200
        assert not server.tracker.test_active and server._beat_task is None

    settings = SimpleNamespace(effect_enabled=lambda key: False, output_delay_ms=0,
                               fade_seconds_for_cue=lambda cue: 0.12, fps=40)
    _serve(go, engine=CueEngine(), settings=settings)


def test_band_check_http_conflicts_and_stop():
    async def go(server, port):
        async def post(action, **fields):
            code, _, reply = await _request(port, "POST", "/api/test", dict(action=action, **fields))
            assert json.loads(reply)["status"] == ("ok" if code == 200 else "error")
            return code

        server.tracker.on_packet()
        assert await post("band_check") == 409
        server.tracker._last_packet_time = 0
        for action, fields in (
            ("pattern", {"pattern": "verse"}),
            ("strobe", {"level": "fast"}),
            ("beat_check", {}),
        ):
            assert await post(action, **fields) == 200
            session = server.engine.session
            assert await post("band_check") == 409
            assert server.engine.session == session
            assert await post("stop") == 200
        assert server.settings.set_effect("calibration", True)
        assert await post("band_check") == 409
        assert server.settings.set_effect("calibration", False)
        assert await post("band_check") == 200
        status, _, body = await _request(port, "GET", "/api/status")
        assert status == 200
        snap = json.loads(body)
        assert snap["band_check_supported"] and snap["test_pattern"] == "band_check"
        assert snap["band_check"] == {"phase": "starting", "turn": None, "part": None}
        for action in ("beat_check", "band_check", "pattern", "bpm", "strobe"):
            assert await post(action, pattern="verse", bpm=90, level="fast") == 409
        before = server.settings.snapshot()
        mixed = {"brightness": 90, "effects": {"camera_cut": False, "calibration": True}}
        assert (await _request(port, "POST", "/api/settings", mixed))[0] == 409
        assert server.settings.snapshot() == before
        look = {"brightness": 90, "effects": {"camera_cut": False}}
        assert (await _request(port, "POST", "/api/settings", look))[0] == 200
        assert server.settings.brightness == 90 and not server.settings.effect_enabled("camera_cut")
        assert await post("stop") == 200
        assert not server.tracker.test_active and server._beat_task is None

    _serve(go, engine=CueEngine(), settings=ReplayBridge().settings)
