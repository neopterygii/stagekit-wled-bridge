"""Lightweight status web server using stdlib only.

Serves a live dashboard page and an SSE endpoint that streams
bridge state (cue, zones, strobe, BPM, packets/sec) in real time.
Includes built-in test pattern controls to trigger cues from the web UI.
"""

import asyncio
import collections
import json
import logging
import math
import threading
import time
from http import HTTPStatus
from typing import NamedTuple

import beat_check
from config import OUTPUT_HISTORY
from dashboard import STATUS_HTML
from output_history import OutputHistory
from timing_feed import TimingFeed
from protocol.yarg_packet import (
    CueByte, BeatByte, SceneIndexByte, StrobeSpeed, CameraCutSubject, CameraCutPriority,
    VenueSizeByte, SongSectionByte, YARGPacket, Performer,
)
from version import BUILD_INFO

log = logging.getLogger(__name__)

# A YARG sender is considered "connected" if we've heard from it within this
# many seconds. YARG sends ~88 Hz, so anything beyond a few seconds means
# the stream stopped.
CONNECTED_TIMEOUT = 3.0

# Longest a dashboard test pattern runs before the bridge ends it. A pattern
# keeps the strip live and holds off the idle timeout for as long as it runs,
# so one left going in a closed browser tab would light the room indefinitely.
# Choosing a pattern again restarts the allowance.
TEST_PATTERN_MAX_S = 600.0

# Part, normal camera subject and spotlight mask in rehearsal order.
BAND_TURNS = (
    ("drums", 11, Performer.DRUMS),
    ("guitar", 7, Performer.GUITAR),
    ("bass", 16, Performer.BASS),
    ("keys", 23, Performer.KEYBOARD),
    ("vocals", 20, Performer.VOCALS),
    ("drums_vocals", 27, Performer.DRUMS | Performer.VOCALS),
)

# Largest POST body read. Every control request is a few dozen bytes of JSON.
MAX_POST_BODY = 4096


# Reverse lookup: cue byte value → name
_CUE_NAMES = {v: k for k, v in vars(CueByte).items() if isinstance(v, int)}

# YARG scene index → human label, derived from the protocol enum
_SCENE_NAMES = {v: k.title() for k, v in vars(SceneIndexByte).items()
                if isinstance(v, int)}

# Test patterns available from the web UI
TEST_PATTERNS = {
    "default": CueByte.DEFAULT,
    "verse": CueByte.VERSE,
    "chorus": CueByte.CHORUS,
    "intro": CueByte.INTRO,
    "warm_automatic": CueByte.WARM_AUTOMATIC,
    "warm_manual": CueByte.WARM_MANUAL,
    "cool_automatic": CueByte.COOL_AUTOMATIC,
    "cool_manual": CueByte.COOL_MANUAL,
    "big_rock_ending": CueByte.BIG_ROCK_ENDING,
    "frenzy": CueByte.FRENZY,
    "searchlights": CueByte.SEARCHLIGHTS,
    "sweep": CueByte.SWEEP,
    "harmony": CueByte.HARMONY,
    "dischord": CueByte.DISCHORD,
    "stomp": CueByte.STOMP,
    "flare_slow": CueByte.FLARE_SLOW,
    "flare_fast": CueByte.FLARE_FAST,
    "silhouettes": CueByte.SILHOUETTES,
    "silhouettes_spotlight": CueByte.SILHOUETTES_SPOTLIGHT,
    "blackout_spotlight": CueByte.BLACKOUT_SPOTLIGHT,
    "menu": CueByte.MENU,
    "score": CueByte.SCORE,
}


# Stage Kit visualizer feed. The dashboard's SSE snapshot runs at ~10 Hz, but
# cue patterns step faster than that (4 steps a beat at 180 BPM is 12 Hz), so
# sampling the current masks would alias — a rotation could stall or run
# backwards on screen. Instead the tracker logs every mask change with its
# time, each snapshot carries the recent window, and the page replays the
# changes at their recorded spacing a fixed delay behind live.
STAGEKIT_WINDOW_S = 1.0     # history each snapshot carries; > the 0.1 s push
STAGEKIT_LOG_MAX = 256      # ~4 s of changes at the 60 fps render ceiling


class _PacketSample(NamedTuple):
    """Last accepted input, independent of engine latches and render updates."""
    received: float
    version: int | None = None
    complete: bool = False
    scene: int = 0
    pause: int = 0
    cue: int = CueByte.NO_CUE
    section: int = SongSectionByte.NONE
    bpm: float = 0.0
    spotlight: int = 0
    singalong: int = 0
    active_count: int = 0
    charge: float = 0.0

    def age(self, now: float) -> float:
        return max(0.0, now - self.received)


def _classify(sample: _PacketSample | None, connected: bool, test: bool) -> tuple[str, str | None]:
    if test:
        return "test", None
    if sample is None:
        return "waiting", None
    if not connected:
        return "signal_lost", None
    if not sample.complete:
        return "unknown", None
    if sample.scene in (SceneIndexByte.MENU, SceneIndexByte.SCORE, SceneIndexByte.CALIBRATION):
        scene = _SCENE_NAMES[sample.scene]
        return scene.lower(), scene
    if sample.scene == SceneIndexByte.GAMEPLAY:
        scene = "Gameplay"
    elif sample.scene == 5 and sample.version != 1:
        # Practice is absent from the legacy scene enum and was added after v1.
        scene = "Practice"
    else:
        return "unknown", None
    if sample.version == 1 or sample.pause not in (1, 2):
        return "unknown", scene
    return ("paused" if sample.pause == 2 else "playing"), scene


