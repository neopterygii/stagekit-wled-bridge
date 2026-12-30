# Pushes 3 and 4

**3 · Clean cuts.** Fast and Slow blackouts go dark even through a vocal or bonus. Tests clear the previous song's voice. After Stop, the game can return on exactly the same cue. No new controls.

**4 · Follow the band.** Offer a single switch that puts drum hits where the drum camera points, gives the other instruments their own places and lets two parts share the stage. Try it with a 12-second Band check. Leave it off by default.

## Why these two, in this order

Checking lights between songs can leave the next song dark while frames keep flowing. Fix that before adding another test. Then give spectators something they can follow without a phone.

I chose a reproduced failure first and a reversible visual change second. Both work on one strip without new hardware, accounts, purchases, controller settings or upstream changes.

### Evidence at a330963

**Verified** means synthetic input through the real bridge into memory. **Loopback** adds HTTP, scheduling and a fake DDP receiver. **Read** covers source and documentation. Other judgments are proposals. No rig trial. Check the running build separately.

| Test | What happened |
|---|---|
| **Loopback** · Let Verse lapse for 3.3 s, start ordinary Sweep, Stop before idle, resume Verse. | Both commands succeeded. At 1 and 3 s after return the game said VERSE, the bridge said NO_CUE and every outgoing pixel was zero. Chorus, then Verse, both lit. With a voice in the first Verse, light also survived Stop until the next packet. One run per variant. Also reproduced before push 1. |
| **Verified** · Exercise the same handler with an injected clock and no scheduled beats. | Manual Stop and direct timeout cleanup both lost the returning Verse. Stop with no active test, return during the test, and an intervening receiver release all worked. A previous pause could leave the test frozen. |
| **Verified** · v5 Gameplay, 120 synthetic pixels, 40 fps, 120 BPM, default look, zero delay. Change Silhouettes to Fast or Slow blackout. | With a sustained vocal value of 60, 44 pixels stayed lit after either fade. A separate bonus 500 ms into darkness lit all 120, peak 216, with 10 nonblack frames. With overlays absent the strip went dark. In another run, a paused Sweep left 30 pixels lit through either blackout. |
| **Verified** · End a voice and cut to black with a viewer subscribed. | Half a second later the outgoing frame was zero but Vocal still reported active with peak 170/255. Disabling the effect also left this reading. |
| **Verified** · On a full Silhouettes wash, change just one input at a time. | Against a matched control, drum notes changed pixels 58–91 and a normal drum camera changed 0–25, inclusive after blur. They do not overlap. |

