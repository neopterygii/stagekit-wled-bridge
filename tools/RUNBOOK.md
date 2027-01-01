# Desync investigation runbook

For when the strip looks out of sync again. Everything here already exists and
was exercised on 2026-07-28; this is how to call it back up without rebuilding
the reasoning.

Background: `evidence/desync-latency-investigation-2026-07-28.md` and
`evidence/wled-realtime-latch-2026-07-28.md`.

**The controller runs WLED 16.0.1 since ~2026-11**, which has no `/json/live`.
The tools now read the device through `tools/wled_peek.py` — the websocket
live peek, falling back to `/json/live` on firmware that still has it — and
print which one they used. Numbers below dated 2026-07-28 were taken through
`/json/live` on 0.14.4 and carry a different systematic offset: compare
16.x readings with 16.x readings.

**Check for a second sender first.** `curl -s http://192.168.0.53/json/info`
→ `live`/`lm`/`lip`: `lip` is whoever last wrote the realtime buffer. On
2026-11-02 it was the YARG PC (`192.168.0.15`) — YALCY's WLED output, sending a
10 Hz keep-alive alongside the bridge. Two senders interleave frames on the
strip, and that looks exactly like a desync.

## During a party: anomaly detection

The bridge detects anomalies itself (`anomalies.py`, the dashboard's **Health** card): every
rendered frame is judged, and each new episode leaves a replayable capture of the 30 s before it in
`captures/anomalies/` (on Tower: `/mnt/user/appdata/stagekit-wled-bridge/captures/anomalies/`),
with the night's events in `/data/anomalies/<day>.jsonl`.

`tools/party_start.sh` adds the outside view for a party: `tools/party_monitor.py` relays the
bridge's `/api/anomalies` feed with song titles from the Mac, and raises what the bridge cannot
say about itself (bridge down, restarts, pid exhaustion). Against an image without
`/api/anomalies` it runs every detector itself, from the 10 Hz status stream. Afterwards
`python -m tools.party_monitor report out/sessions/<date>-party` writes `report.md`, grouped by
cause class, which is what the update plan is drafted from. The `party-lights` skill drives
start / status / end. An ALERT means: come here and capture first.

## If it is happening right now — do this first, before anything else

**Do not power cycle yet.** The bad state is the evidence. Capture it:

```bash
cd ~/yarg-lighting/stagekit-wled-bridge

# 1. Is the controller latched in realtime? (the known failure mode)
curl -s http://192.168.0.53/json/info | .venv/bin/python -m json.tool | grep -E '"live"|"lm"|"fps"|freeheap|uptime'
curl -s http://192.168.0.53/json/cfg  | .venv/bin/python -c \
  'import sys,json; t=json.load(sys.stdin)["if"]["live"]["timeout"]; print("realtime timeout:", t*100, "ms", "<-- NEVER TIMES OUT" if t*100==65000 else "(ok)")'

# 2. Is the strip showing what the bridge sent?  (works even on a static strip;
#    refuses if the bridge isn't rendering, and names a second sender if any)
.venv/bin/python tools/frame_match.py

# 3. How far behind is it?  Needs the song *playing* — aperiodic motion.
.venv/bin/python -m tools.wled_lag probe --seconds 55 --max-lag 3.0
```

Compare the lag against the 2026-07-28 healthy baseline: **−40 to −60 ms**,
correlation > 0.9, no ambiguity warning. (The sign is negative because of an
uncorrected systematic offset — only the delta matters.)

Then power cycle and re-measure. A large difference across the power cycle is
the reproduction.

## Try DDP priority

Leave `DDP_PRIORITY=off` for normal use. If the strip holds still and then
jumps on Wi-Fi, you can try asking the access point to serve the light
packets sooner. Get the network owner's OK first. The request can cost
another client time. Pings are not light packets. A faster ping cannot
tell you when the strip changed.

1. Pick a part of a song with a clear beat and a short blackout. Note the
   playback settings and leave the controller, access point, channel, strip
   length, FPS, palette, trim and other traffic the same within each pair.
2. Leave `OUTPUT_HISTORY=1` for the review. Set `DDP_PRIORITY=off` in the
   bridge environment. Restart between songs (recreate the container if
   you edited its environment). Give it the same warm-up each time.
   Check **Health → Packet priority** on every run. **Health shows the
   local mark only.** The access point can ignore or clear it. For the
   CS4 runs look for **CS4 set locally**. If unavailable, restore off.
3. With YARG closed, choose **Sweep** in **Check**, set 120 BPM and
   select **Start test**. Let it run for 30 seconds.
   Watch from playing distance. Count freezes and jumps. Stop the test,
   then play the same song passage each time. Watch for missed blackouts,
   late cuts and drift against the beat. Have someone else watch too if
   possible. Note any trouble on a second device using the same network.
4. Within a minute of a skip, open **Health → Review last minute**. Note
   the second, input gaps during play, render work and gaps, incomplete
   sends and send gaps against the target. Check for a different sender,
   an uptime reset or a slow controller check nearby. A long local gap
   can explain a hitch before the packets leave. Steady local sends still
   leave delivery and the display loop open. Compare the check's TCP setup
   and full reply times using the [soak guide](#long-run-soak). Save your
   notes before restarting.
5. Repeat with `DDP_PRIORITY=cs4`, then repeat the pair in reverse order
   (CS4 first, off second). Restart between runs, even for the two CS4 runs.
   Try both quiet and busy periods. Include a pair with extra probes off.
   Repeat enough times to see how much two runs of the same setting vary.

**Undo** by setting `DDP_PRIORITY=off` and restarting between songs. Confirm
**Off** in Health. Revert if motion gets worse, cuts slip or another
client suffers. Leave it off if the results are mixed or receiver timing
is missing. Watching the strip can expose a regression on its own.

**Optional measurements.** Use an indexed moving pattern at 60 fps and the
same song. Match outgoing and received DDP by payload and order with clocks
in sync. Sequence numbers repeat every 15 frames. Check DSCP on departure
and, if available, the access point's downlink queue and retry counters.
A receiver on the same radio path can screen for improvement. For the real
strip, pair controller timestamps where available with high-speed video or
a light sensor synchronized to the beat. Compare p95, p99 and worst gaps,
missing or reversed frames and a second client's latency and loss. Keep
CS4 only if both receiver timing and visible motion improve repeatedly
beyond normal variation, with cuts, beat timing, healthy runs and other
clients at least as good.

**Offline comparison.** Run `python -m tools.link_model` from the project
root. It renders 12 seconds of Sweep and injects delays and losses in memory.
In the queue model a second client sends 80 packets every 500 ms. Each packet
takes 1 ms. Across 500 burst offsets, giving waiting DDP first choice every
fourth slot brings the mean worst arrival gap from 89 to 20 ms. The other
client's mean packet completion time rises from 40.5 to 43.0 ms. Ignoring
the mark gives the original result. Real Wi-Fi service varies.

## Long-run soak

```bash
# Sample device + bridge onto one timeline. Survives a dropped session.
.venv/bin/python -m tools.wled_soak log --out soak.jsonl --interval 60 --duration 6h

# Read it back — trends, per-hour degradation, TCP and HTTP timing,
# realtime-latch detection, counter resets that would void deltas.
.venv/bin/python -m tools.wled_soak analyse soak.jsonl
```

The soak opens a bare TCP connection, then makes a separate HTTP request.
Compare connect times during the slowest tenth of replies with the rest.
A slow connect points to the network path or the controller's network
stack. A quick connect leaves later network delay and application work
open. Since the probes use separate connections, subtracting their times
cannot isolate firmware work. Health times setup and reply on the same
connection, so it can locate the slow phase of that check. Neither check
measures when a DDP frame arrived or when the strip changed.

Compare bridge render gaps and send times over the same period. A rise
shows a local delay worth investigating. Flat readings still leave the
path and controller open. Signal strength alone cannot show congestion.

## Latency, decomposed

Compare the whole path with a direct send to WLED. Healthy values measured
2026-07-28 in brackets.

```bash
# Whole path, via the bridge. Injects cues, so NOT during a real YARG session.
# The 145-164 ms reading predates the cue-fade change; expect ~55-80 ms once
# that is deployed, and note the number now depends on which cue is injected.
.venv/bin/python -m tools.wled_lag step --cycles 12                 # [145-164 ms]

# Bridge removed. Stop the bridge's DDP output first, or both fight for the
# same realtime buffer and the last writer wins. The probe refuses to start
# while WLED is still in realtime mode and names the sender (`lip`); it also
# switches WLED on for the run if it is off (the peek reads black while off)
# and restores it afterwards.
curl -s -X POST http://192.168.0.230:36180/api/power -d '{"action":"off"}'
.venv/bin/python -m tools.wled_lag step --direct --cycles 12        # [22.8 ms on 0.14.4]
curl -s -X POST http://192.168.0.230:36180/api/power -d '{"action":"on"}'
```

Through the websocket peek every step latency includes up to one push interval
(~44 ms measured, so ~22 ms on average) of waiting for the next frame. The
summary prints the observed interval.

The difference estimates the extra time through the bridge, including the
cue crossfade. The two runs also differ in packet timing and network load.

**That is now `settings.cue_fade_ms` (default 120 ms) with per-cue overrides in
`settings.CUE_FADE_MS_OVERRIDES`**, so this measurement depends on which cue
`wled_lag step` injects: the cues YARG names "fast" (`BLACKOUT_FAST`,
`FLARE_FAST`, `FRENZY`, `STROBE_*`) now snap with no fade at all, and
`BLACKOUT_SLOW`/`FLARE_SLOW` still take 250 ms. Compare like against like when
reading a before/after, and record which cue was used.

## Reproducing the original failure

The trigger is **a long pause with the stream still running**. Pausing does not
stop YARG; it keeps sending ~90 datagrams/s and the bridge keeps pushing ~60
FPS, about 220,000 frames an hour.

1. Power cycle the controller. Play a song. Measure lag — this is the baseline,
   and confirm by eye that it looks right.
2. Pause and leave it. **4+ hours**; 2h51m was not enough to reproduce on
   2026-07-28.
3. While paused, lag is not measurable (a static strip carries no timing
   information) — the probe will refuse rather than guess. Track state instead:
   `tools/wled_soak.py` plus `tools/frame_match.py`.
4. Unpause. Measure lag immediately and compare against step 1.

## Which probe to trust when

| Probe | Needs | Fails silently when |
|---|---|---|
| `wled_lag probe` | aperiodic motion on the strip | the cue is repetitive — flags `[AMBIGUOUS]`, retry for a clean window |
| `wled_lag step` | to own the cue | another sender is feeding the bridge — every step reads "not seen" |
| `wled_lag step --direct` | no other DDP sender | — (refuses, naming `lip`) |
| `frame_match.py` | the bridge rendering; works on a static strip | — (refuses on an empty preview) |
| any of them, via the peek | WLED on, nobody else using its live view | — (refuses: WLED off reads black; WLED's UI live preview takes the single live-view slot) |

If no device read ever succeeds, the step summary now prints the read error
(off, stale peek, 501) instead of "never visibly reacted".
| `wled_soak` | nothing | — |

Absolute lag values carry a systematic offset and can come back negative, which
is physically impossible. **Only compare deltas.**

Polling the ESP32 perturbs it: `/json/live` at ~20 Hz measurably loads the
device. The websocket peek is a ≤25 Hz push with no HTTP handling, which should
be lighter, but that is unmeasured. Keep probes short and occasional, and
prefer a probe-free window when asking "does it look bad to you".

## Known-good reference values (2026-07-28, after the realtime-timeout fix)

| | Healthy |
|---|---|
| lag, via bridge, song playing | −40 to −60 ms, corr > 0.9 |
| step latency, via bridge | 145–164 ms median at the old flat 250 ms crossfade; expect ~55–80 ms on a base-fade cue once `cue_fade_ms=120` is deployed, and ~25–35 ms on a snapping cue |
| step latency, direct DDP | ~23 ms median (0.14.4, `/json/live`); **29 ms** median, n=12, via the peek on 16.0.1 (2026-11-02; may have overlapped YALCY starting — retake in a clean window) |
| frame match | mean per-channel diff ~0.1, worst ~1 |
| device RSSI | −34 fresh; drifts ~−1.4 dB/h, benign to at least −40 |
| device heap | ~181,000, flat |
| device strip FPS | 44–58 against a 60 FPS send |
| bridge | 60.00 DDP/s, 0 send errors, gap ≈ 17 ms vs 16.7 target |
| WLED realtime timeout | **2500 ms** — 65000 means *never*, and latches the device |
