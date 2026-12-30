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

from protocol.yarg_packet import (
    CueByte, BeatByte, SceneIndexByte, StrobeSpeed, CameraCutSubject,
    VenueSizeByte, SongSectionByte, YARGPacket,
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
        self.test_active = False
        self.test_pattern = ""
        # Why the last test pattern ended without the operator stopping it:
        # "timeout", "yarg", or "" while one runs or after a manual stop.
        self.test_ended = ""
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

    def on_packet(self, packet: YARGPacket | None = None, complete: bool = False):
        now = time.monotonic()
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
        return {
            "now_ms": round(now * 1000),
            "events": [[round(t * 1000), *masks] for t, masks in log if t >= cutoff],
            "fog": self.fog,
        }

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


# ── Embedded HTML page ──────────────────────────────────────────────

STATUS_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Stage Kit Bridge</title>
<link rel="icon" type="image/png" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAABGdBTUEAALGPC/xhBQAAACBjSFJNAAB6JgAAgIQAAPoAAACA6AAAdTAAAOpgAAA6mAAAF3CculE8AAAABmJLR0QA/wD/AP+gvaeTAAAACXBIWXMAAAsTAAALEwEAmpwYAAAAB3RJTUUH6gQCDx0PQA3KvwAABVdJREFUWMPl132o3mUZB/DPdf+ec/biRptjmekkEgfaZmkvioERBhZlQoX1Ty4D/4owSHuhZi8LxCKJ0iCTEIvSQHz9KwgJwsGmc57T3JzOiW9onKZubjvnebnu/nienfM828521r9d8OP5wXPd1/d7f6+X+/7x/25xyivqizx/DouymI5GJ0LqoWdncM2phWwtyGtXsqSGt+IMT/mw6iK1rMVqLW9obMKe/0WBExN4pscFhen6PgfjWunLOBeH8ZawX/XwhtPry3efGZfWD9SzZOZJFH8Ke6GUcgICTydp3Lb6BR03q94vbFbcoXhc8W/FIeHATatKr6rvwR14N45HosFj+PrJdXk6mcwlnsyNtuQ7tuaEbfkVE7nc5sqe3oh7Zup2uyUzr8/Mt+tRlpk1M7dl5vrM1Ov1TgK+I8c8mTfbktOeyAdsz3Ntruycf2FmyszlmfloZh4N/mxmXppZ1ToaYzQFk9kXr+cKfE3jIS03SK9blaxt5gWvtTYRcR0+ETHSCS93q2+OP2HSklrEaHrKSKSXKovQsU11pep6Xa+7qJwQPDNLRGzATyNi2ZH/aq1TEb41PuGQcXdLa/RG2zSODjZQ5eIIK2sd8QnsjYhdmalpmuGC/zTuiYjVQ+D78e3yaNxlTb1G1z2KHzkUt1pZWTe691kCnU4nMnNDZk5lZjszZwZPOzMnMvOjRwopM0uv12tl5saj8n44M2/MzNYnn08mcqWt+U9bc7unc7Xtc1mYozGZyg5nj+1qVkbUP+EWdCNifPCMYT1+i3WDPF8WEVejDu28i9twO7qPTVcOx5uK+1XnSRcOV0GZLb520PNVXT+LiRiL8BvcWmttz+arD/oR/X4/B5/FWoO+r7Um7hyQny6lsK5hrFJsFlL6mE70MWcJVFw8E7rO13OlsPLzL2rjF7i9DvXOgMTl+Ixjz5J7sRHvlFJGt1m8gn2q81wyp9mc1+6xFlapDmH6kf3gEH6CP9Ra61Fg40PvDf6Bm7DvmGkcCAexHyu8kLMtNafAcWywi/34Pu49lsMIxOMR8Rq0Wq35fGIWb0SBwNp2F1NYplp6xGGwm//gRjxyAhLDKRq1inQaluNNV5TZlM4R2LK4CruxQjrjCIFWq2UA+hpu0D9QTs0S1dk4Xdjtvlnkwc/60q/UsA2LpY9rB5N9ok3THCGxF9/ApKOn6Hw22et3WLoMRbHVWO1jjgQpaGzDc9KXLKnvGh6bR0hExE48vmACvWBpPV36Ip7VmDA01eeCNNgXbyjuU12i6yrt4F9zFT2U37oQbJM9poOOq1UXK/7sQEwpxyOwvrCi0vijsFvPd43Xtdr6N6NTtRc7dIJF9QLpO8IOLfc6bU7+UQIwhul4SWOT6hxdv1S810zwbC4c/KUO+xqKNXpuU52psclMvKI1Kt4ogXWFpZUl9QGNW6RP6bpTWOuN8PN9J1f+zN3J3hbhfF2/ly7X2GRpfcTi2h/N8xKACwvt6Br3K40fS5freNBp9drvvRortrxzzIrAATw31eH1mVhpWb1O14OqS7X80CK3a0fPhcfCHb+SP1hg2hK3abkOHT136Xj4kj11XYThomjw1wh/Wf1MXaftYT2/w0GNDRb7tWrmeODzE6BfKE3teDvuN+ZzGhuFpVij3wWBNqYi4tWYMC2cpRjX+IFxVzkcD2nV7nDRHU++k9tzPcaF/bFK10z9kFtr9QL+jpcxVXaA5cK4ZXWftjrfNW7YFvZldF4DNTOnIsLgZDwcEU9lZjTNLNCBBcU7ZQJDNriA/g3ba61KKQsbSvPYKX1JDk7GQKm1Zq21znP0Ltj+C9lnq2emY5SYAAAAJXRFWHRkYXRlOmNyZWF0ZQAyMDI2LTA0LTAyVDE1OjI5OjAxKzAwOjAwkovfKQAAACV0RVh0ZGF0ZTptb2RpZnkAMjAyNi0wNC0wMlQxNToyOTowMSswMDowMOPWZ5UAAAAASUVORK5CYII=">
<style>
  :root { --bg: #0d1117; --card: #161b22; --border: #30363d; --text: #e6edf3;
          --dim: #8b949e; --green: #3fb950; --red: #f85149; --yellow: #d29922; --blue: #58a6ff;
          --accent: #1f6feb; --accent-hover: #388bfd; }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { background: var(--bg); color: var(--text); font-family: -apple-system, BlinkMacSystemFont,
         'Segoe UI', Helvetica, Arial, sans-serif; padding: 1rem; }
  h1 { font-size: 1.4rem; margin-bottom: 1rem; }
  h3 { color: var(--dim); margin-bottom: 0.5rem; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 0.75rem; margin-bottom: 1rem; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 1rem; }
  .card .label { font-size: 0.75rem; color: var(--dim); text-transform: uppercase; letter-spacing: 0.05em; }
  .card .value { font-size: 1.5rem; font-weight: 600; margin-top: 0.25rem; font-variant-numeric: tabular-nums; }
  .status-dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 0.5rem; }
  .status-dot.on { background: var(--green); box-shadow: 0 0 6px var(--green); }
  .status-dot.off { background: var(--red); }

  .zone-strip { display: flex; gap: 2px; margin-top: 1rem; }
  .zone-strip h3 { margin-bottom: 0.5rem; font-size: 0.85rem; color: var(--dim); }
  .led-row { display: flex; gap: 2px; }
  .led { width: 28px; height: 28px; border-radius: 4px; border: 1px solid var(--border);
         transition: background 0.08s; }
  .zone-section { margin-bottom: 0.75rem; }
  .zone-label { font-size: 0.7rem; color: var(--dim); text-transform: uppercase; margin-bottom: 4px;
               display: flex; align-items: center; gap: 6px; }
  .zone-swatch { display: inline-block; width: 10px; height: 10px; border-radius: 3px; }

  .sk-wrap { display: flex; flex-wrap: wrap; gap: 1rem; align-items: center; }
  .sk-pod { width: 100%; max-width: 280px; height: auto; flex: 0 1 280px; }
  .sk-led { fill: #1c2128; stroke: #30363d; stroke-width: 1.5; }
  .sk-led.on { stroke: rgba(255,255,255,0.35); filter: url(#sk-glow); }
  .sk-strobe { fill: #1c2128; stroke: #30363d; stroke-width: 1.5; }
  .sk-strobe.on { fill: #ffffff; filter: url(#sk-glow); }
  .sk-haze { fill: url(#sk-haze-grad); opacity: 0; transition: opacity 0.6s; pointer-events: none; }
  .sk-haze.on { opacity: 1; }
  .sk-side { display: flex; flex-direction: column; gap: 0.6rem; min-width: 180px; flex: 1 1 180px; }
  .sk-stat { display: flex; align-items: center; gap: 0.5rem; font-size: 0.9rem; }
  .sk-lamp { width: 12px; height: 12px; border-radius: 50%; background: #21262d;
             border: 1px solid var(--border); flex: none; }
  .sk-lamp.strobe.on { background: #fff; box-shadow: 0 0 8px #fff; }
  .sk-lamp.fog.on { background: #9aa4b2; box-shadow: 0 0 8px #9aa4b2; }
  .sk-note { font-size: 0.75rem; color: var(--dim); line-height: 1.4; max-width: 34em; }

  /* Live strip + per-layer preview (Phase 7) */
  .strip-canvas { width: 100%; height: 34px; border-radius: 6px; border: 1px solid var(--border);
                  image-rendering: pixelated; image-rendering: crisp-edges; display: block; }
  .layer-rows { display: flex; flex-direction: column; gap: 4px; margin-top: 0.75rem; }
  .layer-row { display: flex; align-items: center; gap: 0.6rem; transition: opacity 0.2s; }
  .layer-row.idle { opacity: 0.32; }
  .layer-row .layer-name { width: 70px; flex-shrink: 0; font-size: 0.72rem; color: var(--dim);
                           text-transform: uppercase; letter-spacing: 0.04em; }
  .layer-row .layer-canvas { flex: 1; height: 14px; border-radius: 4px; border: 1px solid var(--border);
                             image-rendering: pixelated; image-rendering: crisp-edges; display: block;
                             background: var(--bg); }
  /* While the bridge is not driving the strip it composes no frames at all,
     so the canvases below draw black on their own. The dimming here is for the
     labels and chrome around them, which would otherwise still read as a live
     panel wrapped around a dark strip. */
  #strip-wrap.not-sending .layer-rows { opacity: 0.3; }
  #strip-wrap.not-sending .strip-canvas { border-style: dashed; }

  /* Idle look editor */
  .idle-grid { display: grid; gap: 0.7rem; margin-top: 0.5rem;
               grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); }
  .idle-field { display: flex; flex-direction: column; gap: 0.3rem; }
  .idle-field > span { font-size: 0.7rem; color: var(--dim); text-transform: uppercase;
                       letter-spacing: 0.04em; }
  .idle-field select, .idle-field input[type=number] {
      padding: 0.35rem; border-radius: 6px; border: 1px solid var(--border);
      background: var(--bg); color: var(--text); font-size: 0.8rem;
      font-family: inherit; cursor: pointer; width: 100%; }
  .idle-field input[type=range] { width: 100%; accent-color: var(--accent); }
  .idle-field input[type=color] { width: 100%; height: 30px; padding: 0; cursor: pointer;
      border: 1px solid var(--border); border-radius: 6px; background: var(--bg); }
  #idle-panel.mode-off .idle-look-only { opacity: 0.35; pointer-events: none; }
  .strip-note { font-size: 0.7rem; color: var(--yellow); margin-top: 0.4rem;
                text-transform: uppercase; letter-spacing: 0.05em; }

  /* Beat indicator */
  .beat-dot { display: inline-block; width: 14px; height: 14px; border-radius: 50%;
              background: var(--yellow); box-shadow: 0 0 8px var(--yellow);
              transition: opacity 0.05s linear, transform 0.05s linear; vertical-align: middle; }

  .log { background: var(--card); border: 1px solid var(--border); border-radius: 8px;
         padding: 0.75rem; max-height: 300px; overflow-y: auto; font-family: 'SF Mono', Monaco,
         'Cascadia Code', monospace; font-size: 0.8rem; line-height: 1.6; }
  .log-entry { color: var(--dim); }
  .log-entry .ts { color: var(--blue); }
  .log-entry .cue { color: var(--green); font-weight: 600; }
  .log-entry .strobe { color: var(--yellow); }
  .log-entry .beat { color: var(--red); }

  /* Test Controls */
  .test-panel { background: var(--card); border: 1px solid var(--border); border-radius: 8px;
                padding: 1rem; margin-bottom: 1rem; }
  .test-panel .section-label { font-size: 0.75rem; color: var(--dim); text-transform: uppercase;
                                letter-spacing: 0.05em; margin-bottom: 0.5rem; }
  .btn-grid { display: flex; flex-wrap: wrap; gap: 0.5rem; }
  .test-btn { background: var(--card); color: var(--text); border: 1px solid var(--border);
              border-radius: 6px; padding: 0.4rem 0.75rem; font-size: 0.8rem; cursor: pointer;
              transition: all 0.15s; font-family: inherit; }
  .test-btn:hover { background: var(--accent); border-color: var(--accent); }
  .test-btn.active { background: var(--accent); border-color: var(--accent-hover);
                     box-shadow: 0 0 8px rgba(31,111,235,0.4); }
  .test-btn.stop { border-color: var(--red); color: var(--red); }
  .test-btn.stop:hover { background: var(--red); color: var(--text); }
  .test-btn.strobe-btn { border-color: var(--yellow); color: var(--yellow); }
  .test-btn.strobe-btn:hover { background: var(--yellow); color: var(--bg); }
  .test-btn.strobe-btn.active { background: var(--yellow); color: var(--bg); }

  /* Effect-layer toggle switches */
  .toggle-grid { display: flex; flex-wrap: wrap; gap: 0.5rem; }
  .toggle-item { display: flex; align-items: center; gap: 0.75rem; background: var(--bg);
                 border: 1px solid var(--border); border-radius: 6px; padding: 0.5rem 0.75rem;
                 min-width: 240px; flex: 1; }
  .toggle-item .toggle-text { flex: 1; }
  .toggle-item .toggle-label { font-size: 0.85rem; font-weight: 600; }
  .toggle-item .toggle-desc { font-size: 0.7rem; color: var(--dim); margin-top: 0.15rem; }
  .switch { position: relative; display: inline-block; width: 38px; height: 22px; flex-shrink: 0; }
  .switch input { opacity: 0; width: 0; height: 0; }
  .slider-sw { position: absolute; cursor: pointer; inset: 0; background: var(--border);
               transition: 0.15s; border-radius: 22px; }
  .slider-sw:before { position: absolute; content: ""; height: 16px; width: 16px; left: 3px;
                      bottom: 3px; background: var(--dim); transition: 0.15s; border-radius: 50%; }
  .switch input:checked + .slider-sw { background: var(--accent); }
  .switch input:checked + .slider-sw:before { transform: translateX(16px); background: #fff; }

  .bpm-control { display: flex; align-items: center; gap: 0.75rem; margin-top: 0.75rem; }
  .bpm-control label { font-size: 0.75rem; color: var(--dim); text-transform: uppercase; }
  .bpm-control input[type=range] { flex: 1; accent-color: var(--accent); }
  .bpm-control .bpm-val { font-size: 0.9rem; font-weight: 600; min-width: 3em; font-variant-numeric: tabular-nums; }

  .test-indicator { display: inline-block; font-size: 0.7rem; padding: 0.15rem 0.5rem;
                    border-radius: 4px; margin-left: 0.75rem; vertical-align: middle; }
  .test-indicator.on { background: var(--accent); color: white; }
  .test-indicator.off { display: none; }

  .pill { display: inline-block; font-size: 0.6rem; padding: 0.1rem 0.4rem;
          border-radius: 4px; margin-left: 0.4rem; vertical-align: middle;
          font-weight: 600; letter-spacing: 0.05em; }
  .pill.auto { background: var(--dim); color: var(--bg); }
  .pill.paused { background: var(--yellow); color: var(--bg); }
  .pill.sp { background: var(--blue); color: var(--bg); }
  /* HELD — the cue shown is the last one received, not a live one. Outlined
     rather than filled, so it reads as "this value is not current" instead of
     competing with the state pills next to it. */
  .pill.held { background: transparent; color: var(--yellow);
               border: 1px solid var(--yellow); }
  .pill.hidden { display: none; }
  .hidden { display: none; }
  .scene-label { font-size: 0.7rem; color: var(--dim); margin-top: 0.25rem;
                 text-transform: uppercase; letter-spacing: 0.05em; }
  /* Build identity. Deliberately quiet: it is something to go looking for when
     a deploy is in doubt, not something to read during a show. Hover gives the
     full commit and build time. */
  .build { font-size: 0.7rem; color: var(--dim); font-weight: 400;
           letter-spacing: 0.02em; margin-left: 0.6rem; white-space: nowrap; }
  /* A checkout build is a developer running from source, not the image CI
     pushed — worth flagging, because it is never what the rig should be on. */
  .build.checkout { color: var(--yellow); }

  /* ── Layout: status first, controls below ────────────────────────────── */
  .band { font-size: 1rem; color: var(--dim); text-transform: uppercase; letter-spacing: 0.08em;
          margin: 1.75rem 0 0.75rem; padding-top: 1rem; border-top: 1px solid var(--border); }
  .status-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
                 gap: 0.75rem; margin-bottom: 1rem; }
  .stat-val { font-size: 1.2rem; font-weight: 600; margin-top: 0.2rem;
              font-variant-numeric: tabular-nums; }
  .stat-sub { font-size: 0.72rem; color: var(--dim); margin-top: 0.2rem;
              font-variant-numeric: tabular-nums; }

  /* Now: connection and cue keep the full-size value; the musical context sits under them. */
  .now-main { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 1rem; }
  .stat-row { display: flex; flex-wrap: wrap; gap: 0.75rem 1.5rem; margin-top: 1rem;
              padding-top: 0.75rem; border-top: 1px solid var(--border); }

  /* Output chain: one stage per hop, so a break shows where it is. Stages carry their own
     border because the render/DDP checks colour it red. */
  .chain { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
           gap: 0.5rem; margin-top: 0.6rem; }
  .stage { border: 1px solid var(--border); border-radius: 6px; padding: 0.6rem; background: var(--bg); }

  /* Health: the anomaly feed. Quiet when all is well, loud when it isn't. */
  .health-card { margin-bottom: 0.75rem; }
  .health-card.alert { border-color: var(--red); box-shadow: 0 0 0 1px var(--red) inset; }
  .health-card.warn { border-color: var(--yellow); }
  .health-head { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }
  .health-today { font-size: 0.75rem; color: var(--dim); font-variant-numeric: tabular-nums; }
  .health-state { font-size: 1.1rem; font-weight: 600; margin-top: 0.3rem; }
  .health-item { display: flex; gap: 0.5rem; align-items: baseline; margin-top: 0.4rem;
                 font-size: 0.85rem; flex-wrap: wrap; }
  .health-item .kind { font-weight: 600; }
  .health-item .msg { color: var(--dim); }
  .pill.lvl-ALERT { background: var(--red); color: #fff; margin-left: 0; }
  .pill.lvl-WARN { background: var(--yellow); color: var(--bg); margin-left: 0; }
  .pill.lvl-NOTE, .pill.lvl-SONG, .pill.lvl-CLEAR, .pill.lvl-END { background: var(--border);
      color: var(--text); margin-left: 0; }
  .health-more { margin-top: 0.6rem; font-size: 0.8rem; }
  .health-more summary, .sk-raw summary { cursor: pointer; color: var(--dim); }
  .health-recent { margin-top: 0.4rem; max-height: 260px; overflow-y: auto; }
  .health-recent .health-item { font-size: 0.78rem; }
  .health-recent .ts { color: var(--blue); font-variant-numeric: tabular-nums; }
  .health-recent .ev { color: var(--dim); font-size: 0.7rem; word-break: break-all; }
  .health-note { color: var(--dim); font-size: 0.7rem; margin-top: 0.5rem; }
  .sk-raw { flex: 1 1 100%; margin-top: 0.25rem; font-size: 0.8rem; }
  .sk-raw #zones { margin-top: 0.5rem; }

  /* Controls: grouped cards of compact rows. */
  .control-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
                  gap: 0.75rem; margin-bottom: 1rem; }
  .group-title { font-size: 0.85rem; font-weight: 600; margin-bottom: 0.25rem; }
  .ctl { padding: 0.6rem 0; border-top: 1px solid var(--border); }
  .ctl:first-of-type { border-top: none; }
  .ctl-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 0.35rem; }
  .ctl-head .label { font-size: 0.72rem; color: var(--dim); text-transform: uppercase; letter-spacing: 0.05em; }
  .ctl-val { font-size: 1rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .ctl input[type=range] { width: 100%; accent-color: var(--accent); }
  .ctl-select { width: 100%; padding: 0.4rem; border-radius: 6px; border: 1px solid var(--border);
                background: var(--bg); color: var(--text); font-size: 0.85rem; font-family: inherit;
                cursor: pointer; }
  @media (max-width: 420px) {
    body { padding: 0.75rem; }
    .status-grid, .control-grid { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<h1><img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAABGdBTUEAALGPC/xhBQAAACBjSFJNAAB6JgAAgIQAAPoAAACA6AAAdTAAAOpgAAA6mAAAF3CculE8AAAABmJLR0QA/wD/AP+gvaeTAAAACXBIWXMAAAsTAAALEwEAmpwYAAAAB3RJTUUH6gQCDx0PQA3KvwAABVdJREFUWMPl132o3mUZB/DPdf+ec/biRptjmekkEgfaZmkvioERBhZlQoX1Ty4D/4owSHuhZi8LxCKJ0iCTEIvSQHz9KwgJwsGmc57T3JzOiW9onKZubjvnebnu/nienfM828521r9d8OP5wXPd1/d7f6+X+/7x/25xyivqizx/DouymI5GJ0LqoWdncM2phWwtyGtXsqSGt+IMT/mw6iK1rMVqLW9obMKe/0WBExN4pscFhen6PgfjWunLOBeH8ZawX/XwhtPry3efGZfWD9SzZOZJFH8Ke6GUcgICTydp3Lb6BR03q94vbFbcoXhc8W/FIeHATatKr6rvwR14N45HosFj+PrJdXk6mcwlnsyNtuQ7tuaEbfkVE7nc5sqe3oh7Zup2uyUzr8/Mt+tRlpk1M7dl5vrM1Ov1TgK+I8c8mTfbktOeyAdsz3Ntruycf2FmyszlmfloZh4N/mxmXppZ1ToaYzQFk9kXr+cKfE3jIS03SK9blaxt5gWvtTYRcR0+ETHSCS93q2+OP2HSklrEaHrKSKSXKovQsU11pep6Xa+7qJwQPDNLRGzATyNi2ZH/aq1TEb41PuGQcXdLa/RG2zSODjZQ5eIIK2sd8QnsjYhdmalpmuGC/zTuiYjVQ+D78e3yaNxlTb1G1z2KHzkUt1pZWTe691kCnU4nMnNDZk5lZjszZwZPOzMnMvOjRwopM0uv12tl5saj8n44M2/MzNYnn08mcqWt+U9bc7unc7Xtc1mYozGZyg5nj+1qVkbUP+EWdCNifPCMYT1+i3WDPF8WEVejDu28i9twO7qPTVcOx5uK+1XnSRcOV0GZLb520PNVXT+LiRiL8BvcWmttz+arD/oR/X4/B5/FWoO+r7Um7hyQny6lsK5hrFJsFlL6mE70MWcJVFw8E7rO13OlsPLzL2rjF7i9DvXOgMTl+Ixjz5J7sRHvlFJGt1m8gn2q81wyp9mc1+6xFlapDmH6kf3gEH6CP9Ra61Fg40PvDf6Bm7DvmGkcCAexHyu8kLMtNafAcWywi/34Pu49lsMIxOMR8Rq0Wq35fGIWb0SBwNp2F1NYplp6xGGwm//gRjxyAhLDKRq1inQaluNNV5TZlM4R2LK4CruxQjrjCIFWq2UA+hpu0D9QTs0S1dk4Xdjtvlnkwc/60q/UsA2LpY9rB5N9ok3THCGxF9/ApKOn6Hw22et3WLoMRbHVWO1jjgQpaGzDc9KXLKnvGh6bR0hExE48vmACvWBpPV36Ip7VmDA01eeCNNgXbyjuU12i6yrt4F9zFT2U37oQbJM9poOOq1UXK/7sQEwpxyOwvrCi0vijsFvPd43Xtdr6N6NTtRc7dIJF9QLpO8IOLfc6bU7+UQIwhul4SWOT6hxdv1S810zwbC4c/KUO+xqKNXpuU52psclMvKI1Kt4ogXWFpZUl9QGNW6RP6bpTWOuN8PN9J1f+zN3J3hbhfF2/ly7X2GRpfcTi2h/N8xKACwvt6Br3K40fS5freNBp9drvvRortrxzzIrAATw31eH1mVhpWb1O14OqS7X80CK3a0fPhcfCHb+SP1hg2hK3abkOHT136Xj4kj11XYThomjw1wh/Wf1MXaftYT2/w0GNDRb7tWrmeODzE6BfKE3teDvuN+ZzGhuFpVij3wWBNqYi4tWYMC2cpRjX+IFxVzkcD2nV7nDRHU++k9tzPcaF/bFK10z9kFtr9QL+jpcxVXaA5cK4ZXWftjrfNW7YFvZldF4DNTOnIsLgZDwcEU9lZjTNLNCBBcU7ZQJDNriA/g3ba61KKQsbSvPYKX1JDk7GQKm1Zq21znP0Ltj+C9lnq2emY5SYAAAAJXRFWHRkYXRlOmNyZWF0ZQAyMDI2LTA0LTAyVDE1OjI5OjAxKzAwOjAwkovfKQAAACV0RVh0ZGF0ZTptb2RpZnkAMjAyNi0wNC0wMlQxNToyOTowMSswMDowMOPWZ5UAAAAASUVORK5CYII=" alt="YARG" style="width:24px;height:24px;vertical-align:middle;margin-right:6px"> Stage Kit Bridge <span class="test-indicator off" id="test-badge">TEST MODE</span><span class="build" id="build-label"></span></h1>

<!-- ═══ STATUS: what is happening now ═══ -->
<div class="card health-card" id="anomaly-card">
  <div class="health-head">
    <div class="label">Health</div>
    <div class="health-today" id="anomaly-today"></div>
  </div>
  <div class="health-state" id="anomaly-state"><span class="status-dot off"></span>waiting for the bridge&hellip;</div>
  <div id="anomaly-open"></div>
  <details class="health-more" id="anomaly-details">
    <summary>Tonight&rsquo;s log</summary>
    <div class="health-recent" id="anomaly-recent"></div>
    <div class="health-note">Each new problem saves the 30&nbsp;s of YARG datagrams before it as a
      replayable capture under <code>captures/anomalies/</code>. WARN items are heuristics: they mean
      &ldquo;this looked unintended&rdquo;, not &ldquo;this is a bug&rdquo;.</div>
  </details>
</div>

<div class="status-grid">
  <div class="card now-card" id="now-card">
    <div class="now-main">
      <div>
        <div class="label">YARG Connection</div>
        <div class="value"><span class="status-dot off" id="dot"></span><span id="conn">Disconnected</span></div>
        <div class="scene-label" id="scene-label"></div>
      </div>
      <div>
        <div class="label">Current Cue</div>
        <div class="value"><span id="cue">&mdash;</span> <span class="pill held hidden" id="held-pill">HELD</span><span class="pill auto hidden" id="autogen-pill">AUTO</span><span class="pill paused hidden" id="paused-pill">PAUSED</span><span class="pill auto hidden" id="venue-pill"></span></div>
        <div class="scene-label hidden" id="cue-held-note">last cue received &mdash; sender gone</div>
      </div>
    </div>
    <div class="stat-row">
      <div class="stat"><div class="label">BPM</div><div class="stat-val" id="bpm">&mdash;</div></div>
      <div class="stat" id="beat-card"><div class="label">Beat in bar</div>
        <div class="stat-val"><span class="beat-dot" id="beat-dot"></span> <span id="beat-num">&mdash;</span></div></div>
      <div class="stat" id="section-card"><div class="label">Section</div><div class="stat-val" id="section">&mdash;</div></div>
      <div class="stat"><div class="label">Strobe</div><div class="stat-val" id="strobe">Off</div></div>
      <div class="stat" id="starpower-card"><div class="label">Star Power</div>
        <div class="stat-val"><span id="sp-state">&mdash;</span> <span class="pill sp hidden" id="sp-pill">ACTIVE</span></div>
        <div class="stat-sub"><span id="camera-label"></span></div></div>
    </div>
  </div>

  <div class="card chain-card">
    <div class="label">Output chain &mdash; YARG &rarr; bridge &rarr; strip</div>
    <div class="chain">
      <div class="stage">
        <div class="label">Packets/sec</div>
        <div class="stat-val" id="pps">0</div>
        <div class="stat-sub">from YARG</div>
      </div>
      <div class="stage" id="render-card">
        <div class="label">Render</div>
        <div class="stat-val" id="render-fps">&mdash;</div>
        <div class="stat-sub"><span id="render-gap"></span> &middot; <span id="render-work"></span>
          <span id="render-stalls" style="color:var(--red)"></span></div>
      </div>
      <div class="stage" id="ddp-card">
        <div class="label">DDP Frames</div>
        <div class="stat-val" id="ddp">0</div>
        <div class="stat-sub"><span id="ddp-send-time"></span> <span id="ddp-errors"></span></div>
      </div>
      <div class="stage" id="power-card">
        <div class="label">WLED</div>
        <div class="stat-val"><span class="status-dot off" id="power-dot"></span><span id="power-state">Unknown</span></div>
        <div class="stat-sub" id="power-timer"></div>
        <div class="stat-sub" id="wifi-info"></div>
        <button class="test-btn" id="btn-power" onclick="togglePower()" style="margin-top:0.5rem;font-size:0.75rem">Toggle</button>
      </div>
    </div>
  </div>
</div>

<h3 style="margin-bottom:0.5rem">Live Strip</h3>
<div id="strip-wrap">
  <canvas id="strip-canvas" class="strip-canvas" width="60" height="1"></canvas>
  <div class="strip-note hidden" id="strip-note">not being sent &mdash; WLED output is off</div>
  <div class="layer-rows" id="layer-rows"></div>
</div>

<h3 style="margin:1rem 0 0.5rem">Stage Kit</h3>
<div class="card sk-wrap">
  <svg id="sk-pod" class="sk-pod" viewBox="-150 -150 300 300" role="img"
       aria-label="Stage Kit pod: the four LED masks laid out as the physical pod">
    <defs>
      <filter id="sk-glow" x="-100%" y="-100%" width="300%" height="300%">
        <feGaussianBlur stdDeviation="4" result="b"/>
        <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
      <radialGradient id="sk-haze-grad">
        <stop offset="0%" stop-color="#c9d1d9" stop-opacity="0.22"/>
        <stop offset="100%" stop-color="#c9d1d9" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <circle cx="0" cy="0" r="146" fill="none" stroke="#21262d" stroke-width="2"/>
    <g id="sk-leds"></g>
    <circle id="sk-strobe" class="sk-strobe" cx="0" cy="0" r="22"><title>strobe</title></circle>
    <circle id="sk-haze" class="sk-haze" cx="0" cy="0" r="150"/>
  </svg>
  <div class="sk-side">
    <div class="sk-stat"><span class="sk-lamp strobe" id="sk-strobe-lamp"></span>
      Strobe <span id="sk-strobe-text" style="color:var(--dim)">off</span></div>
    <div class="sk-stat"><span class="sk-lamp fog" id="sk-fog-lamp"></span>
      Fog <span id="sk-fog-text" style="color:var(--dim)">off</span></div>
    <div class="sk-stat" style="color:var(--dim)">Cue <span id="sk-cue" style="color:var(--text)">&mdash;</span></div>
    <div class="sk-note">The cue engine's four 8-LED masks drawn as the physical pod:
      blue inner diamond, green pairs, yellow and red alternating round the outer
      ring, LED&nbsp;0 at the top, clockwise. Every step is replayed about
      0.2&nbsp;s behind live, so fast chases show each step instead of aliasing
      against the 10&nbsp;Hz page update. Stage Kit colours, not the palette.
      The strobe lamp shows the rate, not the exact flash phase.</div>
  </div>
  <details class="sk-raw">
    <summary>Raw zone bitmasks</summary>
    <div id="zones"></div>
  </details>
</div>

<h3 style="margin:1rem 0 0.5rem">Event Log</h3>
<div class="log" id="log"></div>

<!-- ═══ CONTROLS: what you can change ═══ -->
<h2 class="band">Controls</h2>
<div class="control-grid">
  <div class="card">
    <div class="group-title">Look</div>
    <div class="ctl" id="brightness-card">
      <div class="ctl-head"><span class="label">Brightness</span><span class="ctl-val" id="brightness-pct">100%</span></div>
      <input type="range" id="brightness-slider" min="0" max="255" value="255" step="1">
    </div>
    <div class="ctl" id="palette-card">
      <div class="ctl-head"><span class="label">Color Palette</span></div>
      <select id="palette-select" class="ctl-select">
        <option value="default">Default (RGBY)</option>
      </select>
      <div id="palette-preview" style="display:flex;gap:2px;margin-top:0.4rem;height:16px;border-radius:4px;overflow:hidden"></div>
    </div>
    <div class="ctl" id="palette-strictness-card"
         title="How tightly the vocal ribbon, biases, cue gradients and star-power tint follow the selected palette. 0% restores their original fixed colours.">
      <div class="ctl-head"><span class="label">Palette Strictness</span><span class="ctl-val" id="palette-strictness-pct">100%</span></div>
      <input type="range" id="palette-strictness-slider" min="0" max="100" value="100" step="1">
    </div>
    <div class="ctl" id="blur-card">
      <div class="ctl-head"><span class="label">Blur Amount</span><span class="ctl-val" id="blur-pct">35%</span></div>
      <input type="range" id="blur-slider" min="0" max="100" value="35" step="1">
    </div>
  </div>

  <div class="card">
    <div class="group-title">Timing &amp; output</div>
    <div class="ctl" id="cue-fade-card"
         title="How long a cue change is blended against the previous frame. This is the largest latency term in the pipeline — 250 ms was the old value and cost ~120 ms per cue change. Cues YARG names 'fast' (blackout/flare/strobe/frenzy) always snap, and the 'slow' ones always take 250 ms, whatever this is set to.">
      <div class="ctl-head"><span class="label">Cue Fade</span><span class="ctl-val" id="cue-fade-ms">120 ms</span></div>
      <input type="range" id="cue-fade-slider" min="0" max="250" value="120" step="5">
    </div>
    <div class="ctl" id="output-delay-card"
         title="Holds every frame this long before it is sent, to line the strip up with the game's picture and sound. It can only make the light later. Leave it at 0 unless the strip is visibly early: turn on Calibration Flash under Effects, play a song, and raise this until the flash lands on the beat.">
      <div class="ctl-head"><span class="label">Output Delay (ms)</span><span class="ctl-val" id="output-delay-ms">0 ms</span></div>
      <input type="range" id="output-delay-slider" min="0" max="500" value="0" step="5">
    </div>
    <div class="ctl" id="fps-card">
      <div class="ctl-head"><span class="label">Target FPS</span><span class="ctl-val" id="fps-val">40</span></div>
      <div class="btn-grid" id="fps-btns"></div>
    </div>
    <div class="ctl" id="direction-card">
      <div class="ctl-head"><span class="label">LED Direction</span><span class="ctl-val" id="direction-val">Normal</span></div>
      <button class="test-btn" id="btn-direction" onclick="toggleDirection()" style="font-size:0.75rem">Reverse</button>
    </div>
  </div>

  <div class="card">
    <div class="group-title">Venue response</div>
    <div class="ctl" id="venue-intensity-card">
      <div class="ctl-head"><span class="label">Venue Sparkle</span><span class="ctl-val" id="venue-intensity-pct">100%</span></div>
      <input type="range" id="venue-intensity-slider" min="0" max="100" value="100" step="1">
    </div>
    <div class="ctl" id="section-intensity-card">
      <div class="ctl-head"><span class="label">Section Bias</span><span class="ctl-val" id="section-intensity-pct">100%</span></div>
      <input type="range" id="section-intensity-slider" min="0" max="100" value="100" step="1">
    </div>
  </div>
</div>

<h3 style="margin:1rem 0 0.5rem">Effect Layers</h3>
<div class="test-panel">
  <div class="section-label">Reactivity Toggles</div>
  <div class="toggle-grid" id="effect-toggles"></div>
</div>

<h3 style="margin:1rem 0 0.5rem">Idle Look</h3>
<div class="test-panel" id="idle-panel">
  <div class="section-label">What this strip shows when the bridge owns it but is not sending</div>
  <div class="idle-grid">
    <label class="idle-field"><span>Mode</span>
      <select id="idle-mode">
        <option value="preset">WLED effect</option>
        <option value="black">Black (stay on)</option>
        <option value="off">Power off at grace</option>
      </select></label>
    <label class="idle-field"><span>Grace</span>
      <input type="number" id="idle-grace" min="0" max="300" step="1"></label>
    <label class="idle-field idle-look-only"><span>Effect</span>
      <select id="idle-effect"></select></label>
    <label class="idle-field idle-look-only"><span>Palette</span>
      <select id="idle-palette"></select></label>
    <label class="idle-field idle-look-only"><span>Colour</span>
      <input type="color" id="idle-color"></label>
    <label class="idle-field idle-look-only"><span>Brightness <b id="idle-brightness-val"></b></span>
      <input type="range" id="idle-brightness" min="0" max="255" step="1"></label>
    <label class="idle-field idle-look-only"><span>Speed <b id="idle-speed-val"></b></span>
      <input type="range" id="idle-speed" min="0" max="255" step="1"></label>
    <label class="idle-field idle-look-only"><span>Intensity <b id="idle-intensity-val"></b></span>
      <input type="range" id="idle-intensity" min="0" max="255" step="1"></label>
  </div>
  <div class="strip-note" id="idle-note"></div>
</div>

<h3 style="margin:1rem 0 0.5rem">Test Patterns</h3>
<div class="test-panel">
  <div class="section-label">Cues</div>
  <div class="btn-grid" id="cue-btns">
    <button class="test-btn" data-pattern="default">Default</button>
    <button class="test-btn" data-pattern="verse">Verse</button>
    <button class="test-btn" data-pattern="chorus">Chorus</button>
    <button class="test-btn" data-pattern="intro">Intro</button>
    <button class="test-btn" data-pattern="warm_automatic">Warm Auto</button>
    <button class="test-btn" data-pattern="warm_manual">Warm Manual</button>
    <button class="test-btn" data-pattern="cool_automatic">Cool Auto</button>
    <button class="test-btn" data-pattern="cool_manual">Cool Manual</button>
    <button class="test-btn" data-pattern="big_rock_ending">Big Rock Ending</button>
    <button class="test-btn" data-pattern="frenzy">Frenzy</button>
    <button class="test-btn" data-pattern="searchlights">Searchlights</button>
    <button class="test-btn" data-pattern="sweep">Sweep</button>
    <button class="test-btn" data-pattern="harmony">Harmony</button>
    <button class="test-btn" data-pattern="dischord">Dischord</button>
    <button class="test-btn" data-pattern="stomp">Stomp</button>
    <button class="test-btn" data-pattern="flare_slow">Flare Slow</button>
    <button class="test-btn" data-pattern="flare_fast">Flare Fast</button>
    <button class="test-btn" data-pattern="silhouettes">Silhouettes</button>
    <button class="test-btn" data-pattern="silhouettes_spotlight">Silhouettes Spot</button>
    <button class="test-btn" data-pattern="menu">Menu</button>
    <button class="test-btn" data-pattern="score">Score</button>
  </div>

  <div class="section-label" style="margin-top:0.75rem">Strobe</div>
  <div class="btn-grid" id="strobe-btns">
    <button class="test-btn strobe-btn" data-strobe="slow">Slow</button>
    <button class="test-btn strobe-btn" data-strobe="medium">Medium</button>
    <button class="test-btn strobe-btn" data-strobe="fast">Fast</button>
    <button class="test-btn strobe-btn" data-strobe="fastest">Fastest</button>
    <button class="test-btn strobe-btn" data-strobe="off">Strobe Off</button>
  </div>

  <div class="bpm-control">
    <label>BPM</label>
    <input type="range" id="test-bpm" min="60" max="240" value="120" step="1">
    <span class="bpm-val" id="test-bpm-val">120</span>
  </div>

  <div class="btn-grid" style="margin-top:0.75rem">
    <button class="test-btn stop" id="btn-stop" onclick="sendTest('stop')" style="display:none">&#9632; Stop Test</button>
  </div>
  <div id="test-note" style="display:none;margin-top:0.5rem;font-size:0.8rem;color:var(--red, #e5484d)"></div>
</div>


<script>
const ZONE_NAMES = ['red','green','blue','yellow'];
let ZONE_COLORS = { red: '#f85149', green: '#3fb950', blue: '#58a6ff', yellow: '#d29922' };
const ZONE_OFF = '#21262d';
let lastCue = '', lastStrobe = -1, lastBeat = -1, activePattern = '';
// Written once, on the first snapshot. The build cannot change under a
// running process, and rewriting it at 10 Hz would defeat text selection
// for anyone trying to copy the commit out of the page.
let buildShown = false;

function rgbToHex(r, g, b) {
  return '#' + ((1<<24)+(r<<16)+(g<<8)+b).toString(16).slice(1);
}

function updateZoneColors(colors) {
  if (!colors) return;
  for (const name of ZONE_NAMES) {
    if (colors[name]) {
      ZONE_COLORS[name] = rgbToHex(colors[name][0], colors[name][1], colors[name][2]);
    }
  }
  // Update zone swatches to match palette
  document.querySelectorAll('.zone-section').forEach(sec => {
    const label = sec.querySelector('.zone-label');
    if (!label) return;
    const zone = label.dataset.zone;
    if (zone && ZONE_COLORS[zone]) {
      const swatch = label.querySelector('.zone-swatch');
      if (swatch) swatch.style.background = ZONE_COLORS[zone];
    }
  });
  // The rows repaint only on a mask change, so recolour lit cells now.
  if (typeof skMasks !== 'undefined' && skMasks[0] !== -1) {
    const cur = skMasks.slice();
    skMasks = [-1, -1, -1, -1];
    skApply(cur);
  }
}

function initZones() {
  const container = document.getElementById('zones');
  for (const name of ['red','green','blue','yellow']) {
    const sec = document.createElement('div');
    sec.className = 'zone-section';
    const idx = ZONE_NAMES.indexOf(name) + 1;
    sec.innerHTML = '<div class="zone-label" data-zone="' + name + '"><span class="zone-swatch" style="background:' + ZONE_COLORS[name] + '"></span>Zone ' + idx + '</div><div class="led-row" id="zone-' + name + '"></div>';
    const row = sec.querySelector('.led-row');
    for (let i = 0; i < 8; i++) {
      const led = document.createElement('div');
      led.className = 'led';
      led.id = 'led-' + name + '-' + i;
      led.style.background = ZONE_OFF;
      row.appendChild(led);
    }
    container.appendChild(sec);
  }
}

// ── Stage Kit visualizer ─────────────────────────────────────────────
// Pod geometry: LED i of each colour sits at the position the physical pod
// gives it, LED 0 at 12 o'clock and running clockwise (bit i of the engine's
// mask is LED i, as in YALCY's StageKitTalker). Coordinates centred on 0.
const SK_COLORS = { red: '#ff453a', green: '#32d74b', blue: '#3d8bff', yellow: '#ffd60a' };
function skRing(radius, startDeg) {
  const pts = [];
  for (let i = 0; i < 8; i++) {
    const a = (startDeg + 45 * i) * Math.PI / 180;
    pts.push([radius * Math.sin(a), -radius * Math.cos(a)]);
  }
  return pts;
}
const SK_LAYOUT = {
  // inner diamond: tips at the cardinals, edge midpoints between them
  blue: [[0,-68],[34,-34],[68,0],[34,34],[0,68],[-34,34],[-68,0],[-34,-34]],
  // a pair either side of each diamond tip, further out
  green: [[35,-88],[88,-35],[88,35],[35,88],[-35,88],[-88,35],[-88,-35],[-35,-88]],
  // outer ring of 16: yellow on the cardinals/diagonals, red between
  yellow: skRing(128, 0),
  red: skRing(128, 22.5),
};
const SK_DELAY_MS = 200;   // > one SSE period plus delivery jitter
let skOffset = null;       // page clock minus bridge clock, min-filtered
let skLastEventT = -Infinity, skLastNow = null;
let skQueue = [];
let skMasks = [-1, -1, -1, -1];
let skStrobeHz = 0;
const skEls = { red: [], green: [], blue: [], yellow: [] };

function initStageKit() {
  const g = document.getElementById('sk-leds');
  const ns = 'http://www.w3.org/2000/svg';
  for (const name of ZONE_NAMES) {
    SK_LAYOUT[name].forEach(([x, y], i) => {
      const c = document.createElementNS(ns, 'circle');
      c.setAttribute('cx', x.toFixed(1));
      c.setAttribute('cy', y.toFixed(1));
      c.setAttribute('r', name === 'blue' || name === 'green' ? 10 : 11);
      c.setAttribute('class', 'sk-led');
      const t = document.createElementNS(ns, 'title');
      t.textContent = name + ' ' + i;
      c.appendChild(t);
      g.appendChild(c);
      skEls[name].push(c);
    });
  }
  requestAnimationFrame(skFrame);
}

// One set of masks, in engine zone order [red, green, blue, yellow], drives
// both the pod and the bitmask rows so the two can never disagree.
function skApply(masks) {
  ZONE_NAMES.forEach((name, z) => {
    const mask = masks[z];
    if (mask === skMasks[z]) return;
    for (let i = 0; i < 8; i++) {
      const on = (mask >> i) & 1;
      const c = skEls[name][i];
      c.classList.toggle('on', !!on);
      c.style.fill = on ? SK_COLORS[name] : '';
      document.getElementById('led-' + name + '-' + i).style.background =
        on ? ZONE_COLORS[name] : ZONE_OFF;
    }
    skMasks[z] = mask;
  });
}

function skIngest(d) {
  const sk = d.stagekit;
  if (!sk) { skApply(d.zones_raw); return; }
  // The bridge restarted (its monotonic clock went backwards): start over.
  if (skLastNow !== null && sk.now_ms < skLastNow - 1000) {
    skOffset = null; skLastEventT = -Infinity; skQueue = [];
  }
  skLastNow = sk.now_ms;
  // Min-filter the clock offset: the fastest-delivered snapshot is the
  // truest. Let it creep up 1 ms per snapshot (10 ms/s — far above real
  // clock drift, far below delivery jitter) so a lucky early minimum cannot
  // pin it forever without the timeline wobbling with every delivery.
  const off = performance.now() - sk.now_ms;
  skOffset = skOffset === null ? off : Math.min(off, skOffset + 1);
  if (skLastEventT === -Infinity && !sk.events.length) skApply(d.zones_raw);
  for (const ev of sk.events) {
    if (ev[0] > skLastEventT) { skQueue.push(ev); skLastEventT = ev[0]; }
  }
  skStrobeHz = d.strobe_hz || 0;
  document.getElementById('sk-strobe-text').textContent =
    skStrobeHz > 0 ? skStrobeHz.toFixed(1) + ' Hz' : 'off';
  document.getElementById('sk-fog-lamp').classList.toggle('on', !!sk.fog);
  document.getElementById('sk-haze').classList.toggle('on', !!sk.fog);
  document.getElementById('sk-fog-text').textContent = sk.fog ? 'on' : 'off';
  document.getElementById('sk-cue').textContent = d.cue;
}

function skFrame(now) {
  if (skOffset !== null) {
    const due = now - skOffset - SK_DELAY_MS;   // bridge time to show now
    if (skQueue.length > 240) {                 // tab was hidden: skip ahead
      skApply(skQueue[skQueue.length - 1].slice(1));
      skQueue = [];
    }
    while (skQueue.length && skQueue[0][0] <= due) skApply(skQueue.shift().slice(1));
  }
  const flash = skStrobeHz > 0 && ((now / 1000) * skStrobeHz) % 1 < 0.3;
  document.getElementById('sk-strobe').classList.toggle('on', flash);
  document.getElementById('sk-strobe-lamp').classList.toggle('on', flash);
  requestAnimationFrame(skFrame);
}

function addLog(msg) {
  const log = document.getElementById('log');
  const now = new Date().toLocaleTimeString();
  const el = document.createElement('div');
  el.className = 'log-entry';
  el.innerHTML = '<span class="ts">[' + now + ']</span> ' + msg;
  log.prepend(el);
  while (log.children.length > 200) log.removeChild(log.lastChild);
}

function togglePower() {
  fetch('/api/power', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'toggle' }) });
}

// Brightness slider — sends raw 0-255 with light debouncing so we don't
// flood the bridge while dragging.
const brightnessSlider = document.getElementById('brightness-slider');
const brightnessPct = document.getElementById('brightness-pct');
let brightnessSendTimer = null;
let brightnessUserDragging = false;

function showBrightness(raw) {
  const pct = Math.round(raw / 255 * 100);
  brightnessPct.textContent = pct + '%';
}

function sendBrightness(raw) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ brightness: raw }) });
}

brightnessSlider.addEventListener('input', () => {
  brightnessUserDragging = true;
  const raw = parseInt(brightnessSlider.value);
  showBrightness(raw);
  clearTimeout(brightnessSendTimer);
  brightnessSendTimer = setTimeout(() => sendBrightness(raw), 80);
});
brightnessSlider.addEventListener('change', () => {
  brightnessUserDragging = false;
  // Final send to ensure the latest value lands even if a timer was queued.
  clearTimeout(brightnessSendTimer);
  sendBrightness(parseInt(brightnessSlider.value));
});

// Blur-amount slider — sends 0.0-1.0 (percent / 100) with the same debounce
// as brightness. Fog lifts the blur further on top of this at render time.
const blurSlider = document.getElementById('blur-slider');
const blurPct = document.getElementById('blur-pct');
let blurSendTimer = null;
let blurUserDragging = false;

function sendBlur(pct) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ blur_amount: pct / 100 }) });
}

