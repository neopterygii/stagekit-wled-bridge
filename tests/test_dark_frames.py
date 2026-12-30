"""Whole-strip chart blackouts through the receiver and render loop."""

import hashlib
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import LED_COUNT
from effects.mapper import LEDMapper, MAPPED_REGION, PREVIEW_CELLS
from main import STUCK_ONESHOT_RUN
from protocol.schema import layout
from protocol.yarg_packet import (
    BeatByte, CueByte as Cue, PostProcessing, SceneIndexByte, StrobeSpeed,
)
from replay.player import ReplayBridge
from test_sender import build_packet


BLACK = bytes(LED_COUNT * 3)
DARK = (Cue.BLACKOUT_FAST, Cue.BLACKOUT_SLOW)
VOICES = (60, 48, 67, 72)


def packet(cue, *, voices=(), bonus=False, paused=False, **kw):
    data = bytearray(build_packet(cue=cue, bpm=60, fog_remaining_cs=100, **kw))
    offsets = layout(5).offsets
    data[offsets["scene"]] = SceneIndexByte.GAMEPLAY
    data[offsets["paused"]] = 2 if paused else 1
    data[offsets["bonus_effect"]] = bonus
    data[offsets["fog_state"]] = 1
    data[offsets["post_processing"]] = PostProcessing.PHOTO_NEGATIVE
    if voices:
        struct.pack_into("<4f", data, offsets["vocal_note"], *voices)
    return bytes(data)


def layers(bridge):
    return {row["name"]: row for row in bridge.mapper.layer_preview()["layers"]}


@pytest.mark.parametrize("cue", DARK)
@pytest.mark.parametrize("watch,delay", [(False, 0), (True, 0), (False, 137), (True, 137)])
def test_every_sent_frame_and_layer(cue, watch, delay):
    b = ReplayBridge()
    b.settings.set_effect("mirror", True)
    b.settings.output_delay_ms = delay
    if watch:
        b.tracker.subscribe()
    start = b.now
    cut = start + 0.25
    expected = []
    # At 40 fps the latest frame old enough for a 137 ms delay is six ticks back.
    lag = 6 if delay else 0
    for i in range(40):
        b.advance_to(start + i / 40)
        b.feed(packet(Cue.SILHOUETTES if i < 10 else cue, voices=VOICES,
                      star_power=[(200, True)], bonus=i in (9, 30),
                      drum_notes=i % 2, camera_subject=11,
                      beat=BeatByte.STRONG if i % 4 == 0 else BeatByte.WEAK))
        sent = b.render_frame()
        if i < 10:
            expected.append(b.render.last_frame())
        else:
            if i == 10:
                source = expected[-1]
                assert any(source)
            fraction = 0 if cue == Cue.BLACKOUT_FAST else max(0, 1 - (b.now - cut) / 0.25)
            expected.append(bytes(int(v * fraction) for v in source))
        assert sent == b.sink.frames[-1] == (expected[i - lag] if i >= lag else BLACK)
        sample = b.render.preview_snapshot()
        if watch:
            index = round((sample["sample_ms"] / 1000 - start) * 40)
            assert sample["strip"] == LEDMapper.downsample_rgb(
                b.sink.frames[index], MAPPED_REGION, PREVIEW_CELLS)
            if sample["sample_ms"] >= cut * 1000:
                wash, *overlays = sample["layers"]
                assert wash == {"name": "wash", "active": True, "rgb": [0] * (3 * PREVIEW_CELLS)}
                assert all(not row["active"] and row["rgb"] == [] for row in overlays)
        else:
            assert sample is None


