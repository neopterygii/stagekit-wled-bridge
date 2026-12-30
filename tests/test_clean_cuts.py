"""Game → dashboard → game and chart cuts, through the offline packet and DDP paths."""

import asyncio
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
import replay.player
import status_server
import timing_feed
from config import LED_COUNT
from protocol.yarg_packet import (
    BeatByte, CueByte as C, KeyframeByte, PostProcessing, SongSectionByte, StrobeSpeed,
)
from replay.player import ReplayBridge
from status_server import StatusServer
from test_sender import build_packet


def packet(cue, *, paused=False, voice=0, harmony=0, bonus=False, grade=0,
           fog=False, section=0, beat=BeatByte.WEAK, **fields):
    data = bytearray(build_packet(cue=cue, beat=beat, fog_remaining_cs=0, **fields))
    data[6:8] = bytes((2, 2 if paused else 1))  # Gameplay, paused / playing
    data[13] = section
    struct.pack_into("<ff", data, 18, voice, harmony)
    data[35:37] = bytes((grade, fog))
    data[42] = int(bonus)  # v5 inserts the fog timer before the one-shots.
    return bytes(data)


class Show:
    """Half-open runs in ms. Packets win ties with the 40 fps renderer."""

    def __init__(self, monkeypatch, **options):
        b = self.bridge = ReplayBridge(start_time=1000, **options)
        clock = SimpleNamespace(monotonic=lambda: b.now)
        for module in (main, status_server, timing_feed):
            monkeypatch.setattr(module, "time", clock)
        b.tracker.render_thread = b.render
        b.tracker.subscribe()
        self.server = StatusServer(b.tracker, engine=b.engine, settings=b.settings,
                                   clock=clock.monotonic)
        b.protocol.bind_test_controls(self.server)
        # Exercise immediate commands without scheduling real-time test beats.
        monkeypatch.setattr(self.server, "_start_test_beats", lambda bpm: None)
        self.ms = 0

    def run(self, duration, data=None, *, jitter=False):
        b = self.bridge
        first = len(b.sink.frames)
        end = self.ms + duration
        frame = (self.ms + 24) // 25 * 25
        arrival = self.ms if data is not None else end
        while min(frame, arrival) < end:
            b.advance_to(1000 + min(frame, arrival) / 1000)
            if arrival <= frame:
                b.feed(data)
                arrival += (12, 7, 11)[b.packets_fed % 3] if jitter else 10
            else:
                b.render_frame()
                frame += 25
        self.ms = end
        b.advance_to(1000 + end / 1000)
        return b.sink.frames[first:]

    def status(self):
        return self.bridge.tracker.snapshot(settings=self.bridge.settings)

    def action(self, action, **fields):
        code, message = self.server._handle_test_action(dict(action=action, **fields))
        assert code == 200, message

    def layer(self, name):
        preview = self.status()["preview"]
        return next(row for row in preview["layers"] if row["name"] == name)


@pytest.fixture
def show(monkeypatch):
    return Show(monkeypatch)


def test_stop_then_same_verse(show):
    assert any(show.run(500, packet(C.VERSE))[-1])
    show.run(3300)
    show.action("pattern", pattern="sweep")
    assert any(show.run(1000)[-1])
    show.action("stop")
    show.run(1000)
    frames = show.run(3025, packet(C.VERSE))
    status = show.status()
    assert status["game_state"]["cue"]["id"] == C.VERSE
    assert (status["cue_id"], any(frames[40]), any(frames[120])) == (C.VERSE, True, True)