blurSlider.addEventListener('input', () => {
  blurUserDragging = true;
  const pct = parseInt(blurSlider.value);
  blurPct.textContent = pct + '%';
  clearTimeout(blurSendTimer);
  blurSendTimer = setTimeout(() => sendBlur(pct), 80);
});
blurSlider.addEventListener('change', () => {
  blurUserDragging = false;
  clearTimeout(blurSendTimer);
  sendBlur(parseInt(blurSlider.value));
});

// Intensity sliders (venue sparkle, section bias) — same debounced POST as
// blur. `scale` divides the slider position to get the value sent: 100 for the
// 0-100% → 0.0-1.0 knobs, 1 for one sent in its own raw units (cue fade, in
// ms). Each returns its dragging-flag getter so the live update() poll can skip
// syncing the slider back while the user drags it.
function wireIntensitySlider(sliderId, pctId, settingsKey, scale = 100, unit = '%') {
  const slider = document.getElementById(sliderId);
  const pctEl = document.getElementById(pctId);
  let sendTimer = null;
  let dragging = false;
  const send = (pct) => fetch('/api/settings',
    { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ [settingsKey]: pct / scale }) });
  slider.addEventListener('input', () => {
    dragging = true;
    const pct = parseInt(slider.value);
    pctEl.textContent = pct + unit;
    clearTimeout(sendTimer);
    sendTimer = setTimeout(() => send(pct), 80);
  });
  slider.addEventListener('change', () => {
    dragging = false;
    clearTimeout(sendTimer);
    send(parseInt(slider.value));
  });
  return { slider, pctEl, isDragging: () => dragging, scale, unit };
}
const venueIntensity = wireIntensitySlider(
  'venue-intensity-slider', 'venue-intensity-pct', 'venue_intensity');