def _game_state(sample: _PacketSample | None, now: float, test: bool,
                output_live: bool, power: dict | None) -> dict:
    """Project one receipt and cached output observations into schema 1."""
    age = sample.age(now) if sample else None
    connected = age is not None and age < CONNECTED_TIMEOUT
    state, scene = _classify(sample, connected, test)
    in_song = None
    if state in ("playing", "paused"):
        in_song = True
    elif state in ("menu", "score", "calibration"):
        in_song = False
    result = {
        "schema_version": 1,
        "state": state,
        "connected": connected,
        "packet_age_ms": int(age * 1000) if age is not None else None,
        "datagram_version": sample.version if sample else None,
        "scene": scene,
        "in_song": in_song,
        "paused": state == "paused" if in_song else None,
        "cue": None, "section": None, "bpm": None,
        "performers": None, "star_power": None,
        "output_live": output_live,
        "wled": ({"mode": power["mode"], "reachable": power["reachable"]}
                 if power is not None else None),
    }
    if not in_song or sample is None:
        return result

    if sample.cue != CueByte.NO_CUE and sample.cue in _CUE_NAMES:
        result["cue"] = {"id": sample.cue, "name": _CUE_NAMES[sample.cue]}
    if sample.section != SongSectionByte.NONE:
        result["section"] = SongSectionByte.NAMES.get(sample.section)
    if math.isfinite(sample.bpm) and sample.bpm > 0:
        result["bpm"] = sample.bpm
    result["performers"] = {"spotlight": sample.spotlight, "singalong": sample.singalong}
    if sample.version >= 4:
        result["star_power"] = {
            "active": sample.active_count > 0,
            "active_count": sample.active_count,
            "charge": sample.charge,
        }
    return result


