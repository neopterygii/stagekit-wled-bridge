"""Offline DDP model. Run python -m tools.link_model from the project root.

Exact sends, whole-ms arrivals before each loop pass. Blackouts and bursts
repeat every two seconds. Blackout spans [1500, 1600), the sender hold spans
[1450, 1650), burst loss spans [1310, 1500), and every tenth starts at zero.
Count frame indices even when successive renders have the same colour.
The queue experiment schedules the same clean packets independently.
"""

import math
import random
import statistics
import struct
from collections import deque
from dataclasses import dataclass
from unittest.mock import patch

from protocol import ddp_sender
from protocol.yarg_packet import BeatByte, CueByte, SceneIndexByte, VenueSizeByte
from replay import player
from test_sender import build_packet

CUTS = range(1500, 12000, 2000)


def sweep(fps=60):
    def inputs():
        for ms in range(0, 12000, 10):
            cue = CueByte.BLACKOUT_FAST if 1500 <= ms % 2000 < 1600 else CueByte.SWEEP
            beat = BeatByte.WEAK
            if ms % 500 == 0:
                beat = BeatByte.MEASURE if ms % 2000 == 0 else BeatByte.STRONG
            packet = bytearray(build_packet(cue=cue, bpm=120, beat=beat, fog_remaining_cs=0))
            packet[6] = SceneIndexByte.GAMEPLAY
            packet[8] = VenueSizeByte.SMALL
            yield ms / 1000, bytes(packet)

    # Replay drains all pending input, including one render at the 12 s boundary.
    with patch.object(player, "LED_COUNT", 120):
        return player.replay_packets(inputs(), fps=fps, trace=False).frames[:12 * fps]


@dataclass(frozen=True)
class Packet:
    index: int
    sent: float
    data: bytes


def encode(frames, fps):
    """Collect real sender datagrams in memory, including split frames."""
    packets = []

    class Sink:
        def sendto(self, data, destination):
            packets.append(Packet(index, index * 1000 / fps, data))
            return len(data)

        def close(self):
            pass

    with patch.object(ddp_sender, "socket") as network:
        network.socket.return_value = Sink()
        sender = ddp_sender.DDPSender("")
        for index, pixels in enumerate(frames):
            sender.send_pixels(pixels)
        sender.close()
    return packets


def transit(packets, *, lose_tenth=False, duplicate=False, protect_copy=False,
            hold=False, late_ms=0, burst_loss=False, seed=None, shift_ms=0):
    """Return ordered (arrival ms, packet) pairs. Copies leave 8 ms later."""
    rng = random.Random(seed) if seed is not None else None
    arrivals = []
    for packet in packets:
        tenth = packet.index % 10 == 0
        for extra in (0, 8) if duplicate else (0,):
            sent = packet.sent + shift_ms + extra
            phase = sent % 2000
            if lose_tenth and tenth and not (extra and protect_copy):
                continue
            if burst_loss and 1310 <= phase < 1500:
                continue
            if hold and 1450 <= phase < 1650:
                sent += 1650 - phase
            jitter = rng.uniform(0, 8) if rng else 0
            arrival = math.ceil(sent + 2 + jitter + (late_ms if tenth else 0))
            arrivals.append((arrival, packet))
    return sorted(arrivals, key=lambda item: item[0])


@dataclass(frozen=True)
class Show:
    ms: int
    index: int
    pixels: bytes


def display(arrivals, *, gate=16, filtering=False, stall=False):
    """Shared RGB buffer with a pending show, assuming PUSH already seen.

    Jump over idle loop ticks. All packets arriving on the due tick can
    still overwrite the pending buffer before the strip shows it.
    """
    pixels = bytearray()
    shown = []
    previous = 0
    pending = None
    for ms, packet in arrivals:
        if pending is not None and pending.ms < ms:
            shown.append(pending)
            pending = None

        flags, sequence, _, _, offset, length = struct.unpack_from(">BBBBIH", packet.data)
        if filtering and previous and sequence and 1 <= (previous - sequence) % 15 <= 4:
            continue
        previous = sequence
        # Unwritten channels start dark. Further updates only touch their own range.
        end = offset + length
        if end > len(pixels):
            pixels.extend(bytes(end - len(pixels)))
        pixels[offset:end] = packet.data[ddp_sender.DDP_HEADER_LEN:]
        if flags & ddp_sender.DDP_FLAGS_PUSH or pending is not None:
            due = max(ms, shown[-1].ms + gate) if shown else ms
            # Stall the loop over the corresponding interval at the receiver
            # (the same 200 ms shifted by the fixed 2 ms transit).
            if stall and 1452 <= due % 2000 < 1652:
                due += 1652 - due % 2000
            pending = Show(due, packet.index, bytes(pixels))
    if pending is not None:
        shown.append(pending)
    return shown


def worst_gap(shown):
    changes = [frame.ms for i, frame in enumerate(shown)
               if i == 0 or frame.index != shown[i - 1].index]
    return max((b - a for a, b in zip(changes, changes[1:])), default=0)


