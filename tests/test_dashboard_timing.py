"""Timing windows and inspection on the dashboard's strict scripted clock."""

import pytest

from test_dashboard_js import band_ready, band_running, needs_node, playing, push, scenario

pytestmark = needs_node
OPEN = {"hash": "#timing"}
BACK = {"hash": "#stage"}
BLACK = [0, 0, 0, 0]


def legacy():
    data = playing()
    data["stagekit"].pop("timing", None)
    data["preview"].pop("sample_ms", None)
    return data


def packet(now, events=(), masks=(), *, segment=1, source="game", seq=None,
           sample=None, color=90, state="playing"):
    data = playing()
    data["game_state"].update(state=state, connected=state != "signal_lost")
    data["game_state"]["cue"] = {"id": 6, "name": "WARM_MANUAL"}
    data["preview"] = dict(cells=60, source="live", strip=[color]*180,
                           sample_ms=now if sample is None else sample)
    data["zones_raw"] = masks[-1][1:] if masks else BLACK
    if seq is None:
        seq = events[-1][0] if events else 0
    data["stagekit"] = dict(now_ms=now, events=masks, timing=dict(
        seq=seq, game_beat_seq=0, source=source, segment=segment, events=events))
    return data


def scrub(ms, save=None):
    return {"id": "scrub", "event": "input", "value": ms, "save": save}


def click(name, save=None):
    return {"id": name, "event": "click", "save": save}


def test_band_turns_announce_only_start_and_end_across_navigation(tmp_path):
    ready = band_ready()
    active = band_running()
    parts = ["drums", "guitar", "bass", "keys", "vocals", "drums_vocals"]
    steps = [{"hash": "#check"}, push(ready),
             push(dict(active, band_check={"phase": "starting", "turn": None, "part": None}), "start")]
    for turn, part in enumerate(parts, 1):
        progress = {"phase": "running", "turn": turn, "part": part}
        snap = dict(active, band_check=progress)
        steps += [{"advance": 2000}, push(snap, part), push(snap)]
        if turn == 2:
            steps += [BACK, {"hash": "#look"}, {"hash": "#check"}]
    done = dict(ready, test_ended="band_complete")
    states = scenario(tmp_path, [*steps, push(done), push(done, "end")], trace=["message", "test-note"])
    assert "Starting…" in states["start"]["elements"]["active-test"]["text"]
    for turn, part in enumerate(parts, 1):
        el = states[part]["elements"]
        assert f"{turn} of 6" in el["active-test"]["text"]
        assert not el["stop"]["disabled"] and not el["testbar"]["hidden"]
    assert "Drums + vocals · 6 of 6" in states["drums_vocals"]["elements"]["active-test"]["text"]
    assert [text for _, key, text in states["end"]["trace"] if key == "message" and text] == [
        "Band check started", "Band check complete"]
    assert not any(r["method"] == "POST" for r in states["end"]["requests"])


def test_stale_check_locks_then_reconciles_without_restarting(tmp_path):
    active = band_running()
    states = scenario(tmp_path, [
        {"hash": "#check"}, push(band_ready()), click("start-band-check"), push(active),
        {"advance": 3000, "save": "stale"}, click("start-band-check"), click("start-beat-check"),
        {"advance": 1000}, push(active, "back"), {"hash": "#stage"}, {"id": "stop", "event": "focus"},
        push(dict(band_ready(), test_ended="unavailable"), "end"),
    ], responses={"/api/test": [{"reject": "lost"}]})
    assert states["stale"]["elements"]["remote"]["disabled"]
    assert states["stale"]["elements"]["start-band-check"]["disabled"]
    assert not states["back"]["elements"]["stop"]["disabled"]
    assert states["end"]["focus"] == "message"
    assert states["end"]["elements"]["message"]["text"] == "Output unavailable"
    assert len([r for r in states["end"]["requests"] if r["method"] == "POST"]) == 1


