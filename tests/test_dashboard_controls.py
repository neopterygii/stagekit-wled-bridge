"""Dispatch actual controls through the shared page and scripted clock."""

import copy
import json

import pytest

from test_dashboard_js import (
    band_ready, band_running, idle_snapshot, live_snapshot, needs_node, off_snapshot, push, scenario,
)

pytestmark = needs_node
OK = {"body": {"status": "ok", "message": "Updated"}}
SET = "/api/settings"
TEST = "/api/test"
POWER = "/api/power"
OUTPUT_HISTORY = "/api/output-history"


def event(name, kind="click", **kwargs):
    return {"id": name, "event": kind, **kwargs}


def history_status():
    return dict(idle_snapshot(), signal_path=dict(
        window_s=1, history=True, input=dict(packets=0, gap_ms=None),
        render=dict(gap_ms=16.7, work_ms=0.5),
        send=dict(attempts=0, complete=0, incomplete=0, gap_ms=None)), controller=None)


def output_history(ms=262):
    second = dict(t=-14, covered_ms=1000, output="live", input=88, input_gap_ms=ms, renders=60,
                  render_gap_ms=17.2, work_ms=1.8, attempts=60, complete=59, send_gap_ms=17,
                  target_ms=16.7)
    quiet = dict(second, output="off", input=0, input_gap_ms=None, attempts=0,
                 complete=0, send_gap_ms=None)
    bins = [second] + [dict(quiet, t=t) for t in range(-13, 0)]
    bins.append(dict(quiet, t=0, covered_ms=312, renders=18))
    return dict(enabled=True, window_s=60, uptime_s=14.312, priority=dict(requested="cs4", state="set"),
                bins=bins,
                probes=[dict(start_s=-14.3, end_s=-13.7, resolve_ms=0.1, tcp_ms=4, http_ms=612,
                             failed_phase=None)],
                worst=dict(input=dict(ms=ms, t=-14), render=None, send=dict(ms=17, t=-14)))


def test_review_freezes_once_and_keeps_live_status(tmp_path):
    snap = history_status()
    states = scenario(tmp_path, [
        push(snap), {"hash": "#health", "save": "arrived"},
        event("review-open", save="opened"), {"advance": 2000},
        push(dict(snap, controller=None, packets_per_sec=23)), {"advance": 1500, "save": "live"},
        event("review-refresh", save="refreshed"), event("review-close", save="closed"),
    ], responses={OUTPUT_HISTORY: [{"body": output_history()}, {"body": output_history(901)}]},
        trace=["review-status"], inspectChildren=["review-bars"])
    assert not states["arrived"]["requests"]
    opened = states["opened"]
    assert opened["focus"] == "review-worst"
    el = opened["elements"]
    assert "Input" in el["review-worst"]["text"] and "262 ms" in el["review-worst"]["text"]
    assert "14 s" in el["review-worst"]["text"]
    assert "ready" in el["review-status"]["text"]
    assert sum("ready" in line[-1] for line in opened["trace"]) == 1
    assert "CS4 set locally" in el["review-info"]["text"]
    assert "612 ms" in el["review-probes"]["text"]
    bars = el["review-bars"]["children"]
    assert len(bars) == 61
    assert "missing" in bars[0]["cls"] and "partial" in bars[-1]["cls"]
    assert "probe" in bars[-16]["cls"] and "probe" in bars[-15]["cls"]
    assert "incomplete" in bars[-15]["cls"]
    assert "312 ms" in el["review-seconds"]["text"]
    assert "0 attempts · 0 complete" in el["review-last"]["text"]
    assert "Gap unknown" in el["review-last"]["text"]
    assert "17.2 ms" in el["review-seconds"]["text"]
    assert "23 packets/s" in states["live"]["elements"]["packets"]["text"]
    assert states["live"]["trace"] == opened["trace"]
    assert states["live"]["elements"]["review-bars"] == el["review-bars"]
    assert "901 ms" in states["refreshed"]["elements"]["review-worst"]["text"]
    assert states["closed"]["focus"] == "review-open"
    requests = states["closed"]["requests"]
    assert [(r["url"], r["method"], r["cache"]) for r in requests] == [(OUTPUT_HISTORY, "GET", "no-store")]*2


