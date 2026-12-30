"""Short event-loop history of inputs accepted by the cue engine."""

import time
from collections import deque

from protocol.yarg_packet import BeatByte

_SOURCES = {"playing": "game", "test": "test"}


class TimingFeed:
    def __init__(self):
        self._interval = ("waiting", None)
        self._source = "none"
        self._segment = 0
        self._seq = 0
        self._game_beat_seq = 0
        self._events = deque(maxlen=128)
        self._received = 0.0

    def transition(self, state: str, scene: str | None):
        """Use the tracker's game-state classification, even between pushes."""
        interval = (state, scene)
        if interval != self._interval:
            self._interval = interval
            self._source = _SOURCES.get(state, "none")
            self._segment += 1
            self._events.clear()

    def packet(self, received: float, state: str, scene: str | None) -> "TimingFeed | None":
        self.transition(state, scene)
        self._received = received
        return self if self._source == "game" else None

    def _expire(self, now: float):
        cutoff = now - 1.0
        while self._events and self._events[0][1] < cutoff:
            self._events.popleft()

    def _append(self, stamp: float, kind: str, cue: int | None = None):
        self._expire(stamp)
        self._seq += 1
        self._events.append((self._seq, stamp, kind, cue))

    def cue(self, value: int, source: str = "game"):
        if source == self._source:
            self._append(self._received if source == "game" else time.monotonic(), "cue", value)

    def beat(self, engine, value: int, source: str):
        """Bracket dispatch only. Pause release can move the clock again."""
        if source != self._source or value not in (BeatByte.MEASURE, BeatByte.STRONG):
            engine.on_beat(value)
            return
        stamp = self._received if source == "game" else time.monotonic()
        before = engine.last_beat_at
        engine.on_beat(value)
        if engine.last_beat_at != before:
            if source == "game":
                self._game_beat_seq += 1
            self._append(stamp, "measure" if value == BeatByte.MEASURE else "strong")

    def next_step(self, engine, value: int):
        before = engine._keyframe_count
        engine.on_keyframe(value)
        if engine._keyframe_count != before:
            self._append(self._received, "next")

    def snapshot(self, now: float) -> dict:
        self._expire(now)
        return {
            "seq": self._seq,
            "game_beat_seq": self._game_beat_seq,
            "source": self._source,
            "segment": self._segment,
            "events": [[seq, round(stamp * 1000), kind, cue]
                       for seq, stamp, kind, cue in self._events],
        }
