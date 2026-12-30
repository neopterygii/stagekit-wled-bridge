"""The bridge side of anomaly detection: render ring, status-loop hook, evidence, API.

The detectors themselves are covered in test_anomalies.py; this checks the plumbing that feeds
them inside the bridge, and that none of it can take the dashboard stream down.
"""

import asyncio
import json
import sys
from array import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import anomalies
import main
from main import LEVEL_RING, RenderThread, _read_pids, wire_anomalies
from replay.capture import read_capture
from status_server import StatusServer, StatusTracker
from tests.test_anomalies import practice_state, snap, timed_snap


class FakeRender:
    """Stands in for RenderThread: the two methods the hook reads, backed by the real code."""

    frame_levels_since = RenderThread.frame_levels_since
    last_frame = RenderThread.last_frame
    failed = False
    calibrating = False

    def render_stats(self):
        return {"alive": True, "fatal_error": None}

    def preview_snapshot(self):
        return None

    def __init__(self):
        self._levels = array('f', bytes(4 * LEVEL_RING))
        self._levels_n = 0
        self._last_sent = bytearray(360)

    def send(self, level):
        self._levels[self._levels_n % LEVEL_RING] = level
        self._levels_n += 1
        self._last_sent[:] = bytes([int(level)]) * 360


def test_level_ring_returns_new_frames_in_order_and_survives_wrap():
    r = FakeRender()
    for v in range(5):
        r.send(v)
    n, levels = r.frame_levels_since(0)
    assert (n, levels) == (5, [0, 1, 2, 3, 4])
    assert r.frame_levels_since(n) == (5, [])
    for v in range(1000):
        r.send(v % 200)
    n2, levels = r.frame_levels_since(n)
    assert n2 == 1005 and len(levels) == LEVEL_RING - 1  # a slow reader gets the newest, not junk
    assert levels[-1] == 999 % 200


def test_read_pids(tmp_path):
    (tmp_path / "pids.current").write_text("17\n")
    (tmp_path / "pids.max").write_text("2048\n")
    assert _read_pids(str(tmp_path)) == (17, 2048)
    (tmp_path / "pids.max").write_text("max\n")
    assert _read_pids(str(tmp_path)) is None
    assert _read_pids(str(tmp_path / "missing")) is None


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def _wired(tmp_path, monkeypatch, clock=None):
    monkeypatch.setattr(main, "_bridge_ip_toward", lambda host: "192.168.0.230")
    monkeypatch.setattr(main, "_read_pids", lambda: None)
    tracker = StatusTracker()
    render = FakeRender()
    protocol = SimpleNamespace(recent=deque((i * 0.011, bytes([i % 256]) * 20) for i in range(300)))
    wled_api = SimpleNamespace(device_info=None)
    loop = asyncio.new_event_loop()
    tracker.render_thread = render
    log = wire_anomalies(tracker, protocol, wled_api, str(tmp_path / "captures"),
                         str(tmp_path / "anomalies"), loop, clock=clock or Clock())
    return tracker, render, log, loop


def test_practice_hook_still_reports_an_independent_bad_cue(tmp_path, monkeypatch):
    clock = Clock()
    tracker, render, log, loop = _wired(tmp_path, monkeypatch, clock)
    try:
        tracker.on_scene(5)
        for cue in ("CHORUS", "UNKNOWN(77)"):
            for _ in range(20):
                clock.t += 0.1
                tracker.on_packet()
                render.send(100)
                tracker.on_snapshot(tracker.snapshot() | {"game_state": practice_state(), "cue": cue})
            alerts = [e for e in log.since(0) if e["kind"] == "parser_garbage"]
            if cue == "CHORUS":
                assert not alerts
            else:
                assert len(alerts) == 1 and "UNKNOWN(77)" in alerts[0]["msg"]
        loop.run_until_complete(asyncio.sleep(0.2))  # let the executor write
    finally:
        loop.close()


def test_hook_detects_from_frames_and_writes_replayable_evidence(tmp_path, monkeypatch):
    clock = Clock()
    tracker, render, log, loop = _wired(tmp_path, monkeypatch, clock)
    try:
        assert log.since(0)[0]["kind"] == "bridge_start"
        for i in range(60):  # 6 s of a lit cue whose frames are black
            clock.t += 0.1
            for _ in range(6):
                render.send(0.0)
            tracker.on_snapshot(snap(i / 10, cue="CHORUS", live=False) | {"output_live": True})
        loop.run_until_complete(asyncio.sleep(0.2))  # let the executor write
    finally:
        loop.close()
    ev = next(e for e in log.since(0) if e["kind"] == "black_strip")
    path = tmp_path / "captures" / ev["evidence_file"]
    header, packets = read_capture(path)
    assert header.extra["anomaly"]["kind"] == "black_strip"
    assert len(packets) == 300 and packets[0].t == 0.0
    statuses = path.with_suffix(".status.jsonl").read_text().splitlines()
    assert statuses and "settings" not in json.loads(statuses[-1])["snap"]
    day_log = list((tmp_path / "anomalies").glob("*.jsonl"))
    assert day_log and "black_strip" in day_log[0].read_text()