def test_review_late_close_reopen_and_lost_stream(tmp_path):
    snap = history_status()
    states = scenario(tmp_path, [
        push(snap), {"hash": "#health"}, event("review-open"), event("review-close"),
        {"advance": 100, "save": "late"}, event("review-open"),
        event("review-refresh"), {"advance": 200, "save": "latest"},
        event("review-refresh"), {"advance": 3000, "save": "offline"},
        {"advance": 1100}, push(snap, "back"), event("review-refresh", save="retry"),
    ], responses={OUTPUT_HISTORY: [
        {"delay": 50, "body": output_history()}, {"delay": 100, "body": output_history()},
        {"body": output_history(903)}, {"delay": 4000, "body": output_history()},
        {"body": output_history(700)}]})
    assert states["late"]["focus"] == "review-open"
    assert "ignored" in states["late"]["elements"]["review-status"]["text"].lower()
    assert states["late"]["elements"]["review-body"]["hidden"]
    assert "903 ms" in states["latest"]["elements"]["review-worst"]["text"]
    assert "unavailable" in states["offline"]["elements"]["review-status"]["text"].lower()
    assert "262 ms" not in states["back"]["elements"]["review-worst"]["text"]
    assert "700 ms" in states["retry"]["elements"]["review-worst"]["text"]


def test_review_errors_off_old_bridge_and_partial_coverage(tmp_path):
    snap = history_status()
    empty = dict(output_history(), bins=[], probes=[], worst=dict(input=None, render=None, send=None))
    replies = [{"status": 404}, {"body": {"enabled": False}}, {"reject": "offline"},
               {"raw": "{"}, {"status": 500}, {"body": empty}]
    states = scenario(tmp_path, [push(snap), {"hash": "#health"}, event("review-open", save="0")] +
                      [event("review-refresh", save=str(i)) for i in range(1, len(replies))],
                      responses={OUTPUT_HISTORY: replies})
    for i, expected in enumerate(["support", "off", "failed", "failed", "failed", "coverage"]):
        el = states[str(i)]["elements"]
        assert expected in el["review-status"]["text"].lower()
        assert not el["review-refresh"]["disabled"]
        assert el["review-result"]["hidden"]


def test_review_partial_first_second_and_stale_status(tmp_path):
    snap = history_status()
    report = output_history()
    first = dict(report["bins"][-1], renders=0, work_ms=None, render_gap_ms=None)
    report.update(bins=[first], probes=[], uptime_s=0.312, worst=dict(input=None, render=None, send=None))
    states = scenario(tmp_path, [
        push(snap), {"hash": "#health"}, event("review-open", save="partial"),
        {"advance": 3000, "save": "stopped"}, event("review-close", save="closed"),
        {"advance": 1000}, push(snap, "again"), event("review-open", save="reopen"),
    ], responses={OUTPUT_HISTORY: [{"body": report}, {"body": output_history()}]},
        inspectChildren=["review-bars"])
    el = states["partial"]["elements"]
    assert "unknown" in el["review-worst"]["text"].lower()
    assert "No controller samples" in el["review-probes"]["text"]
    assert "partial" in el["review-bars"]["children"][-1]["cls"]
    assert "unknown" in el["review-bars"]["children"][-1]["cls"]
    assert "0 ms" not in el["review-last"]["text"]
    offline = states["stopped"]["elements"]
    assert not offline["review-disconnected"]["hidden"]
    assert offline["review-refresh"]["disabled"] and not offline["review-result"]["hidden"]
    assert states["closed"]["focus"] == "review-open"
    assert len(states["again"]["requests"]) == 1
    assert len(states["reopen"]["requests"]) == 2


def test_review_timeout_ignores_late_success(tmp_path):
    snap = history_status()
    states = scenario(tmp_path, [
        push(snap), {"hash": "#health"}, event("review-open"), {"advance": 2400}, push(snap),
        {"advance": 2700, "save": "timeout"}, push(snap), {"advance": 1000, "save": "late"},
    ], responses={OUTPUT_HISTORY: [{"delay": 6000, "body": output_history()}]})
    for state in states.values():
        assert "timed out" in state["elements"]["review-status"]["text"]
        assert state["elements"]["review-result"]["hidden"]


