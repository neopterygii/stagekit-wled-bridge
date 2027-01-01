"""The dashboard's JavaScript parses, loads and survives real snapshots.

`status_server.STATUS_HTML` is one Python string holding the whole page. A
syntax error in its script passes every other test and ships a blank
dashboard. These tests run the script in Node: a syntax check, then a smoke
test against stand-in browser objects (`tests/fixtures/dashboard_stub.js`) fed
with snapshots built by the real `StatusTracker.snapshot()`.

Skipped, with the reason, when `node` is not installed; on CI that is a failure.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from anomalies import AnomalyLog  # noqa: E402
from config import LED_COUNT  # noqa: E402
from effects.cue_engine import CueEngine  # noqa: E402
from effects.mapper import LEDMapper  # noqa: E402
from main import DeviceMode, RenderThread, WLEDPowerManager  # noqa: E402
from protocol.yarg_packet import CueByte  # noqa: E402
from settings import BridgeSettings  # noqa: E402
from status_server import STATUS_HTML, StatusTracker
from version import BUILD_INFO  # noqa: E402

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(
    NODE is None, reason="node is not on PATH; the dashboard script cannot be checked")

STUB = Path(__file__).resolve().parent / "fixtures" / "dashboard_stub.js"
_NO_SETTINGS_FILE = "/proc/dashboard-js-tests-have-no-settings/settings.json"
_SCRIPT = re.compile(r"<script\b[^>]*>(.*?)</script>", re.DOTALL)


def page_scripts() -> list[str]:
    return _SCRIPT.findall(STATUS_HTML)


# ── snapshots ───────────────────────────────────────────────────────────


class _Api:
    """WLEDApi stand-in: the attributes power_snapshot() and capabilities() read."""

    reachable = True
    wifi_info = {"rssi": -58, "signal": 84, "channel": 6, "bssid": "00:00:00:00:00:00"}
    effects = ["Solid", "Blink", "Breathe"]
    palettes = ["Default", "Party"]
    realtime_timeout_ms = 2500


class _Sink:
    frames_sent = 0

    def send_pixels(self, data):
        self.frames_sent += 1

    def stats(self):
        return {"send_us_avg": 0.0, "send_us_max": 0.0,
                "send_errors": 0, "frames_sent": self.frames_sent}


def _bridge(mode: str):
    """A tracker wired to real collaborators, with the strip in `mode`."""
    clock = lambda: 1000.0  # noqa: E731
    tracker = StatusTracker()
    tracker._sse_queues.append(object())    # a dashboard is watching: build previews
    settings = BridgeSettings(path=_NO_SETTINGS_FILE, warn_unwritable=False)
    power = WLEDPowerManager(_Api(), idle_timeout=1800, settings=settings)
    power._wled_on = mode != DeviceMode.OFF
    power._output_live = mode == DeviceMode.LIVE
    assert power.mode == mode

    engine = CueEngine(clock=clock)
    engine.bpm = 120.0
    thread = RenderThread(engine, LEDMapper(LED_COUNT, clock=clock), _Sink(),
                          tracker, settings, power)
    tracker.render_thread = thread
    tracker.anomalies = AnomalyLog(directory=None, clock=lambda: 1_700_000_000.0)
    return tracker, settings, power, engine, thread


def live_snapshot() -> dict:
    """Mid-song: a cue, a strobe, star power, a venue, and one open warning."""
    tracker, settings, power, engine, thread = _bridge(DeviceMode.LIVE)
    tracker.on_packet()
    tracker.on_cue(CueByte.CHORUS)
    engine.on_cue(CueByte.CHORUS)
    tracker.on_beat(1)
    tracker.on_scene(2)
    tracker.on_venue_size(1)
    tracker.on_song_section(2)
    tracker.on_camera_cut(1, 1)
    tracker.on_star_power(True, 0.5, 2)
    thread.render_frame(1000.0, 40)
    thread.render_frame(1001.0, 40)     # past the cue cross-fade from black
    log = tracker.anomalies
    log.start("for the dashboard test")
    log.det.cond(log.clock(), "wled_slow_http", True, msg="WLED took 900 ms <to> answer")
    log._flush()
    snap = tracker.snapshot(power, settings)
    snap["render"]["alive"] = True  # test renders synchronously without a thread
    assert snap["output_live"] is True and any(snap["preview"]["strip"])
    assert snap["anomalies"]["open"] and snap["anomalies"]["recent"]
    return snap


def idle_snapshot() -> dict:
    tracker, settings, power, _, thread = _bridge(DeviceMode.IDLE)
    thread.render_frame(1000.0, 40)
    snap = tracker.snapshot(power, settings)
    snap["render"]["alive"] = True  # test renders synchronously without a thread
    assert snap["output_live"] is False and snap["preview"]["source"] == DeviceMode.IDLE
    return snap


def band_ready():
    snap = dict(idle_snapshot(), beat_check_supported=True, band_check_supported=True)
    settings = snap["settings"]
    settings["effect_toggles"]["band_layout"] = {
        "label": "Band layout", "description": "Group chart accents with their camera positions.",
    }
    settings["effects"].update(band_layout=False, mirror=False)
    return snap


def band_running():
    snap = band_ready()
    snap.update(test_active=True, test_pattern="band_check", bpm=120)
    snap["game_state"]["state"] = "test"
    return snap


def off_snapshot() -> dict:
    tracker, settings, power, _, thread = _bridge(DeviceMode.OFF)
    thread.render_frame(1000.0, 40)
    snap = tracker.snapshot(power, settings)
    snap["render"]["alive"] = True  # test renders synchronously without a thread
    assert snap["wled_power"]["on"] is False
    return snap


def older_bridge_snapshot() -> dict:
    """What a bridge from before the version line and the Health card sends."""
    snap = idle_snapshot()
    del snap["version"], snap["anomalies"], snap["game_state"]
    snap["stagekit"].pop("timing", None)
    snap["preview"].pop("sample_ms", None)
    return snap


def bare_snapshot() -> dict:
    """No power manager, settings or render thread: StatusTracker on its own."""
    return StatusTracker().snapshot()


# ── tests ───────────────────────────────────────────────────────────────


def test_the_page_has_exactly_one_inline_script():
    """The checks below cover every script on the page; say so if that changes."""
    scripts = page_scripts()
    assert len(scripts) == 1
    assert "new EventSource('/events')" in scripts[0]
    assert "<script src" not in STATUS_HTML


def test_ci_does_not_skip_these_tests():
    """A skip is right on a laptop without node. On CI it would hide the check."""
    if os.environ.get("CI"):
        assert NODE is not None, "node is missing on the CI runner; add actions/setup-node"


@needs_node
def test_script_is_valid_javascript(tmp_path):
    for n, source in enumerate(page_scripts()):
        path = tmp_path / f"dashboard_{n}.js"
        path.write_text(source, encoding="utf-8")
        result = subprocess.run([NODE, "--check", str(path)],
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr


def test_dashboard_loads_from_an_unrelated_directory(tmp_path):
    import dashboard

    package = Path(dashboard.__file__).parent
    for name in dashboard.FILES:
        assert (package / name).is_file(), name
    result = subprocess.run(
        [sys.executable, "-B", "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); import status_server; "
         "sys.stdout.buffer.write(status_server.STATUS_HTML.encode())", str(package.parent)],
        cwd=tmp_path, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert result.stdout == STATUS_HTML.encode()


def test_missing_dashboard_file_stops_startup(tmp_path):
    import dashboard

    package = tmp_path / "dashboard"
    shutil.copytree(Path(dashboard.__file__).parent, package)
    (package / "page.html").unlink()
    result = subprocess.run([sys.executable, "-B", "-c", "import dashboard"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert "FileNotFoundError" in result.stderr and "page.html" in result.stderr


def _run(tmp_path, snapshots=(), script: str | None = None, **scenario):
    (tmp_path / "dashboard.js").write_text(
        page_scripts()[0] if script is None else script, encoding="utf-8")
    (tmp_path / "page.html").write_text(STATUS_HTML, encoding="utf-8")
    _, _, power, _, _ = _bridge(DeviceMode.IDLE)
    (tmp_path / "input.json").write_text(json.dumps({
        "snapshots": [{"name": name, "data": data} for name, data in snapshots],
        "routes": {"/api/wled": power.capabilities()},
        **scenario,
    }), encoding="utf-8")
    return subprocess.run(
        [NODE, "--unhandled-rejections=strict", str(STUB),
         str(tmp_path / "dashboard.js"), str(tmp_path / "page.html"),
         str(tmp_path / "input.json")],
        capture_output=True, text=True, timeout=60)


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    """The page after each snapshot in turn: {snapshot name: {element id: state}}."""
    if NODE is None:
        pytest.skip("node is not on PATH; the dashboard script cannot be run")
    result = _run(tmp_path_factory.mktemp("dashboard"), [
        ("live", live_snapshot()),
        ("idle", idle_snapshot()),
        ("off", off_snapshot()),
        ("older", older_bridge_snapshot()),
        ("bare", bare_snapshot()),
        ("live_again", live_snapshot()),
    ])
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def older_page(tmp_path_factory):
    """A freshly loaded page whose first snapshots come from an older bridge.

    Separate from `page` because the script keeps state between snapshots: the
    build line is written once, so after a live snapshot the code that reads
    `version` never runs again.
    """
    if NODE is None:
        pytest.skip("node is not on PATH; the dashboard script cannot be run")
    result = _run(tmp_path_factory.mktemp("older"), [
        ("older", older_bridge_snapshot()),
        ("bare", bare_snapshot()),
    ])
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_script_loads_and_survives_every_snapshot(page):
    assert set(page) == {"live", "idle", "off", "older", "bare", "live_again", "after_error"}


def test_live_snapshot_reaches_the_page(page):
    live = page["live"]
    assert live["cue"]["text"] == "Chorus"
    assert live["conn"]["text"] == "State unavailable"
    assert live["send"]["text"] == "Sending DDP"
    assert live["strip-note"]["text"] == "Outgoing sample"
    assert not live["strip-canvas"]["hidden"]


def test_build_label_is_written_from_the_snapshot(page):
    assert page["live"]["build-label"]["text"] == BUILD_INFO["label"]


def test_not_sending_note_names_the_reason(page):
    assert page["idle"]["strip-note"]["text"] == "Idle look · no DDP"
    assert page["off"]["strip-note"]["text"] == "Power off · no DDP"
    assert page["live_again"]["strip-note"]["text"] == "Outgoing sample"


def test_strip_preview_is_painted_only_while_live(page):
    """`lit` is how many pixels of the last canvas paint had any colour."""
    assert page["live"]["strip-canvas"]["lit"] > 0
    assert page["idle"]["strip-canvas"]["hidden"]
    assert page["off"]["strip-canvas"]["hidden"]
    assert page["live_again"]["strip-canvas"]["lit"] > 0


def test_health_card_lists_the_open_warning_escaped(page):
    live = page["live"]
    assert "warn" in live["anomaly-card"]["cls"].split()
    assert "wled_slow_http" in live["anomaly-open"]["text"]
    assert "<to>" in live["anomaly-open"]["text"]
    assert "<to>" not in live["anomaly-open"]["html"]
    assert "bridge_start" in live["anomaly-recent"]["text"]


def test_older_bridge_payload_does_not_break_the_page(page, older_page):
    """An absent status block cannot prove detection is disabled."""
    assert "Detection unavailable" in page["older"]["anomaly-state"]["text"]
    assert "Detection unavailable" in older_page["older"]["anomaly-state"]["text"]
    assert older_page["older"]["build-label"]["text"] == ""
    assert older_page["bare"]["build-label"]["text"] == BUILD_INFO["label"]


@needs_node
def test_band_capabilities_and_positions_follow_current_settings(tmp_path):
    old = idle_snapshot()
    old.pop("band_check_supported", None)
    old["settings"]["effects"].pop("band_layout", None)
    old["settings"]["effect_toggles"].pop("band_layout", None)
    normal, reverse, unknown, mirror = (band_ready() for _ in range(4))
    normal["settings"]["direction"] = "normal"
    reverse["settings"]["direction"] = "reverse"
    del unknown["settings"]["direction"]
    mirror["settings"]["effects"]["mirror"] = True
    s = scenario(tmp_path, [
        push(old, "old"), {"hash": "#look"}, push(normal, "normal"), push(reverse, "reverse"),
        push(unknown, "unknown"), push(mirror, "mirror"), {"hash": "#check"}, push(old, "back"),
    ])
    assert "effect-band_layout" not in s["old"]["elements"]
    assert s["old"]["elements"]["band-check"]["hidden"]
    assert s["back"]["elements"]["effect-band_layout-field"]["hidden"]
    assert s["back"]["elements"]["band-check"]["hidden"]
    assert not s["normal"]["elements"]["band-check"]["hidden"]
    order = "effect-band_layout-order"
    assert s["normal"]["elements"][order]["text"] == "Drums · Guitar · Bass · Keys · Vocals"
    assert s["reverse"]["elements"][order]["text"] == "Vocals · Keys · Bass · Guitar · Drums"
    assert s["unknown"]["elements"][order]["text"] == ""
    assert s["mirror"]["elements"][order]["text"] == (
        "Mirror is on. Both ends combine Drums and Vocals. Guitar and Keys also overlap.")
    assert not s["back"]["requests"]


@needs_node
def test_band_mode_follows_disabled_effects(tmp_path):
    ready, some, all_off = band_ready(), band_ready(), band_ready()
    some["settings"]["effects"].update(band_layout=True, vocal_ribbon=False, camera_cut=False)
    all_off["settings"]["effects"].update(note_accents=False, vocal_ribbon=False,
                                          performer_bias=False, camera_cut=False)
    states = scenario(tmp_path, [push(ready, "off"), push(some, "some"), push(all_off, "all")])
    assert states["off"]["elements"]["band-mode"]["text"] == "Band layout off"
    assert states["some"]["elements"]["band-mode"]["text"] == (
        "Band layout on · Vocal Ribbon off · Camera Cuts off")
    assert states["all"]["elements"]["band-mode"]["text"] == "Band layout off · Accents off · Verse only"
    assert not states["all"]["elements"]["start-band-check"]["disabled"]


def test_idle_editor_is_filled_from_the_wled_capabilities(tmp_path):
    """/api/wled is fetched once and its names become the select options."""
    states = scenario(tmp_path, [push(idle_snapshot(), "initial"),
                                 {"id": "idle-look", "event": "toggle", "open": True},
                                 {"id": "idle-look", "event": "toggle", "open": False},
                                 {"id": "idle-look", "event": "toggle", "open": True, "save": "loaded"}])
    assert not states["initial"]["requests"]
    assert [r["url"] for r in states["loaded"]["requests"]] == ["/api/wled"]
    elements = states["loaded"]["elements"]
    assert elements["idle-effect"]["kids"] == len(_Api.effects)
    assert elements["idle-palette"]["kids"] == len(_Api.palettes)


def test_no_element_ever_reads_undefined_or_nan(page, older_page):
    for pages in (page, older_page):
        for name, elements in pages.items():
            for element_id, state in elements.items():
                for field in ("text", "html"):
                    assert not re.search(r"\bundefined\b|\bNaN\b", state[field]), (
                        f"#{element_id} after the {name} snapshot: {state[field]!r}")


def test_stream_error_shows_reconnecting(page):
    assert page["after_error"]["conn"]["text"] == "Reconnecting…"
    assert page["after_error"]["connection"]["hidden"] is False


@needs_node
def test_the_harness_fails_when_the_script_throws(tmp_path):
    """The smoke test can fail: a reference to a missing element is caught."""
    broken = page_scripts()[0].replace(
        "document.getElementById('conn')", "document.getElementById('no-such-element')", 1)
    assert broken != page_scripts()[0]
    result = _run(tmp_path, [("live", live_snapshot())], script=broken)
    assert result.returncode != 0
    assert "TypeError" in result.stderr


@needs_node
def test_scripted_timers_and_controls(tmp_path):
    result = _run(tmp_path, steps=[
        {"source": 0, "event": "open"},
        {"source": 0, "event": "message", "data": off_snapshot()},
        {"id": "brightness-slider", "event": "focus"},
        {"id": "brightness-slider", "event": "pointerdown"},
        {"id": "brightness-slider", "event": "input", "value": "24"},
        {"advance": 79, "save": "editing"},
        {"id": "brightness-slider", "event": "input", "value": "42"},
        {"advance": 79, "save": "replaced"},
        {"id": "brightness-slider", "event": "pointerup"},
        {"advance": 1, "save": "sent"},
        {"id": "brightness-slider", "event": "blur"},
        {"id": "power-on", "event": "click", "save": "confirm"},
        {"id": "accept-action", "event": "click", "save": "toggle"},
    ])
    assert result.returncode == 0, result.stderr
    states = json.loads(result.stdout)
    for name in ("editing", "replaced"):
        assert states[name]["focus"] == "brightness-slider"
        assert not states[name]["requests"]
    sent = states["sent"]
    assert sent["now"] == 159
    assert sent["elements"]["conn"]["text"] == "Waiting for YARG"
    assert len(sent["requests"]) == 1
    assert sent["requests"][0]["method"] == "POST"
    assert json.loads(sent["requests"][0]["body"]) == {"brightness": 42}
    assert states["confirm"]["focus"] == "cancel-action"
    assert len(states["confirm"]["requests"]) == 1
    assert states["toggle"]["focus"] == "power-on"
    assert states["toggle"]["requests"][-1]["url"] == "/api/power"
    assert json.loads(states["toggle"]["requests"][-1]["body"]) == {"action": "on"}


@needs_node
def test_clock_orders_frames_timers_and_promise_reactions(tmp_path):
    script = """
        const label = document.getElementById('conn');
        const start = Date.now();
        const mark = x => label.textContent += x;
        setTimeout(() => mark('last'), 20);
        setTimeout(() => {
          mark('first');
          Promise.resolve().then(() => mark('promise'));
          setTimeout(() => mark('nested'), 5);
        }, 5);
        setTimeout(() => mark('tie'), 5);
        const id = requestAnimationFrame(() => mark('cancelled'));
        cancelAnimationFrame(id);
        requestAnimationFrame(t => mark('frame' + t + '/' + (Date.now() - start)));
    """
    result = _run(tmp_path, script=script, steps=[
        {"advance": 4, "save": "early"}, {"advance": 16, "save": "done"}])
    assert result.returncode == 0, result.stderr
    states = json.loads(result.stdout)
    assert states["early"]["elements"]["conn"]["text"] == ""
    assert states["done"]["elements"]["conn"]["text"] == "firstpromisetienestedframe16/16last"


@needs_node
def test_fetch_outcomes_including_late_and_malformed_replies(tmp_path):
    script = """
        const label = document.getElementById('conn');
        for (let i = 0; i < 5; i++) {
          fetch('/write', {method: 'POST', body: String(i)}).then(async r => {
            try {
              const body = await r.json();
              label.textContent += [r.status, r.ok, body.reason].join('/') + ' ';
            } catch { label.textContent += 'bad-json '; }
          }, () => label.textContent += 'offline ');
        }
    """
    result = _run(tmp_path, script=script, responses={"/write": [
        {"delay": 50, "body": {"reason": "late"}},
        {"reject": "offline"},
        {"status": 403, "body": {"reason": "refused"}},
        {"status": 409, "body": {"reason": "busy"}},
        {"raw": "{"},
    ]}, steps=[{"save": "early"}, {"advance": 50, "save": "done"}])
    assert result.returncode == 0, result.stderr
    states = json.loads(result.stdout)
    early = "offline 403/false/refused 409/false/busy bad-json "
    assert states["early"]["elements"]["conn"]["text"] == early
    assert states["done"]["elements"]["conn"]["text"] == early + "200/true/late "
    assert [r["body"] for r in states["done"]["requests"]] == list("01234")


@needs_node
def test_visibility_and_event_source_generations(tmp_path):
    script = """
        const label = document.getElementById('conn');
        let stream;
        function connect() {
          stream = new EventSource('/feed');
          stream.onopen = () => label.textContent += 'open ';
          stream.onmessage = e => label.textContent += e.target === stream ? e.data : 'late ';
          stream.onerror = e => label.textContent += 'error' + e.target.readyState;
        }
        document.addEventListener('visibilitychange', () => {
          if (document.hidden) stream.close();
          else connect();
        });
        connect();
    """
    result = _run(tmp_path, script=script, steps=[
        {"source": 0, "event": "open"},
        {"source": 0, "event": "message", "data": 123},
        {"source": 0, "event": "error", "save": "retry"},
        {"hidden": True, "save": "hidden"},
        {"hidden": False},
        {"source": 0, "event": "message", "raw": "ignored"},
        {"source": 0, "event": "message", "raw": "stale", "late": True},
        {"source": 1, "event": "open"},
        {"source": 1, "event": "message", "raw": "{", "save": "back"},
        {"source": 1, "event": "error", "closed": True, "save": "failed"},
    ])
    assert result.returncode == 0, result.stderr
    states = json.loads(result.stdout)
    assert states["retry"]["sources"][0]["readyState"] == 0
    assert states["hidden"]["hidden"] and states["hidden"]["sources"][0]["readyState"] == 2
    assert [s["readyState"] for s in states["back"]["sources"]] == [2, 1]
    assert states["failed"]["elements"]["conn"]["text"] == "open 123error0late open {error2"


@needs_node
@pytest.mark.parametrize(("script", "step", "error"), [
    ("", {"id": "missing", "event": "click"}, "missing"),
    ("document.addEventListener('visibilitychange', () => { throw Error('broken hide') })",
     {"hidden": True}, "broken hide"),
    ("new EventSource('/feed').onmessage = () => { throw Error('broken message') }",
     {"event": "message", "data": {}}, "broken message"),
    ("document.getElementById('conn').onclick = () => { throw Error('broken click') }",
     {"id": "conn", "event": "click"}, "broken click"),
    ("setTimeout(() => { throw Error('broken timer') }, 1)", {"advance": 1}, "broken timer"),
    ("requestAnimationFrame(() => { throw Error('broken frame') })", {"advance": 16}, "broken frame"),
    ("fetch('/read').then(() => { throw Error('broken promise') })", {}, "broken promise"),
])
def test_scripted_failures_are_fatal(tmp_path, script, step, error):
    result = _run(tmp_path, script=script, steps=[step])
    assert result.returncode != 0
    assert error in result.stderr


def scenario(tmp_path, steps, **kwargs):
    result = _run(tmp_path, steps=steps, **kwargs)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def push(data, save=None):
    return {"event": "message", "data": data, "save": save}


def playing():
    snap = live_snapshot()
    snap["strobe_hz"] = 0
    snap["game_state"].update(state="playing", scene="Gameplay", in_song=True, paused=False,
                              datagram_version=5, section="Chorus", bpm=120,
                              cue={"id": 26, "name": "WARM_AUTOMATIC"})
    return snap


@needs_node
def test_receipt_deadline_and_stale_source(tmp_path):
    snap = playing()
    s = scenario(tmp_path, [
        {"save": "init"}, push(snap), {"advance": 2999, "save": "fresh"},
        {"advance": 1, "save": "expired"}, {"advance": 1000},
        {"source": 0, "event": "message", "late": True, "data": snap, "save": "late"},
        push(snap, "back"), {"hidden": True}, {"advance": 9000, "save": "hidden"},
        {"hidden": False}, {"event": "open", "save": "open"}, push(snap, "again"),
    ])
    assert s["init"]["elements"]["conn"]["text"] == "Connecting…"
    assert s["fresh"]["elements"]["conn"]["text"] == "Playing"
    for name in ("expired", "late", "hidden", "open"):
        el = s[name]["elements"]
        assert el["conn"]["text"] == "Reconnecting…"
        assert el["cue"]["text"] == "—"
        assert el["strip-canvas"]["hidden"]
        assert el["remote"]["disabled"]
    assert len(s["hidden"]["sources"]) == 2
    assert [v["readyState"] for v in s["again"]["sources"]] == [2, 2, 1]
    assert s["again"]["elements"]["cue"]["text"] == "Warm Automatic"


@needs_node
@pytest.mark.parametrize("color", [[255, 255, 255], [255, 0, 0]])
def test_flash_guard_and_quiet_second(tmp_path, color):
    data = playing()
    steps = []
    for i in range(14):
        data["preview"] = dict(cells=1, source="live", strip=color if i % 2 else [0]*3)
        steps.extend([push(dict(data)), {"advance": 100, "save": str(i)}])
    steps.extend([{"advance": 899, "save": "early"}, {"advance": 1}, push(data, "clear")])
    states = scenario(tmp_path, steps)
    assert states["1"]["elements"]["strip-canvas"]["lit"] == 1
    for key in ("6", "9", "13", "early"):
        assert states[key]["elements"]["strip-note"]["text"] == "Rapid changes · preview hidden"
        assert states[key]["elements"]["strip-canvas"]["hidden"]
    assert not states["clear"]["elements"]["strip-canvas"]["hidden"]



@needs_node
def test_navigation_shared_visibility_and_static_samples(tmp_path):
    data = playing()
    stamp = data["stagekit"]["now_ms"]
    data["preview"] = dict(data["preview"], sample_ms=stamp)
    dark = dict(data, preview=dict(cells=1, source="live", strip=[0]*3, sample_ms=stamp))
    s = scenario(tmp_path, [
        push(data, "static"), push(dark, "frozen"),
        {"id": "refreshStage", "event": "click", "save": "new"},
        {"id": "visuals", "event": "click"},
        {"id": "quick", "event": "click"}, {"hash": "#look", "save": "look"},
        {"hidden": True}, {"hidden": False}, push(data), {"reduced": False, "save": "still"},
        {"id": "lookVisuals", "event": "click", "save": "visible"},
        {"hash": "#stage", "save": "back"},
    ], reduced=True)
    for name in ("static", "frozen"):
        assert s[name]["elements"]["strip-canvas"]["lit"] > 0
    assert s["new"]["elements"]["strip-canvas"]["lit"] == 0
    assert s["look"]["focus"] == "brightness-slider"
    for name in ("look", "still"):
        assert s[name]["elements"]["lookSource"]["text"] == "Visuals hidden"
        assert s[name]["elements"]["look-canvas"]["hidden"]
    assert s["visible"]["elements"]["look-canvas"]["lit"] > 0
    assert s["back"]["focus"] == "quick"
    assert not [r for r in s["back"]["requests"] if r["method"] == "POST"]


@needs_node
def test_state_table_and_malformed_status(tmp_path):
    data = playing()
    steps = []
    expected = {
        "waiting": "Waiting for YARG", "signal_lost": "Signal lost", "unknown": "State unavailable",
        "playing": "Playing", "paused": "Paused", "menu": "Menu", "score": "Score",
        "calibration": "Calibration", "test": "Test mode",
    }
    for state in expected:
        connected = state not in ("waiting", "signal_lost")
        game = dict(data["game_state"], state=state, connected=connected)
        steps.append(push(dict(data, game_state=game, connected=connected,
                               test_active=state == "test"), state))
    steps.extend([push(dict(data, game_state={"schema_version": 2}), "future"),
                  push(dict(data, preview={"source": "live", "cells": 1, "strip": [999,0,0]}), "bad"),
                  push({"connected": True}, "partial"), push(data),
                  {"event": "message", "raw": "{", "save": "invalid"},
                  push({"connected": True, "test_active": False}, "legacy"),
                  push({"connected": False, "test_active": True}, "testing"),
                  push({"connected": False, "test_active": False}, "gone")])
    s = scenario(tmp_path, steps)
    for state, headline in dict(expected, future="State unavailable", partial="Reconnecting…",
                                invalid="Reconnecting…", legacy="Connected", testing="Test mode",
                                gone="Disconnected").items():
        el = s[state]["elements"]
        assert el["conn"]["text"] == headline
        assert el["testbar"]["hidden"] == (state not in ("test", "testing"))
        assert el["remote"]["disabled"] == (state in ("future", "partial", "invalid"))
    assert s["bad"]["elements"]["strip-canvas"]["hidden"]


@needs_node
def test_native_then_capped_retry_and_no_status_on_open(tmp_path):
    steps = [push(playing()), {"event": "error"}, {"event": "open", "save": "native"},
             push(playing(), "good")]
    for i, delay in enumerate([1, 2, 4, 8, 8]):
        steps.extend([{"event": "error", "closed": True}, {"advance": delay*1000-1, "save": str(i)},
                      {"advance": 1}])
    steps.append(push(playing(), "success"))
    s = scenario(tmp_path, steps)
    assert s["native"]["elements"]["conn"]["text"] == "Reconnecting…"
    assert len(s["good"]["sources"]) == 1
    for i in range(5):
        assert len(s[str(i)]["sources"]) == i+1
    assert len(s["success"]["sources"]) == 6
    assert s["success"]["elements"]["conn"]["text"] == "Playing"



@needs_node
def test_same_cue_loss_and_release(tmp_path):
    data = playing()
    data.update(cue="WARM_AUTOMATIC", cue_id=26)
    gone = dict(data, connected=False, cue_held=True, game_state=dict(
        data["game_state"], connected=False, state="signal_lost", packet_age_ms=3000))
    s = scenario(tmp_path, [push(data, "song"), push(gone, "loss"),
                            push(dict(gone, cue_held=False), "released"), push(data, "return")])
    for name in ("song", "return"):
        el = s[name]["elements"]
        assert el["cue"]["text"] == "Warm Automatic"
        assert el["held"]["hidden"]
        assert el["section"]["text"] == "Chorus"
    assert not s["loss"]["elements"]["held"]["hidden"]
    assert s["loss"]["elements"]["cue"]["text"] == "Warm Automatic"
    for name in ("loss", "released"):
        assert s[name]["elements"]["section"]["text"] == "—"
    assert s["released"]["elements"]["cue"]["text"] == "No cue"


def masks(now, rows, raw):
    return dict(stagekit=dict(now_ms=now, events=rows, fog=True), zones_raw=raw)


@needs_node
def test_ordered_pod_chase_and_overlapping_windows(tmp_path):
    data = playing()
    rows = [[1000+round(i*1000/12), 1 << (i % 8), 0, 0, 0] for i in range(36)]
    steps = []
    elapsed = 0
    for i in range(34):
        now = 1000+i*100
        arrival = now-1000 + [0,40,15,20,5][i % 5]
        events = [r for r in rows if now-1000 <= r[0] <= now]
        steps.extend([{"advance": arrival-elapsed}, push(dict(data, **masks(now, events, rows[min(i*12//10,35)][1:])))])
        elapsed = arrival
    steps.append({"advance": 250, "save": "end"})
    s = scenario(tmp_path, steps, trace=["mask-red"])
    trace = s["end"]["trace"]
    assert [value for _, _, value in trace if len(value) == 8] == [
        f"{r[1]:08b}" for r in rows]
    for (at, _, _), row in zip((item for item in trace if len(item[2]) == 8), rows):
        assert 200 <= at - (row[0]-1000) < 220


@needs_node
def test_pod_order_and_rollback(tmp_path):
    a, b = [1, 0, 0, 0], [2, 0, 0, 0]
    data = playing()
    rows = [[1000,*a], [1040,*b], [1080,*a]]
    s = scenario(tmp_path, [
        push(dict(data, **masks(1100, rows, a))), {"advance": 208, "save": "chase"},
        push(dict(data, **masks(3000, [[2980,*a]], b)), "gap"),
        push(dict(data, **masks(800, [[790,*b]], a)), "restart"),
        {"advance": 300, "save": "late"}, {"event": "error", "save": "error"},
    ], trace=["mask-red"])
    assert [v for _, _, v in s["chase"]["trace"] if len(v) == 8] == [
        "00000001", "00000010", "00000001"]
    for name, mask in (("gap","00000010"), ("restart","00000001"), ("late","00000001")):
        assert s[name]["elements"]["mask-red"]["text"] == mask
    assert s["error"]["elements"]["mask-red"]["text"] == "—"


@needs_node
def test_history_uses_cursor_deduplicates_and_restarts(tmp_path):
    data = playing()
    def report(seq):
        return dict(seq=seq, events=[dict(seq=seq, kind="black_strip", level="WARN",
                                          msg="<script>alert(1)</script>")]*2)
    url = "/api/anomalies?since="
    replies = {url+"0": [{"body": report(10)}, {"body": report(1)}],
               url+"10": [{"body": report(11)}]}
    s = scenario(tmp_path, [
        push(data), {"hash":"#health"}, {"id":"more-history","event":"click","save":"once"},
        {"id":"more-history","event":"click","save":"twice"},
        push(dict(data, anomalies=dict(data["anomalies"], seq=0)), "rollback"),
        {"id":"more-history","event":"click","save":"again"},
    ], responses=replies)
    for key, count in (("once",1), ("twice",2), ("rollback",0), ("again",1)):
        text = s[key]["elements"]["retained"]["text"]
        assert text.count("<script>") == count
        assert s[key]["elements"]["retained"]["html"] == ""
    assert [r["url"] for r in s["again"]["requests"] if "anomalies" in r["url"]] == [
        url+"0", url+"10", url+"0"]



@needs_node
@pytest.mark.parametrize(("width", "layers", "expect_hidden"), [
    (272, False, False), (273, False, True), (140, True, True), (0, False, True),
])
def test_area_across_visible_bands(tmp_path, width, layers, expect_hidden):
    snap = playing()
    steps = []
    expanded = ["details", "layers"] if layers else []
    for i in range(7):
        rgb = [255 if i % 2 else 0]*3
        sample = dict(cells=1, source="live", strip=rgb,
                      layers=[dict(name="wash", active=True, rgb=rgb)])
        steps.extend([push(dict(snap, preview=sample)), {"advance": 100, "save": str(i)}])
    rect = dict(left=10, top=0, width=width, height=40)
    states = scenario(tmp_path, steps, expanded=expanded, rects={
        "strip-canvas": rect, "layer-wash": dict(rect, top=70)})
    if width:
        assert not states["5"]["elements"]["strip-canvas"]["hidden"]
    assert states["6"]["elements"]["strip-canvas"]["hidden"] == expect_hidden


@needs_node
def test_smooth_ramp_and_small_chase_stay_live(tmp_path):
    snap = playing()
    steps = []
    for i in range(10):
        rgb = [round(255*(i/9)**.45)] * 3
        for bit in range(8):
            rgb.extend([255 if bit == i%8 else 0,0,0])
        sample = dict(cells=9, source="live", strip=rgb)
        steps.extend([push(dict(snap, preview=sample)), {"advance": 100, "save": str(i)}])
    states = scenario(tmp_path, steps)
    assert all(not state["elements"]["strip-canvas"]["hidden"] for state in states.values())



@needs_node
def test_signal_path_counts_unknowns_and_priority(tmp_path):
    snap = playing()
    snap.pop("controller", None)
    snap.pop("signal_path", None)
    snap["render"]["ddp"].pop("priority", None)
    fresh = dict(snap, signal_path={
        "window_s": 1, "history": True, "input": {"packets": 0, "gap_ms": None},
        "render": {"gap_ms": 52, "work_ms": 3.2},
        "send": {"attempts": 40, "complete": 38, "incomplete": 2, "gap_ms": 51}},
        controller=None)
    steps = [push(snap, "before")]
    for state, requested in [("off", "off"), ("set", "cs4"), ("unavailable", "cs4")]:
        ddp = dict(snap["render"]["ddp"], priority=dict(requested=requested, state=state))
        steps.append(push(dict(fresh, render=dict(snap["render"], ddp=ddp)), state))
    steps += [push(dict(fresh, signal_path=dict(fresh["signal_path"], input={}, send=None,
                                                history=False)), "unknown"), push(snap, "old")]
    s = scenario(tmp_path, steps)
    for name in ("before", "old"):
        for panel in ("controller-block", "priority-block", "review-panel", "review-body"):
            assert s[name]["elements"][panel]["hidden"]
    for state, label in [("off", "Off"), ("set", "CS4 set locally"), ("unavailable", "CS4 unavailable")]:
        el = s[state]["elements"]
        assert label in el["packet-priority"]["text"]
        assert el["send"]["text"] == "Send errors"
        assert "Local send incomplete" in el["signal-window"]["text"]
        assert "network may ignore" in el["priority-note"]["text"]
        assert "0 packets" in el["signal-window"]["text"]
        assert "52 ms" in el["signal-window"]["text"] and "3.2 ms" in el["signal-window"]["text"]
        assert "40 attempts · 38 complete at socket · 2 incomplete" in el["signal-window"]["text"]
        assert "No sample" in el["controller-reading"]["text"]
    unknown = s["unknown"]["elements"]
    assert "0 packets" not in unknown["signal-window"]["text"]
    assert "— attempts" in unknown["signal-window"]["text"]
    assert "unknown" in unknown["packet-priority"]["text"].lower()
    assert not unknown["review-off"]["hidden"] and unknown["review-open"]["disabled"]


@needs_node
def test_controller_phases_sample_clock_and_advice(tmp_path):
    snap = playing()
    good = dict(age_s=13, last_good_age_s=13, resolve_ms=0.1, tcp_ms=4, http_ms=612,
                failed_phase=None, error=None, live=True, mode="DDP", source_match=False,
                uptime_s=8123, fps=59)
    failed = dict(good, age_s=0, last_good_age_s=31, tcp_ms=None, http_ms=None,
                  failed_phase="connect", error="timeout", live=None, mode=None,
                  source_match=None, uptime_s=None, fps=None)
    idle = dict(kind="idle_failed", cls="bridge", level="WARN")
    s = scenario(tmp_path, [
        {"hash": "#health"}, push(dict(snap, controller=good), "fast"),
        {"advance": 2100, "save": "aged"},
        push(dict(snap, controller=dict(good, tcp_ms=550)), "slow"),
        push(dict(snap, controller=failed)), {"advance": 1030, "save": "failed"},
        push(dict(snap, controller=dict(good, source_match=None, age_s=None),
                  anomalies=dict(snap["anomalies"], open=[idle])), "idle"),
        {"advance": 3000, "save": "stale"},
    ])
    el = s["fast"]["elements"]
    assert "13 s ago" in el["controller-age"]["text"]
    assert "15 s ago" in s["aged"]["elements"]["controller-age"]["text"]
    reading = el["controller-reading"]["text"]
    for part in ("0.1 ms", "4 ms", "612 ms", "DDP", "Source match No", "8123 s", "59 FPS"):
        assert part in reading
    assert "application" in el["anomaly-open"]["text"]
    assert "network stack" in s["slow"]["elements"]["anomaly-open"]["text"]
    failed = s["failed"]["elements"]
    assert "connect" in failed["controller-reading"]["text"]
    assert "DDP" not in failed["controller-reading"]["text"]
    assert "32 s ago" in failed["controller-age"]["text"]
    idle = s["idle"]["elements"]
    assert "Source match —" in idle["controller-reading"]["text"]
    assert "0 s ago" not in idle["controller-age"]["text"]
    assert "grace" in idle["anomaly-open"]["text"] and "last power request" in idle["anomaly-open"]["text"]
    assert "Compare renderer" not in idle["anomaly-open"]["text"]
    assert s["stale"]["elements"]["controller-block"]["hidden"]


@needs_node
def test_signal_path_idle_no_wifi_and_missing_controller(tmp_path):
    snap = idle_snapshot()
    snap["wled_power"].pop("wifi", None)
    snap["render"]["ddp"].update(frames_complete=0, frames_partial=0, frames_failed=0,
                                 priority=dict(requested="off", state="off"))
    snap.update(signal_path=dict(window_s=1, history=True,
                                input=dict(packets=0, gap_ms=None),
                                render=dict(gap_ms=82, work_ms=80),
                                send=dict(attempts=0, complete=0, incomplete=0, gap_ms=None)),
                controller=None, test_ended_age_s=None)
    missing = snap.copy()
    del missing["controller"]
    blank = dict(age_s=None, last_good_age_s=None, live=None, mode=None, source_match=None,
                 uptime_s=None, fps=None, tcp_ms=None, resolve_ms=None, http_ms=None,
                 failed_phase="resolve", error="timeout")
    states = scenario(tmp_path, [
        push(snap, "idle"), push(missing, "missing"),
        push(dict(snap, controller=blank), "failure"),
        push(dict(snap, controller=dict(blank, failed_phase="reply", tcp_ms=0, age_s=0,
                                          resolve_ms=0, last_good_age_s=None)), "reply"),
    ])
    el = states["idle"]["elements"]
    assert "Ethernet" not in el["timers"]["text"]
    assert "No sample" in el["controller-reading"]["text"]
    assert "exceeded the frame budget" in el["signal-window"]["text"]
    assert "Send gap unknown" in el["signal-window"]["text"]
    assert "Local send incomplete" not in el["signal-window"]["text"]
    assert "unknown" in states["missing"]["elements"]["controller-reading"]["text"]
    failure = states["failure"]["elements"]
    assert "0 s ago" not in failure["controller-age"]["text"]
    assert "0 ms" not in failure["controller-reading"]["text"]
    assert "timeout" in failure["controller-reading"]["text"]
    reply = states["reply"]["elements"]
    assert "TCP connect 0 ms" in reply["controller-reading"]["text"]
    assert "HTTP total unknown" in reply["controller-reading"]["text"]
    assert "Last good unknown" in reply["controller-age"]["text"]


@needs_node
def test_first_failed_frame_without_send_timing(tmp_path):
    snap = playing()
    snap["render"]["ddp"].update(frames_sent=1, frames_complete=0, frames_partial=0,
                                frames_failed=1, send_errors=1, send_us_avg=0, send_us_max=0)
    snap.update(ddp_frames_sent=1, anomalies=dict(snap["anomalies"], open=[]))
    states = scenario(tmp_path, [push(snap, "first"), push(snap, "same")])
    first = states["first"]["elements"]
    assert first["send"]["text"] == "Send errors"
    assert "1 new" in first["problem"]["text"]
    assert "No send timing yet" in first["network"]["text"]
    assert "1 attempt · 0 complete" in first["ddpStatus"]["text"]
    assert "1 failed" in first["network"]["text"]
    assert "New errors 0" in states["same"]["elements"]["network"]["text"]
    assert "1 packet error total" in states["same"]["elements"]["ddpStatus"]["text"]


@needs_node
def test_ddp_error_delta_reset_and_incomplete_checks(tmp_path):
    data = playing()
    def sample(count):
        r = dict(data["render"])
        r["ddp"] = dict(r["ddp"], send_errors=count, send_us_avg=0, send_us_max=0)
        return dict(data, render=r, anomalies=dict(data["anomalies"], errors=2, open=[]))
    s = scenario(tmp_path, [push(sample(10)), push(sample(18), "bad"), push(sample(5), "reset"),
                            push(dict(data, render={"alive": False, "fatal_error":"failed"}), "dead")])
    el = s["bad"]["elements"]
    assert el["send"]["text"] == "Send errors"
    assert "8" in el["network"]["text"] and "18" in el["network"]["text"]
    assert "No send timing yet" in el["network"]["text"]
    assert "Checks incomplete" in el["anomaly-open"]["text"]
    assert "New errors 0" in s["reset"]["elements"]["network"]["text"]
    assert s["dead"]["elements"]["strip-canvas"]["hidden"]
    assert s["dead"]["elements"]["send"]["text"] == "Renderer stopped"


@needs_node
def test_history_absence_retry_and_generation(tmp_path):
    data = playing()
    data.pop("anomalies")
    press = {"id":"more-history", "event":"click"}
    replies = {"/api/anomalies?since=0": [
        {"delay":500, "body":{"seq":1, "events":[{"seq":1, "msg":"stale"}]}},
        {"raw":"{"}, {"status":404}]}
    s = scenario(tmp_path, [
        push(data), press, {"event":"error"}, push(data), {"advance":600,"save":"stale"},
        dict(press, save="retry"), dict(press, save="off"),
    ], responses=replies)
    assert not s["stale"]["elements"]["retained"]["text"]
    assert s["retry"]["elements"]["more-history"]["text"] == "Retry"
    assert "Detection off" in s["off"]["elements"]["anomaly-state"]["text"]
    assert s["off"]["elements"]["more-history"]["disabled"]


@needs_node
def test_strobe_calibration_tail_strip_and_look(tmp_path):
    data = playing()
    data["settings"]["output_delay_ms"] = 400
    blink = dict(data, strobe_hz=8)
    flash = dict(data, settings=dict(data["settings"], effects={"calibration": True}))
    s = scenario(tmp_path, [
        push(data), push(blink, "strobe"), {"advance": 100}, push(data, "off"),
        {"advance": 400}, push(data, "tail"), {"advance": 999}, push(data, "early"),
        {"advance": 1}, push(data, "clear"), {"hash": "#look"}, push(flash, "calibration"),
        {"advance": 100}, push(data, "stopping"), {"advance": 1399}, push(data, "waiting"),
        {"advance": 1}, push(data, "back"),
    ])
    for key in ("strobe", "off", "tail", "early", "calibration", "stopping", "waiting"):
        e = s[key]["elements"]
        assert e["strip-canvas"]["hidden"] and e["look-canvas"]["hidden"]
        assert e["pod"]["hidden"]
    assert not s["clear"]["elements"]["strip-canvas"]["hidden"]
    assert not s["back"]["elements"]["look-canvas"]["hidden"]


@needs_node
def test_cross_view_and_reconnect_cannot_bypass_the_guard(tmp_path):
    data = playing()
    steps = []
    for i in range(7):
        frame = dict(cells=1, source="live", strip=[255 if i%2 else 0]*3)
        steps.extend([push(dict(data,preview=frame)), {"advance":80}])
    steps.extend([{"id":"visuals","event":"click"}, {"hash":"#look"},
                  {"id":"lookVisuals","event":"click","save":"show"}, {"event":"error"},
                  push(data), {"reduced":True},
                  {"id":"refreshLook","event":"click","save":"manual"}])
    s = scenario(tmp_path,steps)
    for key in ("show","manual"):
        e = s[key]["elements"]
        assert e["look-canvas"]["hidden"]
        assert "Rapid changes" in e["lookSource"]["text"]


@needs_node
@pytest.mark.parametrize("view", ["look", "check", "health"])
def test_leaving_stage_mid_change_keeps_previews_working(tmp_path, view):
    """A cell that was changing fast has no box once its view is hidden. That
    must not read as a broken guard, which switches previews off until reload."""
    data = playing()
    rect = dict(left=10, top=0, width=60, height=40)
    steps = []
    for i in range(24):
        frame = dict(cells=1, source="live", strip=[255 if i % 2 else 0]*3)
        steps.append(push(dict(data, preview=frame)))
        if i == 12:
            steps.append({"hash": "#" + view})
        steps.append({"advance": 100, "save": str(i)})
    steps += [{"hash": "#stage"}, push(data, "back")]
    s = scenario(tmp_path, steps, rects={"strip-canvas": rect, "look-canvas": rect})
    assert not s["11"]["elements"]["strip-canvas"]["hidden"]
    assert s["back"]["elements"]["strip-note"]["text"] == "Outgoing sample"
    assert not s["back"]["elements"]["strip-canvas"]["hidden"]


@needs_node
def test_pattern_fallback_and_static_refresh(tmp_path):
    data = playing()
    first, last = [3,0,0,0], [4,0,0,0]
    changed = dict(data, **masks(1200, [[1190,*last]], last))
    s = scenario(tmp_path, [
        push(dict(data, zones_raw=first, stagekit=None),"first"),
        {"reduced":True}, push(changed), {"advance":400,"save":"locked"},
        {"id":"refreshStage","event":"click","save":"fresh"},
        {"id":"visuals","event":"click","save":"hidden"},
    ])
    for key in ("first","locked"):
        assert s[key]["elements"]["mask-red"]["text"] == "00000011"
    assert s["fresh"]["elements"]["mask-red"]["text"] == "00000100"
    assert s["hidden"]["elements"]["pod"]["attrs"]["aria-hidden"] == "true"


@needs_node
def test_preview_throws_or_lacks_protection(tmp_path):
    for replacement in ("null", "() => { throw Error('guard failed') }"):
        script = page_scripts()[0].replace("inspect = guard();", "inspect = " + replacement + ";")
        assert script != page_scripts()[0]
        result = _run(tmp_path, script=script, steps=[push(playing(),"end")])
        assert result.returncode == 0, result.stderr
        el = json.loads(result.stdout)["end"]["elements"]
        assert el["strip-canvas"]["hidden"]
        assert el["pod"]["attrs"]["aria-hidden"] == "true"
        assert el["conn"]["text"] == "Playing"


@needs_node
def test_every_detector_has_a_title_and_explanation(tmp_path):
    from anomalies import KINDS

    data = playing()
    steps = []
    for kind, (level, cls, _) in KINDS.items():
        event = dict(kind=kind, level=level, cls=cls, msg="Observation")
        feed = dict(data["anomalies"], open=[event], today=dict(alerts=1, warnings=1))
        steps.append(push(dict(data, anomalies=feed), kind))
    steps.append(push(dict(data, anomalies=dict(data["anomalies"], open=[dict(
        kind="future_problem", level="WARN", cls="bridge")])), "future"))
    s = scenario(tmp_path, steps)
    for kind in KINDS:
        el = s[kind]["elements"]
        title = el["problem"]["text"]
        assert title == el["anomaly-state"]["text"]
        assert title and title != kind.replace("_", " ").title()
        details = el["anomaly-open"]["text"].splitlines()
        assert any(line.endswith(".") and len(line.split()) >= 4 for line in details[1:-1])
        assert kind in el["anomaly-open"]["text"]
        assert "1 alert · 1 warning" in el["anomaly-today"]["text"]
    assert s["parser_garbage"]["elements"]["problem"]["text"] == "Unreadable game data"
    assert s["future"]["elements"]["problem"]["text"] == "Future Problem"