const sectionIntensity = wireIntensitySlider(
  'section-intensity-slider', 'section-intensity-pct', 'section_intensity');
const paletteStrictness = wireIntensitySlider(
  'palette-strictness-slider', 'palette-strictness-pct', 'palette_strictness');
const cueFade = wireIntensitySlider(
  'cue-fade-slider', 'cue-fade-ms', 'cue_fade_ms', 1, ' ms');
const outputDelay = wireIntensitySlider(
  'output-delay-slider', 'output-delay-ms', 'output_delay_ms', 1, ' ms');

// ── Idle look editor ─────────────────────────────────────────────
// The effect and palette lists come from the device itself (/api/wled), not
// from a table baked in here: this firmware carries 220 effects and 72
// palettes, and both lists move with the WLED version.
const IDLE_FIELDS = ['mode', 'grace', 'effect', 'palette', 'color',
                     'brightness', 'speed', 'intensity'];
const idleEls = {};
for (const f of IDLE_FIELDS) idleEls[f] = document.getElementById('idle-' + f);
let idleCapsLoaded = false;
let idleTouchedAt = 0;
let idleSendTimer = null;

function idleHex(rgb) {
  if (!rgb || rgb.length !== 3) return '#000000';
  return '#' + rgb.map(c => Math.max(0, Math.min(255, c)).toString(16).padStart(2, '0')).join('');
}