def test_global_stop_focus_gets_only_the_takeover_outcome(tmp_path):
    takeover = dict(playing(), test_ended="yarg", band_check_supported=True)
    states = scenario(tmp_path, [
        push(band_running()), {"id": "stop", "event": "focus"},
        push(takeover), push(takeover, "taken"),
    ], trace=["message"])
    taken = states["taken"]
    assert taken["focus"] == "message"
    assert [text for _, _, text in taken["trace"] if text] == [
        "Band check started", "Test stopped · YARG is sending"]


@pytest.mark.parametrize("action", ["band_check", "beat_check"])
def test_short_check_confirmation_deadline_unlocks_without_another_packet(tmp_path, action):
    ready = band_ready()
    states = scenario(tmp_path, [
        push(ready), click("start-" + action.replace("_", "-")),
        {"advance": 2100}, push(ready, "pending"), {"advance": 901, "save": "free"},
    ], routes={"/api/test": {"status": "ok", "message": "Starting"}})
    assert states["pending"]["elements"]["pattern"]["disabled"]
    assert "3 s" in states["free"]["elements"]["pattern-status"]["text"]
    for key in ("start-band-check", "start-beat-check", "pattern"):
        assert not states["free"]["elements"][key]["disabled"]


def test_stop_supersedes_a_band_check_before_the_start_reply(tmp_path):
    ready = band_ready()
    states = scenario(tmp_path, [
        {"hash": "#check"}, push(ready), click("start-band-check"), push(band_running()),
        click("stop-here"), push(ready), {"advance": 500, "save": "late"},
    ], responses={"/api/test": [{"delay": 400, "status": 409},
                               {"body": {"status": "ok", "message": "Stopped"}}]})
    late = states["late"]["elements"]
    assert late["test-note"]["text"] == "Test stopped"
    assert not late["start-band-check"]["disabled"]
    assert not late["pattern-status"]["text"]


def test_overlap_order_beat_delay_freeze_and_back(tmp_path):
    rows = [[1, 1010, "strong", None], [2, 1010, "strong", None],
            [3, 1011, "cue", 26], [4, 1012, "cue", 6], [5, 1012, "next", None]]
    changes = [[1012, 1, 0, 0, 0], [1012, 2, 0, 0, 0]]
    data = packet(1100, rows, changes)
    s = scenario(tmp_path, [
        push(legacy(), "old"), push(packet(1000)), {"advance": 100}, push(data, "early"),
        push(data), {"advance": 124, "save": "due"}, click("inspect"), dict(OPEN, save="open"),
        scrub(10, "tie"), click("next", "b"), click("next", "a"),
        push(packet(1400, rows+[[6, 1400, "measure", None]], changes), "still"),
        dict(BACK, save="back"), dict(OPEN, save="again"),
    ])
    assert s["old"]["elements"]["inspect"]["hidden"]
    assert s["early"]["elements"]["beat-rail"]["hidden"] is False
    assert "Strong" not in s["early"]["elements"]["beat-age"]["text"]
    assert "Strong" in s["due"]["elements"]["beat-age"]["text"]
    assert s["open"]["focus"] == "timing-heading"
    assert s["tie"]["elements"]["timing-event"]["text"] == "Strong + Strong"
    assert s["b"]["elements"]["timing-cue"]["text"] == "Warm Automatic"
    assert s["a"]["elements"]["timing-event"]["text"] == "Warm Manual + Next accepted + Mask change + Mask change"
    assert s["a"]["focus"] == "scrub"
    assert s["still"]["elements"]["position"]["text"] == "0.012 s"
    assert s["back"]["focus"] == "inspect"
    assert s["again"]["elements"]["position"]["text"] == "0.40 s"
    assert len(s["again"]["sources"]) == 1