@pytest.mark.parametrize("exit", ["stop", "timeout", "takeover", "idle-stop", "release"])
@pytest.mark.parametrize("cue", [C.VERSE, C.CHORUS], ids=["same", "different"])
def test_first_return_packet(show, exit, cue):
    assert any(show.run(400, packet(C.VERSE, camera_subject=11))[-1])
    show.run(3300)
    assert show.status()["cue_held"]
    if exit != "idle-stop":
        show.action("pattern", pattern="sweep")
        assert any(show.run(500)[-1])
        test = show.status()["stagekit"]["timing"]
        assert test["source"] == "test"
        assert test["events"][-1][2:] == ["cue", C.SWEEP]
    show.run(5)
    if exit == "timeout":
        show.server._end_test("timeout")
    elif exit != "takeover":
        show.action("stop")
        if exit == "release":
            show.bridge.protocol.release_latched_state()

    # No intervening render or neutral packet to re-arm an identical byte.
    show.run(8)
    receipt_ms = show.status()["stagekit"]["now_ms"]
    show.run(10, packet(cue, beat=BeatByte.MEASURE, camera_subject=11))
    snap = show.status()
    timing = snap["stagekit"]["timing"]
    assert snap["packets_received"] == 41
    assert snap["test_ended"] == {"timeout": "timeout", "takeover": "yarg"}.get(exit, "")
    assert snap["game_state"]["cue"]["id"] == snap["cue_id"] == cue
    assert snap["camera_subject_id"] == 11
    assert timing["source"] == "game"
    if exit != "idle-stop":
        assert timing["segment"] > test["segment"]
        assert timing["seq"] > test["seq"]
    expected = [["measure", None]]
    if exit != "idle-stop" or cue != C.VERSE:
        expected.insert(0, ["cue", cue])
    assert [row[2:] for row in timing["events"]] == expected
    assert {row[1] for row in timing["events"]} == {receipt_ms}
    returned = show.run(500, packet(cue, camera_subject=11), jitter=True)
    assert len(returned) == 20 and any(returned[-1])


def test_paused_song_does_not_freeze_sweep(show):
    assert any(show.run(500, packet(C.VERSE, paused=True))[-1])
    show.run(3300)
    show.action("pattern", pattern="sweep")
    frames = show.run(1000)
    assert any(frames[-1])
    assert len(set(frames[12:])) > 1
    assert not show.status()["paused"]


def test_voice_ends_with_test(show):
    assert any(show.run(500, packet(C.VERSE, voice=60))[-1])
    assert show.layer("vocal")["active"]
    show.run(3300)
    show.action("pattern", pattern="sweep")
    assert any(show.run(500)[-1])
    vocal_in_test = show.layer("vocal")
    show.action("stop")
    assert show.status()["cue_id"] == C.NO_CUE
    assert not any(show.run(500)[-1])
    assert not vocal_in_test["active"]


@pytest.mark.parametrize("grade", [PostProcessing.SEPIA_TONE, PostProcessing.MIRROR],
                         ids=["sepia", "mirror"])
def test_song_inputs_and_saved_mirror_across_test(monkeypatch, grade):
    held = packet(C.VERSE, grade=grade, fog=True,
                  star_power=[(220, True)], camera_subject=11, section=SongSectionByte.CHORUS,
                  beat=BeatByte.STRONG, keyframe=KeyframeByte.NEXT, bonus=True)
    show = Show(monkeypatch)
    assert show.bridge.settings.set_effect("mirror", True)
    assert any(show.run(500, held)[-1])
    before = show.status()
    assert before["stagekit"]["fog"] and before["sp_active"]
    assert set(before["stuck_inputs"]) == {"beat", "bonus_effect", "keyframe"}
    show.run(3300)
    show.action("pattern", pattern="sweep")
    sweep = show.run(600)
    during = show.status()
    show.action("stop")
    show.run(225)
    show.run(10, held)
    after = show.status()
    returned = show.run(400, held)

    # Same look, clock and pattern with no preceding game.
    clean = Show(monkeypatch)
    clean.bridge.settings.set_effect("mirror", True)
    clean.run(3800)
    clean.action("pattern", pattern="sweep")
    control = clean.run(600)
    assert any(sweep[-1]) and any(control[-1])
    assert during["settings"]["effects"]["mirror"] and after["settings"]["effects"]["mirror"]
    assert not during["stagekit"]["fog"] and not during["sp_active"]
    assert during["stuck_inputs"] == []
    # Compare after the 120 ms transition has finished.
    assert sweep[5:] == control[5:]
    assert after["stagekit"]["fog"] and after["sp_active"]
    assert after["camera_subject_id"] == 11 and after["song_section_id"] == SongSectionByte.CHORUS
    assert after["stuck_inputs"] == []
    assert any(returned[-1])
    assert [row[2] for row in after["stagekit"]["timing"]["events"]] == [
        "cue", "strong", "next"
    ]
    if grade == PostProcessing.SEPIA_TONE:
        frame = returned[-1]
        assert sum(frame[::3]) > sum(frame[1::3]) > sum(frame[2::3])


