"""Bounded signal-path measurements. All times come from the same monotonic clock."""

from collections import deque
from dataclasses import dataclass, replace
from functools import wraps
import threading
import time

WINDOW = 60


def _observe(method):
    """Diagnostics must never take down the renderer or interrupt input."""
    @wraps(method)
    def record(self, *args):
        try:
            with self._lock:
                method(self, *args)
        except Exception:
            # No I/O on a producer thread, even on failure.
            self.dropped += 1
    return record


def _gap(previous, now, peak):
    if previous is None:
        return peak
    return max(peak or 0, (now - previous) * 1000)


def _ms(value):
    return None if value is None else round(value, 1)


@dataclass(slots=True)
class _Bin:
    second: int
    output: str = "off"
    mixed: bool = False
    target_ms: float | None = None
    input: int = 0
    input_gap_ms: float | None = None
    renders: int = 0
    render_gap_ms: float | None = None
    work_ms: float | None = None
    attempts: int = 0
    complete: int = 0
    send_gap_ms: float | None = None

    def row(self, newest, covered):
        return dict(t=self.second - newest, covered_ms=covered,
                    output="mixed" if self.mixed else self.output,
                    input=self.input, input_gap_ms=_ms(self.input_gap_ms),
                    renders=self.renders, render_gap_ms=_ms(self.render_gap_ms),
                    work_ms=_ms(self.work_ms), attempts=self.attempts, complete=self.complete,
                    send_gap_ms=_ms(self.send_gap_ms), target_ms=_ms(self.target_ms))


