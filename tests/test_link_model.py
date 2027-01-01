"""Offline DDP link controls. Every packet comes from the bridge encoder."""

import statistics

import pytest

from tools import link_model as link


@pytest.fixture(scope="module")
def stream():
    return link.encode(link.sweep(), fps=60)


def test_clean_control_and_sequence_wrap(stream):
    assert len(stream) == 720
    assert [packet.data[1] for packet in stream[13:17]] == [14, 15, 1, 2]
    shown = link.display(link.transit(stream), filtering=True)
    assert [frame.index for frame in shown] == list(range(720))
    assert link.worst_gap(shown) == 17
    assert round(link.mean_age(shown, 60), 2) == 2.33
    assert link.cut_delays(shown) == [2] * 6


def test_sequence_one_rejects_the_previous_four_across_wrap(stream):
    # Following sequence 1, send 15, 14, 13, 12, 11 one gate apart.
    packets = [stream[i] for i in (15, 14, 13, 12, 11, 10)]
    arrivals = [(20 * i, packet) for i, packet in enumerate(packets)]
    shown = link.display(arrivals, filtering=True)
    assert [frame.index for frame in shown] == [15, 10]


def test_drop_every_tenth_frame(stream):
    shown = link.display(link.transit(stream, lose_tenth=True))
    assert len(shown) == 648
    assert link.worst_gap(shown) == 34
    assert link.cut_delays(shown) == [19] * 6
    copies = link.display(link.transit(stream, lose_tenth=True, duplicate=True, protect_copy=True))
    assert len({frame.index for frame in copies}) == 690


def test_hold_replaces_pending_blackouts(stream):
    held = link.display(link.transit(stream, hold=True))
    stalled = link.display(link.transit(stream), stall=True)
    for shown in (held, stalled):
        assert link.worst_gap(shown) == 216
        assert link.cut_delays(shown) == [None] * 6


def test_reordering_and_limits_of_sequence_filter(stream):
    arrivals = link.transit(stream, late_ms=40)
    raw = link.display(arrivals)
    filtered = link.display(arrivals, filtering=True)
    assert link.reversals(raw) == 48
    assert link.reversals(filtered) == 0
    assert len({frame.index for frame in raw}) == 696
    assert len({frame.index for frame in filtered}) == 648
    older = link.transit(stream, late_ms=110)
    assert link.reversals(link.display(older, filtering=True)) == 48


def test_filter_can_reject_a_fresh_cut_after_loss(stream):
    arrivals = link.transit(stream, burst_loss=True)
    raw = link.display(arrivals)
    filtered = link.display(arrivals, filtering=True)
    assert link.worst_gap(raw) == 200
    assert link.worst_gap(filtered) == 250
    assert link.cut_delays(filtered) == [52] * 6


def test_split_frame_missing_first_chunk_keeps_old_pixels_until_refresh():
    frames = [bytes([level]) * (481 * 3) for level in (1, 2, 3)]
    packets = link.encode(frames, fps=60)
    assert len(packets) == 6
    assert [packet.data[1] for packet in packets] == [1, 1, 2, 2, 3, 3]
    # The first chunk alone after a complete show cannot trigger a refresh.
    incomplete = link.display(link.transit(packets[:3]))
    assert [frame.pixels for frame in incomplete] == frames[:1]
    arrivals = link.transit(packets[:2] + packets[3:])
    shown = link.display(arrivals, filtering=True)
    assert [frame.pixels for frame in shown] == [
        frames[0], frames[0][:1440] + frames[1][1440:], frames[2],
    ]


def test_priority_only_helps_when_served(stream):
    fifo = link.queue(stream, offset=1)
    ignored = link.queue(stream, offset=1, marked=True, honor=False)
    video = link.queue(stream, offset=1, marked=True)
    assert ignored == fifo
    assert fifo.gap_ms > 80
    assert video.gap_ms <= 20
    assert video.peer_ms > fifo.peer_ms


def test_empty_queue_and_service_outage(stream):
    for marked in (False, True):
        assert link.queue(stream, marked=marked).gap_ms == 17
        assert link.queue(stream, marked=marked, outage=True).gap_ms == 216


def test_queue_means_over_all_burst_offsets(stream):
    for marked, gap, peer in ((False, 88.84, 40.5), (True, 19.82, 42.9624)):
        runs = [link.queue(stream, offset, marked=marked) for offset in range(500)]
        assert round(statistics.fmean(run.gap_ms for run in runs), 2) == gap
        assert round(statistics.fmean(run.peer_ms for run in runs), 4) == peer


def test_jitter_trades_age_for_longer_gaps(stream):
    arrivals = [link.transit(stream, seed=seed) for seed in range(100)]
    for gate, gap, age in ((16, 22.22, 8.15), (10, 24.25, 6.51)):
        runs = [link.display(events, gate=gate) for events in arrivals]
        assert round(statistics.fmean(link.worst_gap(run) for run in runs), 2) == gap
        assert round(statistics.fmean(link.mean_age(run, 60) for run in runs), 2) == age
