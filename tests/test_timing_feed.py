"""Count accepted inputs through the receiver on a synthetic monotonic clock."""

from types import SimpleNamespace

import pytest

import status_server
import timing_feed
from main import DeviceMode, STUCK_ONESHOT_RUN
from protocol.yarg_packet import BeatByte, CueByte, KeyframeByte
from replay.player import ReplayBridge
from status_server import StatusServer
from test_sender import build_packet


@pytest.fixture
def bridge(monkeypatch):
    bridge = ReplayBridge(start_time=10)
    clock = SimpleNamespace(monotonic=lambda: bridge.now)
    monkeypatch.setattr(status_server, "time", clock)
    monkeypatch.setattr(timing_feed, "time", clock)
    return bridge


def packet(scene=2, pause=1, **kwargs):
    data = bytearray(build_packet(**kwargs))
    data[6:8] = bytes((scene, pause))
    return bytes(data)


def timing(bridge):
    return bridge.tracker.snapshot()["stagekit"]["timing"]


def test_filtered_events_in_dispatch_order_without_viewers(bridge):
    assert not bridge.tracker.has_subscribers
    initial = timing(bridge)
    assert initial["source"] == "none" and initial["game_beat_seq"] == 0
    bridge.feed(packet(cue=26, beat=BeatByte.MEASURE, keyframe=KeyframeByte.NEXT))
    bridge.advance_to(10.011)
    bridge.feed(packet(cue=26, beat=BeatByte.STRONG, keyframe=KeyframeByte.NEXT))
    bridge.advance_to(10.5)
    bridge.feed(packet(cue=26, beat=BeatByte.STRONG, keyframe=KeyframeByte.NEXT))
    bridge.advance_to(10.51)
    bridge.feed(packet(cue=26, beat=BeatByte.STRONG))
    bridge.feed(packet(cue=27, beat=3))
    bridge.feed(packet(cue=26, beat=3))
    snap = bridge.tracker.snapshot()
    feed = snap["stagekit"]["timing"]
    assert feed["segment"] > initial["segment"]
    assert feed == {
        "seq": 7, "game_beat_seq": 2, "source": "game", "segment": feed["segment"],
        "events": [
            [1, 10000, "cue", 26], [2, 10000, "measure", None],
            [3, 10000, "next", None], [4, 10500, "strong", None],
            [5, 10500, "next", None], [6, 10510, "cue", 27], [7, 10510, "cue", 26],
        ],
    }
    assert snap["beats_received"] == 6 and snap["last_beat"] == 3
    assert "timing" not in bridge.tracker.game_state()


def test_game_rows_share_receipt_time_even_if_dispatch_runs_late(bridge, monkeypatch):
    original = bridge.engine.on_cue

    def slow_launch(cue):
        bridge.advance_to(10.02)
        original(cue)

    monkeypatch.setattr(bridge.engine, "on_cue", slow_launch)
    bridge.feed(packet(cue=26, beat=BeatByte.MEASURE, keyframe=KeyframeByte.NEXT))
    stagekit = bridge.tracker.snapshot()["stagekit"]
    assert bridge.engine.last_beat_at == 10.02
    assert stagekit["now_ms"] == 10020
    assert [row[1] for row in stagekit["timing"]["events"]] == [10000] * 3


def test_filler_and_coasting_clock_do_not_fill_in_missing_beats(bridge):
    bridge.feed(packet(beat=BeatByte.MEASURE))
    for i in range(1, 121):
        bridge.advance_to(10 + i / 10)
        bridge.feed(packet(beat=3))
    silent = timing(bridge)
    assert silent["game_beat_seq"] == 1 and silent["events"] == []
    bridge.advance_to(22.5)
    bridge.feed(packet(beat=BeatByte.STRONG))
    assert bridge.engine._beat_count > 2
    assert timing(bridge)["game_beat_seq"] == 2