function idleRgb(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || '');
  if (!m) return [0, 0, 0];
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function sendIdle() {
  const body = {
    mode: idleEls.mode.value,
    grace_seconds: parseInt(idleEls.grace.value) || 0,
    effect: parseInt(idleEls.effect.value) || 0,
    palette: parseInt(idleEls.palette.value) || 0,
    color: idleRgb(idleEls.color.value),
    brightness: parseInt(idleEls.brightness.value) || 0,
    speed: parseInt(idleEls.speed.value) || 0,
    intensity: parseInt(idleEls.intensity.value) || 0,
  };
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ idle: body }) });
}

for (const f of IDLE_FIELDS) {
  const el = idleEls[f];
  const handler = () => {
    // Hold off the status poll's sync for a moment so a half-finished edit is
    // not overwritten by the value the server still has.
    idleTouchedAt = Date.now();
    if (f === 'mode') syncIdleMode(idleEls.mode.value);
    if (f === 'brightness' || f === 'speed' || f === 'intensity') {
      document.getElementById('idle-' + f + '-val').textContent = el.value;
    }
    clearTimeout(idleSendTimer);
    idleSendTimer = setTimeout(sendIdle, 120);
  };
  el.addEventListener('input', handler);
  el.addEventListener('change', handler);
}

