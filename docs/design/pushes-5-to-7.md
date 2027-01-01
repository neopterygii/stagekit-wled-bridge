# Pushes 5 to 7

**Ship an optional packet priority trial in push 5. Leave it off by default.** A network that honors the request may deliver light changes sooner without changing what the bridge renders. Marked pings improved, but nobody measured the light packets during play. Keep the current frame rate, colors, cuts and timing.

1. **5 · Catch the skip.** When motion freezes, open Health to see the last minute, even if the dashboard was closed. Health shows which priority the sender requested so you can compare runs. Running a test after a song stops raising a false idle warning.
2. **6 · Recover cleanly.** This is the large hardening release. You can check an installation before it drives the strip. Stop discards queued motion, power changes survive races, and the dashboard tells you when a save failed.
3. **7 · Full circuit.** You can audition a light that travels the entire strip in three smooth cues. Keep the original path unless the new one looks better from playing distance.

Start with timing evidence so that we can judge recovery under stress. Change the choreography last because a regular reversal in the animation can look like a network hitch. All three pushes work with one stock controller and require no new purchase, hosted service, account or change to YARG.

## What earns an S

- [ ] A new installer can check the target and pixel count, run a dim first cue, stop and restore the previous image and settings from the guide alone.
- [ ] A host can distinguish missing game input, late rendering, local send errors and a slow controller reply on a phone. The page makes clear when delivery is unknown.
- [ ] A player can pause, resume, lose the sender, run a test and return on the identical cue. Fast blackout still cuts on the first eligible frame, subject to saved output delay. No stale test flash leaves after cancellation.
- [ ] With zero and three viewers, healthy playback matches the previous build's light packets and pacing. Report missed deadlines and sample counts. The priority trial also passes the comparison below before anyone recommends enabling it.
- [ ] Each fault below recovers even if another occurs during recovery. No second sender starts, queues stay bounded and failed commands never appear confirmed.
- [ ] The [dashboard checks](dashboard-ux.md#acceptance) pass on real phones, Safari and a screen reader. The owner and a spectator judge the motion with the phone put away.

**Evidence key.** V means verified locally against 78abd02 with synthetic inputs. R means read in source or documentation. O identifies reported measurements from a separate operator. M identifies model results and G a hypothesis. None establish what the physical strip showed during a song.

## 5 · Catch the skip

The bridge receives cues from YARG, renders a picture of the strip and sends it to WLED using DDP, a stream of UDP packets. WLED also answers occasional HTTP status requests. A slow reply can be a clue about the path, but it cannot tell us when a picture arrived.

**G.** Irregular freezes followed by jumps suggest variable delivery delay. A busy controller can produce the same symptoms. Check for another sender and long input or render gaps first. Good signal strength and a steady average frame rate can both hide interruptions.

### Ask for earlier delivery without changing a frame

**O.** In one interleaved test of 200 pings per stream at five per second, about 40% of unmarked replies took over 100 ms. With CS5, EF and CS6 priority markings, about 20%, 17% and 13% did. A second run reversed the order and repeated only unmarked and CS6. About 7% versus at most 1% exceeded 100 ms. The baseline moved considerably. These are round trips with different traffic and no controlled song. A third interleaved run, on a worse stretch of the same link, included CS4 in two streams: about 64% of unmarked replies took over 100 ms, 32% with CS4 and 20% with CS6.

A marking called DSCP asks equipment along the path to classify an IP packet. Wi-Fi Multimedia (WMM) gives different queues different chances to transmit. The important decision here is how the access point sends traffic **toward** the controller.

- Choose **CS4**, the [real-time interactive class](https://www.rfc-editor.org/rfc/rfc4594.html#section-4.4). It suits a time-sensitive stream that cannot slow down on demand. [RFC 8325](https://www.rfc-editor.org/rfc/rfc8325.html) maps it to user priority 4 and the video queue. The common top-three-bit mapping agrees. Both [Aruba AOS 10](https://arubanetworking.hpe.com/techdocs/VSG/docs/010-campus-design/esp-campus-design-048-wlan-features/) and [Meraki MR](https://documentation.meraki.com/Wireless/Design_and_Configure/Architecture_and_Best_Practices/Wireless_QoS_and_Fast_Lane) place CS4 and CS5 in video by default. CS5 can mean signaling. EF gets video on the former and voice on the latter. CS6 is for network control. Leave voice and network control alone.
- Voice usually contends sooner and can get [shorter transmission opportunities](https://info.support.huawei.com/network/ptmngsys/Web/tsrev_wlan/en/content/wlan/27_edesk_sta_loss_packet/edesk_sta_loss_packet_edesk010.html). Video can combine packets into a radio transmission and [retry selected missing frames](https://documentation.extremenetworks.com/extremewireless/AP7161_SYSTEM_PLANNER_EN.pdf#page=13). [Espressif's transmit queues](https://docs.espressif.com/projects/esp-idf/en/v4.4.4/esp32/api-guides/wifi.html) illustrate video aggregation with voice excluded. The access point controls this direction. It may configure [aggregation](https://www.cisco.com/c/en/us/td/docs/wireless/controller/8-10/cmd-ref/b-cr810/config_commands_802_11.pdf#page=21) and [retry caps](https://www.cisco.com/c/en/us/td/docs/routers/access/1900/software/configuration/guide/radio_config.pdf#page=32) separately per priority. Fewer retries can trade delay for loss. No universal retry count follows from a mark.
- A [switch](https://documentation.meraki.com/Switching/MS_-_Switches/Operate_and_Maintain/How-Tos/MS_Switch_Quality_of_Service_Defined) can ignore a mark, select a queue or rewrite it. A [policy boundary](https://www.rfc-editor.org/rfc/rfc9435.html) can clear it. Even a preserved mark may get ordinary service. On Ethernet leave priority off unless that network independently benefits.

### Four tests for the trial

**Conservative.** Accept only `DDP_PRIORITY=off` (default) or `cs4` at startup. Off leaves the socket untouched. For each new IPv4 DDP socket set [IP_TOS](https://www.man7.org/linux/man-pages/man2/ip_tos.2const.html) once before sending. DSCP 32 shifted left two bits gives `0x80` with ECN clear. Check local readback. On invalid configuration, unsupported option, denial or mismatch, warn once and continue with an untouched socket. An unsuccessful `setsockopt` must never block startup. Never seek privileges or retry per frame. Keep all chunks in one class. To undo, select off and restart between songs. Leave HTTP unmarked. It uses little outbound traffic, its probes should sample normal service, and marking a request cannot choose the reply queue. Shorten startup waits directly in push 6.

**Confident enough to test.** M · I replayed 720 actual encoded frames through a simplified queue. Every 500 ms another client offered 80 packets. Each packet cost one millisecond. I tried all 500 whole-millisecond burst offsets. Serving waiting DDP first every fourth slot reduced the mean worst arrival gap from 89 to 20 ms versus arrival order. The other client's mean completion time rose from 40.5 to 43.0 ms. Both modes gave 17 ms worst gaps on an empty link and 216 ms during a 200 ms service outage. This tests a scheduling mechanism. Real WMM is probabilistic. The experiment below decides whether to keep it enabled.

**Predictable under failure.** If the network ignores or strips priority, keep sending the current picture. A network can even drop marked traffic despite local success. Stop the trial and revert if delivery deteriorates. Never change class automatically mid-song. Loss can hold an old frame, bursts can replace one and reordering can show an older one. After a stall, continue from current frames without replaying a backlog. If a controller restarts, the existing sender keeps refreshing while permitted. Push 6 adds explicit recovery on reboot evidence. No mark can make a frozen controller display a cut.

**No intentional timing cost.** The request adds 0 ms of buffering, removes 0 fps, loses 0 color bits and adds 0 fade frames or packets. For 120 example pixels at 60 fps, 60 packets of 370 bytes per second carry about 178 kbit/s before UDP and IP overhead. Radio airtime depends on link speed and retries. More pixels, split frames or higher rates increase the cost. A different queue can worsen loss, timing or service for other clients.

### How to decide on the actual link

1. With network and owner approval, compare off and CS4 in repeated blocks in both orders. Restart and warm up equally. Hold firmware, access point, channel, workload, palette, trim and input constant. Use an identical synthetic moving pattern with indexed steps at 60 fps, then the same game passage. Run on a quiet and a troubled link. Include a pass without extra probes.
2. Record departures and the received DDP stream with synchronized timestamps. Match frame indices from known payloads and order because sequence numbers wrap. A test receiver on the same radio path can screen the idea. Verify the actual controller with receiver timestamps where available and a synchronized light sensor or high-speed video against the beat. Distinguishing callback from display can require instrumented firmware. Check DSCP at egress and, if available, the access point's downlink traffic class and retry counters.
3. Compare p95/p99 and worst gaps, missing or reversed frames, missed cuts, delay against the beat, visible freezes and a competing client's latency and loss. Keep CS4 only if receiver timing and visible motion repeatedly improve beyond run-to-run variation without worsening beat timing, cuts, healthy playback or peer service. If evidence is missing or mixed, leave it off. Health alone cannot settle this.
4. Separately, try a quieter permitted 2.4 GHz channel at the same width, then restore the original or Auto unless improvement repeats. Compare a borrowed wired controller before buying. Ethernet removes the radio hop while device scheduling and pixel output remain. Check clock and data support for the strip.

### What stock WLED actually does

**R.** I checked [v16.1.0](https://github.com/wled/WLED/releases/tag/v16.1.0) at revision `3104d5cc`.

- The [DDP listener](https://github.com/wled/WLED/blob/v16.1.0/wled00/wled.cpp#L883-L895) operates separately from the ordinary UDP realtime switch. Its [callback](https://github.com/wled/WLED/blob/v16.1.0/wled00/src/dependencies/e131/ESPAsyncE131.cpp#L100-L141) records the [source before DDP validation](https://github.com/wled/WLED/blob/v16.1.0/wled00/e131.cpp#L130-L133).
- The [handler](https://github.com/wled/WLED/blob/v16.1.0/wled00/e131.cpp#L20-L94) skips timecode, applies the channel and DMX offsets and writes shared pixels unless overridden. Keep the DMX address at its default and the [realtime offset](https://github.com/wled/WLED/blob/v16.1.0/wled00/udp.cpp#L735-L739) at zero. Until the first PUSH flag, even an intermediate packet can request display. PUSH signals pending work. It cannot guarantee an atomic frame. Above 480 pixels the bridge splits frames, so chunks can mix until an intact refresh.
- Correct [the setup guide](../../WLED_SETUP.md). The [sequence filter](https://github.com/wled/WLED/blob/v16.1.0/wled00/cfg.cpp#L609-L629) affects DDP. For this sender's nonzero sequence it rejects the preceding four values around the 1–15 ring. Equal and older values can pass. At 60 fps the numbers repeat every 250 ms.
- The [loop](https://github.com/wled/WLED/blob/v16.1.0/wled00/udp.cpp#L529-L541) waits at least 16 ms since the last show unless PUSH permits a shorter [frame interval](https://github.com/wled/WLED/blob/v16.1.0/wled00/FX_fcn.cpp#L1815-L1819). Targets of 42 and 60 fps both yield 16 ms, while 100 yields 10 ms. The loop calls show for the whole strip or triggers service for the main segment. Actual display can be later. Arrivals can replace pending pixels. [Device FPS](https://github.com/wled/WLED/blob/v16.1.0/wled00/FX_fcn.cpp#L1763-L1774) averages show rates.
- Accepted data renews the [realtime lock](https://github.com/wled/WLED/blob/v16.1.0/wled00/udp.cpp#L461-L506) and can restore brightness from off. Timeout setting 25 means 2,500 ms. A value of 65,000 ms latches indefinitely. Expiry requires a running loop.

### Why keep the frame stream

**V/M.** The [sender](../../protocol/ddp_sender.py) produced the 720 packets above from 12 seconds of synthetic Small Sweep at 120 BPM. Input arrived every 10 ms with six 100 ms Fast blackouts starting at 1.5 s and repeating every 2 s. I modeled exact sends, 2 ms transit rounded up to a millisecond, then arrivals before each 1 ms loop pass with a 16 ms whole-strip gate. A gap measures time between changes of displayed frame index.

| Injection | Current sender at 60 fps | Alternative |
|---|---|---|
| Clean link | All 720 indices appeared. The worst gap was 17 ms. | A duplicate 8 ms later doubled traffic and raised mean age from 2.33 to 10.01 ms. |
| Lose every tenth frame from index zero | 648 indices appeared. Cuts arrived 19 ms late. | Protecting every duplicate yielded 690 indices. At 30 fps without copies the worst gap rose from 34 to 67 ms. |
| Hold sends for 200 ms starting 50 ms before each cut | All six cuts disappeared. Stalling the display loop produced the same 216 ms gap. | Neither 30 fps nor a 10 ms gate rescued the cuts. A 50 ms sender shift showed black 152 ms late. |
| Delay every tenth frame by 40 ms | The display stepped backwards 48 times. | Filtering prevented all 48 but reduced distinct frames from 696 to 648. At 110 ms both reversed 48 times. |
| Lose sends from 1,310 up to 1,500 ms every two seconds | The worst gap was 200 ms and cuts arrived 2 ms late. | Filtering rejected fresh frames, extending the gap to 250 ms and delaying cuts to 52 ms. |
| Add uniform independent 0–8 ms jitter across 100 seeds | The average worst gap was 22.22 ms. | A 10 ms gate reduced mean age from 8.15 to 6.51 ms but increased the average worst gap to 24.25 ms. |

Keep full RGB refreshes, final PUSH, sequence and pacing. Do not change sequence filtering or target refresh on the device. Halving fps doubles potential cue wait to 33.3 ms. Smoothing blunts cuts. Timed playout needs receiver changes, buffer delay and lookahead the game lacks.

I also checked cheaper options. [SO_PRIORITY](https://man7.org/linux/man-pages/man7/socket.7.html) influences local queues without requesting the access point's video class. [NQB](https://www.rfc-editor.org/rfc/rfc9956.html#section-7.3) needs appropriate flow limits and queue support. Shrinking [UDP buffers](https://man7.org/linux/man-pages/man7/udp.7.html) can exchange local delay for loss while leaving downstream queues intact. Instead, resolve the target outside rendering and bound local sends in push 6.

### What the host sees in Health

**Signal path** shows gaps between game packets, time spent rendering, gaps between frames and local send results. V · After 60 forced failures the counters showed zero attempts and errors. The first success exposed all 60 errors. Preserve existing attempt counters and `output_live` semantics while distinguishing complete submissions, partial frames and packet errors. Show initial failures on Stage too.

**Packet priority** reports Off, CS4 set locally or CS4 unavailable. Record requested and local state at startup, in status and with each history window. Missing fields mean unknown. Never claim the network honored the request.

**Controller** times the existing [info request](../../protocol/wled_api.py) on one fresh direct connection. Show resolution, TCP connect, total through body read, failure phase, sample age, mode, source match, uptime and device fps. Keep the existing 500 ms warning. Missing fields stay unknown. A slow connect implicates the path or endpoint stack. A quick connect leaves later network and application delay open. Update [soak](../../tools/wled_soak.py) and [runbook](../../tools/RUNBOOK.md) advice accordingly.

**Review last minute** freezes 60 one-second summaries plus the current partial second. Producers count against monotonic time even without a viewer or anomaly logging. Carry live gaps across seconds and record maximum work and gaps, counts, rate, output transitions, probe intervals and coverage. Keep this separate from the version 1 game-state API. Exclude identities and raw packets. Opening or refreshing reads one no-store `GET /api/output-history` snapshot. Live status continues with latest readings only. Restore focus on close. Restart clears history. `OUTPUT_HISTORY=0` disables recording and review.

**Idle alerts** should wait until a test has ended. V · In a simulation a test after 897 seconds of silence immediately raised `idle_failed`. Clear it during tests and measure grace plus the existing 60 seconds from the later of disconnect and test end. Timestamp every exit so the external watcher also catches short tests. Respect zero grace, keep the prior sender requirement and explain genuinely overdue handoffs.

## 6 · Recover cleanly

This release makes the bridge dependable when the controller, storage or dashboard stops responding. One part of the bridge decides what the operator requested, what WLED confirmed and whether frames may leave. Move that decision out of [main](../../main.py), separate it from network and disk work, and keep the standard-library runtime.

### Ranked faults

Ranks reflect estimated likelihood and harm on a trusted local network, weighted by exposure and evidence. H, M and L mean high, medium and low. IDs stay stable as ranks change. Work on F1 and F2 starts in push 5.

| Rank · ID · likelihood/harm | What happens today | Required behavior | Proving test |
|---|---|---|---|
| 1 · F1 · H/H | R · Lost, bunched or reordered packets can freeze or reverse light. | Keep sending current frames and report uncertainty. | Repeat the priority trials with outages, sequence wrap, a sender restart and each missing chunk at 481 pixels. Confirm recovery without backlog. |
| 2 · F2 · H/M | V · Late tests trip idle. The detector treats zero grace as 15 seconds. | Warn only on a real overrun. | Cross both deadlines with a long absence, a short test between samples, Stop, timeout and game return. |
| 3 · F4 · M/H | V · Off during wake can vanish. An idle command can fail without retry. | Honor the newest request and show unconfirmed state. | Pause each read and write, reverse On and Off, lose a reply, adopt external Off and return on the same cue. |
| 4 · F6 · M/H | V · A stopped test can still send light 617 ms later. R · Standalone strobe can lack a deadline. | Cancel queued light and enforce deadlines on the server. | Inspect every frame across Stop, timeout, takeover, failed output, renderer replacement and End flash at three trims. |
| 5 · F7 · M/H | V · All sends can fail invisibly. R · A stuck renderer can still look alive. | Count failures and detect lost progress. | Fail one chunk, then all sends. Recover, then freeze the worker. Verify one sender and no restart for quiet input. |
| 6 · F8 · M/H | V · An invalid palette can leave brightness changed. A failed save reports success. A list in the settings file breaks startup. | Apply each valid edit together and report durability separately. | Race two tabs, retry identical values, fill storage, interrupt replacement and reload malformed files. |
| 7 · F5 · M/H | R · A reboot back to On can leave the old device settings trusted. | Reapply them on restart evidence. | Reset uptime with power unchanged, lose the reply and recover. Compare slow HTTP and missing uptime alone. |
| 8 · F3 · L/H cold, M/M wake | O · Starting the bridge during play can delay light for seconds. A slow wake can repeat a write. V · Zero grace can interrupt fresh input. | Give pending output precedence and keep active sessions live. | Run cold, idle and already playing cases separately. Inject input at each wait and verify one successful setup per wake. |
| 9 · F9 · M/H | V · Same-second recordings can overwrite. R · Flushing can overlap closing. | Keep unique files and report partial results. | Block storage across Stop, restart and shutdown. Exhaust a small byte budget and read earlier records. |
| 10 · F10 · M/M | R · A slow subscriber can wait forever after eviction. A bad snapshot can halt updates. | Close stranded readers and keep the feed recoverable. | Fill a queue, inject a snapshot exception and reconnect twice. Check memory, live Stop and other viewers. |
| 11 · F11 · M/H | R · Future layouts can supply uncertain fields. Packet counts alone bound some evidence. | Keep numbers finite and bound retained bytes. | Replay v1/3/4/5, truncated and future packets, invalid numbers and sustained traffic, then a valid cue. |
| 12 · F12 · L/H | R · Any reachable client can operate controls. | Enforce optional read-only operation and validate writes. | Check every route, proxy, origin, authority, request size and read deadline. Rejected requests change nothing. |
| 13 · F13 · M/H | V · Seven pixels break Sweep. R · An example launch can immediately claim a device. | Check the installation before output. | Start fresh at 7, 8, 15, 119, 120, 121, 480 and 481 pixels. Count all requests on mismatch and exit. |
| 14 · F14 · M/H | R · CI tests source before building. A release tag can move latest. | Publish only tested images under explicit rules. | Exercise both architectures, conflicting branch names, stale runs, tags and restoration with saved data. |

### How recovery should work

**First light.** Before sending frames, the bridge writes a known set of live settings to WLED. O · With a loopback fake at about 40 fps, starting the bridge with input already arriving took about 50 ms to first lit packet. Adding 600 ms to each of five initial reads pushed that to about 3 seconds. This overlap is unusual. Waking an already powered controller from idle took about 20 ms normally and 620 ms with slow requests. Only the first write delayed light, though the bridge issued a second. The short live trial ended before the next scheduled poll, so its steady frame rate cannot clear slow polls.

Service pending output before discovery and between reads. Wait for at most the current read, necessary power and live writes, then the next render. Keep the required live settings. Never cut ongoing playback for a slow status request.

**Commands.** Run one bounded device operation at a time outside rendering and the event loop. Number changed requests so late completions cannot override newer ones. Repeated input renews activity without requesting another write. Resolve toggles once. If a write may have landed, read back affected fields and reconcile current intent with bounded backoff. Preserve periodic observations, show pending or unconfirmed operations and distinguish a failed idle request from ongoing transmission.

**Permission to send.** Revoke permission before changing ownership and check again at dispatch. Clear old cue state once on departure. Skip missed frames. On observed uptime rollback, pause dispatch, clear delayed frames, preserve current game input and reapply live settings before resuming. A reboot between polls may escape detection. Flag competing sources for the host. Serialize shutdown with dispatch. Packets already sent cannot be recalled.

**Grace.** Automatic idle and power-off wait while a test runs or input is fresh. After game loss use the later of the three-second freshness deadline and the last receipt plus grace. After tests allow full grace from the end. Keep automatic power timeout separate and optional. Explicit Off can cancel a wake or test. Later activity can wake again.

**Stop.** V · At 60 fps the last lit Silhouettes frame followed Stop by 117, 267 or 617 ms with 0, 137 or 500 ms of saved delay. On interruption, discard queued override frames and their fade source before dispatch. When an ordinary test without strobe returns to quiet, immediately dim its last complete submission to black outside the delay, using the shorter of the base fade and 120 ms. Stop dimming on takeover or loss of permission. Treat an uncertain source as black. Preserve natural check endings. End flash and game takeover clear the override immediately. Resume game fades and saved delay from black, which can take up to 500 ms plus tick rounding. Normal game cuts stay unchanged.

**Rapid starts.** M · A hard Stop after one second of Silhouettes raised the largest change in strip-mean relative luminance from 0.148 to 0.512. Dimming held it at 0.148. At four starts per second, all 120 pixels reached nine general transitions in one second. Dimming and admitting only two starts reduced that to five. Apply that rolling limit across clients to manual pattern, check and flash starts. Reject excess with a retry time. Never queue a start or delay Stop, End, tempo edits or game input.

Require an ordinary test for manual strobe. Calibration requires fresh gameplay and ends on pause or loss of eligibility. Preserve ten-minute ceilings across renderer restarts. Retain preview suppression through uncertain tails. Retest mixed controls and rates before acceptance.

**Progress.** Track render completion even at idle. Use nonblocking UDP, report failures and try the current picture next tick. A failed send alone should never restart the process. Retain backoff for crashed threads. For a stuck thread, fail health and exit nonzero with bounded cleanup so the restart policy can recover without two senders. Final black and power-down are best effort. Choose the deadline after measuring loaded builds and the slowest supported rate. A wholly frozen process needs an external watchdog.

**Storage.** Validate the entire change and publish one immutable revision per frame. Save revisions in order off the rendering and control paths with temporary-file replacement. Report saving, saved or temporary and let identical edits retry without overwriting newer work. Protect unreadable files. Use one bounded writer for recordings and evidence, including encoded and in-flight bytes. Close by recording identity, use exclusive names and never automatically delete personal files.

**Access.** Keep the dashboard writable by default on a trusted network. `DASHBOARD_READ_ONLY=1` rejects every control POST and disables controls in every tab, including Stop. It leaves status visible. Keep origin checks, support trusted Host restrictions, prevent framing and enforce the 4 KiB limit with unambiguous request lengths and deadlines. Bound direct controller requests and refuse redirects. Document firewall, UDP exposure and an authenticated proxy for shared networks. Keep parser compatibility warnings and reject nonfinite values before use.

### Installation and releases

A separate `python -m tools.preflight` checks local settings and storage. Only `--controller` adds limited reads. Report pixel count, timeout, segment mode, offsets, gamma, forced brightness, sequence filtering and refresh without dumping configuration. Unverified fields stay unknown. Fail on invalid settings, known count mismatch or a latched timeout setting. Never run normal startup or shutdown, send DDP or write to WLED.

Require a target in examples. Reject invalid stored files and strips shorter than eight pixels before output. Missing files still use defaults. Explain how to restore settings, how saved values override defaults and how to set idle brightness separately. Correct the diagram to eight cells of 15 at 120 pixels. Cover broadcast interface selection, one sender, host networking, `init: true` and template equivalents. Walk through a dim Beat check, Stop, gameplay and idle.

Package only required files. Test both image architectures against isolated fakes with writable and read-only storage, a custom bind and port, health GET, live feed, frames, shutdown and restart. Pin actions, restrict publication permissions and verify release ancestry, tag, version and date. Promote only tested digests. Disable implicit latest tagging and reserve it for a successful current main run. Rehearse rollback with saved data. A firmware restore drill needs owner approval, a matching asset and board, a cable and possibly serial tools. Protect backups and avoid erasing the only working unit.

## 7 · Full circuit

In a Small venue the bridge reduces two opposite moving lights to one. **V.** For Warm and Cool Automatic, [the engine](../../effects/cue_engine.py) visits positions 0, 1, 2 and 3 before returning to 0. Sweep visits 2, 1, 0 and 3. Every fourth step covers three cells in one beat, even with perfect delivery. **R.** This [YARG revision](https://github.com/YARC-Official/YARG/blob/8e5c4a81f4ed80ae4360605017d71273584e7c86/Assets/Script/Integration/Data%20Stream/DataStreamGameplayMonitor.cs#L85-L86) always chooses Small at chart load because [Unity excludes the upper bound](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/Random.Range.html). Check the actual venue reading.

**Full circuit** sends the primary light one position per beat around all eight cells. Automatic travels from 0 through 7. Sweep follows 2, 1, 0, 7, 6, 5, 4, 3. A lap takes four seconds at 120 BPM. Keep launch phase, accent timing, trails, direction, Mirror and grading. Overlaps and local colors can change. Keep the beat indicator on screen without adding a pulse.

**M.** Over eight settled seconds of Small Sweep at 60 fps and 120 BPM, lit positions increased from 77 to 120 of 120. Mean channel value changed from 10.58 to 10.53 out of 255. Slowing near each step retained the reversal and raised the largest adjacent-frame sum of channel changes from 1,100 to 1,404 at 40 fps. Full circuit gave 1,013.

- Under **Look → Color and motion → Venue response**, save `effects.full_circuit`, initially false. Apply it only when a Small cue launches with Venue Chase Density enabled. Keep the preference dormant otherwise. A mid-cue edit waits for the next launch.
- In **Check → Beat check**, keep Standard unchanged. When `small_rehearsal_supported` is present and true, offer Small · Original and Small · Full circuit. Accept `small_path` of `original` or `full` only for this check. Force Small and density for the selected 24-beat, 12-second pass. Show progress, save nothing and clear overrides on every exit, including the first returning game packet.
- Stage, the logical pod, raw masks, motion layer and timing history follow the actual steps. Keep navigation, captions, Hide and reduced motion. Compare both passes in alternating order at playing distance. Ask a spectator whether the beat survives the wrap. Check both ends with Band layout and Mirror before opting in.

## Parallel work and acceptance

Each row gives one worker's scope, local proof and the overseer's completion test. Use the project Python with one file at a time, for example `timeout 30s "$PY" -m pytest -q tests/test_anomalies.py`. Test names below omit `tests/test_` and `.py`. Use fake clocks, memory sockets and Node fixtures locally. The overseer runs all event-loop, browser, network and image checks. Show each regression on the parent build with a passing control.

| Worker and boundary | Sandbox proof | Overseer check and done condition |
|---|---|---|
| **5A** · Protocol engineer owns socket setup, DDP counters and info timing. | Simulate unsupported, denied, mismatched and recreated sockets, failed first sends and split frames. | Read received TOS and compare payloads. Only opted-in DDP carries CS4. Each info sample uses one connection. |
| **5B** · Runtime engineer owns history, status and idle detection. | Run anomalies and timing_feed. Cross test boundaries, logging off and gaps between bins. | History works with zero or three viewers and disappears when disabled. Review adds no probe. Real overdue alerts still fire. |
| **5C** · UI engineer owns Health and Stage labels. | Run dashboard_js and dashboard_controls with missing fields, stale replies and fallback states. | Phone users can identify each failure and distinguish local marking from delivery. Closing review restores focus. |
| **5D** · Test engineer owns the link model, soak isolation and guide. | Reproduce the tables and queue controls. Stub both TCP and HTTP before running wled_soak. | Impaired loopback distinguishes honored and ignored marks, loss, reordering and stalled service. Keep real-link acceptance separate. |
| **6A** · Concurrency engineer owns device commands and recovery. | Inject F3–5 with barriers. Run wled_ownership with `-k 'entering or baseline or adopting or unsent'`. | Test cold start, wake, live poll, reboot and shutdown during each operation. One writer converges on current intent. |
| **6B** · Realtime engineer owns dispatch, cancellation and supervision. | Test F6–7 with output_delay and clean_cuts using `-k 'not zero_grace'`. | Inspect frames through Stop, takeover, crash and stall. No stale dispatch or overlapping senders survive. |
| **6C** · State engineer owns settings and persistence. | Run effect_toggles and F8 with blocked replacement and reload. | Race tabs and kill during save. Applied and durable revisions remain truthful. |
| **6D** · Storage engineer owns recordings and evidence. | Run F9 and capture with `-k 'not flush_loop'`. | Saturate storage while playing. Memory stays bounded and earlier files remain readable. |
| **6E** · Server engineer owns access, inputs, subscriptions and test lifecycle. | Inject F10–12 using fake streams, packet_schema and game_state. | Exercise mixed clients, rapid starts and proxy routes. Healthy viewers recover and rejected commands have no effect. |
| **6F** · UI engineer owns power, saves and permissions. | Run all three dashboard files with absent blocks and late replies. | Check two tabs and lost responses. Authorized Stop remains reachable and pending actions never replay. |
| **6G** · Release engineer owns installation, packaging and CI. | Test F13–14 with release_check, fake reads and tag and asset lists. | A fresh install and rollback succeed without unsolicited light, private build inputs or tag drift. |
| **7A** · Motion engineer owns launch and settings. | Run rhythm_replay, scanner and venue_size with `-k 'not every_transformed'`. | Compare sizes, directions, pause and missing beats. Only eligible launches change. |
| **7B** · Test engineer owns temporary rehearsal state. | Check both paths with synchronous beat callbacks and timing_feed. | Run beat_check and band_check. Takeover at every boundary leaves no temporary state. |
| **7C** · UI engineer owns Look and Check. | Exercise older servers, disabled density, missing progress and failed saves. | Run both passes from a phone. Stop works across views and no extra flash appears. |

Agree on fields and fixtures before starting each batch. In 5 integrate A, B and C in order while D checks independently. In 6 define command generations, cancellation, settings revisions and health together. A owns main wiring, B owns render wiring and E owns routes. Join A and B first, then C–E, then F and G. Review races independently. In 7 agree on selection and progress fields, then combine A and B before C.

Replace the two zero-grace expectations that cancel active checks. Keep the real loss and same-cue return case. Standalone strobe and disconnected calibration should now fail to start while exits remain idempotent.

### Common release checks

**V.** 594 selected checks passed across 19 files. Socket restrictions blocked six replay and six soak cases. Isolate all network fixtures before the full suite. Compare zero and three viewers at matched rates and widths. Record send gaps, p95/p99 work, event-loop delay, memory and status size under normal load, slow disk and recovery.

Compare every replay frame. All 13 digests in each of GOLDEN, PRE_FADE and PRE_STRICTNESS and the three mid-launch hashes must hold by default. **M.** Forcing Full circuit changed only `warm_beats`, `malformed_stream`, `rapid_cue_changes` and `star_power_run` in each table. The three No Venue hashes held. Add Small and cancellation fixtures separately.

**V/M.** The [flash guard](../../dashboard/preview.js) processed 30 pairs of twelve-beat streams covering three cues, two venue sizes, 15–60 fps and 120–240 BPM. Peak general/red transitions per pixel per second fell from 6/10 to 5/8. No isolated strip preview was hidden. A 5 Hz red or white control against black suppressed 114 of 120 samples at 748 × 44 and zero at 300 × 36, below the area limit.

Keep both histories, sixth-transition protection, 10,912 CSS px² in any 341 × 256 window, neutral replacement, one clear second and flash tails. Check [combined surfaces](dashboard-ux.md#acceptance) before paint with [general and red analysis](https://www.w3.org/WAI/WCAG22/Techniques/general/G15), zoom, navigation and negative controls. Keep unqualified motion static. Measure timestamped output per pixel, contiguous region and whole strip for luminance, red reversals, area and repetition in rolling seconds. Include strobe, abrupt exits, accents, trim and reordered arrivals. Investigate increases before owner review. Screen rules cannot certify physical lighting.

## Prior art, rollback and exclusions

[YALCY](https://github.com/YARC-Official/YALCY/blob/402e3be99f36b65bd6aea471c32c7506e41439bc/YALCY/Lighting/Lighting.Cues.cs) varies patterns by venue. [Photonics](https://github.com/NullCarrierNC/photonics-dmx/blob/a1397ed74befe10158bd5856c7eee999ca6f2fe4/resources/defaults/node-data/cues/yarg/yarg-stagekit.json) uses rings and opposing pairs. Borrow the geometry while preserving continuous phase. Follow [Compose init](https://docs.docker.com/reference/compose-file/container-spec/#init), [metadata tagging](https://github.com/docker/metadata-action/blob/v5/README.md#latest-tag) and [Actions hardening](https://docs.github.com/en/actions/reference/security/secure-use) for releases.

Save the working image digest, settings and launch options before each push. Disable priority and history separately if timing regresses. Restore the previous image and settings together if recovery fails, retaining external access restrictions. Stop rehearsal or untick Full circuit and change cue to restore motion. The owner controls network changes, tags, publication and deployment.

- Defer MQTT because the read-only API already covers observation.
- Defer multiple controllers until partial failure can be tested on hardware.
- Leave chart timing and global beat pulses alone until the owner judges the current cues.
- Exclude automatic channel changes and reboot buttons because the bridge cannot establish their effects.

