"""Signal-path observations on a synthetic monotonic clock, without viewers."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import main
import status_server
from main import RenderThread, WLEDPowerManager
from output_history import OutputHistory
from replay.player import ReplayBridge
from test_sender import build_packet


def test_last_complete_second_across_render_replacement(monkeypatch):
    clock = SimpleNamespace(now=10.25)
    monkeypatch.setattr(status_server, "time", SimpleNamespace(monotonic=lambda: clock.now))
    bridge = ReplayBridge()
    bridge.feed(build_packet())
    bridge.render_frame()  # stand-in returns None
    clock.now += .25
    bridge.render = RenderThread(bridge.engine, bridge.mapper, bridge.sink, bridge.tracker,
                                 bridge.settings, bridge.power)
    monkeypatch.setattr(bridge.sink, "send_pixels", lambda pixels: False)
    bridge.render_frame()
    clock.now += .75
    status = bridge.tracker.snapshot()
    assert status["signal_path"]["input"]["packets"] == 1
    assert status["signal_path"]["send"] == {
        "attempts": 2, "complete": 1, "incomplete": 1, "gap_ms": 250,
    }
    assert status["controller"] is None
    assert "signal_path" not in bridge.tracker.game_state()


class Clock:
    now = 100.25

    def __call__(self):
        return self.now

    def at(self, elapsed):
        self.now = 100.25 + elapsed


def test_render_loop_measures_the_gate_and_a_rate_change(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(status_server, "time", SimpleNamespace(monotonic=clock))
    bridge = ReplayBridge(fps=40)
    render = bridge.render
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            bridge.settings.fps = 50
            bridge.power.on = False
            clock.at(1)
        else:
            render.stop()

    def send(pixels):
        clock.at(.002)
        return True

    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=clock, perf_counter=clock, sleep=sleep))
    monkeypatch.setattr(bridge.sink, "send_pixels", send)
    render._run_loop()
    first, second = bridge.tracker.history.snapshot()["bins"]
    assert (first["work_ms"], first["target_ms"], first["complete"]) == (2, 25, 1)
    assert (second["output"], second["target_ms"], second["attempts"]) == ("off", 20, 0)
    assert second["render_gap_ms"] == 1000


def test_edges_open_gaps_and_work():
    clock = Clock()
    history = OutputHistory(3, clock=clock)
    assert history.signal_path(clock())["window_s"] == 0
    assert [b["t"] for b in history.snapshot()["bins"]] == [0]
    clock.at(.875)
    history.packet()
    history.frame("live", 40)
    history.sent(True)
    history.work(1.5)
    clock.at(1.125)
    history.packet()
    history.frame("live", 60)
    history.work(7.5)
    history.sent(False)
    clock.at(1.25)
    history.work(1)
    a, b = history.snapshot()["bins"]
    assert a["covered_ms"] == 1000 and b["covered_ms"] == 250
    assert (a["target_ms"], b["target_ms"]) == (25, 16.7)
    assert (a["work_ms"], b["work_ms"]) == (1.5, 7.5)
    assert (b["attempts"], b["complete"]) == (1, 0)
    assert a["input_gap_ms"] is None and a["output"] == "mixed"
    for path in ("input", "render", "send"):
        assert b[path + "_gap_ms"] == 250

    clock.at(3.25)
    stalled = history.snapshot()
    assert [row["t"] for row in stalled["bins"]] == [-3, -2, -1, 0]
    for path in ("input", "render", "send"):
        assert stalled["worst"][path] == {"ms": 2125, "t": 0}
        assert stalled["bins"][-2][path + "_gap_ms"] is None
    # Reviewing the stall must not close it or mutate an earlier review.
    clock.at(4.25)
    history.packet()
    history.frame("live", 60)
    history.sent(True)
    review = history.snapshot()
    assert review["worst"]["input"] == {"ms": 3000, "t": 0}  # capped at the disconnect timeout
    assert review["bins"][1]["input_gap_ms"] == 250
    assert review["worst"]["render"] == {"ms": 3125, "t": 0}
    assert review["bins"][-2]["send_gap_ms"] is None
    assert stalled["bins"][-1]["attempts"] == 0


def test_idle_and_disconnected_stretches():
    clock = Clock()
    history = OutputHistory(3, clock=clock)
    history.frame("live", 40)
    history.packet()
    history.sent(True)
    clock.at(.125)
    history.frame("idle", 40)
    clock.at(15.25)
    rows = history.snapshot()["bins"]
    assert rows[0]["send_gap_ms"] == 125
    assert all(row["output"] == "idle" and row["send_gap_ms"] is None for row in rows[1:])
    assert rows[-1]["input_gap_ms"] is None
    history.frame("live", 40)
    history.packet()
    clock.at(15.375)
    history.sent(None)
    current = history.snapshot()["bins"][-1]
    assert current["send_gap_ms"] == 125
    assert current["input_gap_ms"] == 125
    assert current["output"] == "mixed"


def test_minute_rolls_without_a_reader_and_retains_mode():
    clock = Clock()
    history = OutputHistory(3, clock=clock)
    for second in range(62):
        clock.at(second)
        history.frame("idle", 25)
        for _ in range(second):
            history.packet()
    clock.at(61.5)
    rows = history.snapshot()["bins"]
    assert [b["t"] for b in rows] == list(range(-60, 1))
    assert [b["input"] for b in rows] == list(range(1, 62))
    assert rows[-1]["covered_ms"] == 500
    clock.at(200)
    history.packet()
    rows = history.snapshot()["bins"]
    assert all(b["output"] == "idle" and b["target_ms"] == 40 for b in rows)
    assert sum(b["input"] for b in rows) == 1
    assert rows[-1]["covered_ms"] == 0


def test_disabled_keeps_only_status_and_latest_controller(monkeypatch):
    monkeypatch.setattr(status_server, "OUTPUT_HISTORY", False)
    clock = Clock()
    monkeypatch.setattr(status_server, "time", SimpleNamespace(monotonic=clock))
    tracker = status_server.StatusTracker()
    for second in range(90):
        clock.at(second)
        tracker.on_packet()
        tracker.history.frame("live", 50)
        tracker.history.sent(False)
        tracker.history.work(3)
    tracker.history.probe({"live": True}, clock(), clock(), "")
    clock.at(90)
    tracker.on_packet()
    snap = tracker.snapshot()
    assert snap["signal_path"]["history"] is False
    assert snap["signal_path"]["send"]["incomplete"] == 1
    assert snap["signal_path"]["render"] == {"gap_ms": 1000, "work_ms": 3}
    assert snap["controller"]["live"] is True
    assert snap["controller"]["source_match"] is None
    assert tracker.history.snapshot() == {"enabled": False}


def test_cached_controller_and_probe_intervals(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(status_server, "time", SimpleNamespace(monotonic=clock))
    tracker = status_server.StatusTracker()
    info = dict(started_mono=clock(), ended_mono=clock() + .25, live=True,
                lm="DDP", lip="local", fps=40, uptime=123, resolve_ms=1, tcp_ms=3, http_ms=250)
    calls = []
    api = SimpleNamespace(device_info=info, fetch_wifi_info=lambda: calls.append(1))
    manager = WLEDPowerManager(api, 0, history=tracker.history, bridge_ip="local")
    manager._sample_info()
    clock.at(1.25)
    good = tracker.snapshot()["controller"]
    assert good["age_s"] == good["last_good_age_s"] == 1
    assert good["source_match"] and good["mode"] == "DDP"
    assert good["fps"] == 40 and good["uptime_s"] == 123
    api.device_info = dict(info, error="failed at private-source", failed_phase="reply",
                           started_mono=clock(), ended_mono=clock() + .5)
    manager._sample_info()
    clock.at(2.25)
    failed = tracker.snapshot()["controller"]
    assert failed["age_s"] == .5 and failed["last_good_age_s"] == 2
    assert failed["error"] and failed["failed_phase"] == "reply"
    assert all(failed[key] is None for key in
               ("live", "mode", "fps", "source_match", "uptime_s", "http_ms"))
    data = tracker.history.snapshot()
    assert [(p["start_s"], p["end_s"]) for p in data["probes"]] == [(-2.25, -2), (-1, -.5)]
    assert data["probes"][-1]["tcp_ms"] == 3
    public = json.dumps([good, failed, data])
    assert "private-source" not in public and "local" not in public
    clock.at(64)
    assert tracker.history.snapshot()["probes"] == []
    assert calls == [1, 1]


def test_concurrent_observers_and_writers():
    clock = Clock()
    history = OutputHistory(3, clock=clock)

    def produce():
        for _ in range(1000):
            history.frame("live", 40)
            history.packet()
            history.sent(True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(produce) for _ in range(3)]
        for _ in range(100):
            row = history.snapshot()["bins"][-1]
            assert row["complete"] == row["attempts"] <= row["input"] <= row["renders"]
        for task in tasks:
            task.result()
    row = history.snapshot()["bins"][-1]
    assert row["complete"] == row["input"] == row["renders"] == 3000
    assert history.dropped == 0


def test_bad_measurement_cannot_interrupt_output():
    clock = Clock()
    history = OutputHistory(3, clock=clock)
    history.frame("live", 0)
    history.frame("live", 40)
    history.sent(True)
    assert history.dropped == 1
    assert history.snapshot()["bins"][-1]["complete"] == 1


def test_input_that_stops_is_a_gap_even_after_the_sender_is_disconnected():
    clock = Clock()
    history = OutputHistory(3.0, clock=clock)
    for elapsed in (.1, .2):
        clock.at(elapsed)
        history.packet()
    clock.at(2.9)
    assert history.snapshot()["worst"]["input"] == {"ms": 2700, "t": 0}
    clock.at(8.5)
    assert history.snapshot()["worst"]["input"] == {"ms": 3000, "t": -5}
    history.packet()  # the sender comes back; the earlier silence stays on record
    clock.at(8.51)
    history.packet()
    report = history.snapshot()
    assert report["worst"]["input"] == {"ms": 3000, "t": -5}
    assert report["bins"][-1]["input_gap_ms"] == 10
    clock.at(100)
    assert all(row["t"] + 100 > 11 for row in report["bins"])
    assert {row["input_gap_ms"] for row in history.snapshot()["bins"]} == {None}