def test_takeover_rearms_stuck_edges_before_dispatch(show):
    stuck = packet(C.SILHOUETTES, bonus=True, beat=BeatByte.STRONG, keyframe=KeyframeByte.NEXT)
    assert any(show.run(500, stuck)[-1])
    assert len(show.status()["stuck_inputs"]) == 3
    show.run(3300)
    show.action("pattern", pattern="sweep")
    assert any(show.run(500)[-1])
    show.run(10, stuck)
    snap = show.status()
    assert snap["stuck_inputs"] == []
    assert [row[2:] for row in snap["stagekit"]["timing"]["events"]] == [
        ["cue", C.SILHOUETTES], ["strong", None], ["next", None]
    ]
    assert show.layer("bonus")["active"]
    assert any(show.run(300, packet(C.SILHOUETTES))[-1])


def test_sweep_starts_without_old_trails(monkeypatch):
    def sweep(previous):
        show = Show(monkeypatch)
        song = show.run(1000, packet(previous))
        show.run(3300)
        show.action("pattern", pattern="sweep")
        frames = show.run(500)
        assert any(song[-1]) and any(frames[-1])
        return frames[5:]

    # The same two moving heads should be visible once the fade completes.
    assert sweep(C.HARMONY) == sweep(C.SILHOUETTES)


@pytest.mark.parametrize("cue", [C.BLACKOUT_FAST, C.BLACKOUT_SLOW], ids=["fast", "slow"])
@pytest.mark.parametrize("source", ["moving", "fade", "paused", "strobe"])
def test_blackout_from_live_look(show, cue, source):
    # At 120 BPM the second half of the 125 ms Fast strobe period is blank.
    frames = show.run(500, packet(C.SWEEP))
    assert any(frames[-1]) and len(set(frames[-8:])) > 1
    if source == "fade":
        frames = show.run(50, packet(C.SILHOUETTES))
    elif source == "paused":
        frames = show.run(200, packet(C.SWEEP, paused=True))
    elif source == "strobe":
        frames = show.run(75, packet(C.SWEEP, strobe=StrobeSpeed.FAST))
    assert any(frames[-1])
    strobe = StrobeSpeed.FAST if source == "strobe" else StrobeSpeed.OFF
    cut = show.run(500, packet(cue, paused=source == "paused", strobe=strobe))
    assert len(cut) == 20 and show.status()["cue_id"] == cue
    assert not any(show.status()["zones_raw"])
    if source == "strobe":
        assert not any(cut[0])
    elif cue == C.BLACKOUT_SLOW:
        assert cut[0] == frames[-1]
        assert abs(max(cut[5]) - max(cut[0]) / 2) <= 1
        assert any(cut[9])
    settled = cut[10:] if cue == C.BLACKOUT_SLOW else cut
    assert not any(map(any, settled))
    # A strobe blank normally keeps the last visible fade source.
    # A completed blackout must replace it, even with frozen heads.
    back = show.run(300, packet(C.VERSE))
    assert not any(back[0])
    assert any(back[-1])