function syncIdleMode(mode) {
  document.getElementById('idle-panel').classList.toggle('mode-off', mode === 'off');
  const note = document.getElementById('idle-note');
  if (mode === 'off') {
    note.textContent = 'The strip powers down when the grace period expires, '
      + 'rather than waiting out the idle timeout.';
  } else if (mode === 'black') {
    note.textContent = 'The strip stays powered and owned but shows nothing.';
  } else {
    note.textContent = 'WLED renders this itself while the bridge is quiet. '
      + 'It appears a couple of seconds after the last frame — the device holds '
      + 'the final DDP frame until its own realtime timeout lapses.';
  }
}

function fillIdleSelect(el, names, selected) {
  el.innerHTML = '';
  names.forEach((name, i) => {
    const opt = document.createElement('option');
    opt.value = i;
    opt.textContent = i + '  ' + name;
    el.appendChild(opt);
  });
  el.value = selected;
}

function loadWledCaps(idle) {
  if (idleCapsLoaded) return;
  idleCapsLoaded = true;
  fetch('/api/wled').then(r => r.json()).then(caps => {
    if (!caps.effects || !caps.effects.length) {
      // Device unreachable at startup: leave the selects empty rather than
      // inventing ids, and let the next page load try again.
      idleCapsLoaded = false;
      return;
    }
    fillIdleSelect(idleEls.effect, caps.effects, idle.effect);
    fillIdleSelect(idleEls.palette, caps.palettes, idle.palette);
  }).catch(() => { idleCapsLoaded = false; });
}