def test_stuck_input_filter_precedes_observation(bridge):
    for i in range(STUCK_ONESHOT_RUN + 1):
        bridge.advance_to(10 + i * 0.05)
        bridge.feed(packet(beat=BeatByte.MEASURE, keyframe=KeyframeByte.NEXT))
    feed = timing(bridge)
    assert feed["game_beat_seq"] == STUCK_ONESHOT_RUN - 1
    assert sum(row[2] == "next" for row in feed["events"]) == STUCK_ONESHOT_RUN - 1


def test_pause_resume_and_scene_switch_between_snapshots(bridge):
    bridge.feed(packet(beat=BeatByte.MEASURE))
    playing = timing(bridge)
    bridge.advance_to(10.1)
    bridge.feed(packet(pause=2, beat=BeatByte.STRONG, cue=26, keyframe=KeyframeByte.NEXT))
    paused = timing(bridge)
    assert paused["segment"] > playing["segment"]
    assert paused["source"] == "none" and paused["events"] == []
    before = bridge.engine.last_beat_at
    bridge.advance_to(10.6)
    bridge.feed(packet(cue=26, beat=3))
    assert bridge.engine.last_beat_at > before
    resumed = timing(bridge)
    assert resumed["segment"] > paused["segment"]
    assert resumed["game_beat_seq"] == 1 and resumed["events"] == []
    bridge.advance_to(10.7)
    bridge.feed(packet(scene=5, cue=26, beat=BeatByte.MEASURE))
    practice = timing(bridge)
    assert practice["segment"] > resumed["segment"]
    assert practice["source"] == "game" and practice["game_beat_seq"] == 2
    assert practice["events"] == [[playing["seq"] + 1, 10700, "measure", None]]
    bridge.feed(packet(scene=1, cue=26))
    bridge.feed(packet(scene=5, cue=26))
    returned = timing(bridge)
    assert returned["segment"] > practice["segment"] and returned["events"] == []


@pytest.mark.parametrize("observe_loss", [False, True])
def test_three_second_gap_even_between_snapshots(bridge, observe_loss):
    bridge.feed(packet(beat=BeatByte.MEASURE))
    old = timing(bridge)
    bridge.advance_to(12.999)
    assert timing(bridge)["segment"] == old["segment"]
    bridge.advance_to(13)
    if observe_loss:
        lost = timing(bridge)
        assert lost["source"] == "none" and lost["segment"] > old["segment"]
        assert timing(bridge) == lost
    bridge.feed(packet(beat=BeatByte.STRONG))
    new = timing(bridge)
    assert new["segment"] > old["segment"]
    if observe_loss:
        assert new["segment"] > lost["segment"]
    assert new["events"] == [[old["seq"] + 1, 13000, "strong", None]]
    assert new["game_beat_seq"] == 2


@pytest.mark.parametrize("version", [2, 99, 3])
def test_uncertain_layout_still_renders_without_timing_claims(bridge, version):
    bridge.feed(packet(beat=BeatByte.MEASURE))
    old = timing(bridge)
    bridge.advance_to(10.5)
    data = bytearray(packet(cue=26, beat=BeatByte.MEASURE, keyframe=KeyframeByte.NEXT))
    data[4] = version
    if version == 3:
        data.pop()
    bridge.feed(bytes(data))
    assert bridge.tracker.current_cue == 26
    assert bridge.tracker.game_state()["state"] == "unknown"
    unknown = timing(bridge)
    assert unknown["source"] == "none" and unknown["events"] == []
    assert unknown["seq"] == old["seq"] and unknown["game_beat_seq"] == 1


def test_synthetic_dispatch_then_synchronous_takeover(bridge):
    tracker = bridge.tracker
    server = StatusServer(tracker, engine=bridge.engine)
    bridge.protocol.bind_test_controls(server)
    tracker.test_active = True
    tracker.timing.beat(bridge.engine, BeatByte.MEASURE, "test")
    bridge.advance_to(10.01)
    tracker.timing.beat(bridge.engine, BeatByte.STRONG, "test")
    test = timing(bridge)
    assert test["source"] == "test" and test["game_beat_seq"] == 0
    assert test["events"] == [[1, 10000, "measure", None]]
    bridge.advance_to(10.5)
    bridge.feed(packet(cue=26, beat=BeatByte.STRONG))
    game = timing(bridge)
    assert not tracker.test_active and game["segment"] > test["segment"]
    assert game["source"] == "game" and game["game_beat_seq"] == 1
    assert game["events"] == [[2, 10500, "cue", 26], [3, 10500, "strong", None]]


