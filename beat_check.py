"""Clock-driven quarter notes for the dashboard's finite output check."""

from protocol.yarg_packet import BeatByte, CueByte

CUES = (
    ("Warm Automatic", CueByte.WARM_AUTOMATIC),
    ("Cool Automatic", CueByte.COOL_AUTOMATIC),
    ("Sweep", CueByte.SWEEP),
)
PERIOD = 0.5
POLL = 0.1
BEATS_PER_CUE = 8
TOTAL = BEATS_PER_CUE * len(CUES)


async def run(clock, sleep, ready, lead_in, send, requested_at):
    def edge(beat, value):
        name, cue = CUES[(beat - 1) // BEATS_PER_CUE]
        send(beat, name, cue, value)

    return await run_edges(clock, sleep, ready, lead_in, edge, requested_at)


async def run_edges(clock, sleep, ready, lead_in, send, requested_at):
    """Call send only on scheduled edges. The caller owns the task and output."""
    timeout = requested_at + 5.0
    while not ready():
        remaining = timeout - clock()
        if remaining <= 0:
            return "unavailable"
        await sleep(min(POLL, remaining))
    if clock() > timeout:
        return "unavailable"

    # Start the twelve seconds after the neutral frame has cleared both buffers.
    origin = clock() + lead_in
    for index in range(TOTAL + 1):
        deadline = origin + index * PERIOD
        while True:
            if not ready():
                return "unavailable"
            remaining = deadline - clock()
            if remaining <= 0:
                break
            await sleep(min(POLL, remaining))
        # The engine rounds elapsed periods. Half a period late could count
        # twice, then compress the next interval. End before that can happen.
        if remaining <= -PERIOD / 2:
            return "unavailable"
        if index == TOTAL:
            return "complete"
        value = BeatByte.MEASURE if index % 4 == 0 else BeatByte.STRONG
        send(index + 1, value)
