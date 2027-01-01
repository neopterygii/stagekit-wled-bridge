"""Dashboard test patterns must end on their own and yield to YARG.

A test pattern drives the same engine YARG does and counts as activity for the
idle timeout. Before 2026-11-16 it ran until someone pressed Stop — a pattern
left going in a closed tab lit the room indefinitely — and it could be started
over a live song, where its synthetic beats and cue mixed with YARG's.

Run: python -m pytest tests/test_test_patterns.py -v
"""

import asyncio
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import status_server  # noqa: E402
import timing_feed  # noqa: E402
from main import STUCK_ONESHOT_RUN, YARGProtocol  # noqa: E402
from protocol.yarg_packet import BeatByte, CueByte, KeyframeByte, StrobeSpeed  # noqa: E402
from replay.player import ReplayBridge  # noqa: E402
from status_server import (TEST_PATTERN_MAX_S, TEST_PATTERNS, StatusServer,  # noqa: E402
                           StatusTracker)
from test_sender import build_packet  # noqa: E402

PATTERN = next(iter(TEST_PATTERNS))


class _Engine:
    def __init__(self):
        self.bpm = 0.0
        self.cues = []
        self.strobes = []
        self.beats = []
        self.keyframes = []

    def on_cue(self, value):
        self.cues.append(value)

    def on_strobe(self, value):
        self.strobes.append(value)

    def on_beat(self, value):
        self.beats.append(value)

    def on_keyframe(self, value):
        self.keyframes.append(value)

    def reset_for_test(self):
        self.on_cue(CueByte.NO_CUE)
        self.on_strobe(StrobeSpeed.OFF)

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


class _Power:
    def __init__(self):
        self.ticks = 0

    def on_test_activity(self):
        self.ticks += 1

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _server(**kwargs):
    tracker = StatusTracker()
    engine = _Engine()
    clock = _Clock()
    server = StatusServer(tracker, engine=engine, clock=clock, **kwargs)
    return server, tracker, engine, clock


def _yarg_connects(tracker):
    tracker._last_packet_time = time.monotonic()
    assert tracker.connected


async def _spin(n=3):
    for _ in range(n):
        await asyncio.sleep(0)


def _fast_beats(monkeypatch):
    """Make the beat loop's sleep return at once, so a test steps it by hand."""
    real = asyncio.sleep

    async def sleep(_delay):
        await real(0)

    monkeypatch.setattr(status_server.asyncio, "sleep", sleep)


# ── time limit ──────────────────────────────────────────────────────────


