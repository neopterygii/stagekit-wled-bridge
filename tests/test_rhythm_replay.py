"""Whole-beat v3 streams through the receiver, cue engine and strip renderer."""

import hashlib
import math

import pytest

import replay_fixtures as fx
from config import LED_COUNT
from effects.cue_engine import BLUE, RED, YELLOW
from protocol.yarg_packet import (
    BeatByte as Beat, CueByte as Cue, KeyframeByte as Key, SceneIndexByte,
    VenueSizeByte as Venue,
)
from replay.player import ReplayBridge, replay_packets

GAMEPLAY = SceneIndexByte.GAMEPLAY
PRACTICE = 5  # Wire scene since v2, absent from the legacy scene enum.
SMOOTH = (Cue.WARM_AUTOMATIC, Cue.COOL_AUTOMATIC, Cue.SWEEP)
CHART = (Cue.DEFAULT, Cue.WARM_MANUAL, Cue.COOL_MANUAL, Cue.STOMP)


class TraceBridge(ReplayBridge):
    """Take the pod and scanner observations at the same tick as the pixels."""

    def __init__(self, fps):
        # At this nonzero epoch 15 ms rounds just above the dedup boundary.
        super().__init__(fps=fps, start_time=64.0, seed=17)
        self.masks = []
        self.heads = []

    def render_frame(self):
        frame = super().render_frame()
        self.masks.append(tuple(self.engine.zones))
        self.heads.append(tuple(self.engine.motion_sources))
        return frame


def replay(stream, fps=50):
    bridge = TraceBridge(fps)
    result = replay_packets(stream.build(), fps=fps, bridge=bridge)
    assert result.packets_parsed == result.packets_fed
    return bridge, result.frames


def grid(cue, *, bpm=120, beats=8, scene=GAMEPLAY, venue=Venue.NO_VENUE,
         launch=0, measures=(0, 4), missing=()):
    """30 packets per whole beat. StreamBuilder.play emits subdivisions."""
    stream = fx.StreamBuilder(bpm=bpm, interval=2 / bpm)
    stream.set_defaults(scene=scene, venue_size=venue)
    # End before the next beat, even when the frame loop rounds up.
    for i in range(30 * beats - 1):
        beat = Beat.WEAK
        if i % 30 == 0 and i // 30 not in missing:
            beat = Beat.MEASURE if i // 30 in measures else Beat.STRONG
        stream.emit(cue=cue if i >= launch else Cue.BLACKOUT_FAST, beat=beat)
    return stream


def changes(masks):
    return [(i, mask) for i, mask in enumerate(masks)
            if i == 0 or mask != masks[i - 1]]


def smooth_masks(cue, step, venue=Venue.NO_VENUE):
    # Ring order is red, green, blue, yellow. Opposing pairs rotate forward
    # against a backwards accent. Sweep runs the pair backwards alone.
    pair = 1 << (step % 4)
    if venue != Venue.SMALL:
        pair |= pair << 4
    accent = 1 << ((2 - step) % 8)
    if venue == Venue.LARGE:
        accent |= 1 << ((6 - step) % 8)
    if cue == Cue.WARM_AUTOMATIC:
        return pair, 0, 0, accent
    if cue == Cue.COOL_AUTOMATIC:
        return 0, accent, pair, 0
    sweep = (0x44, 0x22, 0x11, 0x88)[step % 4]
    return sweep & (0x0F if venue == Venue.SMALL else 0xFF), 0, 0, 0


@pytest.mark.parametrize("cue", SMOOTH)
@pytest.mark.parametrize("bpm,venue", [(60, Venue.SMALL), (120, Venue.LARGE),
                                       (180, Venue.NO_VENUE)])