@pytest.mark.parametrize("cue", [C.BLACKOUT_FAST, C.BLACKOUT_SLOW], ids=["fast", "slow"])
def test_held_voice(show, cue):
    assert any(show.run(500, packet(C.SILHOUETTES, voice=60))[-1])
    assert any(show.layer("vocal")["rgb"])
    frames = show.run(525, packet(cue, voice=60))
    last = frames[-1]
    assert sum(any(last[i:i + 3]) for i in range(0, len(last), 3)) == 0
    assert not any(map(any, frames[10:] if cue == C.BLACKOUT_SLOW else frames))
    assert any(show.run(300, packet(C.VERSE, voice=60))[-1])
    assert any(show.layer("vocal")["rgb"])


@pytest.mark.parametrize("cue", [C.BLACKOUT_FAST, C.BLACKOUT_SLOW], ids=["fast", "slow"])
def test_bonus_in_darkness(show, cue):
    assert any(show.run(500, packet(C.SILHOUETTES))[-1])
    assert not any(show.run(500, packet(cue))[-1])
    burst = show.run(10, packet(cue, bonus=True))
    burst += show.run(490, packet(cue))
    assert (sum(map(any, burst)), max(map(max, burst))) == (0, 0)
    assert any(show.run(500, packet(C.VERSE))[-1])
    show.run(10, packet(C.VERSE, bonus=True))
    assert any(show.run(190, packet(C.VERSE))[-1])
    assert show.layer("bonus")["active"]


@pytest.mark.parametrize("cue", [C.BLACKOUT_FAST, C.BLACKOUT_SLOW], ids=["fast", "slow"])
def test_dark_target_layers(show, cue):
    assert any(show.run(500, packet(C.VERSE, voice=60))[-1])
    assert show.layer("vocal")["active"]
    show.run(200, packet(cue, voice=60, harmony=67))
    show.run(10, packet(cue, voice=60, harmony=67, bonus=True, drum_notes=1))
    show.run(15, packet(cue, voice=60, harmony=67))
    preview = show.status()["preview"]
    assert preview["sample_ms"] == 1_000_700
    wash = show.layer("wash")
    assert wash["active"] and wash["rgb"] and not any(wash["rgb"])
    assert [row["name"] for row in preview["layers"] if row["active"]] == ["wash"]
    assert bool(any(preview["strip"])) == (cue == C.BLACKOUT_SLOW)


@pytest.mark.parametrize("end", ["silence", "disable"])
def test_vocal_reading_clears(show, end):
    assert any(show.run(500, packet(C.VERSE, voice=60))[-1])
    assert any(show.layer("vocal")["rgb"])
    if end == "disable":
        assert show.bridge.settings.set_effect("vocal_ribbon", False)
    voice = 60 if end == "disable" else 0
    assert any(show.run(525, packet(C.VERSE, voice=voice))[-1])
    assert show.status()["preview"]["sample_ms"] == 1_001_000
    assert not show.layer("vocal")["active"]
    assert not any(show.layer("vocal")["rgb"])


def test_drum_and_camera_footprints(monkeypatch):
    def wash(**fields):
        show = Show(monkeypatch)
        assert any(show.run(1000, packet(C.SILHOUETTES))[-1])
        return show.run(50, packet(C.SILHOUETTES, **fields))[-1]

    reference = wash()

    def changed(frame):
        return {i // 3 for i in range(0, len(frame), 3)
                if frame[i:i + 3] != reference[i:i + 3]}

    drums = changed(wash(drum_notes=1))
    camera = changed(wash(camera_subject=11))
    assert drums and camera
    if LED_COUNT == 120:
        assert drums == set(range(58, 92))
        assert camera == set(range(26))
        assert drums.isdisjoint(camera)