def edit(value, name="brightness-slider", **kwargs):
    return event(name, "change", value=value, **kwargs)


def posts(state):
    return [(r["url"], json.loads(r["body"])) for r in state["requests"] if r["method"] == "POST"]


def status(state, field="brightness"):
    return state["elements"][field + "-status"]["text"]


def test_no_writes_then_confirm_on_observation(tmp_path):
    snap = idle_snapshot()
    snap["settings"].update(output_delay_ms=137, brightness=200)
    changed = copy.deepcopy(snap)
    changed["settings"]["brightness"] = 187
    states = scenario(tmp_path, [
        push(snap, "loaded"), event("brightness-less", save="sent"),
        push(snap, "old"), push(changed, "applied"),
    ], routes={SET: OK["body"]})
    assert not states["loaded"]["requests"]
    assert states["loaded"]["elements"]["output-delay"]["value"] == "137"
    assert posts(states["sent"]) == [(SET, {"brightness": 187})]
    assert "Applying" in status(states["old"])
    assert "Applied" in status(states["applied"])


def test_two_tabs_compete_on_one_field(tmp_path):
    snap = idle_snapshot()
    other = copy.deepcopy(snap)
    other["settings"]["brightness"] = 84
    steps = [push(snap), edit(111), push(other), {"advance": 2000}, push(other),
             {"advance": 1001, "save": "conflict"}, event("brightness-current", save="discard")]
    states = scenario(tmp_path, steps, routes={SET: OK["body"]})
    assert "Could not confirm" in status(states["conflict"])
    assert "84" in status(states["conflict"])
    assert states["conflict"]["elements"]["brightness-slider"]["value"] == "111"
    assert states["discard"]["elements"]["brightness-slider"]["value"] == "84"
    assert len(posts(states["discard"])) == 1


def test_palette_registry_and_script_boundary(monkeypatch):
    import dashboard
    from settings import PALETTES

    monkeypatch.setitem(PALETTES, "</script><script>", PALETTES["default"])
    page = dashboard._assemble()
    encoded = page.split("const paletteColors = ", 1)[1].split(";\n", 1)[0]
    assert "<" not in encoded
    colors = json.loads(encoded)
    assert set(colors) == set(PALETTES)
    for key, entry in PALETTES.items():
        assert len(colors[key]) == 4
        assert colors[key] == json.loads(json.dumps(entry["colors"]))


@pytest.mark.parametrize(("response", "message"), [
    ({"status": 400, "body": {"message": "Invalid brightness"}}, "Invalid brightness"),
    ({"status": 403, "raw": "Forbidden"}, "origin"),
    ({"status": 409, "body": {"message": "Busy"}}, "conflict"),
    ({"body": {"status": "ok"}}, "Invalid reply"),
    ({"raw": "{"}, "Invalid reply"),
    ({"reject": "offline"}, "Reply lost"),
])
def test_bad_response_and_lost_ack_after_server_applied(tmp_path, response, message):
    snap = idle_snapshot()
    changed = copy.deepcopy(snap)
    changed["settings"]["brightness"] = 92
    s = scenario(tmp_path, [push(snap), edit(92), push(changed, "observed")],
                 responses={SET: [response]})["observed"]
    assert "Could not confirm" in status(s) and message in status(s)
    assert "Current" in status(s)
    assert not s["elements"]["brightness-current"]["hidden"]
    assert len(posts(s)) == 1


def test_timeout_then_late_success_cannot_confirm_new_intent(tmp_path):
    snap = idle_snapshot()
    s = scenario(tmp_path, [push(snap), edit(114), {"advance": 2500}, push(snap),
                            {"advance": 2501, "save": "expired"}, edit(51),
                            {"advance": 200}, push(snap, "late")],
                 responses={SET: [dict(OK, delay=5100), {"status": 403}]})
    assert "timed out" in status(s["expired"])
    assert "origin" in status(s["late"])
    assert s["late"]["elements"]["brightness-slider"]["value"] == "51"