function updateIdle(idle) {
  if (!idle) return;
  loadWledCaps(idle);
  // Do not fight an operator mid-edit.
  if (Date.now() - idleTouchedAt < 2000) return;
  idleEls.mode.value = idle.mode;
  idleEls.grace.value = idle.grace_seconds;
  if (idleEls.effect.options.length) idleEls.effect.value = idle.effect;
  if (idleEls.palette.options.length) idleEls.palette.value = idle.palette;
  idleEls.color.value = idleHex(idle.color);
  for (const f of ['brightness', 'speed', 'intensity']) {
    idleEls[f].value = idle[f];
    document.getElementById('idle-' + f + '-val').textContent = idle[f];
  }
  syncIdleMode(idle.mode);
}

// Palette select
const paletteSelect = document.getElementById('palette-select');
let palettesPopulated = false;
paletteSelect.addEventListener('change', () => {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ palette: paletteSelect.value }) });
});

function updatePalettePreview(colors) {
  const preview = document.getElementById('palette-preview');
  preview.innerHTML = '';
  if (!colors) return;
  for (const [name, rgb] of Object.entries(colors)) {
    const swatch = document.createElement('div');
    swatch.style.cssText = 'flex:1;background:rgb(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ')';
    swatch.title = name;
    preview.appendChild(swatch);
  }
}

// Effect-layer toggles — built once from the registry the server sends, then
// their checked state is synced from each snapshot.
let effectsPopulated = false;
function setEffect(id, on) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ effects: { [id]: on } }) });
}
function buildEffectToggles(toggles, states) {
  const container = document.getElementById('effect-toggles');
  container.innerHTML = '';
  for (const [id, meta] of Object.entries(toggles)) {
    const on = !states || states[id] !== false;
    const item = document.createElement('div');
    item.className = 'toggle-item';
    item.innerHTML = '<div class="toggle-text"><div class="toggle-label">' + meta.label +
      '</div><div class="toggle-desc">' + meta.description + '</div></div>' +
      '<label class="switch"><input type="checkbox" data-effect="' + id + '"' +
      (on ? ' checked' : '') + '><span class="slider-sw"></span></label>';
    const input = item.querySelector('input');
    input.addEventListener('change', () => setEffect(id, input.checked));
    container.appendChild(item);
  }
}

// FPS buttons
let fpsPopulated = false;
function setFps(val) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ fps: val }) });
  highlightFps(val);
}
function highlightFps(val) {
  document.querySelectorAll('#fps-btns .test-btn').forEach(b => {
    b.classList.toggle('active', parseInt(b.dataset.fps) === val);
  });
  document.getElementById('fps-val').textContent = val;
}

// Direction toggle
function toggleDirection() {
  const current = document.getElementById('direction-val').textContent.toLowerCase();
  const next = current === 'normal' ? 'reverse' : 'normal';
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ direction: next }) });
}

function updateSettings(s) {
  if (!s) return;
  // Sync brightness slider from server value (skip while user is dragging
  // so our updates don't fight their input).
  if (typeof s.brightness === 'number' && !brightnessUserDragging) {
    if (parseInt(brightnessSlider.value) !== s.brightness) {
      brightnessSlider.value = s.brightness;
    }
    showBrightness(s.brightness);
  }
  // Sync blur slider from server value (skip while the user is dragging).
  if (typeof s.blur_amount === 'number' && !blurUserDragging) {
    const pct = Math.round(s.blur_amount * 100);
    if (parseInt(blurSlider.value) !== pct) {
      blurSlider.value = pct;
    }
    blurPct.textContent = pct + '%';
  }
  // Sync the intensity sliders from server values (skip while dragging).
  for (const [knob, key] of [[venueIntensity, 'venue_intensity'],
                             [sectionIntensity, 'section_intensity'],
                             [paletteStrictness, 'palette_strictness'],
                             [cueFade, 'cue_fade_ms'],
                             [outputDelay, 'output_delay_ms']]) {
    if (typeof s[key] === 'number' && !knob.isDragging()) {
      const pct = Math.round(s[key] * knob.scale);
      if (parseInt(knob.slider.value) !== pct) knob.slider.value = pct;
      knob.pctEl.textContent = pct + knob.unit;
    }
  }
  updateIdle(s.idle);
  // Populate palette dropdown once
  if (!palettesPopulated && s.palettes) {
    paletteSelect.innerHTML = '';
    for (const [key, label] of Object.entries(s.palettes)) {
      const opt = document.createElement('option');
      opt.value = key;
      opt.textContent = label;
      paletteSelect.appendChild(opt);
    }
    palettesPopulated = true;
  }
  if (paletteSelect.value !== s.palette) {
    paletteSelect.value = s.palette;
  }
  // Update color preview from palette colors
  if (s.colors) {
    updatePalettePreview(s.colors);
    updateZoneColors(s.colors);
  }
  // Populate FPS buttons once
  if (!fpsPopulated && s.fps_options) {
    const container = document.getElementById('fps-btns');
    container.innerHTML = '';
    for (const f of s.fps_options) {
      const btn = document.createElement('button');
      btn.className = 'test-btn';
      btn.dataset.fps = f;
      btn.textContent = f;
      btn.onclick = () => setFps(f);
      container.appendChild(btn);
    }
    fpsPopulated = true;
  }
  if (s.fps) highlightFps(s.fps);
  // Effect toggles — build once, then keep the switches in sync with server state
  if (!effectsPopulated && s.effect_toggles) {
    buildEffectToggles(s.effect_toggles, s.effects);
    effectsPopulated = true;
  }
  if (s.effects) {
    for (const [id, on] of Object.entries(s.effects)) {
      const input = document.querySelector('#effect-toggles input[data-effect="' + id + '"]');
      if (input && input.checked !== on) input.checked = on;
    }
  }
  // Sync direction
  if (s.direction) {
    const label = s.direction === 'reverse' ? 'Reverse' : 'Normal';
    document.getElementById('direction-val').textContent = label;
    document.getElementById('btn-direction').textContent = s.direction === 'reverse' ? 'Normal' : 'Reverse';
  }
}

