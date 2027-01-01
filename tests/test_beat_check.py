"""Guided test through the real server task, with no real sleeps or output."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from effects.cue_engine import CueEngine
from main import WLEDPowerManager, YARGProtocol
from protocol.yarg_packet import BeatByte, CueByte, StrobeSpeed
from settings import DEFAULT_IDLE
from status_server import StatusServer, StatusTracker
from test_sender import build_packet


class Rig:
    def __init__(self, monkeypatch):
        self.now = 100.0
        self.sleep = asyncio.sleep
        self.delay = None

        async def wait(delay):
            assert 0 < delay <= 0.1
            self.delay = delay
            await self.sleep(0)

        monkeypatch.setattr(asyncio, "sleep", wait)
        self.engine = CueEngine(clock=self.clock)
        self.tracker = StatusTracker()
        self.tracker.render_thread = SimpleNamespace(failed=False, calibrating=False, is_alive=lambda: True,
                                                     render_stats=dict, preview_snapshot=lambda: None)
        self.tracker._last_frame_sent = True
        self.power = SimpleNamespace(output_enabled=True, on_test_activity=Mock(), on_activity=Mock())
        self.settings = SimpleNamespace(effect_enabled=lambda key: False, output_delay_ms=137,
                                        fade_seconds_for_cue=lambda cue: 0.25, fps=40)
        self.server = StatusServer(self.tracker, engine=self.engine, wled_power=self.power,
                                   settings=self.settings, clock=self.clock)
        self.protocol = YARGProtocol(self.engine, self.tracker, self.power)
        self.protocol.bind_test_controls(self.server)
        self.beats = []
        self.engine.on_beat = Mock(wraps=self.engine.on_beat)
        self.engine.on_keyframe = Mock(wraps=self.engine.on_keyframe)

    def clock(self):
        return self.now

    def start(self):
        assert self.server._handle_test_action({"action": "beat_check"})[0] == 200
        assert self.tracker.test_active
        assert self.tracker.beat_check == {"phase": "starting", "cue": "Warm Automatic", "beat": None}
        return self.server._beat_task

    async def step(self, advance=None):
        if advance is not None:
            self.now += advance
        elif self.delay is not None:
            self.now += self.delay
        self.delay = None
        before = self.engine.on_beat.call_count
        await self.sleep(0)
        if self.engine.on_beat.call_count != before:
            assert self.engine.on_beat.call_count == before + 1
            self.beats.append((self.now, self.engine.on_beat.call_args.args[0], self.tracker.current_cue))
            assert self.engine.last_beat_at == self.now

    async def launch(self):
        self.start()
        for _ in range(60):
            await self.step()
            if self.beats:
                return
        pytest.fail("no first beat")


def test_sequence_and_output_delay(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        assert r.tracker.snapshot()["beat_check_supported"] is True
        assert "beat_check" not in r.tracker.snapshot()
        assert "beat_check_supported" not in r.tracker.game_state()
        r.power.output_enabled = False
        task = r.start()
        await r.step()
        assert r.power.on_test_activity.called and not r.beats
        r.power.output_enabled = True
        await r.step(2)
        starting = r.tracker.snapshot()
        for _ in range(180):
            await r.step()
            if not r.tracker.test_active:
                break
            if r.beats:
                assert r.tracker.beat_check["beat"] == len(r.beats)
                assert r.tracker.beat_check["phase"] == "running"
        assert task.done()
        await task
        assert starting["beat_check"]["beat"] is None
        assert r.tracker.test_ended == "complete"
        assert r.tracker.snapshot()["test_ended_age_s"] is not None
        assert "beat_check" not in r.tracker.snapshot()
        assert r.tracker.current_cue == CueByte.NO_CUE
        assert r.engine.last_beat_at == 0
        first = r.beats[0][0]
        assert first >= 102.387
        assert r.now == pytest.approx(first + 12)
        assert len(r.beats) == 24
        cues = [CueByte.WARM_AUTOMATIC, CueByte.COOL_AUTOMATIC, CueByte.SWEEP]
        for i, (at, value, cue) in enumerate(r.beats):
            assert at == pytest.approx(first + i / 2)
            assert value == (BeatByte.MEASURE if i % 4 == 0 else BeatByte.STRONG)
            assert cue == cues[i // 8]
        assert r.power.on_test_activity.call_count == 25
        assert r.settings.output_delay_ms == 137
        assert r.engine.on_keyframe.call_count == 0
        assert r.engine.strobe_byte == StrobeSpeed.OFF
    asyncio.run(run())


@pytest.mark.parametrize("fault", ["never", "closed", "renderer", "stall", "cancel"])
def test_ends_without_an_extra_beat(monkeypatch, fault):
    async def run():
        r = Rig(monkeypatch)
        if fault == "never":
            r.power.output_enabled = False
            task = r.start()
            await r.step()
            await r.step(5)
            assert not r.beats
        else:
            await r.launch()
            task = r.server._beat_task
            if fault == "renderer":
                r.tracker.render_thread.failed = True
            elif fault == "cancel":
                task.cancel()
            elif fault != "stall":
                r.power.output_enabled = False
            await r.step(1 if fault == "stall" else 0.1)
            assert len(r.beats) == 1
        assert task.done()
        assert not r.tracker.test_active
        assert r.tracker.test_ended == "unavailable"
        assert r.tracker.snapshot()["test_ended_age_s"] is not None
        assert r.server._beat_task is None
        assert r.engine.last_beat_at == 0
    asyncio.run(run())


def test_stop_then_restart_discards_old_completion(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        await r.launch()
        old = r.server._beat_task
        assert r.server._handle_test_action({"action": "stop"})[0] == 200
        assert not r.tracker.test_active and r.engine.last_beat_at == 0
        new = r.start()
        await r.step()
        assert old.done() and r.server._beat_task is new
        assert r.tracker.test_active and len(r.beats) == 1
        r.server._handle_test_action({"action": "stop"})
    asyncio.run(run())


@pytest.mark.parametrize("edge", [None, 0, 1, 2, 9, 17, 24])
def test_same_packet_reclaims_every_gate(monkeypatch, edge):
    async def run():
        r = Rig(monkeypatch)
        packet = build_packet(cue=CueByte.CHORUS, camera_subject=2, beat=BeatByte.STRONG)
        r.protocol.datagram_received(packet, ())
        r.tracker._last_packet_time = 0
        r.engine.on_paused(True)
        r.engine.on_bonus()
        r.engine.bpm = 190
        r.start()
        if edge == 0:
            await r.step()
            await r.step(0.2)
        elif edge is not None:
            for _ in range(160):
                await r.step()
                if len(r.beats) == edge:
                    break
            assert len(r.beats) == edge
            assert not r.engine.paused and r.engine.bpm == 120
            r.now += 0.010
        assert r.tracker.test_active
        r.engine.on_beat.reset_mock()
        r.engine.on_camera_cut = Mock(wraps=r.engine.on_camera_cut)
        r.engine.on_venue_size = Mock(wraps=r.engine.on_venue_size)
        r.engine.on_cue = Mock(wraps=r.engine.on_cue)
        r.protocol.datagram_received(packet, ())
        assert r.tracker.test_ended == "yarg"
        assert r.engine.last_beat_at == r.now
        assert r.engine._beat_count == 1
        assert r.tracker.current_cue == CueByte.CHORUS
        assert r.engine._camera_subject == 2
        assert r.engine._venue_size == 1
        assert r.engine.on_camera_cut.call_args_list.count(call(2, 0)) == 1
        assert r.engine.on_venue_size.call_args_list.count(call(1)) == 1
        assert r.engine.on_cue.call_args_list.count(call(CueByte.CHORUS)) == 1
        assert r.engine.on_beat.call_count == 1
        await r.step(1)
        assert r.engine.on_beat.call_count == 1
    asyncio.run(run())


def test_conflicts_before_any_settings_write(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        r.settings.effect_enabled = lambda key: True
        assert r.server._handle_test_action({"action": "beat_check"})[0] == 409
        r.settings.effect_enabled = lambda key: False
        r.start()
        for action in ["pattern", "strobe", "bpm", "beat_check"]:
            assert r.server._handle_test_action({"action": action, "pattern": "verse"})[0] == 409
        assert r.server._handle_settings_action({"brightness": 1, "effects": {"calibration": True}})[0] == 409
        assert r.server._handle_test_action({"action": "stop"})[0] == 200
    asyncio.run(run())


def test_zero_grace_watchdog_retains_idle_ownership(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        settings = SimpleNamespace(idle_grace_seconds=0, idle=dict(DEFAULT_IDLE, grace_seconds=0))

        async def inline(call, *args):
            return call(*args)

        monkeypatch.setattr(asyncio, "to_thread", inline)
        api = Mock()
        api.assert_live_baseline = Mock(return_value=True)
        api.is_on.return_value = True
        manager = WLEDPowerManager(api, idle_timeout=0, settings=settings)
        manager.on_release = r.protocol.release_latched_state
        r.server.wled_power = manager
        task = r.start()
        await manager._process_pending_power()
        assert manager.output_enabled
        for _ in range(10):
            await r.step()
            if r.beats:
                break
        assert len(r.beats) == 1

        ticks = 0

        async def one_tick(seconds):
            nonlocal ticks
            ticks += 1
            if ticks == 2:
                raise asyncio.CancelledError

        manager._wait_tick = one_tick
        with pytest.raises(asyncio.CancelledError):
            await manager._watchdog_run()
        assert not manager.output_enabled
        await r.step()
        assert task.done() and r.tracker.test_ended == "unavailable"
        assert len(r.beats) == 1 and manager._grace_seconds() == 0
        assert api.apply_idle_look.called
    asyncio.run(run())


def test_cancellation_before_task_enters(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        task = r.start()
        task.cancel()
        await r.sleep(0)
        await r.sleep(0)
        assert task.cancelled() and not r.tracker.test_active
        assert r.server._beat_task is None and not r.beats
    asyncio.run(run())


def test_late_check_cancellation_cannot_clear_a_returning_packet(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        packet = build_packet(cue=CueByte.VERSE, beat=BeatByte.STRONG,
                              camera_subject=2, strobe=StrobeSpeed.SLOW)
        r.protocol.datagram_received(packet, ())
        r.tracker._last_packet_time = 0
        old = r.start()
        r.server._handle_test_action({"action": "stop"})
        r.server._handle_test_action({"action": "pattern", "pattern": "sweep"})
        r.protocol.datagram_received(packet, ())
        await r.sleep(0)
        await r.sleep(0)
        assert old.cancelled() and r.server._beat_task is None
        assert r.engine.session == 4 and r.tracker.test_ended == "yarg"
        assert r.tracker.current_cue == r.engine.get_effects()["cue"] == CueByte.VERSE
        assert r.engine.last_beat_at == r.now and r.engine._beat_count == 1
        assert r.engine.strobe_byte == StrobeSpeed.SLOW
        assert r.tracker.camera_subject == 2
    asyncio.run(run())


def test_neutral_launch_repeats_after_paused_input(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        await r.launch()
        r.engine.tick(r.now)
        first = r.engine.get_effects()
        motion = r.engine.motion_sources
        r.server._handle_test_action({"action": "stop"})
        packet = build_packet(cue=CueByte.CHORUS, bpm=181, camera_subject=2,
                              beat=BeatByte.STRONG, drum_notes=7)
        r.protocol.datagram_received(packet, ())
        r.engine.on_bonus()
        r.engine.on_keyframe(2)
        r.engine.on_paused(True)
        r.engine.on_star_power(True, 1, 0.8, 2)
        r.engine.on_fog(True)
        r.engine.on_performers(3, 3)
        r.engine.on_strobe(StrobeSpeed.FAST)
        r.tracker._last_packet_time = 0
        r.now += 10
        r.beats.clear()
        await r.launch()
        r.engine.tick(r.now)
        second = r.engine.get_effects()
        assert motion and r.engine.motion_sources == motion
        for effects in (first, second):
            effects.pop("cue_change_at")
        assert first.pop("session") == 1
        assert second.pop("session") == 3
        assert second == first
        r.server._handle_test_action({"action": "stop"})
        assert r.engine.last_beat_at == 0
        assert not r.engine.motion_sources
    asyncio.run(run())


def test_small_jitter_does_not_shift_the_next_deadline(monkeypatch):
    async def run():
        r = Rig(monkeypatch)
        await r.launch()
        origin = r.now
        await r.step(0.57)
        assert len(r.beats) == 2
        for _ in range(6):
            await r.step()
            if len(r.beats) == 3:
                break
        assert r.beats[2][0] == pytest.approx(origin + 1)
        assert r.engine._beat_count == 3
        r.server._handle_test_action({"action": "stop"})
    asyncio.run(run())


def test_accepted_test_events_reach_the_timing_feed(monkeypatch):
    """The page names cues and draws beats from this feed, tests included."""
    async def run():
        r = Rig(monkeypatch)
        monkeypatch.setattr("timing_feed.time", SimpleNamespace(monotonic=r.clock))
        r.start()
        rows = {}
        for _ in range(240):
            await r.step()
            feed = r.tracker.timing.snapshot(r.now)
            rows.update({row[0]: row for row in feed["events"]})
            if not r.tracker.test_active:
                break
            assert feed["source"] == "test"
        events = [rows[seq] for seq in sorted(rows)]
        beats = [row for row in events if row[2] != "cue"]
        assert [row[2] for row in beats] == ["measure", "strong", "strong", "strong"] * 6
        assert [row[1] for row in beats] == [round(at * 1000) for at, _, _ in r.beats]
        assert [row[3] for row in events if row[2] == "cue"] == [
            CueByte.WARM_AUTOMATIC, CueByte.COOL_AUTOMATIC, CueByte.SWEEP]
        # Each cue comes just before the beat it starts on.
        assert [events[i + 1][1:3] for i, row in enumerate(events) if row[2] == "cue"] == [
            [beats[n][1], "measure"] for n in (0, 8, 16)]
        assert feed["game_beat_seq"] == 0

        # The older test patterns report their cue changes too.
        r.now += 5
        for pattern in ("verse", "chorus"):
            assert r.server._handle_test_action({"action": "pattern", "pattern": pattern})[0] == 200
        feed = r.tracker.timing.snapshot(r.now)
        assert [row[3] for row in feed["events"] if row[2] == "cue"] == [CueByte.VERSE, CueByte.CHORUS]
        r.server._handle_test_action({"action": "stop"})
        await r.sleep(0)
    asyncio.run(run())