def test_coalescing_and_disconnect_cancel_unsent_settings(tmp_path):
    snap = idle_snapshot()
    steps = [push(snap), edit(41), edit(42), edit(43), edit(153, "output-delay"),
             {"advance": 100, "save": "queued"}, {"event": "error", "save": "gone"},
             push(snap), {"advance": 100}, push(snap, "back"),
             event("output-delay-retry", save="retry")]
    s = scenario(tmp_path, steps, responses={SET: [dict(OK, delay=150), OK]})
    assert posts(s["queued"]) == posts(s["back"]) == [(SET, {"brightness": 41})]
    assert s["gone"]["elements"]["brightness-slider"]["disabled"]
    assert "Could not confirm" in status(s["back"])
    assert s["back"]["elements"]["brightness-slider"]["value"] == "43"
    assert posts(s["retry"])[-1] == (SET, {"output_delay_ms": 153})


def test_keyboard_repeat_one_write_and_superseding_reply(tmp_path):
    snap = idle_snapshot()
    snap["settings"]["brightness"] = 235
    slider = "brightness-slider"
    steps = [push(snap), event(slider, "focus"), event(slider, "keydown", key="ArrowLeft")]
    for value in range(234, 228, -1):
        steps += [event(slider, "input", value=value), edit(value), push(snap, str(value))]
    steps += [event(slider, "keyup", key="ArrowLeft"), edit(229), edit(180), edit(172),
              {"advance": 80, "save": "newest"}]
    s = scenario(tmp_path, steps, responses={SET: [dict(OK, delay=80), OK]})
    for value in range(234, 228, -1):
        state = s[str(value)]
        assert state["focus"] == slider
        assert state["elements"][slider]["value"] == str(value)
        assert not posts(state)
    assert posts(s["newest"]) == [(SET, {"brightness": 229}), (SET, {"brightness": 172})]


def test_only_single_edits_and_no_flash_in_look(tmp_path):
    snap = idle_snapshot()
    s = scenario(tmp_path, [push(snap, "init"), event("effect-blur", "change", checked=False),
                            edit(81, "idle-speed"), edit(125, "output-delay", save="changed")],
                 routes={SET: OK["body"]})
    assert "effect-calibration" not in s["init"]["elements"]
    assert posts(s["changed"]) == [(SET, {"effects": {"blur": False}}),
                                   (SET, {"idle": {"speed": 81}}), (SET, {"output_delay_ms": 125})]


def running():
    snap = idle_snapshot()
    snap.update(test_active=True, test_pattern="verse", bpm=325)
    snap["game_state"].update(state="test")
    return snap


def test_missing_check_progress_still_locks_controls_and_allows_stop(tmp_path):
    states = scenario(tmp_path, [
        {"hash": "#check"}, push(band_running(), "active"), event("start-test"),
        event("strobe-off"), event("stop-here", save="sent"),
    ], routes={TEST: OK["body"]})
    active = states["active"]["elements"]
    assert active["start-test"]["disabled"]
    assert active["strobe-off"]["disabled"]
    assert not active["stop-here"]["hidden"] and not active["stop-here"]["disabled"]
    assert "Band check" in active["active-test"]["text"]
    assert posts(states["sent"]) == [(TEST, {"action": "stop"})]


def test_band_layout_confirm_and_retry_only_the_toggle(tmp_path):
    ready = band_ready()
    changed = band_ready()
    changed["settings"]["effects"]["band_layout"] = True
    field = "effect-band_layout"
    states = scenario(tmp_path, [
        {"hash": "#look"}, push(ready), event(field, "focus"), event(field, "change", checked=True),
        push(ready, "lost"), event(field + "-retry"), push(ready, "old"),
        push(changed, "current"), {"hash": "#check"}, {"hash": "#look", "save": "back"},
    ], responses={SET: [{"reject": "offline"}, OK]})
    assert "Reply lost" in status(states["lost"], field)
    assert "Current Off" in status(states["old"], field)
    assert "Applied" in status(states["current"], field)
    assert states["current"]["focus"] == field
    assert states["current"]["elements"][field]["checked"]
    assert posts(states["back"]) == [(SET, {"effects": {"band_layout": True}})] * 2