def test_short_test_between_snapshots_clears_history(bridge):
    tracker = bridge.tracker
    tracker.test_active = True
    tracker.timing.beat(bridge.engine, BeatByte.MEASURE, "test")
    first = timing(bridge)
    tracker.test_active = False
    tracker.test_active = True
    second = timing(bridge)
    assert second["segment"] > first["segment"] and second["events"] == []
    tracker.test_active = False
    assert timing(bridge)["source"] == "none"


def test_window_cap_overlap_and_expiry(bridge):
    for i in range(130):
        bridge.feed(packet(cue=26 + i % 2))
    first = timing(bridge)
    assert [e[0] for e in first["events"]] == list(range(3, 131))
    bridge.advance_to(10.1)
    bridge.feed(packet(cue=26))
    second = timing(bridge)
    assert second["events"][:-1] == first["events"][1:]
    assert second["events"][-1] == [131, 10100, "cue", 26]
    bridge.advance_to(11)
    assert timing(bridge) == second
    bridge.advance_to(11.0001)
    assert timing(bridge)["events"] == second["events"][-1:]
    assert len(first["events"]) == 128


def test_preview_stamp_belongs_to_capture_including_black(bridge):
    tracker = bridge.tracker
    tracker.render_thread = bridge.render
    queue = tracker.subscribe()
    bridge.engine.on_cue(CueByte.NO_CUE)
    bridge.render_frame()
    black = tracker.snapshot()["preview"]
    assert black["sample_ms"] == 10000 and black["strip"] and not any(black["strip"])
    bridge.advance_to(10.05)
    bridge.render_frame()
    assert tracker.snapshot()["preview"] == black
    bridge.advance_to(10.1)
    bridge.render_frame()
    assert tracker.snapshot()["preview"]["sample_ms"] == 10100
    assert black["sample_ms"] == 10000
    tracker.unsubscribe(queue)
    bridge.advance_to(10.11)
    bridge.render_frame()
    assert "preview" not in tracker.snapshot()
    tracker.subscribe()
    bridge.advance_to(10.2)
    bridge.render_frame()
    assert tracker.snapshot()["preview"]["sample_ms"] == 10200


def test_queued_preview_keeps_its_layer_pixels_after_next_capture(bridge):
    bridge.tracker.subscribe()
    bridge.engine.on_cue(CueByte.CHORUS)
    bridge.render_frame()
    first = bridge.render.preview_snapshot()
    wash = next(layer for layer in first["layers"] if layer["name"] == "wash")
    previous = wash["rgb"].copy()
    assert any(previous)
    bridge.engine.on_cue(CueByte.NO_CUE)
    bridge.advance_to(11)
    bridge.render_frame()
    latest = bridge.render.preview_snapshot()
    assert latest["sample_ms"] > first["sample_ms"]
    assert not any(next(layer["rgb"] for layer in latest["layers"] if layer["name"] == "wash"))
    assert wash["rgb"] == previous


@pytest.mark.parametrize("mode", [DeviceMode.IDLE, DeviceMode.OFF])
def test_stopping_output_clears_stamp_even_with_a_viewer(bridge, mode):
    bridge.tracker.subscribe()
    bridge.render_frame()
    assert bridge.render.preview_snapshot()["sample_ms"] == 10000
    bridge.render._wled_power = SimpleNamespace(output_enabled=False, mode=mode)
    bridge.render_frame()
    idle = bridge.render.preview_snapshot()
    assert idle["source"] == mode and idle["strip"] == []
    assert "sample_ms" not in idle
    bridge.render._wled_power = bridge.power
    bridge.advance_to(10.01)
    bridge.render_frame()
    assert bridge.render.preview_snapshot() is None
