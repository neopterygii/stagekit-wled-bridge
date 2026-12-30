# The next two pushes

**Build a reliable live dashboard first. Then give the operator a way to see and check the rhythm of the lights.** Keep the strip preview live at about 10 Hz and the Stage Kit pod animated by default, with flash protection verified before release. Add the beat mark **on screen only**. Keep the current glide, the **0 ms** output delay default and any deliberately saved trim.

| Push | What the player or host will notice | Ready when |
|---|---|---|
| **1 · Stage at a glance** | The first phone screen shows Playing or Paused, the cue, live strip sample and a way to dim the room. The animated pod fits on the same screen at 390 × 844. **Hide visuals** stops the moving previews while status stays current. When packets stop, Chorus and star power disappear. A separate **HELD** can remain. If the browser loses the bridge it says **Reconnecting…**. A read-only client gets the same game answer. | W4 and the dashboard agree at the timeout. A late Stop cannot blank a returning cue. The player can see trouble and get to brightness without scrolling through diagnostics. |
| **2 · See the beat** | A small mark beside the Stage Kit follows counted beats. Warm Automatic, Cool Automatic and Sweep keep gliding. **Inspect timing** freezes eight seconds of cues, beats, accepted Next events, pod changes and sampled outgoing color. **Beat check** runs a short, repeatable sequence between songs. | A host can distinguish a pause, missing beats and a smooth glide. The sequence yields immediately to the sender. Existing song renders remain identical. |