@pytest.mark.parametrize("action", ["band_check", "beat_check"])
def test_pending_checks_lock_each_other_until_status(tmp_path, action):
    ready = band_ready()
    active = dict(band_running(), test_pattern=action)
    states = scenario(tmp_path, [
        {"hash": "#check"}, push(ready), event("start-" + action.replace("_", "-"), save="posting"),
        event("start-band-check"), event("start-beat-check"), event("start-test"), event("strobe-off"),
        {"advance": 100, "save": "accepted"}, push(active, "active"),
        event("start-band-check"), event("start-beat-check"), event("stop", save="sent"),
    ], responses={TEST: [dict(OK, delay=100), OK]})
    for step in ("posting", "accepted", "active"):
        view = states[step]["elements"]
        for key in ("start-band-check", "start-beat-check", "pattern", "test-bpm", "start-test",
                    "strobe-off", "strobe-fast", "start-flash"):
            assert view[key]["disabled"]
        assert view["band-check-reason"]["text"]
    assert not states["active"]["elements"]["stop"]["disabled"]
    assert posts(states["sent"]) == [(TEST, {"action": action}), (TEST, {"action": "stop"})]


@pytest.mark.parametrize(("reply", "error"), [
    ({"status": 409, "body": {"message": "Busy"}}, "conflict"),
    ({"reject": "offline"}, "Reply lost"),
])
def test_band_check_uncertain_reply_never_replays(tmp_path, reply, error):
    ready = band_ready()
    states = scenario(tmp_path, [
        push(ready), event("start-band-check", save="failed"), push(band_running(), "other"),
        {"hash": "#look"}, {"hash": "#check"}, push(ready, "stopped"),
    ], responses={TEST: [reply]})
    assert error in status(states["failed"], "pattern")
    assert states["other"]["elements"]["start-band-check"]["disabled"]
    assert states["stopped"]["elements"]["test-note"]["text"] == "Test stopped"
    assert posts(states["stopped"]) == [(TEST, {"action": "band_check"})]


def test_band_check_rerun_preserves_next_pattern_and_tempo(tmp_path):
    ready = band_ready()
    active = band_running()
    done = dict(ready, test_ended="band_complete")
    states = scenario(tmp_path, [
        {"hash": "#check"}, push(ready), edit("sweep", "pattern"), edit(137, "test-bpm"),
        event("start-band-check", "focus"), event("start-band-check"), push(active, "running"),
        push(done, "end"), event("start-band-check", "focus"), event("start-band-check"),
        push(active), event("stop-here"),
        push(ready, "stopped"), event("start-test", save="sent"),
    ], routes={TEST: OK["body"]})
    assert states["running"]["focus"] == "stop-here"
    for name, note in (("end", "Band check complete"), ("stopped", "Test stopped")):
        assert states[name]["focus"] == "test-note"
        view = states[name]["elements"]
        assert view["test-note"]["text"] == note
        assert view["pattern"]["value"] == "sweep" and view["test-bpm"]["value"] == "137"
    assert posts(states["sent"]) == [(TEST, {"action": "band_check"})] * 2 + [
        (TEST, {"action": "stop"}), (TEST, {"action": "pattern", "pattern": "sweep", "bpm": 137})]


def test_band_check_in_another_tab_preserves_a_tempo_drag_without_sending_it(tmp_path):
    tempo = "test-bpm"
    states = scenario(tmp_path, [
        {"hash": "#check"}, push(band_ready()), event(tempo, "pointerdown"),
        event(tempo, "input", value=164), push(band_running()), event(tempo, "pointerup"),
        push(band_ready(), "idle"), event("start-test", save="sent"),
    ], routes={TEST: OK["body"]})
    assert states["idle"]["elements"][tempo]["value"] == "164"
    assert posts(states["sent"]) == [(TEST, {"action": "pattern", "pattern": "default", "bpm": 164})]


