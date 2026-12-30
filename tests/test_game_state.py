"""Game-state contract through the real receiver, without a socket or wall clock."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import status_server
from protocol.yarg_packet import parse_packet
from replay.player import ReplayBridge
from test_sender import build_packet


@pytest.fixture
def bridge(monkeypatch):
    bridge = ReplayBridge(start_time=10)
    monkeypatch.setattr(status_server, "time", SimpleNamespace(monotonic=lambda: bridge.now))
    return bridge


def packet(scene=2, pause=1, section=2, **kwargs):
    data = bytearray(build_packet(**kwargs))
    data[6] = scene
    data[7] = pause
    data[13] = section
    return bytes(data)


def game(bridge):
    snap = bridge.tracker.snapshot()
    state = snap["game_state"]
    assert snap["connected"] is state["connected"]
    assert snap["output_live"] is state["output_live"]
    assert bridge.tracker.game_state() == state
    json.dumps(state, allow_nan=False)
    return state


def assert_no_song(state):
    for key in ("cue", "section", "bpm", "performers", "star_power"):
        assert state[key] is None


def test_waiting_and_diagnostic_receipt(bridge):
    waiting = {
        "schema_version": 1, "state": "waiting", "connected": False,
        "packet_age_ms": None, "datagram_version": None, "scene": None,
        "in_song": None, "paused": None, "cue": None, "section": None,
        "bpm": None, "performers": None, "star_power": None,
        "output_live": False, "wled": None,
    }
    assert game(bridge) == waiting
    bridge.feed(b"short")
    assert game(bridge) == waiting
    bridge.tracker.on_packet()
    assert game(bridge) == dict(waiting, connected=True, state="unknown", packet_age_ms=0)


def test_packet_projection_is_independent_of_mutable_parser_and_engine_data(bridge):
    parsed = parse_packet(packet(cue=26, bpm=135, star_power=[(128, True)]))
    tracker = bridge.tracker
    tracker.on_packet(parsed, complete=True)
    parsed.star_power.clear()
    parsed.sp_charge = parsed.bpm = 0
    parsed.scene = 1
    tracker.on_cue(32)
    tracker.on_render([0] * 4, 0, 175)
    state = game(bridge)
    assert state["state"] == "playing"
    assert state["cue"]["id"] == 26
    assert state["bpm"] == 135
    assert state["star_power"] == {"active": True, "active_count": 1, "charge": 128 / 255}


@pytest.mark.parametrize("scene,pause,version,state,label,in_song,paused", [
    (1, 0, 1, "menu", "Menu", False, None),
    (3, 2, 3, "score", "Score", False, None),
    (4, 1, 3, "calibration", "Calibration", False, None),
    (2, 1, 3, "playing", "Gameplay", True, False),
    (2, 2, 3, "paused", "Gameplay", True, True),
    (5, 1, 3, "playing", "Practice", True, False),
    (5, 2, 3, "paused", "Practice", True, True),
    (2, 0, 3, "unknown", "Gameplay", None, None),
    (5, 99, 3, "unknown", "Practice", None, None),
    (2, 1, 1, "unknown", "Gameplay", None, None),
    (5, 1, 1, "unknown", None, None, None),
    (0, 1, 3, "unknown", None, None, None),
    (99, 1, 3, "unknown", None, None, None),
])
def test_scene_table(bridge, scene, pause, version, state, label, in_song, paused):
    data = bytearray(packet(scene, pause, cue=26))
    if version == 1:
        data[4] = 1
        del data[44:]
    bridge.feed(bytes(data))
    result = game(bridge)
    assert result["connected"] and result["datagram_version"] == version
    assert result["state"] == state
    assert result["scene"] == label
    assert result["in_song"] is in_song
    assert result["paused"] is paused
    if in_song:
        assert result["cue"] == {"id": 26, "name": "WARM_AUTOMATIC"}
        assert result["star_power"] is None
    else:
        assert_no_song(result)


def test_loss_rejection_release_and_same_cue_return(bridge):
    data = packet(5, 2, cue=26, bpm=120, fog_remaining_cs=0,
                  star_power=[(153, False), (20, True)])
    tracker = bridge.tracker
    tracker.on_render([0] * 4, 0, 90, ddp_sent=True)
    bridge.feed(data)
    bridge.advance_to(12.999)
    bridge.feed(b"junk" + data[4:])
    assert tracker.packets_received == 1
    fresh = game(bridge)
    assert fresh == {
        "schema_version": 1, "state": "paused", "connected": True,
        "packet_age_ms": 2999, "datagram_version": 5, "scene": "Practice",
        "in_song": True, "paused": True, "cue": {"id": 26, "name": "WARM_AUTOMATIC"},
        "section": "Chorus", "bpm": 120.0, "performers": {"spotlight": 0, "singalong": 0},
        "star_power": {"active": True, "active_count": 1, "charge": 0.6},
        "output_live": True, "wled": None,
    }
    assert not tracker.snapshot()["cue_held"]
    bridge.advance_to(13)
    snap = tracker.snapshot()
    assert snap["cue_held"] and not snap["connected"]
    assert snap["scene_id"] == 5 and snap["scene"] == "Unknown"
    assert snap["paused"] and snap["song_section"] == "Chorus" and snap["sp_active"]
    lost = game(bridge)
    assert lost["state"] == "signal_lost" and lost["output_live"]
    assert lost["packet_age_ms"] == 3000 and lost["datagram_version"] == 5
    assert lost["scene"] is lost["in_song"] is lost["paused"] is None
    assert_no_song(lost)
    bridge.feed(data)
    assert game(bridge) == dict(fresh, packet_age_ms=0)
    tracker.on_cue(32)
    assert game(bridge)["cue"] == fresh["cue"]
    bridge.advance_to(16)
    assert not tracker.snapshot()["cue_held"]
    assert game(bridge) == lost


@pytest.mark.parametrize("data", [
    packet()[:44], packet()[:46], packet(star_power=[])[:48],
    packet(fog_remaining_cs=0)[:45], packet(fog_remaining_cs=0)[:48],
    packet(fog_remaining_cs=0)[:50],
    packet(star_power=[(1, True)])[:-1],
    packet(fog_remaining_cs=0, star_power=[(1, True), (2, False)])[:-2],
    packet()[:4] + bytes([2]) + packet()[5:],
    packet()[:4] + bytes([99]) + packet(fog_remaining_cs=0)[5:],
])
def test_accepted_uncertain_packet_replaces_song(bridge, data):
    bridge.feed(packet(star_power=[(255, True)]))
    bridge.advance_to(11)
    bridge.feed(data)
    state = game(bridge)
    assert state["connected"] and state["packet_age_ms"] == 0
    assert state["datagram_version"] == data[4]
    assert state["state"] == "unknown"
    assert state["scene"] is state["in_song"] is state["paused"] is None
    assert_no_song(state)
    bridge.advance_to(14)
    assert game(bridge)["state"] == "signal_lost"


def test_count_uses_both_bytes_and_version_specific_offsets(bridge):
    data = bytearray(packet(star_power=[(255, False)]))
    assert len(data) == 51
    data[42:44] = bytes([129, 31])
    bridge.feed(bytes(data))
    state = game(bridge)
    assert state["performers"] == {"spotlight": 129, "singalong": 31}
    assert state["star_power"] == {"active": False, "active_count": 0, "charge": 1}
    data[48] = 1
    bridge.feed(bytes(data))
    assert game(bridge)["state"] == "unknown"
    empty = packet(fog_remaining_cs=0)
    assert len(empty) == 51
    bridge.feed(empty)
    assert game(bridge)["star_power"] == {"active": False, "active_count": 0, "charge": 0}
    bridge.feed(empty + b"extra")
    assert game(bridge)["state"] == "playing"


@pytest.mark.parametrize("bpm", [0, -1, float("nan"), float("inf"), -float("inf")])
def test_invalid_packet_tempo_clears_even_with_engine_tempo(bridge, bpm):
    bridge.feed(packet(bpm=145))
    bridge.feed(packet(bpm=bpm))
    state = game(bridge)
    assert state["state"] == "playing" and state["bpm"] is None


@pytest.mark.parametrize("cue,section", [(32, 0), (253, 255)])
def test_song_fields_come_from_latest_packet(bridge, cue, section):
    bridge.feed(packet(cue=0, section=5))
    state = game(bridge)
    assert state["cue"] == {"id": 0, "name": "DEFAULT"}
    assert state["section"] == "Verse"
    bridge.feed(packet(cue=cue, section=section))
    state = game(bridge)
    assert state["cue"] is state["section"] is None


def test_local_pattern_takes_precedence_even_during_handover(bridge):
    tracker = bridge.tracker
    tracker.test_active = True
    assert game(bridge)["state"] == "test"
    bridge.feed(packet())
    state = game(bridge)
    assert state["state"] == "test" and state["connected"]
    assert state["scene"] is state["in_song"] is state["paused"] is None
    assert_no_song(state)
    bridge.advance_to(14)
    assert game(bridge)["state"] == "test"
    assert not tracker.snapshot()["cue_held"]


def test_single_clock_and_power_read_and_failed_render(bridge, monkeypatch):
    bridge.feed(packet())
    tracker = bridge.tracker
    tracker.on_render([0] * 4, 0, 90, ddp_sent=True)
    tracker.render_thread = SimpleNamespace(failed=True, render_stats=dict, preview_snapshot=dict)
    power = Mock()
    power.power_snapshot.return_value = {"mode": "live", "reachable": False, "wifi": {}}
    clock = Mock(side_effect=[12.9999])
    monkeypatch.setattr(status_server.time, "monotonic", clock)
    snap = tracker.snapshot(wled_power=power)
    power.power_snapshot.assert_called_once_with()
    assert snap["wled_power"] == power.power_snapshot.return_value
    state = snap["game_state"]
    assert state["wled"] == {"mode": "live", "reachable": False}
    assert state["state"] == "playing" and state["packet_age_ms"] == 2999
    assert snap["connected"] and not snap["cue_held"]
    assert not snap["output_live"] and not state["output_live"]


def test_negative_age_is_clamped(bridge, monkeypatch):
    bridge.feed(packet())
    monkeypatch.setattr(status_server.time, "monotonic", lambda: 9)
    assert game(bridge)["packet_age_ms"] == 0