@pytest.mark.parametrize("cue", [C.BLACKOUT_FAST, C.BLACKOUT_SLOW], ids=["fast", "slow"])
def test_blackout_consumes_bonus_until_new_edge(show, cue):
    assert any(show.run(500, packet(C.SILHOUETTES))[-1])
    show.run(10, packet(C.SILHOUETTES, bonus=True))
    assert show.layer("bonus")["active"]
    show.run(40, packet(C.SILHOUETTES))
    show.run(40, packet(cue))
    show.run(10, packet(cue, bonus=True))
    # Return before either burst would have expired. A held flag isn't a new hit.
    show.run(25, packet(C.VERSE, bonus=True))
    show.run(100, packet(C.VERSE))
    assert any(show.status()["preview"]["strip"])
    assert not show.layer("bonus")["active"]
    show.run(100, packet(C.VERSE))
    show.run(10, packet(C.VERSE, bonus=True))
    assert any(show.run(100, packet(C.VERSE))[-1])
    assert show.layer("bonus")["active"]


@pytest.mark.parametrize("cue", [C.BLACKOUT_FAST, C.BLACKOUT_SLOW], ids=["fast", "slow"])
def test_cut_shorter_than_one_frame(show, cue):
    assert any(show.run(510, packet(C.SILHOUETTES))[-1])
    assert show.run(10, packet(cue, bonus=True)) == []
    # Timing still sees the cut. Only the incoming Verse gets a frame.
    back = show.run(20, packet(C.VERSE, bonus=True))
    back += show.run(175, packet(C.VERSE), jitter=True)
    snap = show.status()
    assert [row[1:] for row in snap["stagekit"]["timing"]["events"]] == [
        [1_000_000, "cue", C.SILHOUETTES],
        [1_000_510, "cue", cue],
        [1_000_520, "cue", C.VERSE],
    ]
    assert len(back) == 8 and all(map(any, back))
    assert not show.layer("bonus")["active"]


def test_fast_interrupts_slow_and_slow_stays_dark(show):
    assert any(show.run(500, packet(C.SILHOUETTES))[-1])
    fading = show.run(125, packet(C.BLACKOUT_SLOW))
    assert 0 < max(fading[-1]) < max(fading[0])
    cut = show.run(100, packet(C.BLACKOUT_FAST))
    cut += show.run(300, packet(C.BLACKOUT_SLOW))
    assert len(cut) == 16 and not any(map(any, cut))
    assert any(show.run(300, packet(C.BLACKOUT_SPOTLIGHT))[-1])


def test_spotlight_and_no_cue_keep_their_own_looks(show):
    show.run(500, packet(C.BLACKOUT_SPOTLIGHT))
    spots = show.run(10, packet(C.BLACKOUT_SPOTLIGHT, beat=BeatByte.MEASURE))
    spots += show.run(490, packet(C.BLACKOUT_SPOTLIGHT))
    lit = [any(spots[-1][i:i + 3]) for i in range(0, len(spots[-1]), 3)]
    assert 0 < max(spots[-1]) < max(spots[0])
    if LED_COUNT == 120:
        assert sum(on and not prev for on, prev in zip(lit, [False] + lit)) == 3
    assert not any(show.run(300, packet(C.NO_CUE))[-1])
    assert any(show.run(300, packet(C.NO_CUE, voice=60))[-1])


def test_drum_hit_in_darkness_is_still_decaying_on_return(monkeypatch):
    def return_frame(note):
        show = Show(monkeypatch, cue_fade_ms=0)
        assert any(show.run(500, packet(C.SILHOUETTES))[-1])
        assert not any(show.run(300, packet(C.BLACKOUT_FAST))[-1])
        assert not any(show.run(10, packet(C.BLACKOUT_FAST, drum_notes=note))[0])
        frame = show.run(30, packet(C.SILHOUETTES))[-1]
        assert any(frame)
        return frame

    assert return_frame(1) != return_frame(0)