@pytest.mark.parametrize("pause_at", [1, 3])
@pytest.mark.parametrize("cue", DARK)
def test_paused_sweep(pause_at, cue):
    b = ReplayBridge()
    start = b.now
    for i in range(15):
        b.advance_to(start + i / 8)
        b.feed(packet(Cue.SWEEP if i < 2 else cue, paused=i >= pause_at))
        frame = bytes(b.render_frame())
        if i == 1:
            assert any(frame)
            source = frame
        elif i >= 2:
            expected = BLACK
            if cue == Cue.BLACKOUT_SLOW and i <= 3:
                expected = source if i == 2 else bytes(v // 2 for v in source)
            assert frame == expected


def test_interrupted_slow_uses_last_blended_frame():
    b = ReplayBridge()
    b.feed(packet(Cue.VERSE, voices=VOICES))
    b.render_frame()
    b.advance_to(b.now + 0.5)
    source = bytes(b.render_frame())
    b.advance_to(b.now + 0.125)
    b.feed(packet(Cue.BLACKOUT_SLOW, voices=VOICES))
    assert b.render_frame() == source
    b.advance_to(b.now + 0.125)
    halfway = bytes(v // 2 for v in source)
    assert b.render_frame() == halfway
    b.advance_to(b.now + 0.025)
    b.feed(packet(Cue.CHORUS, voices=VOICES))
    assert b.render_frame() == halfway


@pytest.mark.parametrize("cue", DARK)
def test_operator_fade_with_overrides_off(cue):
    b = ReplayBridge(cue_fade_ms=500, cue_fade_overrides={})
    b.feed(packet(Cue.VERSE))
    b.render_frame()
    b.advance_to(b.now + 0.5)
    source = bytes(b.render_frame())
    assert any(source)
    b.advance_to(b.now + 0.025)
    b.feed(packet(cue, voices=VOICES))
    assert b.render_frame() == source
    b.advance_to(b.now + 0.25)
    assert b.render_frame() == bytes(v // 2 for v in source)
    b.advance_to(b.now + 0.25)
    assert b.render_frame() == BLACK


def test_calibration_replaces_blackout():
    b = ReplayBridge()
    b.settings.set_effect("calibration", True)
    b.feed(packet(Cue.BLACKOUT_FAST, voices=VOICES, beat=BeatByte.MEASURE))
    assert b.render_frame() == bytes([255]) * len(BLACK)
    b.advance_to(b.now + 0.125)
    assert b.render_frame() == BLACK


@pytest.mark.parametrize("cue,elapsed", [(Cue.BLACKOUT_FAST, 0), (Cue.BLACKOUT_SLOW, 0.25)])
def test_strobe_hides_entire_blackout(cue, elapsed):
    b = ReplayBridge()
    b.feed(packet(Cue.VERSE))
    b.render_frame()
    b.advance_to(b.now + 0.5)
    assert any(b.render_frame())
    b.feed(packet(cue, strobe=StrobeSpeed.SLOW))
    # At 60 BPM the slow strobe blanks the second half of each second.
    start = b.now
    for i in range(int(elapsed * 40) + 1):
        b.advance_to(start + i / 40)
        assert not b.engine.get_strobe_visible(b.now)
        assert b.render_frame() == BLACK
    b.advance_to(b.now + 0.025)
    b.feed(packet(Cue.CHORUS))
    assert b.render_frame() == BLACK


@pytest.mark.parametrize("elapsed", [0.225, 0.25])
def test_slow_deadline_between_strobe_blank_and_next_tick(elapsed):
    b = ReplayBridge()
    b.feed(packet(Cue.VERSE))
    b.render_frame()
    b.advance_to(b.now + 0.5)
    visible = bytes(b.render_frame())
    assert any(visible)
    start = b.now
    b.feed(packet(Cue.BLACKOUT_SLOW, strobe=StrobeSpeed.SLOW))
    b.advance_to(start + 0.2)
    assert b.render_frame() == BLACK
    b.advance_to(start + elapsed)
    b.feed(packet(Cue.NO_CUE))
    b.advance_to(start + 0.26)
    # A cue timestamp before the deadline interrupts the fade even when
    # the renderer wakes after the deadline.
    fraction = (start + elapsed + 0.12 - b.now) / 0.12
    expected = BLACK if elapsed == 0.25 else bytes(int(v * fraction) for v in visible)
    assert b.render_frame() == expected


def test_ordinary_strobe_blank_retains_visible_source():
    b = ReplayBridge()
    b.feed(packet(Cue.VERSE))
    b.render_frame()
    b.advance_to(b.now + 0.5)
    visible = bytes(b.render_frame())
    assert any(visible)
    b.feed(packet(Cue.VERSE, strobe=StrobeSpeed.SLOW))
    assert b.render_frame() == BLACK
    b.advance_to(b.now + 0.025)
    b.feed(packet(Cue.CHORUS))
    assert b.render_frame() == visible


@pytest.mark.parametrize("cue", DARK)
@pytest.mark.parametrize("bonus_first", [False, True])
def test_bonus_cannot_survive_either_callback_order(cue, bonus_first):
    b = ReplayBridge()
    b.engine.on_cue(Cue.VERSE)
    if bonus_first:
        b.engine.on_bonus()
    b.engine.on_cue(cue)
    if not bonus_first:
        b.engine.on_bonus()
    b.engine.on_cue(Cue.VERSE)
    assert b.engine.get_effects()["bonus_t"] == 0


@pytest.mark.parametrize("cue", DARK)
def test_bonus_edges_and_held_voice_through_receiver(cue):
    b = ReplayBridge(cue_fade_ms=0)
    b.tracker.subscribe()
    b.feed(packet(Cue.VERSE, bonus=True))
    b.render_frame()
    assert layers(b)["bonus"]["active"]
    b.advance_to(b.now + 0.025)
    b.feed(packet(cue))
    assert b.engine.get_effects()["bonus_t"] == 0
    for i in range(STUCK_ONESHOT_RUN):
        b.feed(packet(cue, bonus=True, voices=VOICES, drum_notes=1,
                      camera_subject=11, beat=BeatByte.STRONG if i == 0 else BeatByte.WEAK))
    assert b.tracker.stuck_inputs == ["bonus_effect"]
    fx = b.engine.get_effects()
    assert fx["vocal_notes"] == list(VOICES) and fx["camera"][0] == 11
    assert any(fx["note_accents"]) and fx["beats_live"]
    b.advance_to(b.now + 0.1)
    b.feed(packet(Cue.NO_CUE, bonus=True, voices=VOICES))
    assert any(b.render_frame())
    assert layers(b)["vocal"]["active"] and not layers(b)["bonus"]["active"]
    b.feed(packet(cue))
    b.feed(packet(Cue.VERSE, bonus=True))
    assert b.engine.get_effects()["bonus_t"] == 1


def test_same_packet_bonus_on_entry_and_exit():
    b = ReplayBridge(cue_fade_ms=0)
    b.feed(packet(Cue.VERSE))
    b.feed(packet(Cue.BLACKOUT_FAST, bonus=True))
    assert b.engine.get_effects()["bonus_t"] == 0
    b.feed(packet(Cue.BLACKOUT_FAST))
    b.feed(packet(Cue.NO_CUE, bonus=True))
    control = ReplayBridge(cue_fade_ms=0)
    control.feed(packet(Cue.NO_CUE, bonus=True))
    assert b.render_frame() == control.render_frame() != BLACK


@pytest.mark.parametrize("disable", [False, True])
def test_vocal_preview_clears_on_silence_or_disable(disable):
    b = ReplayBridge()
    b.tracker.subscribe()
    b.feed(packet(Cue.VERSE, voices=VOICES))
    b.render_frame()
    assert layers(b)["vocal"]["active"]
    b.advance_to(b.now + 0.1)
    if disable:
        b.settings.set_effect("vocal_ribbon", False)
    else:
        b.feed(packet(Cue.VERSE))
    b.render_frame()
    assert layers(b)["vocal"] == {"name": "vocal", "active": False, "rgb": []}


def test_session_change_clears_history_only_once_and_preserves_rng():
    m = LEDMapper(seed=1)
    m.render([255] * 4, effects={"sparkle": 1, "sparkle_continuous": True,
                                "glitch": 1, "glitch_trigger": True, "sp_active": True})
    history = (m._trail, m._sparkle, m._glitch, m._sp_shimmer)
    assert all(map(any, history))
    state = m._rng.getstate()
    m.render([0] * 4, effects={"session": 1, "trails": 5})
    assert not any(map(any, history))
    assert m._rng.getstate() == state
    m.render([255] * 4, effects={"session": 1})
    assert any(m.render([0] * 4, effects={"session": 1, "trails": 5}))


# SHA-256 over every sent byte from the parent renderer, including the bonus
# and all four voices on a cue with empty masks.
@pytest.mark.skipif(LED_COUNT != 120, reason="reference frames use 120 pixels")
@pytest.mark.parametrize("cue,digest", [
    (Cue.VERSE, "ddb854586b296b6ec0ddd3c8138ec3e89815f93da61ab7c7918644f4ae83bb07"),
    (Cue.NO_CUE, "e1ce5e1007f2542a605eea276c1655d2e118e52d18447e414b7722762a5ccd91"),
    (Cue.BLACKOUT_SPOTLIGHT, "cc96a78d9468582fed6bf5c0012de431c705764b290b1e68e4b7febc4bc26538"),
])
def test_lit_controls(cue, digest):
    b = ReplayBridge()
    b.settings.set_effect("mirror", True)
    start = b.now
    for i in range(24):
        b.advance_to(start + i / 40)
        b.feed(packet(cue, voices=VOICES, bonus=i == 10, drum_notes=i % 2,
                      star_power=[(200, True)], camera_subject=11, beat=BeatByte.STRONG))
        b.render_frame()
    assert hashlib.sha256(b"".join(b.sink.frames)).hexdigest() == digest