@pytest.mark.parametrize("snapshot,raw_advances,warns", [
    (snap, True, False), (snap, False, True), (timed_snap, True, True),
])
def test_beat_stall_matches_external_watcher_and_omits_stagekit_from_evidence(
        tmp_path, monkeypatch, snapshot, raw_advances, warns):
    clock = Clock()
    start = clock.t
    tracker, render, log, loop = _wired(tmp_path, monkeypatch, clock)
    watcher = anomalies.Detector()
    try:
        with ThreadPoolExecutor(max_workers=1) as writer:
            loop.set_default_executor(writer)
            for i in range(111):
                clock.t = start + i / 10
                render.send(100)
                data = snapshot(i / 10, beats=i if raw_advances else 0)
                tracker.on_snapshot(data)
                watcher.bridge(clock.t, data)
    finally:
        loop.close()
    embedded = [e for e in log.since(0) if e["kind"] == "beat_stalled"]
    external = [e for e in watcher.drain() if e["kind"] == "beat_stalled"]
    expected = [start + 10] if warns else []
    assert [e["t"] for e in embedded] == [e["t"] for e in external] == expected
    if embedded:
        path = tmp_path / "captures" / embedded[0]["evidence_file"]
        statuses = path.with_suffix(".status.jsonl").read_text().splitlines()
        assert statuses and all("stagekit" not in json.loads(row)["snap"] for row in statuses)


def test_calibration_flash_is_not_reported_as_a_black_strip(tmp_path, monkeypatch):
    """The same six seconds of black frames, with calibration mode on: no verdict."""
    clock = Clock()
    tracker, render, log, loop = _wired(tmp_path, monkeypatch, clock)
    render.calibrating = True
    try:
        for i in range(60):
            clock.t += 0.1
            for _ in range(6):
                render.send(0.0)
            tracker.on_snapshot(snap(i / 10, cue="CHORUS", live=False) | {"output_live": True})
        loop.run_until_complete(asyncio.sleep(0.2))
    finally:
        loop.close()
    kinds = {e["kind"] for e in log.since(0)}
    assert "song_start" in kinds                    # the detector did run
    assert not kinds & {"black_strip", "flicker", "frozen_strip", "long_blackout"}


def test_broadcast_loop_survives_a_failing_hook():
    tracker = StatusTracker()

    def boom(data):
        raise RuntimeError("detector bug")

    tracker.on_snapshot = boom

    async def go():
        q = tracker.subscribe()
        task = asyncio.create_task(tracker.broadcast_loop())
        got = [await asyncio.wait_for(q.get(), 1.0) for _ in range(3)]
        task.cancel()
        return got

    got = asyncio.run(go())
    assert len(got) == 3 and tracker._snapshot_hook_errors >= 3


def test_api_anomalies_route(tmp_path, monkeypatch):
    tracker, render, log, loop = _wired(tmp_path, monkeypatch)
    loop.close()
    server = StatusServer(tracker)
    status, body = server._anomalies_response("/api/anomalies?since=0")
    data = json.loads(body)
    assert status == 200 and data["events"][0]["kind"] == "bridge_start" and data["seq"] == 1
    status, body = server._anomalies_response("/api/anomalies?since=1")
    assert json.loads(body)["events"] == []
    assert server._anomalies_response("/api/anomalies?since=x")[0] == 400
    assert "anomalies" in tracker.snapshot()

    tracker.anomalies = None  # detection switched off: the watcher must learn to run its own
    assert StatusServer(tracker)._anomalies_response("/api/anomalies")[0] == 404
    assert "anomalies" not in tracker.snapshot()


def test_beats_received_counts_only_real_beats():
    tracker = StatusTracker()
    for b in (0, 1, 0, 0, 2, 0):
        tracker.on_beat(b)
    assert tracker.snapshot()["beats_received"] == 2


def test_hook_follows_a_replaced_render_thread(tmp_path, monkeypatch):
    """After a supervisor restart the hook must read the new thread, from frame zero."""
    clock = Clock()
    tracker, old, log, loop = _wired(tmp_path, monkeypatch, clock)
    seen = []
    monkeypatch.setattr(log, "tick", lambda data, levels=None, **kw: seen.append(list(levels)))
    try:
        for _ in range(50):
            old.send(9.0)
        tracker.on_snapshot(snap(0.0))
        assert seen[-1] == [9.0] * 50

        new = FakeRender()
        tracker.render_thread = new
        for _ in range(4):
            new.send(77.0)
            old.send(9.0)          # the dead thread's ring must no longer be read
        tracker.on_snapshot(snap(0.1))
        assert seen[-1] == [77.0] * 4
    finally:
        loop.close()