def test_locked_steps_and_glide(cue, bpm, venue):
    trace, frames = replay(grid(cue, bpm=bpm, venue=venue, launch=15), fps=60)
    period = 3600 // bpm
    start = period // 2
    assert all(not any(frame) for frame in frames[:start])
    # Launch halfway through beat one. Check every transition, allowing one
    # tick at exact cell boundaries for fractional clock rounding.
    steps = changes(trace.masks)[1:]
    assert [mask for _, mask in steps] == [
        smooth_masks(cue, step, venue) for step in range(1, 9)]
    assert steps[0][0] in (start, start + 1)
    for step, (tick, _) in enumerate(steps[1:], 1):
        assert tick in (step * period, step * period + 1)

    # Follow the primary heads between mask changes, including the ring seam.
    zone = BLUE if cue == Cue.COOL_AUTOMATIC else RED
    for tick in range(start + 1, len(frames)):
        phase = 1 + tick / period
        cell = 2 - phase if cue == Cue.SWEEP else phase
        if venue == Venue.SMALL:
            # A single head retraces three cells at the four-step wrap.
            a = math.floor(cell)
            b = a + 1
            cell = a % 4 + (cell - a) * (b % 4 - a % 4)
        positions = [pos for z, pos, _ in trace.heads[tick] if z == zone]
        assert len(positions) == (1 if venue == Venue.SMALL else 2)
        for pos in positions:
            assert (pos - cell + 2) % 4 - 2 == pytest.approx(0, abs=1e-5)
        assert any(frames[tick])


@pytest.mark.parametrize("cue", SMOOTH)
def test_mid_beat_launch_joins_the_running_chase(cue):
    _, running = replay(grid(cue, beats=5, launch=15))
    launched, frames = replay(grid(cue, beats=5, launch=75))
    irregular, practice = replay(grid(cue, beats=5, launch=75, scene=PRACTICE,
                                      measures=(0, 2, 3)))
    # The launch packet at 1.25 s first renders at 1.26 s. Once the cue fade
    # clears, the entire strip matches a chase launched two beats earlier.
    assert launched.masks[63] == smooth_masks(cue, 3)
    assert frames[76:] == running[76:]
    assert launched.masks == irregular.masks
    assert frames == practice

    # Equal runs could both acquire a brightness pulse or a brief dwell.
    # Pin every RGB byte, including the launch fade, at the baseline width.
    if LED_COUNT == 120:
        baseline = {
            Cue.WARM_AUTOMATIC: "d4427043e75bb4741b7f273033d5b775353ec77705a5e2cb9c0c046cf06e7942",
            Cue.COOL_AUTOMATIC: "395827acce3713ce00136c41e31153e41c76a50149ebccc7dde55611bbe30ad7",
            Cue.SWEEP: "4583a0c442be7a4279cc50ab33c5302faf57264b7dacd2fb69832f2d08c60c87",
        }
        assert hashlib.sha256(b"".join(frames)).hexdigest() == baseline[cue]


@pytest.mark.parametrize("cue", SMOOTH)
def test_coast_through_lock_timeout_and_rejoin(cue):
    steady, frames = replay(grid(cue, launch=15))
    # Keep filler flowing for more than two seconds, then restore STRONG.
    gap, coast = replay(grid(cue, launch=15, missing=(3, 4, 5, 6)))
    assert gap.masks == steady.masks
    assert coast == frames


def chart_masks(cue, steps):
    if cue == Cue.DEFAULT:
        return (0, 0, 255, 0) if steps % 2 == 0 else (255, 0, 0, 0)
    if cue == Cue.STOMP:
        # Pairs chase through red, green and yellow, wrapping after eight shifts.
        red = (0xC3, 0x61, 0x30, 0x18, 0x0C, 0x86, 0xC3, 0x61)
        green = (0x0C, 0x86, 0xC3, 0x61, 0x30, 0x18, 0x0C, 0x86)
        yellow = (0x30, 0x18, 0x0C, 0x86, 0xC3, 0x61, 0x30, 0x18)
        return red[steps % 8], green[steps % 8], 0, yellow[steps % 8]
    return smooth_masks(Cue.WARM_AUTOMATIC if cue == Cue.WARM_MANUAL
                        else Cue.COOL_AUTOMATIC, steps)


@pytest.mark.parametrize("cue", CHART)
@pytest.mark.parametrize("gap_ms", [14, 15])
def test_next_on_launch_and_dedup_boundary(cue, gap_ms):
    stream = fx.StreamBuilder(interval=0.001).set_defaults(venue_size=Venue.NO_VENUE)
    stream.emit(cue=Cue.BLACKOUT_FAST, beat=Beat.WEAK)
    stream.idle(0.099)
    key = {0: Key.NEXT, gap_ms: Key.NEXT, 20: Key.FIRST, 40: Key.PREVIOUS}
    for ms in range(41):
        stream.emit(cue=cue, beat=Beat.WEAK, keyframe=key.get(ms, Key.OFF))
    trace, _ = replay(stream, fps=200)
    expected = [(0, (0, 0, 0, 0)), (20, chart_masks(cue, 1))]
    if gap_ms == 15:
        expected.append((23, chart_masks(cue, 2)))
    assert changes(trace.masks) == expected