def test_delayed_fast_cut_keeps_queued_light(show):
    show.bridge.settings.output_delay_ms = 100
    assert any(show.run(500, packet(C.VERSE))[-1])
    frames = show.run(300, packet(C.BLACKOUT_FAST, voice=60))
    assert all(map(any, frames[:4]))
    assert not any(map(any, frames[4:]))


def test_strobe_blank_is_also_the_only_fast_frame(show):
    assert any(show.run(500, packet(C.SWEEP))[-1])
    assert any(show.run(75, packet(C.SWEEP, strobe=StrobeSpeed.FAST))[-1])
    cut = show.run(25, packet(C.BLACKOUT_FAST, strobe=StrobeSpeed.FAST))
    assert len(cut) == 1 and not any(cut[0])
    back = show.run(250, packet(C.VERSE))
    assert not any(back[0])
    assert any(back[-1])


def test_custom_fade_starts_at_jittered_packet(monkeypatch):
    show = Show(monkeypatch, cue_fade_overrides={C.BLACKOUT_FAST: 100})
    source = show.run(510, packet(C.SILHOUETTES), jitter=True)[-1]
    assert any(source)
    frames = show.run(300, packet(C.BLACKOUT_FAST, voice=60), jitter=True)
    # 525, 550, 575 and 600 ms are 15, 40, 65 and 90 ms into the fade.
    for frame, remaining in zip(frames, (.85, .60, .35, .10)):
        assert abs(max(frame) - max(source) * remaining) <= 1
    assert not any(map(any, frames[4:]))


def test_signal_lost_while_slow_is_fading(show):
    assert any(show.run(500, packet(C.VERSE))[-1])
    assert any(show.run(100, packet(C.BLACKOUT_SLOW, harmony=67))[-1])
    lost = show.run(3300)
    snap = show.status()
    assert snap["cue_held"] and snap["cue_id"] == C.BLACKOUT_SLOW
    assert snap["game_state"]["state"] == "signal_lost"
    assert snap["game_state"]["cue"] is None and snap["output_live"]
    assert snap["stagekit"]["timing"]["source"] == "none"
    assert not any(map(any, lost[6:]))
    assert any(show.run(300, packet(C.VERSE))[-1])


def test_zero_grace_releases_before_test_and_same_return(monkeypatch):
    # Use the real watchdog with an in-memory device and exactly one tick.
    api = Mock(spec=main.WLEDApi)
    api.is_on.return_value = True
    settings = SimpleNamespace(idle_grace_seconds=0, idle=dict(main.DEFAULT_IDLE, grace_seconds=0))
    power = main.WLEDPowerManager(api, idle_timeout=0, settings=settings)
    monkeypatch.setattr(replay.player, "PowerStub", lambda on: power)
    show = Show(monkeypatch)
    power.on_release = show.bridge.protocol.release_latched_state
    show.server.wled_power = power

    async def inline(call, *args):
        return call(*args)

    async def tick():
        waits = 0

        async def wait(seconds):
            nonlocal waits
            waits += 1
            if waits == 2:
                raise asyncio.CancelledError

        monkeypatch.setattr(power, "_wait_tick", wait)
        with pytest.raises(asyncio.CancelledError):
            await power._watchdog_run()

    monkeypatch.setattr(asyncio, "to_thread", inline)
    show.run(10, packet(C.VERSE))
    asyncio.run(power._process_pending_power())
    assert any(show.run(490, packet(C.VERSE))[-1])
    show.run(3300)
    asyncio.run(tick())
    assert api.apply_idle_look.called
    assert show.run(100) == []
    assert not show.status()["output_live"]
    assert show.status()["cue_id"] == C.NO_CUE
    show.action("pattern", pattern="sweep")
    asyncio.run(power._process_pending_power())
    assert any(show.run(500)[-1])
    show.action("stop")
    assert any(show.run(500, packet(C.VERSE))[-1])
    assert show.status()["cue_id"] == C.VERSE
