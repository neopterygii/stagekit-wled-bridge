"""Band rehearsal on Beat check's virtual clock and real control path."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from main import WLEDPowerManager
from protocol.yarg_packet import BeatByte, CueByte, StrobeSpeed
from replay.player import ReplayBridge
from settings import DEFAULT_IDLE
from test_beat_check import Rig
from test_sender import build_packet


class BandRig(Rig):
    def action(self, action, **fields):
        return self.server._handle_test_action(dict(action=action, **fields))[0]

    def start(self):
        assert self.action("band_check") == 200
        return self.server._beat_task

    def attach_replay(self, monkeypatch):
        bridge = ReplayBridge(start_time=self.now)
        monkeypatch.setattr(bridge.engine, "_clock", self.clock)
        self.server.engine = self.engine = bridge.engine
        self.engine.on_beat = Mock(wraps=self.engine.on_beat)
        self.server.tracker = self.tracker = bridge.tracker
        self.tracker.render_thread = bridge.render
        monkeypatch.setattr(bridge.render, "is_alive", lambda: True)
        self.tracker._last_frame_sent = True
        bridge.protocol.bind_test_controls(self.server)
        return bridge

    async def reach(self, count):
        for _ in range(180):
            if len(self.beats) == count:
                return
            await self.step()
        pytest.fail(f"expected {count} beats, got {len(self.beats)}")

    async def finish(self):
        for _ in range(180):
            await self.step()
            if not self.tracker.test_active:
                return
        pytest.fail("check still active")


def test_six_turns_on_the_test_feed(monkeypatch):
    async def run():
        r = BandRig(monkeypatch)
        monkeypatch.setattr("timing_feed.time", SimpleNamespace(monotonic=r.clock))
        monkeypatch.setattr("status_server.time", SimpleNamespace(monotonic=r.clock))
        parts = ("drums", "guitar", "bass", "keys", "vocals", "drums_vocals")
        cameras = (11, 7, 16, 23, 20, 27)
        spots = (4, 1, 2, 16, 8, 12)
        r.engine.on_camera_cut = Mock(wraps=r.engine.on_camera_cut)
        r.engine.on_cue = Mock(wraps=r.engine.on_cue)
        r.engine.on_notes = Mock(wraps=r.engine.on_notes)
        r.engine.on_vocals = Mock(wraps=r.engine.on_vocals)
        assert "band_check" not in r.tracker.snapshot()
        assert "band_check_supported" not in r.tracker.game_state()
        r.power.output_enabled = False
        task = r.start()
        await r.step()
        starting = r.tracker.snapshot()
        assert starting["band_check_supported"] is True
        assert starting["test_active"] and starting["test_pattern"] == "band_check"
        assert starting["band_check"] == {"phase": "starting", "turn": None, "part": None}
        assert "beat_check" not in starting
        assert r.tracker.current_cue == CueByte.NO_CUE and not r.beats
        r.power.output_enabled = True
        await r.step(2)
        origin = r.now + 0.25 + 0.137 + 2 / 40
        events = {}
        for i in range(24):
            await r.reach(i + 1)
            turn, edge = divmod(i, 4)
            at, beat, cue = r.beats[i]
            assert at == pytest.approx(origin + i / 2)
            assert beat == (BeatByte.MEASURE if edge == 0 else BeatByte.STRONG)
            assert cue == CueByte.VERSE
            assert r.tracker.snapshot()["band_check"] == {
                "phase": "running", "turn": turn + 1, "part": parts[turn]}
            assert r.engine.on_camera_cut.call_count == turn + 1
            assert r.tracker.camera_subject == cameras[turn]
            fx = r.engine.get_effects()
            assert fx["cue"] == CueByte.VERSE and fx["bpm"] == 120
            assert fx["camera"][0] == cameras[turn] and fx["camera"][2] == 0
            assert fx["performers"] == spots[turn]
            notes = [int(edge == 2 and spots[turn] & bit != 0) for bit in (1, 2, 4, 16)]
            assert [int(level > 0) for level in fx["note_accents"]] == notes
            voice = 60 if edge == 2 and turn >= 4 else 0
            assert fx["vocal_notes"] == [voice, 0, 0, 0]
            changes = turn * 2 + (0, 0, 1, 2)[edge]
            assert r.engine.on_notes.call_count == r.engine.on_vocals.call_count == changes
            if edge in (2, 3):
                assert r.engine.on_notes.call_args == call(*notes)
                assert r.engine.on_vocals.call_args == call(voice, 0, 0, 0)
            feed = r.tracker.timing.snapshot(r.now)
            assert feed["source"] == "test" and feed["game_beat_seq"] == 0
            events.update({row[0]: row[1:] for row in feed["events"]})
        await r.finish()
        await task
        assert r.now == pytest.approx(origin + 12)
        assert len(r.beats) == 24 and r.power.on_test_activity.call_count == 25
        assert r.engine.on_camera_cut.call_args_list == [call(c, 0) for c in cameras]
        assert r.engine.on_cue.call_args_list == [call(CueByte.VERSE)]
        assert r.engine.on_keyframe.call_count == 0 and r.engine.strobe_byte == StrobeSpeed.OFF
        bar = ["measure", "strong", "strong", "strong"]
        assert [row[1] for row in events.values()] == ["cue"] + bar * 6
        snap = r.tracker.snapshot()
        assert snap["packets_received"] == 0 and not snap["connected"]
        assert snap["test_ended"] == "band_complete" and not snap["test_active"]
        assert "band_check" not in snap and snap["test_pattern"] == ""
        assert r.tracker.camera_subject == 0 and r.tracker.current_cue == CueByte.NO_CUE
        assert r.engine.session == 2 and not any(r.engine.get_effects()["vocal_notes"])
    asyncio.run(run())


@pytest.mark.parametrize("fault", ["late_start", "timeout", "lost", "stall", "cancel"])
def test_unavailable_without_catch_up(monkeypatch, fault):
    async def run():
        r = BandRig(monkeypatch)
        task = r.start()
        if fault == "cancel":
            task.cancel()
            await r.step()
            await r.step()
            assert task.cancelled()
        elif fault == "late_start":
            await r.step(5.01)
        elif fault == "timeout":
            r.power.output_enabled = False
            await r.step()
            await r.step(5)
        else:
            await r.reach(3)
            if fault == "lost":
                r.tracker._last_frame_sent = False
            await r.step(0.8 if fault == "stall" else 0.01)
        assert task.done() and r.server._beat_task is None
        assert len(r.beats) == (3 if fault in ("lost", "stall") else 0)
        assert r.tracker.test_ended == "unavailable" and not r.tracker.test_active
        assert "band_check" not in r.tracker.snapshot()
        assert r.engine.session == 2 and r.engine.last_beat_at == 0
    asyncio.run(run())


@pytest.mark.parametrize("edge", [None, 0, *range(1, 25)])
def test_stop_then_immediate_rerun(monkeypatch, edge):
    async def run():
        r = BandRig(monkeypatch)
        old = r.start()
        if edge == 0:
            await r.step()
        elif edge:
            await r.reach(edge)
        assert r.action("stop") == 200
        assert not r.tracker.test_active and r.tracker.test_ended == ""
        assert "band_check" not in r.tracker.snapshot()
        assert r.engine.get_effects()["performers"] == 0
        assert not any(r.engine.get_effects()["vocal_notes"])
        r.beats.clear()
        new = r.start()
        await r.reach(1)
        assert old.done() and r.server._beat_task is new
        assert r.tracker.band_check["part"] == "drums"
        assert r.engine.session == 3
        assert r.action("stop") == 200
    asyncio.run(run())


@pytest.mark.parametrize("edge", [0, 23, 24, "complete"])
def test_identical_packet_lights_strip_again(monkeypatch, edge):
    async def run():
        r = BandRig(monkeypatch)
        bridge = r.attach_replay(monkeypatch)
        packet = build_packet(cue=CueByte.VERSE, camera_subject=27, beat=BeatByte.STRONG, drum_notes=1)
        bridge.feed(packet)
        assert r.action("band_check") == 409 and r.engine.session == 0
        r.tracker._last_packet_time = 0
        task = r.start()
        await r.step()
        await r.step(0.2)
        if edge == "complete":
            await r.finish()
            assert r.tracker.test_ended == "band_complete"
        elif edge:
            await r.reach(edge)
        bridge.advance_to(r.now)
        bridge.render_frame()
        if edge == 24:
            r.now = r.beats[0][0] + 12  # Packet and final deadline in the same loop turn.
        bridge.feed(packet)
        assert r.tracker.test_ended == ("band_complete" if edge == "complete" else "yarg")
        assert not r.tracker.test_active and r.server._beat_task is None
        assert r.engine.session == 2 and r.tracker.camera_subject == 27
        assert r.engine.get_effects()["note_accents"][2] > 0
        assert not any(r.engine.get_effects()["vocal_notes"])
        await r.step(1)
        bridge.advance_to(r.now)
        assert task.done() and r.tracker.current_cue == CueByte.VERSE
        assert any(bridge.render_frame())
    asyncio.run(run())


def test_menu_packet_before_first_tick_owns_the_next_frame(monkeypatch):
    async def run():
        r = BandRig(monkeypatch)
        old = r.start()
        r.protocol.datagram_received(build_packet(cue=CueByte.MENU), ())
        assert r.tracker.test_ended == "yarg" and r.server._beat_task is None
        await r.step()
        await r.step()
        assert old.cancelled() and r.engine.session == 2
        assert r.tracker.current_cue == r.engine.get_effects()["cue"] == CueByte.MENU
    asyncio.run(run())


def test_zero_grace_releases_live_output(monkeypatch):
    async def run():
        r = BandRig(monkeypatch)
        settings = SimpleNamespace(idle_grace_seconds=0, idle=dict(DEFAULT_IDLE, grace_seconds=0))

        async def inline(fn, *args):
            return fn(*args)

        monkeypatch.setattr(asyncio, "to_thread", inline)
        api = Mock()
        api.assert_live_baseline = Mock(return_value=True)
        api.is_on.return_value = True
        power = WLEDPowerManager(api, idle_timeout=0, settings=settings)
        power.on_release = r.protocol.release_latched_state
        r.server.wled_power = power
        task = r.start()
        await power._process_pending_power()
        await r.reach(1)
        power._wait_tick = AsyncMock(side_effect=[None, asyncio.CancelledError])
        with pytest.raises(asyncio.CancelledError):
            await power._watchdog_run()
        await r.step()
        assert task.done() and r.tracker.test_ended == "unavailable"
        assert not power.output_enabled and api.apply_idle_look.called
    asyncio.run(run())


def test_disabled_accents_leave_verse_and_settings_alone(monkeypatch):
    async def run():
        r = BandRig(monkeypatch)
        bridge = r.attach_replay(monkeypatch)
        settings = r.server.settings = bridge.settings
        for name in ("note_accents", "vocal_ribbon", "performer_bias", "camera_cut"):
            assert settings.set_effect(name, False)
        before = settings.snapshot()
        monkeypatch.setattr(settings, "_save", Mock(side_effect=AssertionError("unexpected write")))
        r.start()
        await r.reach(23)
        fx = settings.apply_effect_toggles(r.engine.get_effects())
        assert fx["cue"] == CueByte.VERSE
        assert fx["camera"] is None and fx["performers"] == 0
        assert fx["note_accents"] is None and fx["vocal_notes"] is None
        bridge.advance_to(r.now)
        assert any(bridge.render_frame())
        await r.finish()
        assert r.tracker.test_ended == "band_complete" and settings.snapshot() == before
    asyncio.run(run())


def test_exclusion_and_live_edits(monkeypatch):
    async def run():
        r = BandRig(monkeypatch)
        assert r.action("pattern", pattern="verse") == 200
        assert r.action("band_check") == 409
        assert r.action("stop") == 200
        assert r.action("strobe", level="fast") == 200
        assert r.action("band_check") == 409
        assert r.engine.strobe_byte == StrobeSpeed.FAST
        assert r.action("stop") == 200
        session = r.engine.session
        r.settings.effect_enabled = lambda key: True
        assert r.action("band_check") == 409
        r.settings.effect_enabled = lambda key: False
        r.tracker.render_thread.calibrating = True
        assert r.action("band_check") == 409
        assert r.engine.session == session
        r.tracker.render_thread.calibrating = False
        assert r.action("beat_check") == 200
        owner = r.server._beat_task
        assert r.action("band_check") == 409 and r.server._beat_task is owner
        assert r.action("stop") == 200
        owner = r.start()
        for action in ("beat_check", "band_check", "pattern", "strobe", "bpm"):
            assert r.action(action, pattern="verse", bpm=85) == 409
        r.settings.set_effect = Mock(return_value=True)
        look = {"brightness": 90, "effects": {"band_layout": True}}
        r.settings.brightness = 130
        mixed = {"brightness": 90, "effects": {"band_layout": True, "calibration": True}}
        assert r.server._handle_settings_action(mixed)[0] == 409
        assert r.settings.brightness == 130 and not r.settings.set_effect.called
        assert r.server._handle_settings_action(look)[0] == 200
        r.settings.set_effect.assert_called_once_with("band_layout", True)
        assert r.settings.brightness == 90 and r.server._beat_task is owner
        await r.finish()
        assert r.tracker.test_ended == "band_complete"
    asyncio.run(run())