def test_a_pattern_ends_itself_after_the_limit(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, tracker, engine, clock = _server()
        assert server._handle_test_action({"action": "pattern", "pattern": PATTERN})[0] == 200
        await _spin()
        assert tracker.test_active

        clock.now += TEST_PATTERN_MAX_S - 1
        await _spin()
        assert tracker.test_active

        clock.now += 1
        await _spin()
        assert not tracker.test_active
        assert tracker.test_pattern == ""
        assert tracker.test_ended == "timeout"
        assert tracker.snapshot()["test_ended"] == "timeout"
        assert engine.cues[-1] == CueByte.NO_CUE
        assert engine.strobes[-1] == StrobeSpeed.OFF
        assert server._beat_task is None
        assert server._handle_test_action({"action": "stop"}) == (200, "Stopped")
        assert tracker.test_ended == "timeout"

        # The loop has really stopped: no more beats arrive.
        before = len(engine.beats)
        await _spin(10)
        assert len(engine.beats) == before

    asyncio.run(run())


def test_choosing_a_pattern_again_restarts_the_allowance(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, tracker, _engine, clock = _server()
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        clock.now += TEST_PATTERN_MAX_S - 1
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        clock.now += TEST_PATTERN_MAX_S - 1
        await _spin()
        assert tracker.test_active
        server._handle_test_action({"action": "stop"})

    asyncio.run(run())


def test_a_bpm_change_does_not_extend_the_allowance(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, tracker, _engine, clock = _server()
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        clock.now += TEST_PATTERN_MAX_S - 1
        assert server._handle_test_action({"action": "bpm", "bpm": 90})[0] == 200
        clock.now += 1
        await _spin()
        assert not tracker.test_active
        assert tracker.test_ended == "timeout"

    asyncio.run(run())


def test_a_manual_stop_records_no_reason(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, tracker, engine, _clock = _server()
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        await _spin()
        assert server._handle_test_action({"action": "stop"}) == (200, "Stopped")
        assert not tracker.test_active
        assert tracker.test_ended == ""
        assert engine.cues[-1] == CueByte.NO_CUE

    asyncio.run(run())


def test_starting_a_pattern_clears_the_last_reason(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, tracker, _engine, clock = _server()
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        clock.now += TEST_PATTERN_MAX_S
        await _spin()
        assert tracker.test_ended == "timeout"
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        assert tracker.test_ended == ""
        server._handle_test_action({"action": "stop"})

    asyncio.run(run())


# ── YARG has the engine ─────────────────────────────────────────────────


def test_test_controls_are_refused_while_yarg_is_connected():
    server, tracker, engine, _clock = _server()
    _yarg_connects(tracker)
    for body in ({"action": "pattern", "pattern": PATTERN},
                 {"action": "strobe", "level": "fast"},
                 {"action": "bpm", "bpm": 150}):
        status, message = server._handle_test_action(body)
        assert status == 409
        assert "YARG" in message
    assert not tracker.test_active
    assert engine.cues == [] and engine.strobes == [] and engine.bpm == 0.0
    assert server._beat_task is None


def test_stop_is_allowed_while_yarg_is_connected():
    server, tracker, _engine, _clock = _server()
    _yarg_connects(tracker)
    assert server._handle_test_action({"action": "stop"})[0] == 200


def test_idle_stop_preserves_same_cue_and_lit_frame():
    bridge = ReplayBridge()
    server = StatusServer(bridge.tracker, engine=bridge.engine)
    packet = build_packet(cue=CueByte.CHORUS)
    bridge.feed(packet)
    bridge.render_frame()
    bridge.advance_to(bridge.now + 0.5)
    before = bridge.render_frame()
    assert any(before)
    assert server._handle_test_action({"action": "stop"}) == (200, "Stopped")
    for _ in range(10):
        bridge.advance_to(bridge.now + 0.05)
        bridge.feed(packet)
        after = bridge.render_frame()
    assert (bridge.tracker.current_cue, any(after)) == (CueByte.CHORUS, True)


@pytest.fixture
def controls(monkeypatch):
    bridge = ReplayBridge()
    clock = SimpleNamespace(monotonic=lambda: bridge.now)
    monkeypatch.setattr(status_server, "time", clock)
    monkeypatch.setattr(timing_feed, "time", clock)
    server = StatusServer(bridge.tracker, engine=bridge.engine, clock=clock.monotonic)
    bridge.protocol.bind_test_controls(server)
    return bridge, server


@pytest.mark.parametrize("exit_mode", ["stop", "timeout", "takeover"])
def test_same_verse_lights_after_sweep(controls, exit_mode, monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        bridge, server = controls
        packet = build_packet(cue=CueByte.VERSE)
        assert bridge.tracker.snapshot()["test_ended_age_s"] is None
        bridge.feed(packet)
        bridge.render_frame()
        bridge.advance_to(bridge.now + 0.5)
        assert any(bridge.render_frame())
        bridge.advance_to(bridge.now + 4)
        assert server._handle_test_action({"action": "pattern", "pattern": "sweep"})[0] == 200
        await _spin()
        bridge.render_frame()
        if exit_mode == "timeout":
            bridge.advance_to(bridge.now + TEST_PATTERN_MAX_S)
            await _spin()
        elif exit_mode == "stop":
            server._handle_test_action({"action": "stop"})
            server._handle_test_action({"action": "stop"})
        bridge.feed(packet)
        await _spin()
        reason = {"stop": "", "timeout": "timeout", "takeover": "yarg"}[exit_mode]
        assert bridge.tracker.test_ended == reason
        assert bridge.tracker.snapshot()["test_ended_age_s"] == 0
        assert bridge.engine.session == 2
        bridge.render_frame()
        bridge.advance_to(bridge.now + 0.5)
        assert bridge.tracker.snapshot()["test_ended_age_s"] == .5
        assert any(bridge.render_frame())
        assert bridge.tracker.current_cue == CueByte.VERSE

    asyncio.run(run())


def _song_packet(paused=False):
    packet = bytearray(build_packet(
        cue=CueByte.VERSE, bpm=168, camera_subject=2, camera_priority=1,
        strobe=StrobeSpeed.SLOW, beat=BeatByte.STRONG, keyframe=KeyframeByte.NEXT,
        drum_notes=7, star_power=[(210, True)], fog_remaining_cs=10))
    packet[6:8] = bytes((2, 2 if paused else 1))
    packet[13] = CueByte.VERSE
    packet[36] = 1  # fog
    packet[42:45] = bytes((1, 1, 3))  # v5 bonus, auto-gen, spotlight
    return bytes(packet)


def test_paused_song_yields_to_moving_pattern_and_clean_stop(controls):
    async def run():
        bridge, server = controls
        engine, tracker = bridge.engine, bridge.tracker
        for _ in range(STUCK_ONESHOT_RUN):
            bridge.feed(_song_packet(paused=True))
        assert engine.paused and tracker.stuck_inputs and tracker.sp_active
        receipt = tracker._last_packet_time
        counts = tracker.packets_received, tracker.beats_received
        bridge.advance_to(bridge.now + 4)
        engine.set_blur_base(0.42)
        pattern = {"action": "pattern", "pattern": "sweep", "bpm": 145}
        assert server._handle_test_action(pattern)[0] == 200
        assert not engine.paused and engine.bpm == 145
        assert not tracker.stuck_inputs and not tracker.paused and not tracker.fog
        assert not tracker.scene and not tracker.auto_gen and not tracker.sp_active
        assert not tracker.camera_subject and not tracker.camera_priority
        assert not tracker.venue_size and not tracker.song_section and not tracker.last_beat
        assert not tracker.sp_charge and not tracker.sp_active_count
        assert tracker._last_packet_time == receipt
        assert (tracker.packets_received, tracker.beats_received) == counts
        effects = engine.get_effects()
        assert effects["blur"] == 0.42
        assert not effects["performers"] and not effects["bonus_t"]
        assert not any(effects["note_accents"]) and not effects["sp_active"]
        engine.tick(bridge.now)
        before = engine.motion_sources
        bridge.advance_to(bridge.now + 0.2)
        engine.tick(bridge.now)
        assert before and engine.motion_sources != before
        await _spin()
        assert engine.last_beat_at
        server._handle_test_action({"action": "stop"})
        assert not engine.motion_sources and not engine.last_beat_at
        assert not tracker.last_beat and tracker._last_packet_time == receipt
        assert engine.get_effects()["blur"] == 0.42
    asyncio.run(run())


@pytest.mark.parametrize("stop_first", [True, False])
def test_first_repeated_packet_after_stuck_inputs(controls, stop_first):
    async def run():
        bridge, server = controls
        engine, tracker = bridge.engine, bridge.tracker
        packet = _song_packet()
        for _ in range(STUCK_ONESHOT_RUN):
            bridge.feed(packet)
        assert len(tracker.stuck_inputs) == 3
        previous = tracker.timing.snapshot(bridge.now)
        bridge.advance_to(bridge.now + 4)
        server._handle_test_action({"action": "pattern", "pattern": "sweep"})
        await _spin()
        if stop_first:
            server._handle_test_action({"action": "stop"})
        bridge.feed(packet)
        await _spin()
        fx = engine.get_effects()
        assert fx["cue"] == tracker.current_cue == CueByte.VERSE
        assert fx["camera"][0] == tracker.camera_subject == 2
        assert engine.strobe_byte == StrobeSpeed.SLOW
        assert engine._venue_size == tracker.venue_size == 1
        assert engine._song_section == tracker.song_section == CueByte.VERSE
        assert fx["sp_active"] and fx["performers"] == 3 and tracker.fog
        assert fx["bonus_t"] > 0 and fx["note_accents"][2] > 0
        assert engine._beat_count == engine._keyframe_count == 1
        assert not tracker.stuck_inputs
        timing = tracker.timing.snapshot(bridge.now)
        assert timing["segment"] > previous["segment"]
        assert timing["game_beat_seq"] == previous["game_beat_seq"] + 1
        assert [row[2] for row in timing["events"]] == ["cue", "strong", "next"]
        bridge.feed(packet)
        assert engine._beat_count == engine._keyframe_count == 1
    asyncio.run(run())


def test_only_valid_session_boundaries_reset_state(controls):
    async def run():
        bridge, server = controls
        engine = bridge.engine
        action = server._handle_test_action
        bridge.feed(_song_packet(paused=True))
        assert action({"action": "pattern", "pattern": "verse"})[0] == 409
        bridge.advance_to(bridge.now + 4)
        for bad in ({"pattern": "unknown"}, {"pattern": []}, {"pattern": "verse", "bpm": "nan"}):
            assert action({"action": "pattern", **bad})[0] == 400
        assert engine.paused and engine.session == 0
        assert bridge.protocol._last_cue == CueByte.VERSE
        assert action({"action": "pattern", "pattern": "verse"})[0] == 200
        assert engine.get_effects()["session"] == 1
        engine.on_beat(BeatByte.MEASURE)
        old = server._beat_task
        assert action({"action": "pattern", "pattern": "sweep"})[0] == 200
        assert action({"action": "bpm", "bpm": 99})[0] == 200
        assert action({"action": "beat_check"})[0] == 409
        assert engine.session == 1 and engine.last_beat_at == bridge.now
        assert engine.bpm == 99
        action({"action": "stop"})
        bridge.feed(_song_packet())
        await _spin()
        assert old.done() and engine.get_effects()["session"] == 2
        assert action({"action": "stop"})[0] == 200
        assert engine.session == 2 and engine.last_beat_at == bridge.now
        assert engine.strobe_byte == StrobeSpeed.SLOW
    asyncio.run(run())


def test_takeover_callback_survives_binding_and_fires_only_on_takeover(controls):
    async def run():
        bridge, _ = controls
        calls = []
        server = StatusServer(bridge.tracker, engine=bridge.engine,
                              on_yarg_takeover=lambda: calls.append(bridge.engine.session))
        bridge.protocol.bind_test_controls(server)
        action = server._handle_test_action
        action({"action": "pattern", "pattern": "sweep"})
        action({"action": "stop"})
        assert calls == []
        action({"action": "pattern", "pattern": "sweep"})
        bridge.feed(_song_packet())
        assert calls == [4] and bridge.engine.session == 4
        assert bridge.tracker.current_cue == CueByte.VERSE
    asyncio.run(run())


def test_reset_cannot_split_a_render_tick(controls, monkeypatch):
    bridge, _ = controls
    engine = bridge.engine
    engine.on_cue(CueByte.SWEEP)
    zones, levels = engine.zones, engine.zone_cell_levels
    tick_started = threading.Event()
    reset_waiting = threading.Event()
    resume_tick = threading.Event()
    reset_done = threading.Event()
    lock = engine.session_lock
    tick = engine.tick
    render = bridge.mapper.render

    class ObservedLock:
        def __enter__(self):
            if lock.locked():
                reset_waiting.set()
            lock.acquire()

        def __exit__(self, *exc):
            lock.release()

    def paused_tick(now):
        tick_started.set()
        assert resume_tick.wait(2)
        tick(now)

    def reset_session():
        engine.reset_for_test()
        reset_done.set()

    def check_inputs(frame_zones, **kwargs):
        # The mapper must run unlocked with all inputs from the old tick,
        # even if the new session has already replaced the engine's buffers.
        assert reset_done.wait(2)
        assert kwargs["effects"]["session"] == 0
        assert kwargs["effects"]["cue"] == CueByte.SWEEP
        assert frame_zones is zones and kwargs["zone_cell_levels"] is levels
        assert kwargs["motion_sources"]
        return render(frame_zones, **kwargs)

    monkeypatch.setattr(engine, "session_lock", ObservedLock())
    monkeypatch.setattr(engine, "tick", paused_tick)
    monkeypatch.setattr(bridge.mapper, "render", check_inputs)
    with ThreadPoolExecutor(max_workers=2) as workers:
        frame = workers.submit(bridge.render_frame)
        assert tick_started.wait(2)
        reset = workers.submit(reset_session)
        try:
            assert reset_waiting.wait(2)
            assert engine.session == 0
        finally:
            resume_tick.set()
        frame.result()
        reset.result()
    assert engine.get_effects()["session"] == 1
    assert engine.zones is not zones and not engine.motion_sources


def test_standalone_strobe_stop_only_clears_local_strobe():
    server, tracker, engine, _ = _server()
    assert server._handle_test_action({"action": "strobe", "level": "fast"})[0] == 200
    for _ in range(2):
        assert server._handle_test_action({"action": "stop"}) == (200, "Stopped")
    assert engine.strobes == [StrobeSpeed.FAST, StrobeSpeed.OFF]
    assert engine.cues == []
    assert not tracker.test_active


def test_sender_reclaims_standalone_strobe_even_after_connection_expires():
    server, tracker, engine, _ = _server()
    protocol = YARGProtocol(engine, tracker, _Power())
    protocol.bind_test_controls(server)
    packet = build_packet(cue=CueByte.CHORUS, strobe=StrobeSpeed.SLOW)
    protocol.datagram_received(packet, ())
    tracker._last_packet_time = 0
    server._handle_test_action({"action": "strobe", "level": "fast"})
    protocol.datagram_received(packet, ())
    tracker._last_packet_time = 0
    server._handle_test_action({"action": "stop"})
    assert engine.strobes[-1] == StrobeSpeed.SLOW
    assert engine.cues[-1] == CueByte.CHORUS


def test_first_valid_packet_takes_over_once_before_dispatch(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, tracker, engine, _ = _server()
        protocol = YARGProtocol(engine, tracker, _Power())
        protocol.bind_test_controls(server)
        packet = build_packet(cue=CueByte.CHORUS, strobe=StrobeSpeed.FAST, bpm=160)
        protocol.datagram_received(packet, ())
        tracker._last_packet_time = 0
        assert server._handle_test_action({"action": "pattern", "pattern": PATTERN})[0] == 200
        await _spin()
        protocol.datagram_received(b"bad", ())
        assert tracker.test_active and not tracker.connected
        assert tracker.packets_received == 1
        engine.cues.clear()
        engine.strobes.clear()
        engine.beats.clear()
        protocol.datagram_received(packet, ())
        assert not tracker.test_active and tracker.test_ended == "yarg"
        assert tracker.packets_received == 2
        assert server._beat_task is None
        await _spin(10)
        for _ in range(2):
            assert server._handle_test_action({"action": "stop"}) == (200, "Stopped")
        assert tracker.test_ended == "yarg"
        assert tracker.current_cue == CueByte.CHORUS
        assert engine.cues == [CueByte.NO_CUE, CueByte.CHORUS]
        assert engine.strobes == [StrobeSpeed.OFF, StrobeSpeed.FAST]
        assert len(engine.beats) == 1 and engine.bpm == 160

    asyncio.run(run())


def test_a_running_pattern_ends_when_yarg_connects(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        calls = []
        server, tracker, engine, _clock = _server(
            on_yarg_takeover=lambda: calls.append("takeover"))
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        await _spin()
        cues_before = list(engine.cues)

        _yarg_connects(tracker)
        await _spin()
        assert not tracker.test_active
        assert tracker.test_ended == "yarg"
        assert calls == ["takeover"]
        # A notification-only callback still gets a clean engine.
        assert engine.cues == cues_before + [CueByte.NO_CUE]

        before = len(engine.beats)
        await _spin(10)
        assert len(engine.beats) == before

    asyncio.run(run())


def test_polling_fallback_rearms_the_next_packet_without_the_hook(monkeypatch):
    """Legacy callers can receive YARG's first datagrams before the test notices."""
    async def run():
        _fast_beats(monkeypatch)
        tracker = StatusTracker()
        engine = _Engine()
        protocol = YARGProtocol(engine, tracker, _Power())
        server = StatusServer(tracker, engine=engine,
                              on_yarg_takeover=protocol.release_latched_state)
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        await _spin()

        # YARG's cue reached the engine and the change detector before the
        # beat loop's next check.
        protocol._last_cue = CueByte.DEFAULT
        engine.cues.append(CueByte.DEFAULT)
        _yarg_connects(tracker)
        await _spin()

        assert not tracker.test_active
        assert engine.cues[-1] == CueByte.NO_CUE
        # The detector no longer matches, so YARG's next datagram re-sends it.
        assert protocol._last_cue == -1

    asyncio.run(run())


def test_without_a_takeover_callback_the_engine_is_still_cleared(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, tracker, engine, _clock = _server()
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        await _spin()
        _yarg_connects(tracker)
        await _spin()
        assert tracker.test_ended == "yarg"
        assert engine.cues[-1] == CueByte.NO_CUE

    asyncio.run(run())


# ── keyframes ───────────────────────────────────────────────────────────


def test_keyframes_fire_without_a_power_manager(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        server, _tracker, engine, _clock = _server()
        assert server.wled_power is None
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        await _spin(12)
        server._handle_test_action({"action": "stop"})
        assert engine.keyframes and set(engine.keyframes) == {KeyframeByte.NEXT}

    asyncio.run(run())


def test_each_beat_counts_as_activity_for_the_power_manager(monkeypatch):
    async def run():
        _fast_beats(monkeypatch)
        power = _Power()
        server, _tracker, engine, _clock = _server(wled_power=power)
        server._handle_test_action({"action": "pattern", "pattern": PATTERN})
        await _spin(8)
        server._handle_test_action({"action": "stop"})
        assert power.ticks >= len(engine.beats) > 0

    asyncio.run(run())


# ── dashboard ───────────────────────────────────────────────────────────


def test_the_dashboard_shows_a_refusal_and_an_automatic_stop():
    html = status_server.STATUS_HTML
    assert 'id="test-note"' in html
    assert "d.test_ended" in html
    assert "j.message" in html