def test_band_check_names_blockers(tmp_path):
    ready = band_ready()
    flash, failed, partial = band_ready(), band_ready(), band_ready()
    flash["settings"]["effects"]["calibration"] = True
    failed["render"]["alive"] = False
    del partial["strobe_hz"]
    steps = []
    for snap, name in [(dict(live_snapshot(), band_check_supported=True), "YARG"),
                       (flash, "flash"), (dict(ready, strobe_hz=2), "strobe"),
                       (dict(running(), band_check_supported=True), "test"),
                       (failed, "Output unavailable"), (partial, "complete")]:
        steps += [push(snap, name), event("start-band-check")]
    states = scenario(tmp_path, [*steps, {"save": "blocked"}])
    for name, state in states.items():
        if name != "blocked":
            assert state["elements"]["start-band-check"]["disabled"]
            assert name in state["elements"]["band-check-reason"]["text"]
    assert not posts(states["blocked"])


def test_controls_dispatch_and_end_reason(tmp_path):
    snap = idle_snapshot()
    takeover = live_snapshot()
    takeover["test_ended"] = "yarg"
    s = scenario(tmp_path, [
        push(snap), edit("verse", "pattern"), edit(111, "test-bpm"), event("start-test"),
        push(running(), "active"), event("stop"), push(takeover, "taken"), push(takeover, "again"),
        event("start-test", save="locked"),
    ], routes={TEST: OK["body"]})
    assert "325 BPM" in s["active"]["elements"]["active-test"]["text"]
    assert posts(s["locked"]) == [(TEST, {"action": "pattern", "pattern": "verse", "bpm": 111}),
                                  (TEST, {"action": "stop"})]
    assert "YARG" in s["taken"]["elements"]["test-note"]["text"]
    assert s["again"]["elements"]["start-test"]["disabled"]


def test_dialog_revalidates_and_escape_restores_focus(tmp_path):
    s = scenario(tmp_path, [
        {"hash": "#check"}, push(running()), event("strobe-fast", save="modal"),
        event("confirm-action", "keydown", key="Escape", save="closed"), event("strobe-fast"),
        push(live_snapshot()), event("accept-action", save="changed"),
        push(idle_snapshot()), event("power-off"), event("accept-action", save="power"),
    ], routes={POWER: OK["body"]})
    assert s["modal"]["focus"] == "cancel-action"
    assert s["closed"]["focus"] == "strobe-fast"
    assert not posts(s["changed"])
    assert posts(s["power"]) == [(POWER, {"action": "off"})]


def test_stops_bypass_busy_edits_and_keep_failures(tmp_path):
    snap = running()
    snap["settings"]["effects"]["calibration"] = True
    s = scenario(tmp_path, [push(snap), edit(51), event("stop"), event("end-flash", save="stops")],
                 responses={SET: [dict(OK, delay=500), OK], TEST: [{"status": 409}]})["stops"]
    assert posts(s) == [(SET, {"brightness": 51}), (TEST, {"action": "stop"}),
                        (SET, {"effects": {"calibration": False}})]
    assert "conflict" in status(s, "pattern")


def test_idle_failure_preserves_ids_and_retry_patches_only_choice(tmp_path):
    snap = idle_snapshot()
    snap["settings"]["idle"]["effect"] = 222
    s = scenario(tmp_path, [push(snap), event("idle-look", "toggle", open=True, save="failed"),
                            event("choices-retry"), edit(1, "idle-effect", save="changed")],
                 responses={"/api/wled": [{"reject": "offline"},
                                          {"body": {"effects": ["A", "B"], "palettes": ["C"]}}]})
    assert s["failed"]["elements"]["idle-effect"]["value"] == "222"
    assert not posts(s["failed"])
    assert posts(s["changed"]) == [(SET, {"idle": {"effect": 1}})]


def test_delayed_acknowledgement_needs_another_snapshot(tmp_path):
    snap = idle_snapshot()
    observed = copy.deepcopy(snap)
    observed["settings"]["brightness"] = 76
    states = scenario(tmp_path, [push(snap), edit(76), push(observed),
                                 {"advance": 20, "save": "ack"}, push(observed, "current")],
                      responses={SET: [dict(OK, delay=20)]})
    assert "Applying" in status(states["ack"])
    assert "Applied" in status(states["current"])