Read the [dashboard specification](dashboard-ux.md) for the operator flow, [W4 contract](#w4-contract) for integrations and [review gates](#review-gates-for-both-pushes) for verification. These are two proposed batches of bridge work. Neither needs a broker, another service or a controller upgrade.

## Why this order

The [roadmap](../../VISION.md) records the work already delivered on replay, output delay, layer previews, a beat oscillator and a pod that can show motion faster than the page refresh. Adding another BPM display would repeat a feature. The missing pieces are **trust in what is current**, then **a way to examine what happened between updates**. An operator needs to be able to stop a test safely before running a guided one. A timing view needs a reliable definition of a song, pause and browser gap before it can distinguish a missed beat from missing data.

**Verified on synthetic input.** The measurements below describe the `8e7e64a` product baseline. They used no physical device.

| Exercise | Result | Consequence |
|---|---|---|
| One paused v5 Gameplay packet through `ReplayBridge`, synthetic monotonic time 1000 s | At +2.999 s connected was true even with 0 packets/s. At exactly +3 s connected was false and held was true. Both snapshots still had Gameplay, paused, Chorus and one active player. | Use an expiring view. Preserve last-known diagnostics. |
| After the sender returned, Stop with no test, then the same CHORUS packet | Stop returned 200. The tracker stayed at NO_CUE while the protocol still remembered cue 2. | Make a late Stop harmless independently of UI disabling. |
| 1,090 synthetic Gameplay packets over about 12 s, only beat filler 3, detector sampled every ninth packet | `beats_received` reached 1,090. The engine counted no beat and the detector emitted no beat stall. Practice instead produced `parser_garbage`. | Handle Practice in push 1. Add separate counted-beat evidence in push 2. |
| Same 390 × 844 browser viewport before and after the design study | The strip heading started at y=827, controls at 1751, document width 814. In the playing mockup brightness starts at 159, strip at 307 and the full pod fits above navigation. | Put state and the output sample together. Make this a browser check. See [measurements](dashboard-ux.md#why-this-layout). |

**Read.** [Open work](../../BACKLOG.md) prioritizes W4 and asks about smooth cues. Its evidence ranks Next far above individual lighting cues. The [archive](../../BACKLOG_ARCHIVE.md) records why holding a cue, replaying every mask change, launching in phase and respecting off-beat chart steps matter. The [sender fixture](../../tests/fixtures/DataStreamController_v5.cs) separates Verse/Chorus from the active lighting cue and puts 3 in empty beat slots. [The receiver](../../main.py) can retain tempo and [the tracker](../../status_server.py) counts every nonzero beat. [The detector](../../anomalies.py) treats scene IDs above 4 as suspect. Layout checks alone cannot settle those semantics.

**Assumptions.** One host is likely switching between playing and operating on a phone. A second screen is useful for troubleshooting. Two seconds for a glance, eight seconds of local history and a short fixed-tempo demo are proposed targets. None is a measured human preference. If the host mostly watches from across the room, prioritize legibility and the strip over adding more facts.

## Push 1 · Stage at a glance

### W4 contract

Keep schema 1 as designed. **No changes to W4 for the new UI.** The same projection feeds `GET /api/game-state` and the additive `game_state` member of `GET /api/status` and every `/events` message. Timing history, settings, override controls and detector internals belong outside it. Here is a complete example for Practice.

```json
{
  "schema_version": 1,
  "state": "paused",
  "connected": true,
  "packet_age_ms": 240,
  "datagram_version": 5,
  "scene": "Practice",
  "in_song": true,
  "paused": true,
  "cue": {"id": 26, "name": "WARM_AUTOMATIC"},
  "section": "Chorus",
  "bpm": 120.0,
  "performers": {"spotlight": 1, "singalong": 0},
  "star_power": {"active": true, "active_count": 1, "charge": 0.6},
  "output_live": true,
  "wled": {"mode": "live", "reachable": true}
}
```

Always include the keys. Ignore additions. `null` means unavailable. Evaluate in this order, independent of output health.

| First matching condition | `state` | `in_song` | `paused` | `scene` |
|---|---|---|---|---|
| Local test active, including handover | `test` | null | null | null |
| No accepted packet | `waiting` | null | null | null |
| Unrounded age ≥ `CONNECTED_TIMEOUT` (3 s) | `signal_lost` | null | null | null |
| Unsupported version, incomplete layout or bad declared tail | `unknown` | null | null | null |
| Fresh Menu 1, Score 3 or Calibration 4 | `menu`, `score`, `calibration` | false | null | Corresponding name |
| Fresh Gameplay 2 or Practice 5 with trusted pause 1 / 2 | `playing` / `paused` | true | false / true | Gameplay / Practice |
| Other scene, uncertain pause (including 0 in song) or v1 gameplay | `unknown` | null | null | Reliable name if available, else null |

- At the successful [parse](../../protocol/yarg_packet.py) hook in `YARGProtocol.datagram_received` hand `on_packet` the parsed object and completeness evidence. Preserve its no-argument diagnostic use. Replace a single immutable latest sample with monotonic receipt time. No second parse, history, JSON work or new I/O per datagram. A rejected packet never refreshes it. A newly accepted, uncertain one immediately supersedes the previous song.
- Use [schema](../../protocol/schema.py) membership and version-specific size. v1/3/4/5 fixed lengths are 44/47/49/51. A v2 layout exists but is unverified. Practice was introduced after v1. For v4+ check the **declared** two-byte count at the layout offset against the available pairs before relying on the parser's clamped count. Allow trailing bytes. v4 with one player and v5 with zero both fit 51 bytes. Leave best-effort rendering unchanged.
- One `now` per response. Capture input, test flag, cue and guarded output once. Derive freshness, legacy connected, HELD and the new object from those same values. `connected` describes packet freshness even during tests. Clamp negative age to zero, compare before rounding, floor milliseconds. Age and version stay visible after loss, both null before any packet. At 3 s the example becomes `signal_lost`, `connected=false`, age 3000, version 5. Scene, in-song, pause and all song fields become null. Output fields can remain unchanged. HELD is a separate diagnostic until output release, which can also precede expiry.
- Only playing and paused carry song fields. Use packet values. Cue 0 is DEFAULT, 32 and unknown are null. Unknown or empty section is null. BPM must be finite and positive. Each performer mask uses guitar 1, bass 2, drums 4, vocals 8 and keyboard 16. Keep zero and unknown bits. Star power before v4 is null. With a complete empty list use false, 0, 0. Charge is the fullest meter divided by 255, independent of the count of active meters. No player identity, exact song boundary, song time, title or artist. A replay can be a sender.
- Preserve `output_live`, including its failed-renderer guard. [DDP](../../protocol/ddp_sender.py) can count a send error and return normally. `wled` is null without a manager, otherwise copy only cached mode and reachability from a single power snapshot shared within the response. Reachability starts false. The mode is the bridge's belief. Neither acknowledges pixels.
- Serve a small direct strict-JSON response with `Content-Type: application/json`, `Cache-Control: no-store` and 200 even while waiting, lost or output has failed. No previews, settings, device identifiers, capture data, anomaly hooks, extra probe or CORS. Keep the exact route, existing unsupported-method fallthrough, status 200/503 health behavior, roughly 10 Hz SSE, control origin checks and legacy diagnostic keys. No periodic dashboard GET. On a failed read a script treats state as unavailable. Document a GET example with a placeholder host, field table and `in_song == true` versus `state == "playing"` in README. Compare projections at frozen time, never ages from concurrent HTTP calls.

### Work and ownership

Each row is a reviewable workstream. **S** names sandbox test files by stem (prepend `tests/test_` and append `.py`). **O** names the overseer's extra tests, in addition to the common gate below. The proposed test files `test_game_state.py`, `test_timing_feed.py`, `test_beat_check.py` and `test_rhythm_replay.py` were checked against the checkout and Python 3.12 standard library names. Use a backend engineer for state, a controls engineer for handover, a front-end engineer for the desk and an independent test reviewer. One person may take successive rows.

| Order and owner | Boundary and result | S | O |
|---|---|---|---|
| **1A · State** | Own `main.py` accepted hook, tracker, HTTP route and a pure projection. Write the W4 table tests and route tests. No parser, cue, settings or detector policy edits. | New `game_state`, `packet_schema`, `yarg_packet`, `oneshot_inputs`, replay digests | `status_http`, `status_truth`, `cue_release`. Compare small GET, status and SSE, headers, health and omitted fields. |
| **1B · Page and tests** | Own extraction of the existing page and strict Node harness. Preserve the served document, one inline script, SVG, canvas, existing routes and build. Add scripted clocks, fetch outcomes, DOM events and source generations. | `dashboard_js`, `test_patterns`, `preview`, `stagekit_feed` | Open both page URLs, compare original behavior, test first connection, hidden tab, silent stream and reload. |
| **1C · Handover** | Own the test handler, pre-dispatch takeover hook and lifecycle tests. Stop with no pattern leaves the sender and its gates alone. Preserve the success code, standalone strobe-off path, refusal and expiry semantics. | `test_patterns`, `cue_release` subset, `oneshot_inputs`, replay digests | Race a delayed Stop, duplicate Stop and sender takeover through real HTTP, including identical next cue and strobe. |
| **1D · Stage and Health** | Own page model, stream lifecycle and display sections after A and B. Wire W4, the shared preview guard, ordered pod replay, history, navigation, accessibility and alert drill-down. A separate detector owner may work on the Practice correction below. | `dashboard_js`, `preview`, `stagekit_feed`, `anomalies`, `anomaly_wiring` | Browser matrix including loss and takeover. Verify normal motion and whole-page flash limits, open and cleared issues and disabled detection. |
| **1E · Look and Check** | Own just control components and request coordinator after B. Gate final integration on C. Share Stage’s visual controls with Look. Preserve all settings, power and pattern functions, expose failures and keep calibration separate. Own public feature and test documentation at integration. | `dashboard_js`, `effect_toggles`, `output_delay`, `test_patterns` | `status_http`, `wled_ownership` with fake controller. Two tabs, partial responses, saved delay through reconnect, expired test, unavailable choices, same-origin refusals. |

**Parallel boundaries.** Start A's pure projection, B's page extraction, C's reproducer and the responsive layout study together. B alone moves `STATUS_HTML` out of `status_server.py` first. Use a `dashboard/` directory with a page shell, view fragments, CSS and small classic scripts. Assemble a fixed list once at startup into that same exported string, locating files relative to the module. Check the packaged file set and an unrelated launch directory. No general file server, framework, package install, CDN or build service. Preserve the current script as a behavior checkpoint. One integrator lands A then C, one writer at a time in the shared server and receiver files. Freeze the normalized page model and action interface. D and E then own separate HTML fragments and JS, with B maintaining shared CSS, selectors and stub. Keep feature-specific Node scenarios separate. One final writer reconciles README and test route coverage.

**Handover, separate from W4.** Today the test task polls for input. It can release a game cue that arrived while the task slept. At the first successfully parsed datagram while testing, synchronously invalidate the test generation, end the task with reason `yarg` and use the existing paired engine and receiver gate reset **before dispatching fields from this packet**. Then process that packet once, normally. Make late callbacks no-ops. Retain the fallback for callers lacking the hook. Clear a standalone test strobe on Stop only when locally owned, relinquishing that ownership on sender return. Test that a single returning packet survives even if there is no second packet. Reject malformed packets without yielding the test. Keep the ordinary test tempo algorithm unchanged.

**Practice correction, separate from W4.** A valid Practice packet can trigger a parser alert after one second. Exempt only a trustworthy Practice scene from that one `scene_id > 4` check. Require a matching `game_state.scene` of Practice and a fresh supported version. This includes a trusted scene with uncertain pause. Preserve legacy behavior without that evidence. Keep other unknown scenes, corrupt bytes, stuck fields and independent alerts testable. Keep the legacy scene label and Gameplay episode accounting intact. Label episode history accordingly. Do not invent Practice song counts. Test both with and without `game_state`, bad layout and Practice plus an unrelated bad cue. The dashboard must never silently filter a real detector alert.

**Live previews.** Sampling a 12 Hz chase at 10 Hz drops steps and can make a rotation look wrong. Keep the pod’s ordered changes on their own buffered clock. Paint normal strip samples and expanded layers as they arrive. Limiting every preview to two paints per second loses short accents and makes glides appear to step. Hide strobe, calibration and hazardous rapid changes before display. A pause control alone cannot catch the first flash. Apply the [motion rules and verification](dashboard-ux.md#accessibility-and-motion) to Stage, Look and later additions. No changes to physical output or the data collected.

**Alignment.** Keep `output_delay_ms` at 0 on new configurations and leave saved values alone. The preview samples attempted output and the pod intentionally runs 200 ms behind its source. Neither measures light against audio. Extra delay only moves frames later. Leave manual adjustment in Check and never derive a trim from this display.

**Exit.** Trace no input → playing → paused Practice → loss with held output → idle → same cue on return, then disconnect only the browser. Check no stale badges, no false Practice alarm, no extra controller requests from viewing, one subscription per visible page and the original preview gate when nobody watches. Require the [integrated motion checks](dashboard-ux.md#acceptance) in push 1. A dimmer edit is confirmed or explicitly unresolved. Verify delay bypass at 0 and an unchanged saved nonzero trim across page load, settings changes and restart. All three golden tables stay fixed. Push 1 can stand alone even if no rhythm work follows.

## Push 2 · See the beat

**Show counted beats on the dashboard only.** The strip already travels to tempo. A chart can step between beats, or a fallback can move the pod even though no new Next arrived. The operator should be able to see these differences and revisit a surprising moment without recording a song or interrupting output.

### Work and ownership

| Order and owner | Boundary and result | S | O |
|---|---|---|---|
| **2A · Timing evidence** | Backend owner adds a small, bounded event window to the tracker and observes accepted events in the receiver. Preserve W4, masks and all timing decisions. | New `timing_feed`, `stagekit_feed`, `beat_oscillator`, `oneshot_inputs`, `counter_patterns`, `preview`, digests | Compare SSE and status, check no second feed, measure size and timing at zero, one and three viewers. |
| **2B · Beat health** | Detector owner uses the new sequence for `beat_stalled` only. No changes to legacy counters, packet expiry, existing thresholds, other detectors or episode storage. | `anomalies`, `anomaly_wiring`, new timelines below | Run `party_monitor` tests, compare embedded and external detection against synthetic status with and without the addition. |
| **2C · Timing inspector** | Front-end owner builds pod beat marks, local history, gap handling and accessible inspection. One stream. No writes, file playback, export or second renderer. | `dashboard_js` with jitter, reset and hidden-page cases, `stagekit_feed`, `preview` | Repeat the whole-page flash checks with the beat rail and inspector. Check a 12 Hz chase, gaps, backpressure, tab resume, large text and keyboard input. |
| **2D · Beat check** | Controls owner adds one explicit, finite sequence to the existing test facility. Own its lifecycle, status and Check UI. Keep ordinary pattern behavior and playback untouched. | `test_patterns`, new `beat_check` with fake clock, `beat_lock`, `scanner`, `output_delay`, digests | HTTP conflicts, two clients, delayed output start, timeout, test-to-sender race, no orphan tasks or writes to output delay. |
| **2E · Cue regression tests** | Replay owner adds synthetic fixtures for Next and smooth cues. Pin current motion, mask timing and brightness. No renderer changes. | `counter_patterns`, `beat_lock`, `beat_oscillator`, `scanner`, `oneshot_inputs`, new `rhythm_replay` and all digest cases | Review traces and render costs. Compare all three smooth cues against baseline frame by frame. |

**Parallel boundaries.** Agree the rows and stamps below first. A owns tracker and receiver, E can start from existing replay, B and C can use hand-built rows, D can build its pure schedule. After A, integrate B and C independently. D owns the test handler, with one agreed call into A's event writer. Keep the integration edits in `status_server.py` serial. Use the same engineer for one page component across both pushes where possible.

### Count what the engine accepted

Read [beat and keyframe handling](../../effects/cue_engine.py). Raw 3 doubles as filler. `last_beat` can be overwritten by the next packet. `bar_beat` has no time signature, `beat_phase` saturates, and the motion clock can coast over missing pulses. `_beat_count` may advance by more than one. Pause release can shift the origin. None is a sequence of received beats.

1. Bracket the existing filtered `engine.on_beat` call on the receiving thread. For MEASURE or STRONG only, record one event if `last_beat_at` actually changed **during the call**, before `on_paused`. Do not add another debounce rule. Observe accepted NEXT by a read-only comparison of the engine's keyframe counter around `on_keyframe`. Record cue transitions at the receiver change gate. Do not sample changes by comparing two page snapshots. Test-generated events are tagged separately. Skip uncertain packet layouts for positive timing claims.
2. Add `stagekit.timing` in full snapshots, beside unchanged `stagekit.events`. The proposed wire format uses a sequence number per change.

   ```json
   {"seq": 83, "game_beat_seq": 31, "source": "game",
    "segment": 6, "events": [[81, 10500, "strong", null],
                            [82, 10750, "next", null],
                            [83, 11000, "cue", 26]]}
   ```

   Use the existing `stagekit.now_ms` clock. Stamp received events at packet receipt and test events at dispatch. Rows are sequence, monotonic ms, kind (`measure`, `strong`, `next`, `cue`) and cue ID or null. Order by sequence even within a millisecond. One producer on the event loop. Retain at most one second and 128 rows. No new per-frame lock, raw-packet copy, unbounded history or render-side JSON. The lifetime game beat sequence increments only on accepted, trustworthy playing game events. Keep that scalar working with zero viewers for the detector. A segment changes on source or eligibility changes, including pause, scene, lost/return and test handover. Clear pending rows at a boundary. Seed the new interval with the current cue as context in the page, without inventing a cue change. Compare consecutive receipt times too, so a ≥3 s gap cannot disappear between snapshots. Sources are `game`, `test` and `none`. Exclude synthetic events from game counts. After synchronous handover, classify the first genuine packet under the same eligibility rule as any other packet.
3. Stamp each new outgoing preview sample at capture with monotonic `preview.sample_ms` in the same time domain. Publish stamp and sample as one coherent value. A repeated sample is one column, even if SSE repeats it. A black sample from an attempted send is data, an unavailable sample is a gap. Clear the stamp with the sample at idle and on gate closure. Keep the subscriber gate and existing sampling interval. No extra full-resolution frames. The existing evidence hook drops `stagekit` and `preview`. Keep it that way. Retain only W4's small projection in normal diagnostic snapshots, subject to the existing retention policy.
4. In the detector prefer `game_beat_seq` for the current Gameplay stall test, falling back to legacy `beats_received` when timing is absent. Reset the timer at the first eligible sample and on counter change, source or segment switch, rollback or restart. Leave a pause, test, unsupported layout, missing connection or non-playing interval out of elapsed time. A stalled sequence with fresh Gameplay for 10 seconds should warn once, the next accepted beat clears it. This is a heuristic. Keep the existing Gameplay scope for song accounting and alerts. Never report a BPM extrapolation as a received beat.
5. In the page deduplicate the overlapping windows, buffer the new marks against the existing 200 ms pod clock and retain up to eight seconds locally. If sequence numbers skip or regress, stamps go backwards, a mask window expires between samples or the tab reconnects, show a gap. Do not invent steps across it. A detector still runs if the screen is hidden. See [interaction details](dashboard-ux.md#timing-inspection).

### A repeatable check with an end

**Read.** The ordinary test task calls the beat handler at `60 / BPM / 4` seconds. At 120 BPM that is eight calls per second before engine filtering. The [historical replay builder](../../tests/replay_fixtures.py) also uses sub-beats. They are useful stress inputs. Neither proves a quarter-note marker is right.

**Proposed.** In Check, **Start beat check** means 8 beats each of Warm Automatic, Cool Automatic and Sweep, 120 BPM, 12 seconds of motion. Use a distinct `POST /api/test` action `beat_check`. Old servers refuse the unknown action. Advertise support as `beat_check_supported: true` in full status only. Reuse the one running test task, `test_active`, `test_pattern`, the existing power activity path and override stop. Label it **Test mode · Beat check**. Add a small optional `beat_check` summary to full status while active (phase `starting` / `running`, cue, beat index 1–24 or null). Add `complete` and `unavailable` end reasons. No automatic start, repeat or updates to persisted settings.

- Reject with 409 on any fresh sender, existing test or active calibration. Reject conflicting test edits and calibration start while running. Stop stays available. Recheck inside the task before every mutation. Keep a generation token so an old completion cannot stop a new run. Keep the 10-minute ceiling for ordinary tests.
- Request output via normal test activity. Wait at most 5 s for the output gate and a healthy renderer, then cancel with “Output unavailable” if it never opens. Check for takeover or loss of gate at least every 100 ms while scheduled. End early on loss, stalled scheduling of a whole beat, failed renderer or cancellation. Never fire a catch-up burst. A lost browser must not prolong a run. Never send directly to the controller.
- Isolate the guided check from previous songs. The paired reset alone leaves beat origin and count, tempo, pause and transient effects behind. Initialize a clean beat and keyframe clock, neutral venue, performers, notes, vocals, star power, fog, section and strobe before cue launch. Let old fade and delay contents drain during a neutral lead-in. At exit discard synthetic clock, debounce and effect state before dispatching any returning fields through 1C. Keep rendering and power policy intact. Verify identical launch phase after unrelated histories including a lost paused sender. Test a single packet with STRONG 10 ms after a synthetic beat, plus the same cue, venue and camera as before the test. It must reach the engine once.
- Drive one counted beat per 500 ms against absolute monotonic deadlines, starting with a Measure, every fourth thereafter a Measure, otherwise Strong. No Next or strobe. Label the synthetic meter. Observe accepted beats using the test tag. Keep per-beat power activity and independent stop checks. Exercise grace set to zero, early gate loss and nonzero delay. At the end close the test with no cue, keep normal idle ownership and let delayed frames drain normally. Synthetic control verifies timing and the output path. It cannot guarantee what a person sees or hears.

### Preserve the smooth cues

**Verified.** In a separate 8 s synthetic v5 exercise at 120 BPM, packets every 10 ms, frames every 20 ms and preview every 100 ms, Warm Manual received Next at 0.25, 1.00, 1.75 and 3.75 s. Masks changed at 0.26, 1.00, 1.76, **3.50** and 3.76 s after the opening state. The 3.50 s change had no new Next. At 4 s Warm Automatic began. Its masks then changed every half second while the rendered heads moved between steps. This is the inspector example. The grid fallback explains the synthetic step. In a real incomplete view label it as a possibility.

**Pin this behavior.** Emit one whole beat at a time, filler 3 between, Practice and Gameplay, 60/120/180 BPM, a tempo change, irregular measure spacing, duplicate STRONG, stuck runs, dropped beats, pause/resume and no beat ever. Include automatic and manual cues, Sweep and a deliberate blackout. Exercise Small, Large and no venue synthetically. At equal settings and seed compare frame bytes, step times and continuity, including mid-beat launches. For DEFAULT, both Manual cues and STOMP, test NEXT on the cue packet, two close events below and at the 15 ms deduplication window, fallback starvation, late chart return and syncopation. FIRST/PREVIOUS do not step these counters. DISCHORD is beat-driven. Do not change the dedup window simply because adjacent queued events might be legitimate. That needs sender evidence.

**Decision.** Warm Automatic, Cool Automatic and Sweep already advance one logical step per beat under steady lock. Preserve their continuous motion between steps. A dwell would change the apparent speed and overlap of the trails. A brightness pulse would add emphasis to quiet passages. The dashboard rail gives the operator a distinct beat reference while the room keeps the existing look. Add no easing, pulse, downbeat accent or experimental switch.

**Exit.** On a replay with filler only, a real beat, a pause and a gap, the rail, history and detector must agree on the count and eligible interval. On the guided sequence, compare all 24 accepted beats with the scheduled edges. Require no extra step after Stop, timeout or takeover and no missed first game packet. Separate intentionally delayed frames already in the output buffer from new steps. Repeat the [motion and output checks](dashboard-ux.md#acceptance) with the new marks visible. The three smooth cues must match baseline frames at equal settings, including during mid-beat launches. Keep all playback digests and explicit delay settings unchanged.

## Review gates for both pushes

Run each file alone from its checkout with `PY` set to the project virtual environment interpreter. Use an in-tree temporary directory for generated test material in restricted workspaces. No network is required for the selected checks. Use the strict Node runner and verify it executed.

```sh
timeout -k 5s 30s "$PY" -B -m pytest -p no:cacheprovider tests/test_dashboard_js.py -q
timeout -k 5s 30s "$PY" -B -m pytest -p no:cacheprovider tests/test_cue_release.py -q -k 'not cue_held_clears_once_the_watchdog_gives_up_on_the_sender'
timeout -k 5s 30s "$PY" -B -m pytest -p no:cacheprovider tests/test_replay.py -q -k 'golden_frame_digest or pre_fade_settings_reproduce_the_old_look or zero_strictness_reproduces_the_pre_palette_look'
```

**Verified baseline.** 299 selected tests passed here, including 14 dashboard checks, 8 release cases and all 39 digest comparisons. The full cue-release file timed out here after eight cases. The overseer separately ran all nine successfully. The reported 905-test full baseline is outside this design run. All of these results predate the proposed changes.

**Specific regressions to make fail first**

- W4 with `ReplayBridge` and a controlled nonzero tracker clock. Set scene offset 6 to 2 and pause offset 7 to 1 or 2 explicitly. `test_sender.build_packet` defaults to Menu. Change both clocks. Test 2.999/3.000 s and same-cue return, all table branches, bad magic, each cut-short group, lying count, future and v2 packets, zero masks and charge, invalid BPM, no power manager, failed render, active test and sender during test. Keep all old fields. Assert strict JSON and exclusion of unrelated data.
- Stop with NO test then same cue, automatic takeover plus delayed Stop, rapid duplicate Stop, refusal 409 and expiry. Show the failing pre-fix engine state as well as the HTTP response.
- Real tracker fixtures through [the script harness](../../tests/test_dashboard_js.py). Explicitly strip new blocks for legacy data. Replace the [stub's](../../tests/fixtures/dashboard_stub.js) immediate timers with deadlines and cancellation. Model stream close, delivery, hidden/resume, late response, focus, rejected fetch, 403, 409 and malformed bodies. Preserve strict missing-element and thrown-handler failures. If replacing inline handlers or literal fetch calls, update the inline-handler assertion, the route regex in `test_status_http` and source checks in `test_test_patterns` with actual action dispatch and observed nonempty POST-route coverage.
- Test repeated overlapping windows, two equal beats, cue A→B→A in one push interval, a whole second missed, same-time edges, fallback, 3-only streams longer than 10 s, test-to-game and two tabs. With an injected clock require all 36 steps of an eight-position, single-light chase in order at 12 Hz, 10 Hz delivery and 0–40 ms jitter. For rapid full-mask alternation preserve the data while withholding unsafe paints. Never display a pending animation after an outage.

**Overseer.** Review each failing baseline then passing candidate, run new HTTP tests with fake local peers, then **every test file** with bounded times and exit codes outside the socket-restricted worker. Require zero unexpected skips, failures or timeouts. Check no CORS, existing control origins and health semantics, SSE disconnect cleanup and browser acceptance in the [UX spec](dashboard-ux.md#acceptance). Compare baseline and candidate with the same synthetic workload. Measure frame work and gap p95/p99, stalls, skipped frames, SSE bytes and queue depth, memory plateau after 10 minutes, and whether closing viewers stops preview work. No additional probes. Investigate repeatable new stalls or >5% sustained render-cost growth before accepting. The 5% review threshold is a proposal.

**Golden policy.** Expect zero movement in `GOLDEN_DIGESTS`, `PRE_FADE_DIGESTS` and `PRE_STRICTNESS_DIGESTS` in [replay tests](../../tests/test_replay.py). A guided test and late-Stop correction can change what happens during test control without changing song replay. Verified by parsing the 13 builders that only `warm_beats`, `rapid_cue_changes`, `malformed_stream` and `star_power_run` contain Warm Automatic. Only `rapid_cue_changes` has Cool Automatic. None has Sweep. Add explicit Sweep coverage in 2E. Compare full frames as sampling can miss short changes. An unexpected digest change blocks review until the differing frames and reason are understood.

## Prior art and tradeoffs

**Read as design references.** Dates below refer to the source revisions inspected, without assumptions about current releases or physical hardware.

- [QLC+ web interface](https://docs.qlcplus.org/v4/advanced/web-interface) separates a virtual console, simple desk and configuration for browser users. Borrow task separation. Skip editable desks and channel routing for one output. [Avolites playback controls](https://manual.avolites.com/docs/13.0/running-the-show/playback-controls/) distinguish blind preview from stage changes. Make the inspector strictly observational. Do not imply a setting is a blind preview when it changes the room.
- [YARG Stage Kit cues](https://github.com/YARC-Official/YARG/blob/8e5c4a81f4ed80ae4360605017d71273584e7c86/Assets/Script/Integration/StageKit/StageKitLighting.Cues.cs#L123) and [beat primitive](https://github.com/YARC-Official/YARG/blob/8e5c4a81f4ed80ae4360605017d71273584e7c86/Assets/Script/Integration/StageKit/StageKitLighting.Primitives.cs#L11) (2026-11-02) step masks on denominator beats. [YALCY cues](https://github.com/YARC-Official/YALCY/blob/402e3be99f36b65bd6aea471c32c7506e41439bc/YALCY/Lighting/Lighting.Cues.cs#L106) and [timing](https://github.com/YARC-Official/YALCY/blob/402e3be99f36b65bd6aea471c32c7506e41439bc/YALCY/Lighting/Lighting.Primitives.cs#L8) (2026-10-30) pace masks with BPM delays. [Photonics DMX](https://github.com/NullCarrierNC/photonics-dmx/blob/a1397ed74befe10158bd5856c7eee999ca6f2fe4/resources/defaults/node-data/cues/yarg/yarg-stagekit.json#L1421) (2026-08-31) combines opposing rotations and timing triggers. Borrow the separate logical steps as a reference. Preserve this bridge's continuous heads and chart-driven Manual cues. These are software commands. No physical Stage Kit was observed.
- The detail matters for Sweep. [YARG](https://github.com/YARC-Official/YARG/blob/8e5c4a81f4ed80ae4360605017d71273584e7c86/Assets/Script/Integration/StageKit/StageKitLighting.Cues.cs#L287), [YALCY](https://github.com/YARC-Official/YALCY/blob/402e3be99f36b65bd6aea471c32c7506e41439bc/YALCY/Lighting/Lighting.Cues.cs#L252) and [Photonics](https://github.com/NullCarrierNC/photonics-dmx/blob/a1397ed74befe10158bd5856c7eee999ca6f2fe4/resources/defaults/node-data/cues/yarg/yarg-stagekit.json#L3259) distinguish a red pair in Large from yellow, blue and green patterns in Small. [This engine](../../effects/cue_engine.py#L1529) launches a red sweep with trails. The pod should visualize this engine’s masks. Changing to another venue interpretation would confound a timing comparison.
- [Home Assistant REST](https://www.home-assistant.io/integrations/rest/) can share a JSON read among sensors. One small response suffices for a first consumer. Document polling cadence and missed transitions. Do not promise event delivery. [HTTP caching](https://www.rfc-editor.org/rfc/rfc9111.html#section-5.2.2.5) and [JSON numbers](https://www.rfc-editor.org/rfc/rfc8259.html#section-6) support no-store and finite values. [EventSource](https://html.spec.whatwg.org/multipage/server-sent-events.html) already defines reconnection. Keep one stream.

## Limits and what would change the recommendation

| Leave out | Reason to revisit |
|---|---|
| MQTT, automation setup, inferred metadata, history on disk, remote capture controls | A named consumer needs push delivery or a trusted metadata source exists. Reuse HTTP and the current capture tools meanwhile. |
| Multiple strips, rig editor, firmware and W5 recovery | Geometry and partial failure need real hardware. Recovery is hands-on operator work. |
| Removing Large, assuming a venue source from fog or AUTO, adding a density preference | The inspected sender suggests Small, without evidence about all inputs. Keep both branches tested. Section, generated lighting, camera and generated fog have different semantics. |
| Network or firmware fixes prompted by rare idle HTTP warnings, changing idle or paused output, raising thresholds | Prior observations leave transport versus firmware open. Reopen only on recurrence or paired connect/reply measurements. Never diagnose visible drift from a browser sample. |
| Physical beat accents, automatic delay correction, changes to Next, song editor or library analysis | Preserve the existing motion and chart rhythm. Browser timestamps cannot establish physical alignment. Synthetic inputs suffice for regression tests. |

If scope tightens, keep the W4, Practice, Stop and control feedback gates together. Reduce secondary history features before cutting live preview fidelity, flash protection or the checks that preserve existing song output.