def reversals(shown):
    return sum(a.index > b.index for a, b in zip(shown, shown[1:]))


def cut_delays(shown, fps=60):
    """Include the first black frame of the exit fade at +100 ms."""
    return [next((frame.ms - cut for frame in shown
                  if cut <= frame.index * 1000 / fps <= cut + 100 and not any(frame.pixels)), None)
            for cut in CUTS]


@dataclass(frozen=True)
class QueueResult:
    gap_ms: int
    peer_ms: float


def queue(packets, offset=None, *, marked=False, honor=True, outage=False):
    """One packet per ms. Peers win FIFO ties. Reserve every fourth slot
    for waiting lights when marked and honored. Either queue can use idle slots.
    """
    lights = deque(math.ceil(packet.sent) for packet in packets)
    peers = deque()
    if offset is not None:
        for start in range(offset, 12000, 500):
            peers.extend([start] * 80)
    now = 0
    last = None
    worst = 0
    waits = []
    while lights or peers:
        now = max(now, min(lights[0] if lights else math.inf,
                           peers[0] if peers else math.inf))
        if outage and 1450 <= now % 2000 < 1650:
            now += 1650 - now % 2000
        if lights and lights[0] <= now and (
            not peers or lights[0] < peers[0] or (marked and honor and now % 4 == 0)
        ):
            lights.popleft()
            arrival = now + 2
            if last is not None:
                worst = max(worst, arrival - last)
            last = arrival
        else:
            waits.append(now + 1 - peers.popleft())
        now += 1
    return QueueResult(worst, statistics.fmean(waits) if waits else 0.0)


def mean_age(shown, fps):
    return statistics.fmean(frame.ms - frame.index * 1000 / fps for frame in shown)


def injections(stream):
    print("16 ms gate unless specified. Black onset is delay from the cue in ms.")
    print("Worst gap tracks index changes. Age is time since the displayed frame was rendered.")
    print("Display (ms)                 distinct  backwards  worst gap   mean age   black onset")
    half_rate = encode(sweep(30), fps=30)

    def row(label, packets=stream, fps=60, *, gate=16, filtering=False, stall=False, **options):
        shown = display(transit(packets, **options), gate=gate, filtering=filtering, stall=stall)
        cuts = cut_delays(shown, fps)
        delays = ", ".join("miss" if ms is None else str(ms) for ms in cuts)
        distinct = len({frame.index for frame in shown})
        print(f"{label:29} {distinct:7} {reversals(shown):10} {worst_gap(shown):10} "
              f"{mean_age(shown, fps):10.2f}   {delays}")

    row("Clean")
    row("Clean + copies (2x packets)", duplicate=True)
    row("Lose every tenth", lose_tenth=True)
    row("Loss + protected copies", lose_tenth=True, duplicate=True, protect_copy=True)
    row("Loss at 30 fps", half_rate, 30, lose_tenth=True)
    row("Hold 200 ms", hold=True)
    row("Loop stall 200 ms", stall=True)
    row("Hold at 30 fps", half_rate, 30, hold=True)
    row("Hold at 10 ms gate", hold=True, gate=10)
    row("Hold + shift sends 50 ms", hold=True, shift_ms=50)
    for delay in (40, 110):
        row(f"Late {delay} ms", late_ms=delay)
        row(f"Late {delay} ms filtered", late_ms=delay, filtering=True)
    row("Burst loss", burst_loss=True)
    row("Burst loss filtered", burst_loss=True, filtering=True)

    print("Uniform independent 0–8 ms jitter, means over seeds 0–99")
    for gate in (16, 10):
        results = [display(transit(stream, seed=seed), gate=gate) for seed in range(100)]
        gap = statistics.fmean(worst_gap(shown) for shown in results)
        age = statistics.fmean(mean_age(shown, 60) for shown in results)
        print(f"  {gate} ms gate: worst gap {gap:.2f} ms, age {age:.2f} ms")


def main():
    print("Offline DDP model | synthetic Small Sweep, 120 pixels, 12 s at 60 fps, 120 BPM, 2 ms transit")
    stream = encode(sweep(), fps=60)
    injections(stream)

    print("Queue model | 80 peer packets every 500 ms, 1 ms per packet, 500 offsets")
    print("Peers win FIFO ties. A waiting light packet can take any free slot.")
    print("Each arrival follows 1 ms of service and 1 ms of transit.")
    for marked, label in ((False, "FIFO / ignored"), (True, "Priority every fourth slot")):
        runs = [queue(stream, offset, marked=marked) for offset in range(500)]
        gap = statistics.fmean(run.gap_ms for run in runs)
        peer = statistics.fmean(run.peer_ms for run in runs)
        clean = queue(stream, marked=marked)
        stalled = queue(stream, marked=marked, outage=True)
        print(f"  {label}: mean worst arrival gap {gap:.2f} ms, peer completion {peer:.2f} ms, "
              f"empty gap {clean.gap_ms} ms, outage gap {stalled.gap_ms} ms")


if __name__ == "__main__":
    main()