def test_disconnect_during_drag_and_saved_delay(tmp_path):
    snap = idle_snapshot()
    snap["settings"]["output_delay_ms"] = 137
    s = scenario(tmp_path, [
        push(snap), event("brightness-slider", "pointerdown"),
        event("brightness-slider", "input", value=75), {"event": "error"},
        push(snap), event("brightness-slider", "pointerup", save="draft"),
        event("brightness-retry", save="sent"),
    ], routes={SET: OK["body"]})
    assert not posts(s["draft"])
    assert s["draft"]["elements"]["output-delay"]["value"] == "137"
    assert s["draft"]["elements"]["brightness-slider"]["value"] == "75"
    assert posts(s["sent"]) == [(SET, {"brightness": 75})]


def test_flash_only_while_playing_and_recheck_before_confirm(tmp_path):
    snap = live_snapshot()
    snap["game_state"].update(state="playing", connected=True)
    snap["strobe_hz"] = 0
    paused = copy.deepcopy(snap)
    paused["game_state"]["state"] = "paused"
    s = scenario(tmp_path, [
        {"hash": "#check"}, push(snap), event("start-flash", save="asked"), push(paused),
        event("accept-action", save="cancelled"), push(snap), event("start-flash"),
        event("accept-action", save="accepted"),
    ], routes={SET: OK["body"]})
    assert s["asked"]["focus"] == "cancel-action"
    assert not posts(s["cancelled"])
    assert posts(s["accepted"]) == [(SET, {"effects": {"calibration": True}})]


def test_tempo_strobe_and_immediate_off(tmp_path):
    snap = running()
    changed = copy.deepcopy(snap)
    changed.update(bpm=120, strobe_hz=0)
    s = scenario(tmp_path, [
        {"hash": "#check"}, push(snap), edit(120, "test-bpm"), push(changed),
        event("strobe-fast"), event("accept-action"), event("strobe-off", save="sent"),
    ], routes={TEST: OK["body"]})["sent"]
    assert posts(s) == [(TEST, {"action": "bpm", "bpm": 120}),
                        (TEST, {"action": "strobe", "level": "fast"}),
                        (TEST, {"action": "strobe", "level": "off"})]


def test_disabled_fields_and_invalid_settings_do_not_dispatch(tmp_path):
    snap = idle_snapshot()
    del snap["settings"]["brightness"]
    snap["settings"]["effects"]["blur"] = False
    state = scenario(tmp_path, [
        push(snap), edit(12), edit(100, "blur"), edit("bad", "fps"), edit("other", "direction"),
        edit(999, "output-delay"), edit(256, "idle-effect"), edit(11, "idle-speed", save="partial"),
    ])["partial"]
    assert state["elements"]["brightness-slider"]["disabled"]
    assert state["elements"]["blur"]["disabled"]
    assert posts(state) == [(SET, {"idle": {"speed": 11}})]


def test_power_requested_until_cached_state_moves(tmp_path):
    snap = idle_snapshot()
    s = scenario(tmp_path, [
        {"hash": "#check"}, push(snap), event("power-off"), event("accept-action"),
        push(snap, "pending"), push(off_snapshot(), "off"),
    ], routes={POWER: OK["body"]})
    assert "requested" in status(s["pending"], "power")
    assert "Off" in status(s["off"], "power")
    assert len(posts(s["off"])) == 1