The [cue inventory](../../BACKLOG.md#open-evidence--render-priority-is-now-measured-not-assumed) ranks Fast blackout high. Frequency of these combinations in play is unknown.

## 3 · Clean cuts

### Rules for the light

- **Tests.** Enter an ordinary pattern from outside a test with fresh engine state. When a running test ends by Stop, timeout or takeover, clear it and rearm the receiver as Beat check does. An idle Stop stays harmless. Keep pattern replacement within a session, user settings, test cadence, tempo editing, strobe rules, signal grace and power policy.
- **Chart.** `BLACKOUT_FAST` cuts on the first rendered frame. `BLACKOUT_SLOW` fades to black over 250 ms. Respect current overrides and fade interruption. A cue between ticks need not create a frame. Keep the three pulsing lights on `BLACKOUT_SPOTLIGHT` and today's `NO_CUE` behavior. Never infer a blackout from an empty mask.
- **Overlays.** Cancel the bonus on entry and consume bonus edges while dark. Keep stuck-input detection. Continue tracking voice, note envelopes, camera and beats. A held voice can return with the next lit cue. Preserve the strobe gate, calibration replacement, delay and idle handoff. Calibration can still flash over black. Queued frames can appear after Stop.
- **Readings.** Stage, Look, timing and diagnostics follow the bytes. Layers still precede fade and delay. Show black Wash and inactive overlays on dark targets. Clear Vocal on silence or disable everywhere. The existing Extended blackout note may now appear. Keep logical masks distinct from output.

### Parallel work

Start A, B and C together. Agree on a generation counter that advances at each test boundary, including Beat check. A publishes it, B clears mapper history on the first render of each generation. Integrate A then B then C.

| Stream and boundary | Sandboxed worker | Overseer |
|---|---|---|
| **3A · Test ownership** · [server](../../status_server.py) and receiver binding, engine reset helper only. | Drive the real handlers with a clock. Cover ordinary start, Stop twice, timeout, active takeover, late cancellation and no-test Stop. Run `test_test_patterns`, `test_beat_check`, `test_timing_feed`, `test_oneshot_inputs`. | Repeat the loopback failure including same first beat, camera and strobe. Race two clients, Stop against return, watchdog release and renderer replacement. Include the polling fallback. |
| **3B · Dark frames** · [mapper](../../effects/mapper.py), bonus handling in [engine](../../effects/cue_engine.py), render boundary only. | Compare every frame and subscribed layers through Fast, Slow, interrupted fade, pause, harmonies, bonus spanning the cut and a fresh bonus afterward. Exercise `test_cue_fade`, `test_preview`, `test_vocal_ribbon`, `test_spotlight`, `test_output_delay`. | Compare fake DDP with the stamped sample after downsampling, including strobe, calibration, delay 0/137/500 ms, no viewer and three viewers. Check expanded layers, reduced motion and Hide across navigation. |
| **3C · Regression evidence** · New synthetic test file and behavior notes only. | Build v5 packets at 10 ms intervals with scene 2, pause 1/2 and beat filler 3. Drive replay, status and timing from one fake clock starting at 1000 s. Pin the table above, same and different cue controls, grade, fog, Mirror, star power and stuck flags. Run the new file, `test_rhythm_replay`, digest selection below. | Repeat at off-frame boundaries, realistic packet jitter, grace zero and sender return inside grace. Demonstrate failures on the baseline and a passing lit control on both versions. |

**Render trap.** In [the render loop](../../main.py) the strobe blank skips the fade and leaves its source unchanged. Return ordinary black pixels from the mapper even with frozen heads. Test coincident strobe suppression so the next fade cannot resurrect pre-blackout light. Reset Vocal activity each frame. At test boundaries clear trail, sparkle, glitch and shimmer on the render thread. Retain fades and delay.

**Ownership trap.** [Stop and timeout](../../status_server.py) clear the cue while the receiver remembers Verse. Reset synchronously before dispatching the returning packet. Clear cached pause, fog, camera, venue, section, star power and stuck flags. Preserve receipt, counters, timing segments and end reason. Reject stale tasks. Bind a separate boundary hook to preserve custom takeover callbacks and unbound cleanup. Never lock across I/O.

## 4 · Follow the band

**Read.** The sender uses Expert charts and vocal phrases. [Note data](../../effects/cue_engine.py) carries no player accuracy. Cameras use five regions. Notes use four quarters in another order. Vocals travel the full width. Performer tints average across the wash.

**Proposal.** Align Note Accents, Vocal Ribbon and Performer Highlight with Camera Cuts. Keep positions fixed even if a hit lands in darkness. No new pulse or background.

| Normal order | Drums | Guitar | Bass | Keys | Vocals |
|---|---|---|---|---|---|
| Synthetic 120-pixel example, zero-based | 0–23 | 24–47 | 48–71 | 72–95 | 96–119 |
| Performer bit | 4 | 1 | 2 | 16 | 8 |
| Source | Pads | Frets | Frets | Keys | Lead and harmonies |

- Use `_camera_region` on the mapped span. Each note whitens only existing light in its fifth. Reuse current hold, decay, chord level and rapid-hit sustain. Clear the unused note coverage in the vocal fifth, especially when switching live.
- Fit the existing pitch range and pitch-class colors inside the last fifth. Map the endpoints to its first and last pixel, use a triangular half-width of one fifth of today's radius rounded to the nearest pixel (minimum one), clip within the fifth and retain voice blending. Preserve the ribbon's ability to paint gaps outside explicit blackouts. Multiple voices may merge.
- Apply Performer Highlight's current strength only to lit pixels in each named region. Combine spotlight and singalong flags. Tint each part once with its own palette-mapped color. Ignore unknown bits. Keep camera subjects, pairs and directed global bloom as they are. No additional layer or geometry settings.
- Preserve reveal and spotlight rules, grading, blur, per-channel Mirror, dimmer, Reverse and remainder fill. Positions describe logical contributions before those operations. Mirror can duplicate or obscure a part. The switch applies to new renders, including any active accents, without relaunching the cue. Nothing overrides disabled effects.

### From the phone

**Hypothesis** — one pass teaches the order. On a second pass ask someone to point to drums, voice and both together without the phone. Record mistakes.

1. **Look → Color and motion → Accents → Band layout**. Append the checkbox after the existing switches. “Group chart accents with their camera positions. Pitch travels inside Vocals. Try Band check in Check.” Give the order in plain text, reversed for Reverse. With Mirror explain “Mirror is on. Both ends combine Drums and Vocals. Guitar and Keys also overlap.” The change is live. Untick to return. Keep brightness, effect choices and focus.
2. **Check → Test patterns → Band check**. After Beat check, before Next pattern. “Can wake the lights. Six turns on Verse, 12 seconds at 120 BPM. Brief note flashes. Uses your current look.” Show **Band layout on** or **off** and name disabled participating effects. **Start band check** runs one pass. Use the existing cross-view **Stop test**. Back or closing the tab leaves the finite check running. Compare by running once each way. No automatic switch.
3. **Stage** stays familiar. Test mode, Verse, outgoing sample, layers and Inspect timing use existing surfaces. Only Check adds turn progress. No live instrument meter, success verdict or new view.

| Surface | Empty or partial | Pending and error | Exit and space |
|---|---|---|---|
| Accents | Absent registry hides the choice. Unknown direction omits the order. | Applying immediately, Applied on later matching status. Preserve draft, Current, Retry and Use current. | Native label and checkbox. Wrap help below. |
| Band check | Hide without support. Disable on stale or incomplete state. Name the blocker, including sender, other test, flash, strobe or output failure. | Starting… locks both starts. Show “Drums + vocals · 6 of 6” on dispatch, independent of output delay. Missing progress leaves Stop available. | Wrap text above controls. Announce start and outcome once, no beat announcements. |
| Stop and result | Existing bar everywhere during test, local Stop too. | Retain existing uncertainty on lost reply. Reconcile on fresh status. No replay of actions. | Focus status on local exit. “Band check complete”, “Test stopped”, “Test stopped · YARG is sending” or “Output unavailable”. |

### One rehearsal, no saved changes

Use the [Beat check clock](../../beat_check.py) for 24 quarter notes. Ordinary patterns send events at four times that rate. Hold Verse for six turns, each Measure then three Strong. Follow table order, then drums and vocals together.

| Seconds within each turn | Synthetic input |
|---|---|
| 0 | Set the normal camera subject (11, 7, 16, 23, 20, 27 in sequence) and replace the spotlight with the matching bit or union. |
| 0.5 | Let the camera settle. |
| 1 | Set bit zero of the named instrument mask, or lead pitch 60 for voice, or both in the final turn. Keep the spotlight and camera. Other notes and voices stay off. |
| 1.5 | Clear notes and voice. At 12 seconds release the test normally. |

Drive engine inputs, tracker camera and test timing hooks directly at 120 BPM. No synthetic game receipts, keyframes, directed cuts, bonus, strobe or settings writes. With all four effects disabled allow “Accents off · Verse only”. Breathing phase can vary.

**Contract to agree before splitting work**

- Follow Mirror's [toggle wiring](../../settings.py). Register `band_layout` last, default false. Set the capability true alongside FPS before applying effect toggles. The registry suppresses it when off. Absent means old behavior. Persist and report under `settings.effects`. Submit just that boolean in `effects` to `POST /api/settings`.
- Advertise `band_check_supported: true` in full snapshots. Accept `{"action":"band_check"}` on `POST /api/test`. Set `test_pattern` to `band_check` and schema 1 test state. Include `band_check` only while active. In phase `starting`, turn and part are null. In `running` report turns 1–6 with parts `drums`, `guitar`, `bass`, `keys`, `vocals`, `drums_vocals`. Use `test_ended = band_complete` on success. Keep existing Stop and failure reasons. No extra stream. Old clients still get generic Test and Stop.
- Share the finite task's ownership and deadlines. Reject conflicts with 409 before any mutation, including mixed settings requests enabling calibration. Keep both checks, pattern, tempo and strobe commands mutually exclusive during a check. Allow Stop and ordinary look edits. Wait up to 5 s for ready output, then neutral fade + configured delay + two frames. Maintain test activity. Poll as today. Abort on loss or half a beat late. Never catch up. Any parsed game packet, even Menu, wins synchronously. Apply 3A on every exit.

### Parallel work

After push 3, start all three together. Use sample status for UI and the current look for server tests. Join A and B for frame review before C's integrated checks.

| Stream and boundary | Sandboxed worker | Overseer |
|---|---|---|
| **4A · Positions** · Settings, render capability, mapper and their tests. | Extend `test_effect_toggles` including exact registry, persistence and old files. Run `test_note_hold`, `test_vocal_ribbon`, `test_performer_bias`, `test_camera_cut`. Before blur, diff each bit, chord, pitch endpoint, harmony, duet and disabled layer against a no-input control. Test palette extremes, unknown bits, off/on/off, dark targets and remainder. | Recheck full frames and work time, delay, first differing pixel, mirrored pairs, direction, live toggle and restart through HTTP. Verify no setting migrates on first read. |
| **4B · Rehearsal** · Clock, test ownership, snapshot and API notes only. | New fake-clock tests for exact edges, off times, late starts, cancellation before first tick and every exit. Run `test_beat_check`, `test_test_patterns`, `test_timing_feed`, and `test_status_truth -k 'held or output_live or api_status'`. Verify Beat check unchanged. | Real HTTP, scheduler and fake sink. Drop replies, stall output, race competing requests, return identical packets during lead-in, turn six and completion. Verify no queued work corrupts the next owner. |
| **4C · Controls** · [Dashboard](../../dashboard/) and Node harness only. | Extend `test_dashboard_controls`, `test_dashboard_js`, `test_dashboard_timing`. Update pending-job handling in controls and patterns together. Pin support absent, conflict, stale, missing progress, rerun, other-tab Stop, preserved Next pattern and tempo draft, focus and disabled effects. | Two tabs and mixed versions. Verify all four views, Back, reload, full cycle, polling, keyboard, focus and readable progress. Count requests and check no writes from navigation. |

## What to measure before accepting either push

**Verified baseline.** 392 selected tests passed across 19 files. The full `test_status_truth` timed out here. All 19 passed separately with loopback. Run each file separately with the project Python, pytest and a timeout. For [replay](../../tests/test_replay.py) select `golden_frame_digest or pre_fade_settings_reproduce_the_old_look or zero_strictness_reproduces_the_pre_palette_look`. The overseer runs the complete suite, socket tests, integration and browser checks for each push. Show new regression tests failing on the parent first.

**Expected digests.** Expect no changes for 3 or default 4 across 13 current, 13 old-fade, 13 zero-strictness and three smooth rhythm cases. I decoded all 13 synthetic streams. None carry notes, vocals, camera or bonus. Only `strobe_and_blackout` has a targeted cut, already dark after its fade. `spotlight_cues` stays as drawn. Force Band on separately and expect only `authored_venue` to move from its Cool Manual spotlight and Stomp singalong tints. Compare every frame, explain any difference before accepting hashes and add separate fixtures for the table failures and six turns. Never refresh unrelated baselines.

**Modeled.** Reconstructing today's accents on real wash frames matched all 1,440 frames across three 12 s clips. Driving only the proposed rehearsal events reproduced both current Verse clips exactly. Band output remains a prediction. With blur and accents removed, Small Sweep left pixels 72–95 black for all 440 frames after the first second. Today's keys quarter caught light in 115. Verse lit every region throughout, hence the choice.

**Motion and flash.** Keep the [guard, limits and acceptance matrix](dashboard-ux.md#acceptance). I measured peak transitions per pixel per rolling second at 40 fps. A flash needs two opposing transitions.

| Input | General today → modeled | Red today → modeled |
|---|---|---|
| Verse | 4 → 4 | 2 → 1 |
| Ocean Verse | 2 → 4 | 0 → 0 |
| Small Sweep | 5 → 6 | 5 → 7 |

The worst red edge also appeared untinted at red bytes 0–2. Mirror doubled simultaneously flagged pixels on that Sweep from five to ten. At 300 × 36 and 748 × 44 per row, the guard kept all seven paired clips and Reverse and Mirror variants visible. Black/white and black/red 5 Hz controls each hid 96 of 120 frames. This tests only the strip model and guard.

- **Screen.** Offscreen, analyze the entire integrated viewport in every sliding second for general and red flashes with a [suitable tool](https://www.w3.org/WAI/WCAG22/Techniques/general/G15). Include expanded layers, rail, scrubbing, rapid switches, zoom, navigation, negative controls with guard disabled and the baseline cue set. Require suppression before paint, steady recovery and ordinary motion still visible. Keep affected previews static pending a pass.
- **Strip.** Before viewing, compare timestamped fake DDP frames against baseline per pixel, contiguous region and whole output. Log luminance changes, saturated-red reversals, simultaneous lit area, durations and repetitions per sliding second. Include rapid cuts with sustained vocal, repeated and alternating hits, Mirror, grades, strobe overlap, fades, delays, Stop and takeover. Investigate increases, especially Fast's larger drop and Sweep's exposed edges. Resolve unexplained bursts before viewing. Screen limits give no room safety guarantee. Actual light measurement would require optical instrumentation.
- **Integration.** Compare frame budget, skipped frames, event lag and status size with zero and three viewers under the same load. Reject new frame overruns, test lag or blocking I/O on the rendering and packet paths. Obtain real phone, Safari and screen reader results separately.
- **By eye.** First establish today's baseline. Judge Fast, Slow, spotlight and the first returning beat under normal settings. For 4 compare the same palette both ways from playing distance. Can someone spot the duet without instructions, and can they still read a melody? Keep Band optional even if it wins.

## Influences and alternatives

**Read.** [Pathway's blackout](https://pathway-support.acuitybrands.com/pathway-site-storage/cognito/Cognito_Hardware/Grand_Master_and_Dead_Blackout_Buttons.htm) illustrates an output override that retains underlying levels. [YARG's interpreter](https://github.com/YARC-Official/YARG/blob/8e5c4a81f4ed80ae4360605017d71273584e7c86/Assets/Script/Integration/StageKit/StageKitInterpreter.cs#L37) maps all three variants to [lights out](https://github.com/YARC-Official/YARG/blob/8e5c4a81f4ed80ae4360605017d71273584e7c86/Assets/Script/Integration/StageKit/StageKitLighting.Cues.cs#L654). Preserve the bridge's intentional spotlight exception. [ETC Highlight](https://www.etcconnect.com/webdocs/Controls/HOG/HTML/en/sect-highlight_lowlight.htm) steps through fixtures. Borrow the sequence while retaining the user's brightness. [YARG chart inputs](https://github.com/YARC-Official/YARG/blob/8e5c4a81f4ed80ae4360605017d71273584e7c86/Assets/Script/Integration/Data%20Stream/DataStreamGameplayMonitor.cs#L91) and [YALCY channel holds](https://github.com/YARC-Official/YALCY/blob/402e3be99f36b65bd6aea471c32c7506e41439bc/YALCY/Integrations/DMX/DmxTalker.cs#L665) support keeping independent parts. Those code snapshots date to November 2 and October 30, 2026.

| Also considered | Why leave it out |
|---|---|
| Add a pulse to the smooth cues | Await Beat check feedback. A new pulse would change every song using them. |
| Always light missed hits or follow the nearest beam | The first erases intentional gaps. The second loses the fixed positions. |
| Save and recall whole looks with undo | Attractive for a host. Needs scope, concurrent-edit and restoration rules. One reversible switch tests demand first. |
| First-run wizard and automatic alignment | The bridge cannot observe the speaker or light arrival. Establish where a real host gets stuck first. |
| Panic blackout from every view | Adds another owner that can leave a show dark after disconnect. Fix existing exits first. |
| Low-flash preset | Valuable, but needs measured optical behavior across all cues and overrides before making a protective claim. |
| Spectator score or streaming overlay | No reliable hit accuracy here. A new viewer surface also enlarges the flash review. |
| MQTT relay or another lighting output | No identified subscriber. A broker or another fixture adds setup and a failure path. |
| Spatial canvas | Wait for the hardware and a physical layout. |
| Controller drift, latency tuning or a renderer rewrite | Need fresh field evidence or a measured bottleneck. Keep this change local and replayable. |