class StatusTracker:
    """Collects bridge state for the status page."""

    def __init__(self):
        self.current_cue = CueByte.NO_CUE
        self.current_cue_name = "NO_CUE"
        self.bpm = 0.0
        self.strobe_rate = 0
        self.zones = [0, 0, 0, 0]
        self.beat_phase = 0.0    # continuous 0→1 phase within the current beat
        self.bar_beat = 0        # beat index within the current bar (downbeat=0)
        self.packets_received = 0
        self.packets_per_sec = 0.0
        self.ddp_frames_sent = 0
        self.last_beat = 0
        # Beat datagrams actually received from YARG. The engine's beat_phase free-runs from BPM,
        # so only this can show YARG having stopped sending beats.
        self.beats_received = 0
        self.timing = TimingFeed()
        self.history = OutputHistory(CONNECTED_TIMEOUT, OUTPUT_HISTORY, clock=lambda: time.monotonic())
        self._test_active = False
        self.test_pattern = ""
        # Completion or failure reason, empty during a test or after manual Stop.
        self.test_ended = ""
        self.test_ended_at = None
        self.beat_check = None
        self.band_check = None
        # One-shot inputs (beat, bonus_effect, keyframe) the protocol is
        # ignoring because they read "set" on every datagram — the signature of
        # a datagram layout that shifted under the parser. Rebound, never
        # mutated, by YARGProtocol; empty in normal running.
        self.stuck_inputs: list = []
        self.render_thread = None  # set after creation in main()
        self._latest: _PacketSample | None = None

        # Whether the last rendered frame actually left for the strip. Written
        # from the render thread (plain bool, GIL-safe) off the same
        # wled_power.is_on gate that decides the DDP send, so it is ground
        # truth about output rather than an inference from power state.
        self._last_frame_sent = False

        # YARG game state surfaced for the dashboard
        self.scene = 0          # 0=Unknown 1=Menu 2=Gameplay 3=Score 4=Calibration
        self.auto_gen = False   # True when YARG is using auto-generated venue lighting
        self.paused = False
        self.venue_size = 0     # VenueSizeByte: 0=None 1=Small 2=Large
        self.song_section = 0   # SongSectionByte: 0=None 2=Chorus 5=Verse

        # v4 datagram signals surfaced for the dashboard
        self.camera_subject = 0     # CameraCutSubject id (parse-only, no lighting yet)
        self.camera_priority = 0    # 0=Normal 1=Directed
        self.sp_active = False      # any player's overdrive engaged
        self.sp_charge = 0.0        # fullest player's meter, 0..1
        self.sp_active_count = 0    # players in overdrive

        self.fog = False            # venue fog/haze (the Stage Kit fogger)

        # (monotonic time, (r, g, b, y)) on every change of the four masks.
        # Appended from the render thread, read from the event loop.
        self._zone_log: collections.deque = collections.deque(maxlen=STAGEKIT_LOG_MAX)
        self._zone_log_lock = threading.Lock()

        self._pkt_count_window: list[float] = []
        self._sse_queues: list[asyncio.Queue] = []

        # Anomaly detection (anomalies.AnomalyLog), wired by main() when enabled. `on_snapshot`
        # is called with each ~10 Hz snapshot so the detectors see exactly what the dashboard
        # sees; it must never raise, and broadcast_loop guards it anyway.
        self.anomalies = None
        self.on_snapshot = None
        self._snapshot_hook_errors = 0

    @property
    def has_subscribers(self) -> bool:
        """True when at least one dashboard SSE stream is open.

        Read from the render thread to gate live-preview capture — an unwatched
        dashboard costs the render loop nothing. Reading len() of the queue list
        from another thread is GIL-safe.
        """
        return len(self._sse_queues) > 0

    @property
    def _last_packet_time(self) -> float:
        return self._latest.received if self._latest else 0.0

    @_last_packet_time.setter
    def _last_packet_time(self, received: float):
        # Diagnostic callers backdate a receipt to exercise sender loss.
        if self._latest is None:
            self._latest = _PacketSample(received)
        else:
            self._latest = self._latest._replace(received=received)

    @property
    def connected(self) -> bool:
        """True if we've heard a YARG packet recently."""
        sample = self._latest
        return sample is not None and sample.age(time.monotonic()) < CONNECTED_TIMEOUT

    @property
    def cue_held(self) -> bool:
        """True when the reported cue is a latched leftover, not a live one.

        CueEngine.on_cue() only reacts to a *change* of cue byte, and nothing
        off the packet path resets cue/zone state, so after a sender goes away
        the render thread keeps producing a lit frame from the last cue it saw.
        That is deliberate — YARG sends at ~88 Hz and blacking out on one
        dropped datagram would be far worse than briefly holding a cue — but it
        means the dashboard cannot present the cue as live once the sender is
        gone.

        Computed live, like `connected`, so it can never itself go stale.
        """
        if self.connected or self.test_active:
            return False
        return self.current_cue != CueByte.NO_CUE

    @property
    def output_live(self) -> bool:
        """True when rendered frames are actually reaching the strip."""
        if self.render_thread is not None and self.render_thread.failed:
            return False
        return self._last_frame_sent

    @property
    def test_active(self) -> bool:
        return self._test_active

    @test_active.setter
    def test_active(self, active: bool):
        self._test_active = active
        # A whole test can start and stop between two dashboard pushes.
        self.timing.transition(*_classify(self._latest, self.connected, active))

    @property
    def active_check(self) -> str | None:
        if self.beat_check is not None:
            return "beat check"
        if self.band_check is not None:
            return "band check"
        return None

    def on_packet(self, packet: YARGPacket | None = None,
                  complete: bool = False) -> TimingFeed | None:
        """Return the event writer only for a trustworthy playing packet."""
        now = time.monotonic()
        self.history.packet()
        if self._latest and self._latest.age(now) >= CONNECTED_TIMEOUT:
            self.timing.transition(*_classify(self._latest, False, self.test_active))
        if packet is None:
            self._latest = _PacketSample(now)
        else:
            self._latest = _PacketSample(
                received=now, version=packet.datagram_version, complete=complete,
                scene=packet.scene, pause=packet.paused, cue=packet.lighting_cue,
                section=packet.song_section, bpm=packet.bpm,
                spotlight=packet.spotlight, singalong=packet.singalong,
                active_count=packet.sp_active_count, charge=packet.sp_charge,
            )
        self._pkt_count_window.append(now)
        self.packets_received += 1
        # Trim to last 2 seconds
        cutoff = now - 2.0
        self._pkt_count_window = [t for t in self._pkt_count_window if t > cutoff]
        self.packets_per_sec = len(self._pkt_count_window) / 2.0
        return self.timing.packet(now, *_classify(self._latest, True, self.test_active))

    def on_cue(self, cue_byte: int):
        self.current_cue = cue_byte
        self.current_cue_name = _CUE_NAMES.get(cue_byte, f"UNKNOWN({cue_byte})")

    def on_render(self, zones: list[int], strobe_rate: float, bpm: float, ddp_sent: bool = False,
                  beat_phase: float | None = None, bar_beat: int | None = None):
        self.zones = list(zones)
        masks = tuple(zones)
        with self._zone_log_lock:
            if not self._zone_log or self._zone_log[-1][1] != masks:
                self._zone_log.append((time.monotonic(), masks))
        self.strobe_rate = strobe_rate
        self.bpm = bpm
        if beat_phase is not None:
            self.beat_phase = beat_phase
        if bar_beat is not None:
            self.bar_beat = bar_beat
        self._last_frame_sent = ddp_sent
        if ddp_sent:
            self.ddp_frames_sent += 1

    def on_beat(self, beat: int):
        self.last_beat = beat
        if beat:
            self.beats_received += 1

    def on_fog(self, foggy: bool):
        self.fog = bool(foggy)

    def stagekit_snapshot(self, now: float) -> dict:
        """Mask changes within the last STAGEKIT_WINDOW_S, for the visualizer.

        Times are integer ms on the tracker's monotonic clock, with `now_ms`
        on the same clock, so the page can place each change relative to the
        snapshot without trusting either machine's wall clock. `events` rows
        are [t_ms, red, green, blue, yellow] — the masks in engine zone order.
        """
        cutoff = now - STAGEKIT_WINDOW_S
        with self._zone_log_lock:
            log = list(self._zone_log)
        sample = self._latest
        connected = sample is not None and sample.age(now) < CONNECTED_TIMEOUT
        self.timing.transition(*_classify(sample, connected, self.test_active))
        return {
            "now_ms": round(now * 1000),
            "timing": self.timing.snapshot(now),
            "events": [[round(t * 1000), *masks] for t, masks in log if t >= cutoff],
            "fog": self.fog,
        }

    def reset_test_inputs(self):
        """Clear latched inputs while retaining receipts, counters and frame history."""
        self.on_cue(CueByte.NO_CUE)
        self.on_scene(SceneIndexByte.UNKNOWN)
        self.on_auto_gen(False)
        self.on_paused(False)
        self.on_fog(False)
        self.on_star_power(False, 0.0, 0)
        self.on_venue_size(VenueSizeByte.NO_VENUE)
        self.on_song_section(SongSectionByte.NONE)
        self.on_camera_cut(0, 0)
        self.stuck_inputs = []
        self.last_beat = BeatByte.OFF
        self.beat_phase = 0.0
        self.bar_beat = 0
        self.bpm = 0.0
        self.strobe_rate = 0.0

    def on_scene(self, scene: int):
        self.scene = scene

    def on_auto_gen(self, auto_gen: bool):
        self.auto_gen = auto_gen

    def on_venue_size(self, venue_size: int):
        self.venue_size = venue_size

    def on_song_section(self, section: int):
        self.song_section = section

    def on_paused(self, paused: bool):
        self.paused = paused

    def on_camera_cut(self, subject: int, priority: int):
        self.camera_subject = subject
        self.camera_priority = priority

    def on_star_power(self, active: bool, charge: float, active_count: int):
        self.sp_active = active
        self.sp_charge = charge
        self.sp_active_count = active_count

    def game_state(self, wled_power=None) -> dict:
        """Small read for integrations, independent of dashboard diagnostics."""
        return _game_state(self._latest, time.monotonic(), self.test_active, self.output_live,
                           wled_power.power_snapshot() if wled_power is not None else None)

    def snapshot(self, wled_power=None, settings=None) -> dict:
        # Recompute packets/sec from the rolling window so the value decays
        # to zero when packets stop arriving (instead of sticking at the
        # last observed rate until the next packet).
        now = time.monotonic()
        cue = self.current_cue
        test = self.test_active
        sample = self._latest
        output_live = self.output_live
        power = wled_power.power_snapshot() if wled_power is not None else None
        game = _game_state(sample, now, test, output_live, power)
        cutoff = now - 2.0
        live = [t for t in self._pkt_count_window if t > cutoff]
        if len(live) != len(self._pkt_count_window):
            self._pkt_count_window = live
        pps = len(live) / 2.0
        self.packets_per_sec = pps

        d = {
            "cue": self.current_cue_name,
            "cue_id": cue,
            "bpm": round(self.bpm, 1),
            "strobe_hz": round(self.strobe_rate, 1),
            "zones": {
                "red": f"{self.zones[0]:08b}",
                "green": f"{self.zones[1]:08b}",
                "blue": f"{self.zones[2]:08b}",
                "yellow": f"{self.zones[3]:08b}",
            },
            "zones_raw": self.zones,
            "stagekit": self.stagekit_snapshot(now),
            "packets_received": self.packets_received,
            "packets_per_sec": round(pps, 1),
            "ddp_frames_sent": self.ddp_frames_sent,
            "last_beat": self.last_beat,
            "beats_received": self.beats_received,
            "beat_phase": round(self.beat_phase, 3),
            "bar_beat": self.bar_beat,
            "connected": game["connected"],
            "cue_held": not game["connected"] and not test and cue != CueByte.NO_CUE,
            "output_live": game["output_live"],
            "game_state": game,
            "test_active": test,
            "test_pattern": self.test_pattern,
            "test_ended": self.test_ended,
            "signal_path": self.history.signal_path(now),
            "controller": self.history.controller(now),
            "test_ended_age_s": (now - self.test_ended_at if self.test_ended_at is not None else None),
            "beat_check_supported": True,
            "band_check_supported": True,
            "scene": _SCENE_NAMES.get(self.scene, "Unknown"),
            "scene_id": self.scene,
            "auto_gen": self.auto_gen,
            "venue_size": VenueSizeByte.name(self.venue_size),
            "venue_size_id": self.venue_size,
            "song_section": SongSectionByte.name(self.song_section),
            "song_section_id": self.song_section,
            "paused": self.paused,
            "camera_subject": CameraCutSubject.name(self.camera_subject),
            "camera_subject_id": self.camera_subject,
            "camera_directed": self.camera_priority == 1,
            "sp_active": self.sp_active,
            "sp_charge": round(self.sp_charge, 2),
            "sp_active_count": self.sp_active_count,
            "stuck_inputs": self.stuck_inputs,
            # Static for the process's lifetime, but carried on the same
            # snapshot as everything else so "which image is this?" is
            # answerable from the one endpoint the operator already curls, and
            # so the dashboard needs no second request to fill its version line.
            "version": BUILD_INFO,
        }
        if self.beat_check is not None:
            d["beat_check"] = self.beat_check
        if self.band_check is not None:
            d["band_check"] = self.band_check
        if power is not None:
            d["wled_power"] = power
        if settings:
            d["settings"] = settings.snapshot()
        if self.render_thread:
            d["render"] = self.render_thread.render_stats()
            preview = self.render_thread.preview_snapshot()
            if preview:
                d["preview"] = preview
        if self.anomalies is not None:
            d["anomalies"] = self.anomalies.summary()
        return d

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=20)
        self._sse_queues.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        if q in self._sse_queues:
            self._sse_queues.remove(q)

    async def broadcast_loop(self, wled_power=None, settings=None):
        """Pushes snapshots to all SSE subscribers at ~10Hz."""
        while True:
            data = self.snapshot(wled_power=wled_power, settings=settings)
            if self.on_snapshot is not None:
                # This loop is the dashboard's only feed: a detector bug must cost the anomaly
                # card, never the stream (the watchdog task once died silently and took the
                # strip with it).
                try:
                    self.on_snapshot(data)
                    if self.anomalies is not None:
                        data["anomalies"] = self.anomalies.summary()
                except Exception:
                    self._snapshot_hook_errors += 1
                    if self._snapshot_hook_errors in (1, 10, 100, 1000):
                        log.exception("Anomaly hook failed (%d so far); the stream carries on",
                                      self._snapshot_hook_errors)
            dead = []
            for q in self._sse_queues:
                try:
                    q.put_nowait(data)
                except asyncio.QueueFull:
                    dead.append(q)
            for q in dead:
                self._sse_queues.remove(q)
            await asyncio.sleep(0.1)