def test_zero_alignment_and_local_end_focus(tmp_path):
    snap = idle_snapshot()
    snap["settings"].update(output_delay_ms=0, cue_fade_ms=0, brightness=0)
    flash = copy.deepcopy(snap)
    flash["settings"]["effects"]["calibration"] = True
    power = snap["wled_power"]
    power.update(remaining=1778, wifi={"signal": 100, "rssi": -48, "channel": 6})
    states = scenario(tmp_path, [
        {"hash": "#check"}, event("output-delay", "focus", value=""),
        event("cue-fade", "focus", value=""), push(snap, "zero"),
        push(running()), event("stop-here", "focus"), event("stop-here"), push(snap, "ended"),
        push(flash), event("end-here", "focus"), event("end-here"), push(snap, "dark"),
    ])
    els = states["zero"]["elements"]
    for key in ["output-delay", "cue-fade", "brightness-slider"]:
        assert els[key]["value"] == "0"
    assert "30 min" in els["power-timer"]["text"]
    assert els["wifi-info"]["text"].endswith("6")
    assert states["ended"]["focus"] == "test-note"
    assert states["dark"]["focus"] == "flash-note"


def test_beat_check_capability_controls_and_status(tmp_path):
    old = idle_snapshot()
    old.pop("beat_check_supported", None)
    ready = dict(old, beat_check_supported=True)
    starting = dict(running(), beat_check_supported=True, test_pattern="beat_check",
                    beat_check={"phase": "starting", "cue": "Warm Automatic", "beat": None})
    moving = dict(starting, beat_check={"phase": "running", "cue": "Cool Automatic", "beat": 9})
    states = scenario(tmp_path, [
        {"hash": "#check"}, push(old, "old"), event("start-beat-check"),
        push(ready, "ready"), event("start-beat-check"), push(starting, "starting"),
        push(moving, "moving"), edit(90, "test-bpm"), event("start-test"),
        event("strobe-off"), event("start-beat-check"), event("stop-here", save="sent"),
        push(dict(ready, test_ended="complete"), "done"),
    ], routes={TEST: OK["body"]})
    assert states["old"]["elements"]["beat-check"]["hidden"]
    assert not states["ready"]["elements"]["start-beat-check"]["disabled"]
    assert "Starting…" in states["starting"]["elements"]["active-test"]["text"]
    view = states["moving"]["elements"]
    assert "Cool Automatic · Beat 9 of 24 · 120 BPM" in view["active-test"]["text"]
    for key in ("test-bpm", "start-test", "pattern", "strobe-off", "strobe-fast", "start-beat-check"):
        assert view[key]["disabled"]
    assert not view["stop-here"]["hidden"]
    assert posts(states["sent"]) == [(TEST, {"action": "beat_check"}), (TEST, {"action": "stop"})]
    assert states["done"]["elements"]["test-note"]["text"] == "Beat check complete"


def test_beat_check_conflicts_and_unavailable(tmp_path):
    idle = dict(idle_snapshot(), beat_check_supported=True)
    flash = copy.deepcopy(idle)
    flash["settings"]["effects"]["calibration"] = True
    starting = dict(running(), beat_check_supported=True, test_pattern="beat_check",
                    beat_check={"phase": "starting", "cue": "Warm Automatic", "beat": None})
    states = scenario(tmp_path, [
        push(dict(live_snapshot(), beat_check_supported=True)), event("start-beat-check"),
        push(flash), event("start-beat-check"), push(dict(idle, strobe_hz=2)), event("start-beat-check"),
        push(dict(running(), beat_check_supported=True)), event("start-beat-check", save="blocked"),
        push(starting), push(dict(idle, test_ended="unavailable"), "end"),
    ])
    assert posts(states["blocked"]) == []
    assert states["end"]["elements"]["test-note"]["text"] == "Output unavailable"


def test_check_finishing_before_post_reply_does_not_lock_the_picker(tmp_path):
    ready = dict(idle_snapshot(), beat_check_supported=True)
    states = scenario(tmp_path, [
        push(ready), event("start-beat-check"),
        push(dict(running(), beat_check_supported=True, test_pattern="beat_check",
                  beat_check={"phase": "starting", "cue": "Warm Automatic", "beat": None})),
        push(dict(ready, test_ended="unavailable")), {"advance": 200},
        push(dict(ready, test_ended="unavailable")), {"advance": 2000}, push(ready), {"advance": 1001},
        push(ready, "again"),
    ], responses={TEST: [dict(OK, delay=100)]})
    assert not states["again"]["elements"]["start-beat-check"]["disabled"]
    assert posts(states["again"]) == [(TEST, {"action": "beat_check"})]