@pytest.mark.parametrize("cue", CHART)
def test_syncopation_starvation_and_chart_return(cue):
    stream = fx.StreamBuilder(interval=0.01).set_defaults(venue_size=Venue.NO_VENUE)
    for i in range(-100, 551):
        beat = Beat.WEAK
        if i % 50 == 0:
            beat = Beat.MEASURE if i in (-100, 100, 300, 500) else Beat.STRONG
        key = Key.NEXT if i in (25, 100, 175, 375) else Key.OFF
        current = cue if i < 400 else Cue.WARM_AUTOMATIC
        stream.emit(cue=Cue.BLACKOUT_FAST if i < 0 else current,
                    keyframe=key, beat=beat)
    trace, _ = replay(stream)
    # One second of blackout establishes the grid before the cue starts.
    # Relative to launch, manual fallback lands at 3.50 and NEXT at 3.75
    # steps on the next render (3.76). Automatic takes over at 4.00.
    ticks = [0, 13, 50, 88, 175, 188]
    if cue in (Cue.DEFAULT, Cue.STOMP):  # two nominal steps per beat
        ticks = [0, 13, 50, 75, 88, 125, 150, 175, 188]
    assert changes(trace.masks[50:250]) == [
        (tick, chart_masks(cue, step)) for step, tick in enumerate(ticks)]
    assert changes(trace.masks[250:]) == [
        (step * 25, smooth_masks(Cue.WARM_AUTOMATIC, step + 11))
        for step in range(4)]


@pytest.mark.parametrize("cue", CHART)
def test_late_next_rearms_fallback_on_a_stale_grid(cue):
    stream = fx.StreamBuilder(interval=0.01).set_defaults(venue_size=Venue.NO_VENUE)
    stream.emit(cue=cue, beat=Beat.MEASURE)
    stream.emit(324, cue=cue, beat=Beat.WEAK)
    stream.emit(cue=cue, beat=Beat.WEAK, keyframe=Key.NEXT)
    stream.emit(225, cue=cue, beat=Beat.WEAK)
    trace, _ = replay(stream)
    # A single opening measure anchors the grid. After NEXT at 3.25 s,
    # skip the old deadline at 3.50 and wait for the full allowance again.
    fast = cue in (Cue.DEFAULT, Cue.STOMP)
    ticks = [0, 25, 75, 125, 163, 225, 275]
    if fast:
        ticks = [0, 25, 50, 75, 100, 125, 150, 163, 200, 225, 250, 275]
    # The opening beat reaches grid position one on the cue packet,
    # already a deadline for the faster DEFAULT and STOMP patterns.
    first = 1 if fast else 0
    assert changes(trace.masks) == [
        (tick, chart_masks(cue, step)) for step, tick in enumerate(ticks, first)]


@pytest.mark.parametrize("cue", CHART)
def test_fallback_uses_elapsed_time_without_a_beat_grid(cue):
    stream = fx.StreamBuilder(interval=0.01).set_defaults(venue_size=Venue.NO_VENUE)
    stream.emit(211, cue=cue, beat=Beat.WEAK)
    trace, _ = replay(stream)
    interval = 25 if cue in (Cue.DEFAULT, Cue.STOMP) else 50
    assert changes(trace.masks) == [
        (tick, chart_masks(cue, step))
        for step, tick in enumerate(range(0, 106, interval))]


@pytest.mark.parametrize("cue", SMOOTH)
def test_pause_holds_heads_and_resume_recovers_phase(cue):
    stream = fx.StreamBuilder(interval=0.01).set_defaults(venue_size=Venue.NO_VENUE)
    for i in range(255):
        paused = 75 <= i < 125
        beat = Beat.WEAK
        if i == 0:
            beat = Beat.MEASURE
        elif i in (50, 150, 200, 250):
            beat = Beat.STRONG
        stream.emit(cue=cue if i >= 25 else Cue.BLACKOUT_FAST, beat=beat,
                    paused=fx.PAUSED if paused else fx.PLAYING)
    trace, frames = replay(stream)
    assert trace.heads[38:63] == [trace.heads[37]] * 25
    assert trace.masks[38:63] == [trace.masks[37]] * 25
    assert trace.heads[37]
    for previous, resumed in zip(trace.heads[37], trace.heads[63], strict=True):
        assert abs(resumed[1] - previous[1]) == pytest.approx(0.04)
    assert 0 < max(frames[50]) < max(frames[37])
    assert max(frames[64]) > max(frames[50])
    # After a half-second pause, 2.25 s has the phase of 1.75 s.
    assert trace.masks[112] == smooth_masks(cue, 4)
    assert trace.masks[124] == smooth_masks(cue, 4)
    assert trace.masks[126] == smooth_masks(cue, 5)


