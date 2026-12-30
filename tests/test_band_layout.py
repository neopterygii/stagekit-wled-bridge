"""Band positions on the mapped pixels, before optional output filters."""

import pytest

from effects.cue_engine import CueEngine
from effects.mapper import (
    LEDMapper, MAPPED_REGION, VOCAL_CHROMA, VOCAL_HALFWIDTH, VOCAL_LEVEL,
)
from effects.palette_map import build_ring, remap_at
from protocol.yarg_packet import CueByte
from replay.player import ReplayBridge
from settings import BridgeSettings, PALETTES


COLORS = PALETTES["ocean"]["colors"]
LIT = [0xff, 0, 0, 0]
DARK = [0, 0, 0, 0]
N = MAPPED_REGION


def region(index):
    return set(range(index * N // 5, (index + 1) * N // 5))


def frame(*, band_layout=True, zones=LIT, strict=0, reverse=False, mapper=None, **fx):
    mapper = mapper or LEDMapper(N)
    return mapper.render(zones, zone_colors=COLORS, palette_strictness=strict,
                         reverse=reverse, effects=dict(fx, band_layout=band_layout))


def changed(a, b):
    return {i for i in range(N) if a[3*i:3*i + 3] != b[3*i:3*i + 3]}


@pytest.mark.parametrize("index, fifth, subject", [
    (0, 1, 7), (1, 2, 16), (2, 0, 11), (3, 3, 23),
])
def test_hit_matches_camera(index, fifth, subject):
    masks = [0] * 4
    masks[index] = 1
    engine = CueEngine(clock=lambda: 10.0)
    engine.on_notes(*masks)
    hit = frame(note_accents=engine.get_effects()["note_accents"])
    control = frame()
    assert changed(hit, control) == region(fifth)
    assert changed(frame(camera=(subject, 1.0, 0.0)), control) == region(fifth)


def test_chord_and_simultaneous_hits():
    engine = CueEngine(clock=lambda: 10.0)
    engine.on_notes(1, 0, 1, 0)
    single = frame(note_accents=engine.get_effects()["note_accents"])
    chord = CueEngine(clock=lambda: 10.0)
    chord.on_notes(7, 0, 1, 0)
    hit = frame(note_accents=chord.get_effects()["note_accents"])
    assert changed(hit, frame()) == region(0) | region(1)
    assert changed(hit, single) == region(1)
    assert sum(hit) > sum(single)


@pytest.mark.parametrize("strict", [0, 1])
@pytest.mark.parametrize("bit, fifth", [(4, 0), (1, 1), (2, 2), (16, 3), (8, 4)])
def test_performer_uses_own_colour_at_original_strength(strict, bit, fifth):
    control = frame(strict=strict)
    tinted = frame(strict=strict, performers=bit)
    assert changed(tinted, control) == region(fifth)
    legacy = frame(strict=strict, performers=bit, band_layout=False)
    assert all(tinted[i*3:i*3 + 3] == legacy[i*3:i*3 + 3] for i in region(fifth))


@pytest.mark.parametrize("strict", [0, 1])
def test_spotlight_and_singalong_union_tints_once(strict):
    engine = CueEngine()
    engine.on_performers(4, 4 | 8 | 128)
    duet = frame(strict=strict, performers=engine.get_effects()["performers"])
    assert changed(duet, frame(strict=strict)) == region(0) | region(4)
    split = 3 * (N * 4 // 5)
    assert duet == (frame(strict=strict, performers=4)[:split]
                    + frame(strict=strict, performers=8)[split:])
    assert frame(performers=128) == frame()


@pytest.mark.parametrize("strict", [0, 1])
@pytest.mark.parametrize("notes, fraction", [
    ([36, 0, 0, 0], 0), ([84, 0, 0, 0], 1), ([0, 0, 0, 61], 25 / 48),
])
def test_voice_triangle_on_dark_gap(strict, notes, fraction):
    start = 4 * N // 5
    center = start + fraction * (N - start - 1)
    half = max(1, round(VOCAL_HALFWIDTH / 5))
    pc = max(notes) % 12 / 12
    color = VOCAL_CHROMA.color_at(pc)
    if strict:
        color = remap_at(color, build_ring(COLORS), pc, strict)
    expected = bytearray(3 * N)
    for i in range(start, N):
        weight = max(0, 1 - abs(i - center) / half) * VOCAL_LEVEL
        expected[3*i:3*i + 3] = bytes(int(c * weight) for c in color)
    voice = frame(vocal_notes=notes, zones=DARK, strict=strict)
    assert changed(voice, frame(zones=DARK)) == changed(expected, bytes(N * 3))
    assert voice == expected


def test_overlapping_voices_share_the_vocal_preview():
    mapper = LEDMapper(N)
    pixels = mapper.render(DARK, zone_colors=COLORS, preview=True, effects={
        "band_layout": True, "vocal_notes": [60, 60, 0, 0],
    })
    one = frame(zones=DARK, vocal_notes=[60, 0, 0, 0], strict=1)
    assert pixels == bytes(min(255, c * 2) for c in one)
    preview = mapper.layer_preview()
    vocal = next(row for row in preview["layers"] if row["name"] == "vocal")
    assert vocal["active"]
    assert vocal["rgb"] == mapper.downsample_rgb(pixels, N, preview["cells"])


def test_drums_and_lead_duet():
    hit = frame(note_accents=[0, 0, 1, 0], vocal_notes=[60, 0, 0, 0])
    center = (4 * N // 5 + N - 1) / 2
    radius = max(1, round(VOCAL_HALFWIDTH / 5))
    assert changed(hit, frame()) == region(0) | {i for i in region(4) if abs(i - center) < radius}


@pytest.mark.parametrize("toggle, signal", [
    ("note_accents", {"note_accents": [1] * 4}),
    ("vocal_ribbon", {"vocal_notes": [60] * 4}),
    ("performer_bias", {"performers": 31}),
])
def test_switch_suppresses_its_layer(tmp_path, toggle, signal):
    settings = BridgeSettings(path=str(tmp_path / "settings.json"))
    settings.set_effect("band_layout", True)
    settings.set_effect(toggle, False)
    assert frame(**settings.apply_effect_toggles(dict(signal))) == frame()


def test_dark_pixels_and_blackout_targets():
    signals = dict(note_accents=[1] * 4, performers=31)
    assert frame(zones=DARK, **signals) == bytes(3 * N)
    for cue in (CueByte.BLACKOUT_FAST, CueByte.BLACKOUT_SLOW):
        assert frame(cue=cue, vocal_notes=[60] * 4, **signals) == bytes(3 * N)


def test_mirror_and_reverse_follow_logical_positions():
    drums = [0, 0, 1, 0]
    assert changed(frame(note_accents=drums, mirror=True), frame()) == region(0) | {
        N - 1 - i for i in region(0)}
    assert changed(frame(note_accents=drums, reverse=True), frame()) == {
        N - 1 - i for i in region(0)}


@pytest.mark.parametrize("reverse", [False, True])
def test_tail_copies_output_after_direction(reverse):
    fx = dict(note_accents=[0, 0, 1, 0], vocal_notes=[84, 0, 0, 0])
    full = frame(mapper=LEDMapper(N + 3), reverse=reverse, **fx)
    mapped = frame(reverse=reverse, **fx)
    assert full == mapped + mapped[:9]


def test_live_switch_clears_old_coverage_and_returns_to_legacy():
    mapper = LEDMapper(N)
    fx = dict(note_accents=[0.4, 0.5, 0.6, 1.0], vocal_notes=[60, 0, 0, 0], performers=9)
    legacy = frame(mapper=mapper, band_layout=False, **fx)
    assert frame(mapper=mapper, **fx) == frame(**fx)
    assert frame(mapper=mapper, band_layout=False, **fx) == legacy


def test_render_thread_switch_moves_active_notes():
    bridge = ReplayBridge(cue_fade_ms=0, cue_fade_overrides={})
    bridge.engine.on_cue(CueByte.VERSE)
    bridge.settings.set_effect("blur", False)
    control = bytes(bridge.render_frame())
    bridge.engine.on_notes(0, 0, 1, 0)
    legacy = bytes(bridge.render_frame())
    bridge.settings.set_effect("band_layout", True)
    assert changed(bytes(bridge.render_frame()), control) == region(0)
    bridge.settings.set_effect("band_layout", False)
    assert bytes(bridge.render_frame()) == legacy