function fmtTime(s) {
  if (s <= 0) return '';
  const m = Math.floor(s / 60);
  const sec = s % 60;
  return m > 0 ? m + 'm ' + sec + 's' : sec + 's';
}

function updateRender(r) {
  if (!r) return;
  const fps = document.getElementById('render-fps');
  const gap = document.getElementById('render-gap');
  const work = document.getElementById('render-work');
  const stalls = document.getElementById('render-stalls');

  fps.textContent = r.fps + ' FPS';
  gap.textContent = 'gap ' + r.gap_ms_avg.toFixed(1) + '/' + r.gap_ms_max.toFixed(1) + 'ms';
  work.textContent = 'work ' + r.work_ms_avg.toFixed(1) + '/' + r.work_ms_max.toFixed(1) + 'ms';

  const restarts = r.restarts || 0;
  const stall_text = r.stalls + ' stalls, ' + r.skipped + ' skips' +
    (restarts ? ', ' + restarts + (restarts === 1 ? ' restart' : ' restarts') : '');
  stalls.textContent = stall_text;
  stalls.style.color = (r.stalls > 0 || r.skipped > 0 || restarts > 0) ? 'var(--red)' : 'var(--dim)';

  // Flag the card if gap max exceeds 2x target
  const card = document.getElementById('render-card');
  if (r.gap_ms_max > r.target_ms * 2) {
    card.style.borderColor = 'var(--red)';
  } else {
    card.style.borderColor = '';
  }

  // DDP send stats
  const ddp = r.ddp;
  if (ddp) {
    const sendEl = document.getElementById('ddp-send-time');
    const errEl = document.getElementById('ddp-errors');
    sendEl.textContent = 'send ' + ddp.send_us_avg.toFixed(0) + '/' + ddp.send_us_max.toFixed(0) + '\u00b5s';
    if (ddp.send_errors > 0) {
      errEl.textContent = ' \u00b7 ' + ddp.send_errors + ' errors';
      errEl.style.color = 'var(--red)';
      document.getElementById('ddp-card').style.borderColor = 'var(--red)';
    } else {
      errEl.textContent = '';
      errEl.style.color = 'var(--dim)';
      document.getElementById('ddp-card').style.borderColor = '';
    }
  }
}

function updatePower(p) {
  if (!p) return;
  const dot = document.getElementById('power-dot');
  const state = document.getElementById('power-state');
  const timer = document.getElementById('power-timer');
  const btn = document.getElementById('btn-power');
  const wifiEl = document.getElementById('wifi-info');
  // WiFi info (updated every ~30s)
  const w = p.wifi;
  if (w && w.signal) {
    const sigColor = w.signal >= 60 ? 'var(--green)' : w.signal >= 30 ? 'var(--yellow)' : 'var(--red)';
    wifiEl.innerHTML = 'WiFi: <span style="color:' + sigColor + '">' + w.signal + '%</span> (' + w.rssi + ' dBm) &middot; ch' + w.channel + ' &middot; ' + w.bssid;
  } else if (p.reachable) {
    wifiEl.textContent = 'WiFi: polling...';
  } else {
    wifiEl.textContent = '';
  }
  if (!p.reachable) {
    dot.className = 'status-dot off';
    state.textContent = 'Unreachable';
    btn.textContent = 'Turn On';
    timer.textContent = 'WLED device not responding';
    return;
  }
  if (p.on) {
    dot.className = 'status-dot on';
    // Powered is not the same as driven. "Live" means our DDP frames own the
    // pixels; "Idle" means the strip is powered and owned but WLED is
    // rendering the idle look itself.
    // `mode` is absent only if the page outlives a bridge upgrade mid-session;
    // "On" is the honest answer when we cannot tell live from idle.
    state.textContent = p.mode ? (p.mode === 'live' ? 'Live' : 'Idle') : 'On';
    btn.textContent = 'Turn Off';
    if (p.enabled && p.remaining > 0) {
      timer.textContent = 'Auto-off in ' + fmtTime(p.remaining);
    } else {
      timer.textContent = p.enabled ? 'Waiting for timeout...' : 'Auto-off disabled';
    }
  } else {
    dot.className = 'status-dot off';
    state.textContent = 'Off';
    btn.textContent = 'Turn On';
    timer.textContent = p.enabled ? 'Will auto-on when YARG starts' : 'Auto-off disabled';
  }
}

function sendTest(action, extra) {
  const body = { action: action };
  if (extra) Object.assign(body, extra);
  body.bpm = parseInt(document.getElementById('test-bpm').value);
  return fetch('/api/test', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify(body) })
    .then(r => r.json().then(j => {
      testRefused = r.ok ? '' : (j.message || 'Request refused');
      showTestNote();
      return r.ok;
    }))
    .catch(() => false);
}

let testRefused = '';
let testEnded = '';
function showTestNote() {
  const ended = { timeout: 'Test pattern stopped after 10 minutes.',
                  yarg: 'Test pattern stopped: YARG started sending.' }[testEnded] || '';
  const el = document.getElementById('test-note');
  el.textContent = testRefused || ended;
  el.style.display = el.textContent ? '' : 'none';
}

function highlightActivePattern(pattern) {
  document.querySelectorAll('#cue-btns .test-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.pattern === pattern);
  });
  activePattern = pattern;
}

// Wire up cue buttons
document.querySelectorAll('#cue-btns .test-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    sendTest('pattern', { pattern: btn.dataset.pattern }).then(ok => {
      if (ok) highlightActivePattern(btn.dataset.pattern);
    });
  });
});

// Wire up strobe buttons
document.querySelectorAll('#strobe-btns .test-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    sendTest('strobe', { level: btn.dataset.strobe }).then(ok => {
      if (!ok) return;
      document.querySelectorAll('#strobe-btns .test-btn').forEach(b => b.classList.remove('active'));
      if (btn.dataset.strobe !== 'off') btn.classList.add('active');
    });
  });
});

// BPM slider
const bpmSlider = document.getElementById('test-bpm');
const bpmVal = document.getElementById('test-bpm-val');
bpmSlider.addEventListener('input', () => {
  bpmVal.textContent = bpmSlider.value;
  sendTest('bpm', { bpm: parseInt(bpmSlider.value) });
});

// ── Live strip + per-layer preview ──────────────────────────────
const LAYER_LABELS = { wash: 'Wash', motion: 'Motion', sparkle: 'Sparkle',
  flash: 'Flash', bonus: 'Bonus', note: 'Notes', vocal: 'Vocals' };
let layerRowsBuilt = false;