@pytest.mark.parametrize("cue", SMOOTH)
def test_tempo_change_slows_motion_without_a_snap(cue):
    stream = fx.StreamBuilder(interval=0.01).set_defaults(venue_size=Venue.NO_VENUE)
    for i in range(351):
        if i == 200:
            stream.bpm = 60
        beat = Beat.WEAK
        if i in (0, 50, 100, 150, 200, 300):
            beat = Beat.MEASURE if i in (0, 200) else Beat.STRONG
        stream.emit(cue=cue if i >= 25 else Cue.BLACKOUT_FAST, beat=beat)
    trace, _ = replay(stream)
    steps = changes(trace.masks)[1:]
    assert [mask for _, mask in steps] == [smooth_masks(cue, s) for s in range(1, 7)]
    assert [tick for tick, _ in steps] == [13, 25, 50, 75, 101, 151]
    zone = BLUE if cue == Cue.COOL_AUTOMATIC else RED
    direction = -1 if cue == Cue.SWEEP else 1
    for tick in range(90, 170):
        # Opposing heads coincide modulo four, even at the wrap.
        a = next(pos for z, pos, _ in trace.heads[tick] if z == zone)
        b = next(pos for z, pos, _ in trace.heads[tick + 1] if z == zone)
        travel = ((b - a + 2) % 4 - 2) * direction
        assert 0 < travel <= 0.041
        if tick > 125:
            assert travel == pytest.approx(0.02, abs=0.0001)


@pytest.mark.parametrize("cue", SMOOTH)
def test_no_grid_free_runs_from_zero_and_blackout_clears_the_strip(cue):
    stream = fx.StreamBuilder(interval=0.02).set_defaults(venue_size=Venue.NO_VENUE)
    stream.emit(110, cue=cue, beat=Beat.WEAK)
    stream.emit(30, cue=Cue.BLACKOUT_FAST, beat=Beat.WEAK)
    trace, frames = replay(stream)
    assert changes(trace.masks[:110]) == [
        (step * 25, smooth_masks(cue, step)) for step in range(5)]
    assert all(any(frame) for frame in frames[10:110])
    assert trace.masks[110:] == [(0, 0, 0, 0)] * 30
    assert trace.heads[110:] == [()] * 30
    assert all(not any(frame) for frame in frames[120:])


def test_dischord_counts_beats_and_bridges_a_drop_without_next_steps():
    stream = fx.StreamBuilder(interval=0.01).set_defaults(venue_size=Venue.NO_VENUE)
    events = {0: Beat.MEASURE, 50: Beat.STRONG, 51: Beat.STRONG,
              150: Beat.STRONG, 200: Beat.MEASURE}
    for i in range(401):
        beat = events.get(i, Beat.WEAK)
        stream.emit(cue=Cue.DISCHORD, beat=beat,
                    keyframe=Key.NEXT if i % 25 == 0 else Key.OFF)
    trace, _ = replay(stream)
    # Yellow listens for beats. Green has its own continuous chase.
    assert changes([m[YELLOW] for m in trace.masks]) == [
        (0, 2), (25, 4), (75, 16), (100, 32)]


def test_stuck_beat_and_next_runs_release_on_filler():
    def run(cue):
        stream = fx.StreamBuilder(interval=0.02).set_defaults(venue_size=Venue.NO_VENUE)
        stream.emit(12, cue=cue, beat=Beat.MEASURE, keyframe=Key.NEXT)
        stream.emit(2, cue=cue, beat=Beat.WEAK)
        stream.emit(cue=cue, beat=Beat.MEASURE, keyframe=Key.NEXT)
        trace, _ = replay(stream)
        return trace.masks

    # Seven queued events pass through. From the eighth to the release
    # both counters hold, then the very next real packet gets through.
    steps = [1, 2, 3, 4, 5, 6] + [7] * 8 + [8]
    assert run(Cue.WARM_MANUAL) == [chart_masks(Cue.WARM_MANUAL, s) for s in steps]
    assert [m[YELLOW] for m in run(Cue.DISCHORD)] == [1 << (s % 8) for s in steps]