def test_worked_example_and_sample_clock(tmp_path):
    events = [[1, 0, "cue", 6], [2, 1750, "next", None], [3, 3500, "strong", None],
              [4, 3750, "next", None], [5, 4000, "cue", 26]]
    changes = [[0, *BLACK], [1760, 1, 0, 0, 0], [3500, 2, 0, 0, 0], [3760, *BLACK]]
    steps = []
    for t in range(0, 8100, 100):
        steps.append(push(packet(t, [r for r in events if t-1000 <= r[1] <= t],
                                 [r for r in changes if t-1000 <= r[0] <= t],
                                 seq=sum(r[1] <= t for r in events))))
    s = scenario(tmp_path, [*steps, OPEN, scrub(3500, "fallback"), click("next", "step"),
                            click("next", "mask"), click("next", "cue")])
    el = s["fallback"]["elements"]
    assert el["timing-event"]["text"] == "Strong + Mask change"
    assert el["lastNext"]["text"] == "1.75 s"
    assert "tempo fallback" in el["insight"]["text"]
    for key, t in (("step", "3.75 s"), ("mask", "3.76 s")):
        assert s[key]["elements"]["position"]["text"] == t
        assert s[key]["elements"]["frameLabel"]["text"] == "Outgoing sample · 3.70 s"
    assert s["cue"]["elements"]["timing-cue"]["text"] == "Warm Automatic"


@pytest.mark.parametrize("boundary", ["skip", "rollback", "second", "test", "hidden", "error", "restart"])
def test_coverage_breaks(tmp_path, boundary):
    steps = [push(packet(1000, [[1, 1000, "measure", None]])), {"advance": 220}]
    if boundary == "hidden":
        steps += [{"hidden": True}, {"hidden": False}]
    if boundary == "error":
        steps.append({"event": "error"})
    now = {"second": 2000, "restart": 40}.get(boundary, 1300)
    steps += [push(packet(now, seq={"skip": 3, "rollback": 0}.get(boundary, 1),
                          source="test" if boundary == "test" else "game",
                          state="test" if boundary == "test" else "playing"), "stage"),
              dict(OPEN, save="gap")]
    s = scenario(tmp_path, steps)
    assert "Measure" not in s["stage"]["elements"]["beat-age"]["text"]
    el = s["gap"]["elements"]
    assert "Gap" in el["event-list"]["text"]
    assert el["lastBeat"]["text"] == "—"
    assert el["lastMask"]["text"] == "—"


def test_pause_loss_and_bad_rows(tmp_path):
    rows = [[1, 1000, "measure", None]]
    steps = [push(packet(1000, rows)), {"advance": 224},
             push(packet(1300, source="none", segment=2, state="paused", seq=1), "pause"),
             push(packet(1400, source="none", segment=3, state="signal_lost", seq=1), "loss")]
    for i, row in enumerate(([2, 1500, "oops", None], [2, 1501, "strong", 5],
                             [2, -1, "strong", None], [None], [2, 1500, "cue", {}])):
        steps.append(push(packet(1500, [row], seq=2), str(i)))
    s = scenario(tmp_path, steps)
    assert "Paused" in s["pause"]["elements"]["beat-age"]["text"]
    assert "Measure" in s["pause"]["elements"]["beat-age"]["text"]
    assert "Measure" not in s["loss"]["elements"]["beat-age"]["text"]
    for i in range(5):
        assert s[str(i)]["elements"]["inspect"]["hidden"]