function drawStripCanvas(canvas, cells, rgb) {
  if (!canvas) return;
  if (canvas.width !== cells) canvas.width = cells;
  const ctx = canvas.getContext('2d');
  const img = ctx.createImageData(cells, 1);
  for (let i = 0; i < cells; i++) {
    const o = i * 3, p = i * 4;
    img.data[p]     = rgb && rgb.length ? (rgb[o] || 0) : 0;
    img.data[p + 1] = rgb && rgb.length ? (rgb[o + 1] || 0) : 0;
    img.data[p + 2] = rgb && rgb.length ? (rgb[o + 2] || 0) : 0;
    img.data[p + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
}

function buildLayerRows(layers, cells) {
  const container = document.getElementById('layer-rows');
  container.innerHTML = '';
  for (const L of layers) {
    const row = document.createElement('div');
    row.className = 'layer-row';
    row.id = 'layer-row-' + L.name;
    const label = LAYER_LABELS[L.name] || L.name;
    row.innerHTML = '<span class="layer-name">' + label + '</span>' +
      '<canvas class="layer-canvas" id="layer-canvas-' + L.name + '" width="' + cells + '" height="1"></canvas>';
    container.appendChild(row);
  }
  layerRowsBuilt = true;
}

// The preview is a picture of the strip, not of the render buffer. When the
// bridge is not sending, the server sends empty pixel lists and a `source` of
// "idle" or "off" — the canvases below then draw black, which is what the
// strip is actually doing. The layer rows are kept (dimmed and blanked) rather
// than removed so the panel does not collapse and reflow every time a song
// ends.
function updatePreview(p) {
  if (!p) return;
  const cells = p.cells;
  const live = p.source === undefined || p.source === 'live';
  drawStripCanvas(document.getElementById('strip-canvas'), cells, live ? p.strip : null);
  if (!layerRowsBuilt && p.layers && p.layers.length) buildLayerRows(p.layers, cells);
  const rows = document.querySelectorAll('.layer-row');
  if (!live) {
    rows.forEach(row => {
      row.classList.add('idle');
      drawStripCanvas(row.querySelector('.layer-canvas'), cells, null);
    });
    return;
  }
  if (p.layers) {
    for (const L of p.layers) {
      const row = document.getElementById('layer-row-' + L.name);
      if (row) row.classList.toggle('idle', !L.active);
      drawStripCanvas(document.getElementById('layer-canvas-' + L.name), cells,
                      L.active ? L.rgb : null);
    }
  }
}

function updateBeat(d) {
  const dot = document.getElementById('beat-dot');
  const num = document.getElementById('beat-num');
  // beat_phase ramps 0→1 within each beat; (1-phase) gives a decaying pulse
  // that flashes on each beat and fades toward the next.
  const bp = typeof d.beat_phase === 'number' ? d.beat_phase : 1;
  const pulse = 1 - bp;
  const live = (d.connected || d.test_active) && d.bpm > 0;
  dot.style.opacity = live ? (0.25 + 0.75 * pulse).toFixed(2) : '0.2';
  dot.style.transform = 'scale(' + (live ? (0.75 + 0.45 * pulse) : 0.75).toFixed(2) + ')';
  num.textContent = live ? ((d.bar_beat || 0) + 1) : '\\u2014';
}

// ── Health: the bridge's anomaly feed (anomalies.py) ──────────────────────
function escHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
}
let anomalySeq = -1;
function updateAnomalies(a) {
  const card = document.getElementById('anomaly-card');
  const state = document.getElementById('anomaly-state');
  if (!a) {
    card.className = 'card health-card';
    state.innerHTML = '<span style="color:var(--dim);font-weight:400">Anomaly detection is off (ANOMALY_DETECTION=0)</span>';
    return;
  }
  const open = a.open || [];
  const alerts = open.filter(e => e.level === 'ALERT').length;
  const warns = open.filter(e => e.level === 'WARN').length;
  card.className = 'card health-card' + (alerts ? ' alert' : warns ? ' warn' : '');
  if (alerts) {
    state.innerHTML = '<span class="status-dot off"></span>' + alerts + ' problem' + (alerts > 1 ? 's' : '') + ' right now';
  } else if (warns) {
    state.innerHTML = '<span class="status-dot" style="background:var(--yellow)"></span>' + warns + ' thing' + (warns > 1 ? 's' : '') + ' look' + (warns > 1 ? '' : 's') + ' off';
  } else {
    state.innerHTML = '<span class="status-dot on"></span>All clear';
  }
  document.getElementById('anomaly-open').innerHTML = open.map(e =>
    '<div class="health-item"><span class="pill lvl-' + e.level + '">' + e.level + '</span>' +
    '<span class="kind">' + escHtml(e.kind) + '</span>' +
    '<span class="msg">' + escHtml(e.msg) + ' &middot; ' + escHtml(e.cls) + '</span></div>').join('');
  const t = a.today || {};
  document.getElementById('anomaly-today').textContent =
    'today: ' + (t.alerts || 0) + ' alerts · ' + (t.warnings || 0) + ' warnings' +
    (a.song ? ' · ' + a.song : '') + (a.errors ? ' · detector errors ' + a.errors : '');
  if (a.seq === anomalySeq) return;   // the list only changes when an event arrives
  anomalySeq = a.seq;
  const recent = a.recent || [];
  document.getElementById('anomaly-recent').innerHTML = recent.length ? recent.map(e =>
    '<div class="health-item"><span class="ts">' + escHtml(e.time) + '</span>' +
    '<span class="pill lvl-' + e.level + '">' + e.level + '</span>' +
    '<span class="kind">' + escHtml(e.kind) + '</span>' +
    '<span class="msg">' + escHtml(e.msg) + (e.song ? ' &middot; ' + escHtml(e.song) : '') + '</span>' +
    (e.evidence_file ? '<span class="ev">' + escHtml(e.evidence_file) + '</span>' : '') +
    '</div>').join('') : '<div class="health-item msg">Nothing yet today.</div>';
}

function update(d) {
  updateAnomalies(d.anomalies);
  const dot = document.getElementById('dot');
  const conn = document.getElementById('conn');
  if (d.connected || d.test_active) { dot.className = 'status-dot on'; conn.textContent = d.test_active ? 'Test Mode' : 'Connected'; }
  else { dot.className = 'status-dot off'; conn.textContent = 'Disconnected'; }

  const badge = document.getElementById('test-badge');
  badge.className = d.test_active ? 'test-indicator on' : 'test-indicator off';
  if (!d.connected && testRefused.indexOf('YARG') === 0) testRefused = '';
  testEnded = d.test_ended || '';
  showTestNote();

  // Show/hide Stop Test button based on test state
  document.getElementById('btn-stop').style.display = d.test_active ? '' : 'none';

  document.getElementById('bpm').textContent = d.bpm || '\\u2014';
  document.getElementById('pps').textContent = d.packets_per_sec;
  document.getElementById('ddp').textContent = d.ddp_frames_sent.toLocaleString();

  if (d.cue !== lastCue) {
    document.getElementById('cue').textContent = d.cue;
    addLog('<span class="cue">CUE \\u2192 ' + d.cue + '</span>');
    lastCue = d.cue;
  }

  // Build identity — see `buildShown`. `version` is absent from a snapshot
  // produced by an older bridge, so the line stays empty rather than reading
  // "undefined" at the operator during exactly the deploy they are checking.
  if (!buildShown && d.version && d.version.label) {
    const b = document.getElementById('build-label');
    b.textContent = d.version.label;
    b.title = 'commit ' + (d.version.commit || 'unknown')
            + (d.version.built ? '\\nbuilt ' + d.version.built : '')
            + '\\nsource: ' + d.version.source;
    b.classList.toggle('checkout', d.version.source !== 'image');
    buildShown = true;
  }

  // HELD pill — the cue above is the last one received, not a live one. A
  // separate element from the cue text, so the `d.cue !== lastCue` guard above
  // (which only rewrites the text on a change) cannot leave this out of date.
  document.getElementById('held-pill').classList.toggle('hidden', !d.cue_held);
  document.getElementById('cue-held-note').classList.toggle('hidden', !d.cue_held);

  // "not being sent" — the bridge is not driving the strip, so it composes no
  // frames and the preview above is blank. Say which of the two reasons it is,
  // because they need different things from the operator: an idle look is
  // working as designed, a powered-off strip will not light until YARG starts.
  // Independent of cue_held: either can happen without the other.
  const notSending = d.output_live === false;
  const source = (d.preview && d.preview.source) || (d.wled_power && d.wled_power.mode);
  const note = document.getElementById('strip-note');
  document.getElementById('strip-wrap').classList.toggle('not-sending', notSending);
  note.classList.toggle('hidden', !notSending);
  if (notSending) {
    note.innerHTML = source === 'idle'
      ? 'bridge not sending &mdash; the strip is running its idle look'
      : 'bridge not sending &mdash; the strip is powered off';
  }

  // AUTO badge — YARG auto-generated venue track
  document.getElementById('autogen-pill').classList.toggle('hidden', !d.auto_gen);
  // PAUSED pill — YARG game is paused
  document.getElementById('paused-pill').classList.toggle('hidden', !d.paused);
  // Venue pill — YARG venue size (drives the density branching)
  const venueEl = document.getElementById('venue-pill');
  if (d.venue_size_id > 0) {
    venueEl.textContent = d.venue_size.toUpperCase() + ' VENUE';
    venueEl.classList.remove('hidden');
  } else {
    venueEl.classList.add('hidden');
  }
  // Song section — dedicated readout (drives the palette/energy bias)
  document.getElementById('section').textContent =
    d.song_section_id > 0 ? d.song_section.toUpperCase() : '\u2014';
  // Scene label under the connection card
  const sceneEl = document.getElementById('scene-label');
  if (d.scene && d.scene !== 'Unknown') {
    sceneEl.textContent = 'Scene: ' + d.scene;
  } else {
    sceneEl.textContent = '';
  }

  // Star Power (v4): ACTIVE pill + charge/players readout
  document.getElementById('sp-pill').classList.toggle('hidden', !d.sp_active);
  const spEl = document.getElementById('sp-state');
  if (d.sp_active) {
    spEl.textContent = d.sp_active_count + (d.sp_active_count === 1 ? ' player' : ' players');
  } else {
    spEl.textContent = Math.round((d.sp_charge || 0) * 100) + '%';
  }
  // Camera cut (v4, parse-only): subject + directed flag
  const camEl = document.getElementById('camera-label');
  if (d.camera_subject) {
    camEl.textContent = 'Camera: ' + d.camera_subject + (d.camera_directed ? ' (directed)' : '');
  } else {
    camEl.textContent = '';
  }

  const sh = d.strobe_hz;
  if (sh !== lastStrobe) {
    document.getElementById('strobe').textContent = sh > 0 ? sh + ' Hz' : 'Off';
    if (sh > 0) addLog('<span class="strobe">STROBE ' + sh + ' Hz</span>');
    else if (lastStrobe > 0) addLog('<span class="strobe">STROBE Off</span>');
    lastStrobe = sh;
  }

  if (d.last_beat !== 0 && d.last_beat !== lastBeat) {
    const names = {1:'MEASURE',2:'STRONG',3:'WEAK'};
    addLog('<span class="beat">BEAT ' + (names[d.last_beat]||d.last_beat) + '</span>');
    lastBeat = d.last_beat;
  }

  skIngest(d);

  // Sync active button highlight with server state
  if (!d.test_active && activePattern) {
    highlightActivePattern('');
  } else if (d.test_active && d.test_pattern !== activePattern) {
    highlightActivePattern(d.test_pattern);
  }

  // Update WLED power info
  updatePower(d.wled_power);

  // Update render performance stats
  if (d.render) updateRender(d.render);

  // Update live strip / per-layer preview + beat indicator
  updatePreview(d.preview);
  updateBeat(d);

  // Update settings (brightness, palette)
  updateSettings(d.settings);
}

initZones();
initStageKit();

const evtSource = new EventSource('/events');
evtSource.onmessage = function(e) { update(JSON.parse(e.data)); };
evtSource.onerror = function() {
  document.getElementById('dot').className = 'status-dot off';
  document.getElementById('conn').textContent = 'Reconnecting...';
};
</script>
</body>
</html>
"""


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
        # Called when YARG starts sending while a test pattern runs. Wired to
        # YARGProtocol.release_latched_state, which clears the engine and the
        # protocol's change detectors together before the first packet lands.
        self.on_yarg_takeover = on_yarg_takeover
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
                    self.engine.on_beat(beat_type)
                    self.tracker.on_beat(beat_type)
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
            self.on_yarg_takeover()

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
        self.tracker.test_active = False
        self.tracker.test_pattern = ""
        self.tracker.test_ended = reason
        self._owns_strobe = False
        if reason == "yarg" and self.on_yarg_takeover is not None:
            # YARG's cue may already be in the engine, with the protocol's
            # change detector holding the same byte. Clearing the engine alone
            # would leave the strip dark until YARG's cue next changed.
            self.on_yarg_takeover()
        else:
            self.engine.on_cue(CueByte.NO_CUE)
            self.engine.on_strobe(StrobeSpeed.OFF)
            self.tracker.on_cue(CueByte.NO_CUE)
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
        try:
            bpm = float(body.get("bpm", 120))
        except (ValueError, TypeError):
            return 400, "Invalid BPM value"
        if not math.isfinite(bpm) or not 30.0 <= bpm <= 400.0:
            return 400, "BPM must be between 30 and 400"

        if action == "pattern":
            pattern = body.get("pattern", "")
            if pattern not in TEST_PATTERNS:
                return 400, f"Unknown pattern: {pattern}"
            cue_byte = TEST_PATTERNS[pattern]
            self.engine.bpm = bpm
            self.engine.on_cue(cue_byte)
            self.engine.on_strobe(StrobeSpeed.OFF)
            self._owns_strobe = False
            self.tracker.on_cue(cue_byte)
            self.tracker.test_active = True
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