def _current_task():
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


def _same_origin(origin, host) -> bool:
    """Whether a POST may change state: its Origin, if any, names this server.

    The control endpoints have no authentication, and a browser will send a
    cross-site POST without asking first as long as the page keeps to a
    "simple" content type. So any web page open on a LAN machine could change
    settings or start a test pattern. Browsers attach `Origin` to every
    cross-site POST; requiring it to match `Host` turns those away. A request
    with no Origin (curl, a script, the party watcher) is not a browser acting
    for a third party and is let through.

    This does not authenticate anyone, and does not stop DNS rebinding, where
    Origin and Host agree by construction.
    """
    if origin is None:
        return True
    if not host:
        return False
    _scheme, sep, authority = origin.partition("://")
    return bool(sep) and authority.lower() == host.lower()


class StatusServer:
    """Async HTTP server serving the status page, SSE stream, and test controls."""

    def __init__(self, tracker: StatusTracker, host: str = "0.0.0.0", port: int = 8080,
                 engine=None, wled_power=None, settings=None, capture=None,
                 on_yarg_takeover=None, clock=time.monotonic):
        self.tracker = tracker
        self.host = host
        self.port = port
        self.engine = engine
        self.wled_power = wled_power
        self.settings = settings
        self.capture = capture
        # Legacy takeover callbacks fire only when YARG takes control. A bound
        # receiver also needs to rearm its inputs on Stop, timeout and launch.
        self.on_yarg_takeover = on_yarg_takeover
        self.on_test_boundary = None
        self._owns_strobe = False
        self._clock = clock
        self._test_deadline = 0.0
        # POST path -> handler taking the JSON body, returning (status, message).
        self._post_routes = {
            '/api/test': self._handle_test_action,
            '/api/power': self._handle_power_action,
            '/api/settings': self._handle_settings_action,
            '/api/capture': self._handle_capture_action,
        }
        self._beat_task: asyncio.Task | None = None

    async def start(self):
        server = await asyncio.start_server(self._handle_connection, self.host, self.port)
        log.info("Status page: http://%s:%d/", self.host, self.port)
        return server

    def _start_test_beats(self, bpm: float):
        """Start a background task that fires synthetic beats at the given BPM."""
        self._stop_test_beats()
        self._beat_task = asyncio.ensure_future(self._run_test_beats(bpm))

    def _stop_test_beats(self):
        if self._beat_task is not None:
            self._beat_task.cancel()
            self._beat_task = None

    def _send_test_beat(self, value):
        self.tracker.timing.beat(self.engine, value, "test")
        self.tracker.on_beat(value)

    def _check_output_ready(self):
        render = self.tracker.render_thread
        return (self.wled_power is not None and self.wled_power.output_enabled
                and render is not None and render.is_alive() and self.tracker.output_live)

    def _check_cue(self, cue):
        self.engine.on_cue(cue)
        self.tracker.on_cue(cue)
        self.tracker.timing.cue(cue, "test")

    def _check_edge(self, beat, name, cue, value):
        if (beat - 1) % beat_check.BEATS_PER_CUE == 0:
            self._check_cue(cue)
        self._send_test_beat(value)
        self.wled_power.on_test_activity()
        self.tracker.beat_check = {"phase": "running", "cue": name, "beat": beat}

    def _band_edge(self, beat, value):
        turn, edge = divmod(beat - 1, 4)
        part, subject, spotlight = BAND_TURNS[turn]
        if beat == 1:
            self._check_cue(CueByte.VERSE)
        if edge == 0:
            self.engine.on_camera_cut(subject, CameraCutPriority.NORMAL)
            self.tracker.on_camera_cut(subject, CameraCutPriority.NORMAL)
            self.engine.on_performers(spotlight, Performer.NONE)
            self.tracker.band_check = {"phase": "running", "turn": turn + 1, "part": part}
        elif edge in (2, 3):
            # Release on the fourth beat so the duet's drum is a fresh hit.
            playing = spotlight if edge == 2 else Performer.NONE
            self.engine.on_notes(1 if playing & Performer.GUITAR else 0,
                                 1 if playing & Performer.BASS else 0,
                                 1 if playing & Performer.DRUMS else 0,
                                 1 if playing & Performer.KEYBOARD else 0)
            self.engine.on_vocals(60 if playing & Performer.VOCALS else 0, 0, 0, 0)
        self._send_test_beat(value)
        self.wled_power.on_test_activity()

    async def _run_beat_check(self, requested_at, band=False):
        task = _current_task()

        def ready():
            if self._beat_task is not task:
                raise asyncio.CancelledError
            if self.tracker.connected:
                self._end_test("yarg")
                raise asyncio.CancelledError
            return self._check_output_ready()

        reason = "unavailable"
        try:
            # Leave time for the last fade frame and the configured delay, even
            # when the previous sender disappeared in the middle of a pause.
            lead_in = 0.0
            if self.settings is not None:
                lead_in = (self.settings.fade_seconds_for_cue(CueByte.NO_CUE)
                           + self.settings.output_delay_ms / 1000 + 2 / self.settings.fps)
            if band:
                reason = await beat_check.run_edges(self._clock, asyncio.sleep, ready, lead_in,
                                                     self._band_edge, requested_at)
                if reason == "complete":
                    reason = "band_complete"
            else:
                reason = await beat_check.run(self._clock, asyncio.sleep, ready, lead_in,
                                              self._check_edge, requested_at)
        except asyncio.CancelledError:
            pass
        finally:
            if self._beat_task is task:
                self._end_test(reason)

    def _reset_test(self):
        # Synchronous with datagram dispatch. Rearm even on manual Stop, since
        # the next sender can repeat every byte it sent before this test.
        if self.on_test_boundary is not None:
            self.on_test_boundary()
        self.engine.reset_for_test()
        self.tracker.reset_test_inputs()

    def _check_cancelled(self, task):
        # Cancellation before the first event-loop turn skips the coroutine's
        # finally block. A Stop or handover has already dropped its reference.
        if task.cancelled() and self._beat_task is task:
            self._end_test("unavailable")

    def _start_beat_check(self, action="beat_check"):
        render = self.tracker.render_thread
        if self.tracker.test_active or self._owns_strobe:
            return 409, "Stop the current test or strobe first"
        if ((self.settings and self.settings.effect_enabled("calibration"))
                or (render and render.calibrating)):
            return 409, "End the calibration flash first"
        self._reset_test()
        self.tracker.test_active = True
        self.tracker.test_pattern = action
        self.tracker.test_ended = ""
        band = action == "band_check"
        if band:
            self.tracker.band_check = {"phase": "starting", "turn": None, "part": None}
        else:
            self.tracker.beat_check = {"phase": "starting", "cue": beat_check.CUES[0][0], "beat": None}
        self._beat_task = asyncio.ensure_future(self._run_beat_check(self._clock(), band=band))
        self._beat_task.add_done_callback(self._check_cancelled)
        if self.wled_power:
            self.wled_power.on_test_activity()
        return 200, "Starting band check" if band else "Starting beat check"

    async def _run_test_beats(self, bpm: float):
        """Fires alternating MEASURE/STRONG beats and periodic keyframes at the given BPM."""
        from protocol.yarg_packet import KeyframeByte
        beat_count = 0
        try:
            # The task itself identifies this generation. A late wakeup after
            # replacement or handover must never touch the new owner's state.
            while self._beat_task is _current_task():
                if self.tracker.connected:
                    self._end_test("yarg")
                    return
                if self._clock() >= self._test_deadline:
                    self._end_test("timeout")
                    return
                beat_count += 1
                beat_type = BeatByte.MEASURE if beat_count % 4 == 0 else BeatByte.STRONG
                if self.engine:
                    self._send_test_beat(beat_type)
                # A running test pattern is activity in exactly the sense the
                # idle grace period means — a live stream of frames someone is
                # watching. Ticking it here rather than once when the pattern
                # starts is what stops the strip dropping to its idle look
                # partway through a test.
                if self.wled_power:
                    self.wled_power.on_test_activity()
                # Fire keyframe every other beat for cues that listen for keyframes
                if self.engine and beat_count % 2 == 0:
                    self.engine.on_keyframe(KeyframeByte.NEXT)
                interval = 60.0 / max(bpm, 30.0) / 4  # sub-beats at 4× rate
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            pass

    def on_yarg_packet(self):
        """Yield synchronously after parsing, before the receiver checks its gates."""
        if self.tracker.test_active:
            self._end_test("yarg")
        elif self._owns_strobe:
            self._owns_strobe = False
            # A returning strobe can equal the last byte from the old stream.
            if self.on_test_boundary is not None:
                self.on_test_boundary()
            if self.on_yarg_takeover is not None:
                self.on_yarg_takeover()
            else:
                self.engine.on_strobe(StrobeSpeed.OFF)

    def _end_test(self, reason: str = ""):
        """Leave test mode. `reason` is "" for an operator stop.

        Safe to call from inside the beat task: it drops the task reference
        without cancelling, and the caller returns.
        """
        if not self.tracker.test_active:
            if self._owns_strobe:
                self._owns_strobe = False
                self.engine.on_strobe(StrobeSpeed.OFF)
            return
        task, self._beat_task = self._beat_task, None
        if task is not None and task is not _current_task():
            task.cancel()
        self.tracker.test_ended_at = time.monotonic()
        self.tracker.test_active = False
        self.tracker.test_pattern = ""
        self.tracker.test_ended = reason
        self._owns_strobe = False
        self.tracker.beat_check = None
        self.tracker.band_check = None
        self._reset_test()
        if reason == "yarg" and self.on_yarg_takeover is not None:
            self.on_yarg_takeover()
        if reason:
            log.info("Test pattern ended: %s", {
                "yarg": "YARG started sending",
                "timeout": "ran for %d s" % TEST_PATTERN_MAX_S}.get(reason, reason))

    def _handle_test_action(self, body: dict) -> tuple[int, str]:
        """Process a test control request. Returns (status_code, message)."""
        if self.engine is None:
            return 500, "Engine not connected"

        action = body.get("action", "")
        # The test controls write to the same engine YARG drives. Stop is
        # always allowed; anything that would change the light is not.
        if action != "stop" and self.tracker.connected:
            return 409, "YARG is sending; test controls are disabled while it plays"
        check = self.tracker.active_check
        if action != "stop" and check:
            return 409, f"Stop the {check} first"
        if action in ("beat_check", "band_check"):
            return self._start_beat_check(action)
        try:
            bpm = float(body.get("bpm", 120))
        except (ValueError, TypeError, OverflowError):
            return 400, "Invalid BPM value"
        if not math.isfinite(bpm) or not 30.0 <= bpm <= 400.0:
            return 400, "BPM must be between 30 and 400"

        if action == "pattern":
            pattern = body.get("pattern", "")
            if not isinstance(pattern, str) or pattern not in TEST_PATTERNS:
                return 400, f"Unknown pattern: {pattern}"
            cue_byte = TEST_PATTERNS[pattern]
            if not self.tracker.test_active:
                self._reset_test()
            self.engine.bpm = bpm
            self.engine.on_cue(cue_byte)
            self.engine.on_strobe(StrobeSpeed.OFF)
            self._owns_strobe = False
            self.tracker.on_cue(cue_byte)
            self.tracker.test_active = True
            self.tracker.timing.cue(cue_byte, "test")
            self.tracker.test_pattern = pattern
            self.tracker.test_ended = ""
            self._test_deadline = self._clock() + TEST_PATTERN_MAX_S
            self._start_test_beats(bpm)
            if self.wled_power:
                self.wled_power.on_test_activity()
            return 200, f"Playing {pattern}"

        elif action == "strobe":
            level = body.get("level", "off")
            strobe_map = {
                "off": StrobeSpeed.OFF, "slow": StrobeSpeed.SLOW,
                "medium": StrobeSpeed.MEDIUM, "fast": StrobeSpeed.FAST,
                "fastest": StrobeSpeed.FASTEST,
            }
            speed = strobe_map.get(level, StrobeSpeed.OFF)
            self.engine.on_strobe(speed)
            self._owns_strobe = speed != StrobeSpeed.OFF
            return 200, f"Strobe {level}"

        elif action == "bpm":
            self.engine.bpm = bpm
            if self._beat_task is not None:
                self._start_test_beats(bpm)
            return 200, f"BPM set to {bpm}"

        elif action == "stop":
            self._end_test()
            return 200, "Stopped"

        return 400, f"Unknown action: {action}"

    def _handle_power_action(self, body: dict) -> tuple[int, str]:
        """Process a WLED power control request."""
        if self.wled_power is None:
            return 500, "Power manager not connected"
        action = body.get("action", "")
        if action == "on":
            self.wled_power.manual_power(True)
            return 200, "WLED powered on"
        elif action == "off":
            self.wled_power.manual_power(False)
            return 200, "WLED powered off"
        elif action == "toggle":
            is_on = self.wled_power.is_on
            self.wled_power.manual_power(not is_on)
            return 200, f"WLED powered {'off' if is_on else 'on'}"
        return 400, f"Unknown power action: {action}"

    def _handle_settings_action(self, body: dict) -> tuple[int, str]:
        """Process a settings update request."""
        effects = body.get("effects")
        check = self.tracker.active_check
        if check and isinstance(effects, dict) and effects.get("calibration") is True:
            return 409, f"Stop the {check} before starting calibration"
        if self.settings is None:
            return 500, "Settings not connected"
        if not body:
            return 400, "No settings provided"
        changed = []
        if "brightness" in body:
            try:
                old = self.settings.brightness
                self.settings.brightness = int(body["brightness"])
                if self.settings.brightness != old:
                    changed.append(f"brightness={self.settings.brightness}")
            except (ValueError, TypeError):
                return 400, "Invalid brightness value"
        if "palette" in body:
            old = self.settings.palette_name
            requested = str(body["palette"])
            self.settings.palette_name = requested
            if self.settings.palette_name != old:
                changed.append(f"palette={self.settings.palette_name}")
            elif requested != old:
                # Setter silently ignored an unknown palette name.
                return 400, f"Unknown palette: {requested}"
        if "fps" in body:
            try:
                old_fps = self.settings.fps
                self.settings.fps = int(body["fps"])
                if self.settings.fps != old_fps:
                    changed.append(f"fps={self.settings.fps}")
            except (ValueError, TypeError):
                return 400, "Invalid FPS value"
        if "direction" in body:
            old_dir = self.settings.direction
            self.settings.direction = str(body["direction"])
            if self.settings.direction != old_dir:
                changed.append(f"direction={self.settings.direction}")
        if "blur_amount" in body:
            try:
                old_blur = self.settings.blur_amount
                self.settings.blur_amount = float(body["blur_amount"])
                if self.settings.blur_amount != old_blur:
                    changed.append(f"blur_amount={self.settings.blur_amount:.2f}")
            except (ValueError, TypeError):
                return 400, "Invalid blur_amount value"
        if "venue_intensity" in body:
            try:
                old_vi = self.settings.venue_intensity
                self.settings.venue_intensity = float(body["venue_intensity"])
                if self.settings.venue_intensity != old_vi:
                    changed.append(f"venue_intensity={self.settings.venue_intensity:.2f}")
            except (ValueError, TypeError):
                return 400, "Invalid venue_intensity value"
        if "section_intensity" in body:
            try:
                old_si = self.settings.section_intensity
                self.settings.section_intensity = float(body["section_intensity"])
                if self.settings.section_intensity != old_si:
                    changed.append(f"section_intensity={self.settings.section_intensity:.2f}")
            except (ValueError, TypeError):
                return 400, "Invalid section_intensity value"
        if "palette_strictness" in body:
            try:
                old_ps = self.settings.palette_strictness
                self.settings.palette_strictness = float(body["palette_strictness"])
                if self.settings.palette_strictness != old_ps:
                    changed.append(f"palette_strictness={self.settings.palette_strictness:.2f}")
            except (ValueError, TypeError):
                return 400, "Invalid palette_strictness value"
        if "cue_fade_ms" in body:
            try:
                old_cf = self.settings.cue_fade_ms
                self.settings.cue_fade_ms = int(body["cue_fade_ms"])
                if self.settings.cue_fade_ms != old_cf:
                    changed.append(f"cue_fade_ms={self.settings.cue_fade_ms}")
            except (ValueError, TypeError):
                return 400, "Invalid cue_fade_ms value"
        if "output_delay_ms" in body:
            try:
                old_od = self.settings.output_delay_ms
                self.settings.output_delay_ms = int(body["output_delay_ms"])
                if self.settings.output_delay_ms != old_od:
                    changed.append(f"output_delay_ms={self.settings.output_delay_ms}")
            except (ValueError, TypeError):
                return 400, "Invalid output_delay_ms value"
        if "effects" in body:
            updates = body["effects"]
            if not isinstance(updates, dict):
                return 400, "Invalid effects payload"
            for tid, on in updates.items():
                if not isinstance(on, bool):
                    return 400, f"Effect {tid} must be true or false"
                if not self.settings.set_effect(tid, on):
                    return 400, f"Unknown effect: {tid}"
                changed.append(f"{tid}={'on' if on else 'off'}")
        if "idle" in body:
            updates = body["idle"]
            if not isinstance(updates, dict):
                return 400, "Invalid idle payload"
            before = self.settings.idle
            after = self.settings.update_idle(updates)
            diff = [f"idle.{k}={after[k]}" for k in after if after[k] != before.get(k)]
            # Every field is bounds-checked in settings, so an out-of-range
            # value lands clamped rather than erroring — report what took
            # effect, which is what the operator needs to see.
            changed.extend(diff)
        if not changed:
            return 200, "No change"
        return 200, "Updated: " + ", ".join(changed)

    def _handle_capture_action(self, body: dict) -> tuple[int, str]:
        """Start or stop a datagram capture for replay (replay/controller.py)."""
        if self.capture is None:
            return 500, "Capture not connected"
        action = body.get("action", "")
        if action == "start":
            note = body.get("note", "")
            if not isinstance(note, str):
                return 400, "note must be a string"
            if len(note) > 200:
                return 400, "note is too long (max 200 characters)"
            ok, msg = self.capture.start(note)
            return (200, f"Recording to {msg}") if ok else (409, msg)
        if action == "stop":
            ok, msg = self.capture.stop()
            return (200, f"Saved {msg}") if ok else (409, msg)
        return 400, f"Unknown capture action: {action!r} (use start or stop)"

    async def _handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            request_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            # Keep only the headers something below reads.
            content_length = 0
            host = origin = None
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if line in (b'\r\n', b'\n', b''):
                    break
                name, _, value = line.decode('utf-8', errors='replace').partition(':')
                name, value = name.strip().lower(), value.strip()
                if name == 'content-length':
                    content_length = int(value)
                elif name == 'host':
                    host = value
                elif name == 'origin':
                    origin = value

            parts = request_line.decode('utf-8', errors='replace').strip().split()
            if len(parts) < 2:
                writer.close()
                return

            method, path = parts[0], parts[1]

            if path == '/events' and method == 'GET':
                await self._handle_sse(writer)
            elif path in ('/', '/index.html') and method == 'GET':
                await self._send_response(writer, 200, 'text/html', STATUS_HTML.encode())
            elif path == '/api/game-state' and method == 'GET':
                game = self.tracker.game_state(wled_power=self.wled_power)
                body = json.dumps(game, allow_nan=False).encode()
                await self._send_response(writer, 200, 'application/json', body, no_store=True)
            elif path == '/api/output-history' and method == 'GET':
                thread = self.tracker.render_thread
                priority = None
                if self.tracker.history.enabled and thread is not None:
                    priority = thread.render_stats().get("ddp", {}).get("priority")
                history = self.tracker.history.snapshot(priority)
                body = json.dumps(history, allow_nan=False).encode()
                await self._send_response(writer, 200, 'application/json', body, no_store=True)
            elif path == '/api/status' and method == 'GET':
                snap = self.tracker.snapshot(wled_power=self.wled_power,
                                             settings=self.settings)
                if self.capture is not None:
                    snap["capture"] = self.capture.snapshot()
                body = json.dumps(snap).encode()
                render_thread = self.tracker.render_thread
                healthy = not (render_thread and render_thread.failed)
                await self._send_response(
                    writer, 200 if healthy else 503, 'application/json', body)
            elif method == 'POST' and path in self._post_routes:
                if not _same_origin(origin, host):
                    log.warning("Refused cross-origin POST %s from %s", path, origin)
                    await self._send_json_result(
                        writer, 403, "Cross-origin requests are not accepted")
                else:
                    req_body = await self._read_json_body(reader, content_length)
                    status, msg = self._post_routes[path](req_body)
                    await self._send_json_result(writer, status, msg)
            elif path == '/api/settings' and method == 'GET':
                body = json.dumps(self.settings.snapshot() if self.settings else {}).encode()
                await self._send_response(writer, 200, 'application/json', body)
            elif path.split('?', 1)[0] == '/api/anomalies' and method == 'GET':
                status, body = self._anomalies_response(path)
                await self._send_response(writer, status, 'application/json', body)
            elif path == '/api/wled' and method == 'GET':
                caps = self.wled_power.capabilities() if self.wled_power else {}
                await self._send_response(writer, 200, 'application/json',
                                          json.dumps(caps).encode())
            elif path == '/api/capture' and method == 'GET':
                if self.capture is None:
                    body = json.dumps({"recording": False}).encode()
                else:
                    body = json.dumps({**self.capture.snapshot(),
                                       "captures": self.capture.list_captures()}).encode()
                await self._send_response(writer, 200, 'application/json', body)
            else:
                await self._send_response(writer, 404, 'text/plain', b'Not Found')
        except (asyncio.TimeoutError, ConnectionError, BrokenPipeError):
            pass
        except (ValueError, TypeError) as exc:
            log.debug("Invalid HTTP request: %s", exc)
            await self._send_response(
                writer, 400, 'text/plain', b'Bad Request')
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _read_json_body(self, reader: asyncio.StreamReader, content_length: int) -> dict:
        """The request body as a dict. Anything that is not a JSON object reads as {}."""
        if content_length <= 0:
            return {}
        raw = await asyncio.wait_for(
            reader.readexactly(min(content_length, MAX_POST_BODY)), timeout=5.0)
        try:
            body = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return {}
        return body if isinstance(body, dict) else {}

    async def _send_json_result(self, writer: asyncio.StreamWriter, status: int, message: str):
        resp = json.dumps({"status": "ok" if status == 200 else "error",
                           "message": message}).encode()
        await self._send_response(writer, status, 'application/json', resp)

    async def _send_response(self, writer: asyncio.StreamWriter, status: int, content_type: str,
                             body: bytes, *, no_store: bool = False):
        reason = HTTPStatus(status).phrase
        cache = "Cache-Control: no-store\r\n" if no_store else ""
        header = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"{cache}"
            f"Connection: close\r\n"
            f"\r\n"
        )
        writer.write(header.encode() + body)
        await writer.drain()

    def _anomalies_response(self, path: str) -> tuple[int, bytes]:
        """GET /api/anomalies?since=N — events after sequence N, plus what is open now.

        404 when detection is switched off, which is how an external watcher knows to run the
        detectors itself.
        """
        log_ = self.tracker.anomalies
        if log_ is None:
            return 404, json.dumps({"error": "anomaly detection is off"}).encode()
        since = 0
        query = path.split('?', 1)[1] if '?' in path else ''
        for part in query.split('&'):
            key, _, value = part.partition('=')
            if key == 'since':
                try:
                    since = max(0, int(value))
                except ValueError:
                    return 400, json.dumps({"error": "since must be an integer"}).encode()
        summary = log_.summary()
        return 200, json.dumps({
            "seq": summary["seq"], "open": summary["open"], "today": summary["today"],
            "song": summary["song"], "errors": summary["errors"],
            "events": log_.since(since),
        }).encode()

    async def _handle_sse(self, writer: asyncio.StreamWriter):
        header = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/event-stream\r\n"
            "Cache-Control: no-cache\r\n"
            "Connection: keep-alive\r\n"
            "\r\n"
        )
        writer.write(header.encode())
        await writer.drain()

        q = self.tracker.subscribe()
        try:
            while True:
                data = await q.get()
                msg = f"data: {json.dumps(data)}\n\n"
                writer.write(msg.encode())
                await writer.drain()
        except (ConnectionError, BrokenPipeError, asyncio.CancelledError):
            pass
        finally:
            self.tracker.unsubscribe(q)