class OutputHistory:
    """Only the newest bin is mutable. Readers fill silent seconds and project open gaps."""

    def __init__(self, connected_timeout, enabled=True, clock=time.monotonic):
        self.enabled = enabled
        self._timeout = connected_timeout
        self._clock = clock
        self._start = clock()
        self._lock = threading.Lock()
        # One extra predecessor supplies mode and frame period across a long stall.
        self._bins = deque([_Bin(0)], maxlen=WINDOW + 2 if enabled else 2)
        self._packet = self._render = self._send = None
        self._probes = deque(maxlen=WINDOW + 1)
        # When input went quiet for the whole connected timeout. Each loss needs that long, so this is bounded.
        self._losses = deque(maxlen=WINDOW + 1)
        self._controller = self._good = None
        self.dropped = 0

    def _current(self, now):
        last = self._bins[-1]
        second = int(now - self._start)
        if second > last.second:
            last = _Bin(second, last.output, target_ms=last.target_ms)
            self._bins.append(last)
        return last

    @_observe
    def packet(self):
        now = self._clock()
        b = self._current(now)
        b.input += 1
        if self._packet is not None:
            if now - self._packet < self._timeout:
                b.input_gap_ms = _gap(self._packet, now, b.input_gap_ms)
            else:
                self._losses.append(self._packet + self._timeout)
        self._packet = now

    @_observe
    def frame(self, mode, fps):
        now = self._clock()
        b = self._current(now)
        if mode != b.output:
            if b.output == "live":
                b.send_gap_ms = _gap(self._send, now, b.send_gap_ms)
            self._send = now if mode == "live" else None
            b.mixed |= now > self._start + b.second
            b.output = mode
        b.target_ms = 1000 / fps
        b.renders += 1
        b.render_gap_ms = _gap(self._render, now, b.render_gap_ms)
        self._render = now

    @_observe
    def work(self, ms):
        b = self._current(self._clock())
        b.work_ms = max(b.work_ms or 0, ms)

    @_observe
    def sent(self, result):
        now = self._clock()
        b = self._current(now)
        b.attempts += 1
        b.complete += result is not False
        b.send_gap_ms = _gap(self._send, now, b.send_gap_ms)
        self._send = now

    def probe(self, info, started, ended, bridge_ip):
        """Publish only selected fields. Exception messages can include addresses."""
        start = info.get("started_mono")
        end = info.get("ended_mono")
        if start is None:
            start = started
        if end is None:
            end = ended
        failed = bool(info.get("error") or info.get("failed_phase"))
        timing = dict(resolve_ms=info.get("resolve_ms"), tcp_ms=info.get("tcp_ms"),
                      http_ms=None if failed else info.get("http_ms"),
                      failed_phase=info.get("failed_phase"))
        device = {} if failed else info
        source = device.get("lip")
        match = source == bridge_ip if source and bridge_ip else None
        sample = dict(timing, error="controller info request failed" if failed else None,
                      live=device.get("live"), mode=device.get("lm"), source_match=match,
                      uptime_s=device.get("uptime"), fps=device.get("fps"))
        with self._lock:
            if not failed:
                self._good = end
            self._controller = end, sample
            if self.enabled:
                self._probes.append((start, end, timing))

    def controller(self, now):
        with self._lock:
            if self._controller is None:
                return None
            end, sample = self._controller
            good = self._good
        return dict(sample, age_s=round(max(0, now - end), 2),
                    last_good_age_s=None if good is None else round(max(0, now - good), 2))

    def signal_path(self, now):
        with self._lock:
            second = int(now - self._start) - 1
            b = self._bins[-1]
            if b.second > second and len(self._bins) > 1:
                b = self._bins[-2]
            if b.second != second:
                b = _Bin(second)
            elif b is self._bins[-1]:
                b = replace(b)
        ready = second >= 0
        return {
            "window_s": 1.0 if ready else 0.0, "history": self.enabled,
            "input": {"packets": b.input if ready else None, "gap_ms": _ms(b.input_gap_ms)},
            "render": {"gap_ms": _ms(b.render_gap_ms), "work_ms": _ms(b.work_ms)},
            "send": {"attempts": b.attempts if ready else None,
                     "complete": b.complete if ready else None,
                     "incomplete": b.attempts - b.complete if ready else None,
                     "gap_ms": _ms(b.send_gap_ms)},
        }

    def snapshot(self, priority=None):
        if not self.enabled:
            return {"enabled": False}
        with self._lock:
            now = self._clock()
            bins = list(self._bins)
            bins[-1] = replace(bins[-1])
            probes = list(self._probes)
            packet, render, send = self._packet, self._render, self._send
            losses = list(self._losses)

        # Input that stops altogether counts up to the moment the sender is called disconnected.
        if packet is not None and now - packet >= self._timeout:
            losses.append(packet + self._timeout)
        lost = {int(at - self._start) for at in losses}

        elapsed = now - self._start
        newest = int(elapsed)
        oldest = max(0, newest - WINDOW)
        # Expand only the requested window, even after a long suspension.
        rows = []
        recorded = {b.second: b for b in bins}
        state = bins[0]
        for second in range(oldest, newest + 1):
            if second in recorded:
                state = b = recorded[second]
            else:
                b = _Bin(second, state.output, target_ms=state.target_ms)
            if second == newest:
                if packet is not None and now - packet < self._timeout:
                    b.input_gap_ms = _gap(packet, now, b.input_gap_ms)
                b.render_gap_ms = _gap(render, now, b.render_gap_ms)
                if b.output == "live":
                    b.send_gap_ms = _gap(send, now, b.send_gap_ms)
            row = b.row(newest, int((elapsed - newest) * 1000) if second == newest else 1000)
            if second in lost:
                row["input_gap_ms"] = max(row["input_gap_ms"] or 0, _ms(self._timeout * 1000))
            rows.append(row)

        worst = {}
        for path in ("input", "render", "send"):
            key = path + "_gap_ms"
            peak = max(rows, key=lambda row: row[key] or 0)
            worst[path] = None if peak[key] is None else {"ms": peak[key], "t": peak["t"]}
        return {
            "enabled": True, "window_s": WINDOW, "uptime_s": round(elapsed, 3),
            "priority": priority, "bins": rows, "worst": worst,
            "probes": [dict(timing, start_s=round(start - now, 3), end_s=round(end - now, 3))
                       for start, end, timing in probes if end >= self._start + oldest],
        }