def test_cap_and_stamp_precision(tmp_path):
    steps = []
    for i in range(10):
        events = [[i*128+j+1, i*100+j//2, "strong", None] for j in range(128)]
        steps.append(push(packet(1000+i*100, [[n, t+900, k, v] for n, t, k, v in events])))
    s = scenario(tmp_path, [*steps, dict(OPEN, save="full")])
    el = s["full"]["elements"]
    assert "truncated" in el["collected"]["text"]
    assert el["event-list"]["text"].count("Strong") == 1024


def test_hide_motion_and_rapid_scrub(tmp_path):
    steps = [push(packet(1000+i*100, color=255 if i % 2 else 0)) for i in range(10)]
    steps += [click("visuals"), dict(OPEN, save="hidden"), click("timingVisuals", "shown")]
    for i in range(9):
        steps += [{"advance": 30}, scrub(i*100, str(i))]
    s = scenario(tmp_path, steps, reduced=True)
    assert s["hidden"]["elements"]["history"]["hidden"]
    assert not s["shown"]["elements"]["history"]["hidden"]
    assert s["8"]["elements"]["selected"]["hidden"]
    assert "Rapid" in s["8"]["elements"]["timing-note"]["text"]


def test_source_handoff_reduced_and_legacy_fields(tmp_path):
    test = packet(1000, [[1, 1000, "measure", None]], source="test", state="test")
    first = packet(1100, [[2, 1100, "strong", None]], segment=2)
    legacy = packet(1400)
    del legacy["preview"]["sample_ms"]
    states = scenario(tmp_path, [
        push(test, "local"), push(first, "game"), click("refreshStage", "still"),
        click("visuals", "hide"), click("visuals", "show"), push(legacy, "old")], reduced=True)
    el = states["local"]["elements"]
    assert "Test" in el["beat-age"]["text"] and "Measure" in el["beat-age"]["text"]
    for name in ("game", "still", "show"):
        el = states[name]["elements"]
        assert "Strong" in el["beat-age"]["text"] and "Test" not in el["beat-age"]["text"]
    assert states["hide"]["elements"]["beat-rail"]["hidden"]
    assert states["old"]["elements"]["inspect"]["hidden"]
    assert states["old"]["elements"]["beat-line"]["hidden"]


def test_sample_repeat_black_unavailable_and_shorten(tmp_path):
    black = packet(10, color=0)
    copy = packet(120, sample=10, color=0)
    missing = packet(150)
    missing["preview"] = dict(cells=60, source="idle", strip=[], layers=[])
    steps = [push(black), push(copy), push(missing), push(packet(300, color=0)),
             push(packet(550, color=0, sample=300)), OPEN, scrub(110, "early"),
             scrub(140, "missing"), scrub(289, "before"), scrub(290, "black"), scrub(540, "expired")]
    states = scenario(tmp_path, steps)
    assert "0.00 s" in states["early"]["elements"]["frameLabel"]["text"]
    assert "0.29 s" in states["black"]["elements"]["frameLabel"]["text"]
    assert states["black"]["elements"]["selected"]["lit"] == 0
    for name in ("missing", "before", "expired"):
        assert states[name]["elements"]["frameLabel"]["text"] == "No sample"
        assert states[name]["elements"]["selected"]["hidden"]


def test_equal_mask_ticks_use_ordered_bytes_and_break_on_replacement(tmp_path):
    a = [1000, 1, 0, 0, 0]
    b = [1000, 2, 0, 0, 0]
    states = scenario(tmp_path, [
        push(packet(1000, masks=[a])), push(packet(1050, masks=[a,b,a])),
        push(packet(1100, masks=[a,b,a])), push(packet(1150, masks=[b])), dict(OPEN, save="view")])
    el = states["view"]["elements"]
    assert el["event-list"]["text"].count("Mask change") == 3
    assert "Gap" in el["event-list"]["text"]
    assert el["lastMask"]["text"] == "—"


def test_no_stale_events_and_hatch_during_outage(tmp_path):
    steps = [push(packet(1000, [[1, 1000, "strong", None]])),
             {"hidden": True}, {"hidden": False}, {"advance": 50},
             push(packet(1200, [[1, 1000, "strong", None]])),
             {"advance": 220, "save": "back"}, OPEN, scrub(50, "cursor"),
             {"event": "error", "save": "outage"}]
    states = scenario(tmp_path, steps)
    assert "Strong" not in states["back"]["elements"]["beat-age"]["text"]
    for name in ("cursor", "outage"):
        el = states[name]["elements"]
        assert el["timing-event"]["text"] == "Gap"
        assert el["frameLabel"]["text"] == "No sample"
        assert el["lastBeat"]["text"] == "—"
        assert "Unknown" in el["timing-cue"]["text"]
    assert "Reconnecting" in states["outage"]["elements"]["timing-summary"]["text"]


def test_buffered_beat_rail_preserves_jittered_pod_order(tmp_path):
    frames = [[1000+round(i*1000/12), 1 << (i % 8), 0, 0, 0] for i in range(36)]
    steps = []
    elapsed = 0
    for i in range(34):
        now = 1000+i*100
        arrival = now-1000 + [0, 40, 15, 20, 5][i % 5]
        masks = [r for r in frames if now-1000 <= r[0] <= now]
        rows = [[j+1, r[0], "measure" if j % 2 else "strong", None]
                for j, r in enumerate(frames) if now-1000 <= r[0] <= now]
        steps.extend([{"advance": arrival-elapsed}, push(packet(now, rows, masks, seq=min(36, i*12//10+1)))])
        elapsed = arrival
    steps.append({"advance": 210, "save": "done"})
    states = scenario(tmp_path, steps, trace=["mask-red", "beat-age"])
    trace = states["done"]["trace"]
    masks = [(t, v) for t, name, v in trace if name == "mask-red" and len(v) == 8]
    assert [v for _, v in masks] == [f"{row[1]:08b}" for row in frames]
    for i, (stamp, _) in enumerate(masks):
        assert any(t == stamp and name == "beat-age" and ("Measure" if i%2 else "Strong") in value
                   for t, name, value in trace)


def test_frozen_chart_opens_during_small_rapid_stage_changes(tmp_path):
    steps = []
    for i in range(12):
        steps.extend([push(packet(1000+100*i, color=255 if i % 2 else 0)), {"advance": 100}])
    steps.extend([dict(OPEN, save="open"), scrub(200, "scrubbed"), dict(BACK, save="return")])
    states = scenario(tmp_path, steps, rects={"strip-canvas": dict(left=10, top=0, width=60, height=40)})
    for name in ("open", "scrubbed"):
        el = states[name]["elements"]
        assert not el["history"]["hidden"] and not el["selected"]["hidden"]
        assert el["timing-note"]["text"] == ""
    assert "1.1" in states["open"]["elements"]["collected"]["text"]
    assert not states["return"]["elements"]["strip-canvas"]["hidden"]


def test_timing_deep_link_waits_for_stream_and_expires_old_rows(tmp_path):
    steps = [push(legacy(), "legacy"), push(packet(0, [[1, 0, "strong", None]]), "zero")]
    steps += [push(packet(i*500, seq=1)) for i in range(1, 20)]
    steps += [{"save": "frozen"}, dict(BACK, save="back"), dict(OPEN, save="renewed")]
    states = scenario(tmp_path, steps, hash="#timing")
    assert states["legacy"]["elements"]["timing"]["hidden"]
    assert not states["zero"]["elements"]["timing"]["hidden"]
    assert states["frozen"]["elements"]["position"]["text"] == "0.00 s"
    assert states["back"]["focus"] == "inspect"
    latest = states["renewed"]["elements"]
    assert latest["position"]["text"] == "8.00 s"
    assert "Strong" not in latest["event-list"]["text"]
    assert latest["lastBeat"]["text"].startswith("Strong")


@pytest.mark.parametrize("source", ["idle", "off"])
def test_inspector_survives_the_strip_going_idle_after_a_song(tmp_path, source):
    """The bridge omits sample_ms once it stops sending. That is not an old bridge."""
    rest = packet(1200, [], source="none", segment=2, seq=1, state="menu")
    rest["preview"] = dict(cells=60, source=source, strip=[], layers=[])
    s = scenario(tmp_path, [
        push(packet(1000)), {"advance": 100}, push(packet(1100, [[1, 1050, "strong", None]])),
        {"advance": 100}, push(rest, "rest"), click("inspect"), dict(OPEN, save="open"),
    ])
    assert not s["rest"]["elements"]["inspect"]["hidden"]
    assert s["open"]["focus"] == "timing-heading"
    assert "Strong" in s["open"]["elements"]["event-list"]["text"]
