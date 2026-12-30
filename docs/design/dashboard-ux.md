# Stage Kit Bridge · Dashboard design

**Open on Stage.** A player should be able to glance at a phone and say “Playing, Warm Automatic, sending” or “Signal lost, still holding Warm Automatic.” Put the outgoing strip sample and brightness within reach. Move test starts, power and calibration out of the traffic of a song. In the second push, **Inspect timing** lets the operator stop and examine the last eight seconds on screen while the lights keep running.

**Keep the screen live by default.** The outgoing strip and expanded layers update at about 10 Hz. The pod replays the ordered mask changes, including steps between samples. Verify [flash protection](#accessibility-and-motion) before enabling this behavior in the redesigned page. Mark beats on the dashboard only. Preserve the smooth cues, the 0 ms output delay default and saved adjustments.

The [plan and API](next-two-pushes.md) define what ships together. Jump to [state rules](#rendering-contract), [Stage and Health](#stage-and-health), [Look](#look), [Check](#check), [timing](#timing-inspection) or [acceptance](#acceptance). **Measured** means a synthetic exercise, **read** means existing behavior inspected in source, and the rest specifies the intended implementation. Screen sizes are design targets. No operator study or physical light validation is implied.

## Why this layout

**Measured in Chromium, synthetic playback.** At 390 × 844 the old strip heading started at y=827, Stage Kit at 1041, Controls at 1751 and Test Patterns at 3804. At 1440 × 900 the controls still started at 1117. These heights varied with alerts, log length and status values. The phone page was 4,316–4,349 px long. On an idle first load the page showed Disconnected, 120 BPM, 0% and a camera despite no sender. At 390 wide during playback all seven layer canvases were 722 px wide inside a 366 px row. Removing the automatic flex minimum in the browser brought each to 286 px and document width from 814 to 390. An overflow test must **paint layers first**.

**Working assumptions to test**

| Person and moment | Question or task | Costliest mistake | Success target |
|---|---|---|---|
| Player with one free hand, phone in a dim room | Is the game paused, is the input gone, or did this tab disconnect? Dim the room. | Acting on a frozen last frame | Name both input and output in two seconds. Open brightness in one tap. |
| Host during a party, phone on a stand or shared tablet | Leave a readable view up, spot trouble without reading counters | Accidentally starting a test or cutting power | No write by scrolling, opening a view or touching the preview. One action from a problem to its explanation. |
| Operator before or after play, laptop or tablet | Check a look, explain a chase, locate a missing signal | Mistaking the logical pod, a sampled frame or a cached probe for physical output | Reach a controlled test without hunting, stop from any view, identify which signal a timing mark represents. |

Stage is watchable by default. It has **no direct light-changing gesture** except stopping an already running override. Opening Look is deliberate. This is protection against stray touches, with the same trusted-network access as the rest of the page. Anyone who can reach it can still use the controls. No guest permission model.

## Navigation and reading order

One document, one status stream. Use ordinary fragment links with `aria-current="page"`, landmarks, a skip link and one visible main view. Keep the URL paths `/` and `/index.html`. Fragments never go to the server. Unknown fragments land on Stage. Phone navigation is a bottom row with safe-area padding and reserved document space. Desktop puts the same four labels in the header. At compact heights or enlarged text put the row in flow before main. Do not hide focused content under fixed UI.

```text
Stage Kit Bridge       Stage   Look   Check   Health       [No alerts]
[If present, Stop test / End flash, or a stream warning]
[Highest priority current problem and +N → Health]
Stage
  YARG / Gameplay         Bridge output       [Brightness 92% →]
  Playing                 Sending DDP          Party
  Lighting cue · Warm Automatic [HELD]          [Hide visuals]
  Outgoing strip sample                         Output delay
  Section      Tempo      Star power           Spotlight
  Stage Kit · logical pod / strobe / fog        Signal path
  Raw zones, layer samples                      Packet → render → send → WLED
  Timing (push 2) → Inspect timing              Recent activity
Look       Brightness and palette → Effects → Venue response → Idle look
Check      Test patterns → Beat check (push 2) → Alignment → Output and power
Health     Current problems → Signal path → Recent episodes → Build
```

Keep the first two answers adjacent on a phone. In compact layouts move the brightness and palette link to its own row just below the state, ahead of the strip. Keep Section, Tempo and Star power together under the strip. Move Spotlight into Signal details and stack the pod next. Keep a compact setting summary on other views. A start or end of play **never moves the operator to another view**. A persistent override strip is the exception to quiet chrome. Show separate stops if a legacy client activates both overrides.

- Selecting the brightness summary opens Look at **Brightness**, focuses the named control and keeps the outgoing strip visible. **Back to Stage** and browser Back return to the source and restore focus and scroll. Changing view by link focuses the new heading. No auto-focus on stream changes. When a focused transient Stop disappears, focus the nearby end message.
- **Health** opens the current issue when invoked from an alert. **Check** opens with the start conditions explained. Menus and disclosures retain expansion for this tab. Keep previews, histories and drafts in memory only. A reload starts clean. A confirmation dialog starts on **Cancel**, traps focus, closes on Escape or Cancel, and returns focus to its opener. Revalidate eligibility on confirm. Closing a dialog never reverts a previously confirmed action.
- **Inspect timing** opens a read-only copy of the visible recent interval. **Back to Stage** returns to the current view without replay and preserves the visual preference. A timestamped **Frozen** label belongs to history alone. Stream warnings, override stops and the top line stay current. No gesture on history changes the lights.

## Rendering contract

Render from one normalized view model per snapshot. Separate four questions. Can the page hear the bridge? What does the latest accepted packet say? What is the bridge sending? What does the power manager believe? The first controls trust in all the others. All rules below are proposals unless called out as read.

| Priority for the main line | Headline and context | Keep or clear |
|---|---|---|
| No valid snapshot yet | **Connecting…** · Waiting for bridge status | No placeholder tempo, assumed health or enabled writes. |
| Event stream error, invalid frame or 3 s without valid status | **Reconnecting…** · Bridge status unavailable | Clear every live claim, including HELD, health, output, timers, canvas, masks and animation queue. Keep marked history and unsent drafts. Never say Signal lost here. |
| `test` | **Test mode** · pattern name, **Stop test** | Show test tempo as such. If also connected say “YARG is taking over”. Never show synthetic play as game input. |
| `waiting` | **Waiting for YARG** · No packets yet | Show actual idle/off or other output. Offer **Check**. No red fault just for waiting. |
| `signal_lost` | **Signal lost** · Last packet 3 s ago | Clear song context immediately. Independently show the diagnostic cue with **HELD** only while `cue_held` is true. After release show “No cue”. |
| `unknown` | **State unavailable** · Receiving packets | Show a trusted scene if provided. For unknown layout show version in Health. No song claims or invitation to start a test. |
| `menu`, `score`, `calibration` | **Menu**, **Score**, **Calibration** · YARG | No song facts. Distinguish the sender scene from the bridge's **Calibration flash** override. Connected still locks tests. |
| `playing`, `paused` | **Playing** or **Paused** · Gameplay / Practice | Show packet details, even when paused. A paused sender can still have active output. Stop advancing the beat display on pause. |
| Older snapshot, object absent | **Test mode**, **Connected** or **Disconnected** · Limited status | Keep legacy diagnostics. Suppress song details when disconnected or testing. No new state inference. An incompatible object gives State unavailable. |

Use `game_state` as specified in [W4](next-two-pushes.md#w4-contract). Always recompute dependent text, visibility and accessibility names even if the cue string is unchanged. An absent or invalid optional block clears its own previous paint. A structurally invalid envelope or invalid JSON invalidates the stream view. A valid legacy envelope includes boolean `connected` and `test_active`. A future schema does not enable writes by default.

- **Input.** Use sender scene, section, positive packet BPM and star power only within their defined scope. Section is the last Verse or Chorus tag. Show it separately from the lighting cue. Format `active_count` as “1 active” or “2 active”, show the fullest charge separately, and use “—” for unavailable. Zero is meaningful. Spell out spotlight and singalong independently in instrument order. Show unknown mask bits as “Other” in details. No player names or title, timecode, progress bar or predicted next cue.
- **Lighting cue.** In a song use the packet name, title-cased with separators replaced. Show “—” for null. Use “No cue” for a diagnostic `cue_id` of 32. An independent engine cue belongs under **Bridge cue** for a test, a non-song scene, a mismatch or a hold. Never pass it off as game state. Show AUTO and venue only from fresh, supported song diagnostics. Gate camera and directed flag on v3 or later. Camera priority is from the last subject change. A missing field is unknown. Interface colors never depend on these flags.
- **Output.** `output_live` means an attempted send on the last render, guarded for renderer failure. Read `render.alive`, `fatal_error`, the send-error delta and open episodes too. Prefer “Renderer stopped” or “Send errors” over quiet “Sending DDP”. If false, say “No DDP” and report **Idle look** or **Power off** only when mode supports it. Otherwise “Output starting or stopped”. Unknown reads “Output unavailable”. Show the cached mode and reachability separately, e.g. “Live · cached”, “No reply yet or probe failed”, “No controller data”. A false initial probe cannot locate a fault. Never promise LED delivery. Keep intentional black under a live cue distinct from no frame.
- **Stream.** One resettable three-second deadline from valid receipt, independent of packet age. First error clears live UI immediately. Allow native EventSource retry while connecting. If silent past the deadline, or closed, close the old source and replace once with capped backoff (1, 2, 4, 8 s). Invalidate old callbacks by generation. Do not create competing timers. Clear the pending retry on success. An open socket alone never restores status. On page hide stop painting, invalidate the generation and close the subscription. On return request a fresh stream, discard queued animations and mark any timing gap. On permanent refusal retain **Retry**. Never replay writes on reconnect.

## Visual system

**Operate** is the default. The strip and pod supply the changing color. Keep surrounding surfaces stable in a dark room. Timing inspection uses the same scale with more space for reading. Use local fonts and line icons with text. No downloads or color sampled from the song for chrome.

| Token group | Value and use |
|---|---|
| Canvas / panel / raised | `#0d1012` / `#15191c` / `#20262a`. Fine rules `#343c40` for grouping. Strong edges `#829096` where a boundary conveys control state. |
| Type | Main `#f4f6f1`, secondary `#aeb9bf`. System sans for labels and a tight bold display face from the same local stack. System monospace, tabular digits for measurements. |
| Action and status | Citron `#d0f86f` for selected, primary action and play. Dark ink on filled actions. Amber `#ffca78` for held, warning or pause, coral `#ff9288` for failures. Pair with words and shape. |
| Rhythm | 4 px unit, 8/12/16/24/32 gaps. Corners 8 px on controls and 16 px on grouped panels. 44 × 44 CSS px minimum target, 48 for Stop. A 3 px citron outline with 3 px offset marks keyboard focus. |
| Scale | State 44–76 px, cue 24–36, section titles 18–22, body 16, supporting labels 13–14. Use rem and wrapping. Uppercase only for short instrument labels. |
| Grid | Center up to 1200 px. Above 820 px use two panels about 1.6:1 with the pod to the right of the strip. At 640–820 stack panels, use two columns for the signal path and wrap navigation above the state. Below 640 use 16 px gutters and one column, compact fact pairs. At 320 keep critical status ahead of detail. |
| Motion | Local button feedback within 100 ms, 120 ms color change at most. No flashing chrome, sweeping page transitions or beat-synced text. Show pending state immediately. Reduced motion uses static samples. |

Use `minmax(0,1fr)` for fluid tracks, `min-inline-size:0` on children including the canvases, and explicit CSS widths independent of backing pixel dimensions. Wrap long cues on words, allow identifiers to break anywhere and keep units with values. Avoid hiding document overflow to pass tests. At 200% text and 400% browser zoom, switch layout when the remaining space requires it. Never clip a warning or a Stop.

## States by component

| Component | Empty | Loading | Error and recovery | Partial data | Overflow |
|---|---|---|---|---|---|
| State and navigation | Waiting is normal | Connecting, read only | Reconnecting, then Retry | Legacy copy above | Stack facts, never ellipsize state |
| Alert and Health | No open alerts, or “Detection off” | No health claim | “Checks incomplete” for detector errors, Retry for history | Preserve known open issues, label missing history | Highest severity first, “+N more”, wrap all in detail |
| Strip and layers | Inactive outline and reason when unsent | “Waiting for sample” | Clear stale frame, automatic retry next snapshot | Keep strip if layers absent, clear old rows | Fluid width, labels outside canvas |
| Pod and song facts | Inactive outline, — | No fake beat | Reset buffered changes | Static masks if history missing | Stack under pod, expand raw bits |
| Look | No settings → unavailable | Controls disabled until populated | Retain draft, show current value, explicit Retry | Disable only missing controls | Stack label, readout, input |
| Idle editor | Unlisted ID shown verbatim | Loading choices | “Choices unavailable” · Retry | Keep current IDs, patch unaffected fields | Native select, selected text wraps beside it |
| Check and power | Explain eligibility | Show pending action | Surface refusal and next action | No power actions without a manager | Sticky stop while room permits, otherwise first item and repeated near action |
| Activity and timing | “Listening for changes” | Show how much history exists | Break at gaps, keep frozen copy labeled | No marks for unavailable channels | Bounded view and equivalent keyboard list |
| Confirmation | Closed until requested | Pending blocks duplicate | Keep form and failure reason | Invalidate on state change | Scroll body, keep Cancel reachable |

Closed dialogs have no separate empty payload. Local navigation works during outages. A stale view disables all remote commands, including unconfirmed stops. State the consequence explicitly, e.g. “Status unavailable. Test may still be running.” Never imply a browser action stopped output.


## Stage and Health

**Stage answers “what is happening now?”** Put the outgoing colors in a long, contiguous band with a subtle position ruler and no decorative glow over the pixels. Give the logical pod a square footprint with a fixed orientation. On wide screens place the cue, strip and facts in the wider left panel, pod at right, path across the width below. On small screens the pod shares its row with strobe and fog text. The path is a two-by-two grid below it.

| Surface | Data and behavior |
|---|---|
| Outgoing sample | Use `preview.source`, `cells` and `strip`. Validate the flat array of `cells × 3` RGB bytes. Live is a downsample of the composed strip after overrides and output delay. Keep the positions in send order, with no second direction reversal, palette recoloring or local brightness multiplication. Label delay in ms. An all-zero live sample reads “Outgoing sample · black”. Idle reads “Idle mode · no DDP”. Off reads “Power off · no DDP”. Suppress on ambiguous source, renderer failure or absent send. |
| Signal details | Show song context, fullest meter, camera, venue, AUTO and raw zone rows in red, green, blue, yellow order, bit 0 first with bit numbers. Use current palette colors for those rows. Give binary masks separately in conventional high-bit-first order. Keep the old `beat_phase` and `bar_beat` as optional engine diagnostics only, for fresh playing input. No assumed bar length. |
| Effect layers | Expand below the raw rows. Wash, motion, sparkle, flash, bonus, note and vocal each get a label, presence/level text and a narrow band from `preview.layers`. These are intermediate contributions and can lead the outgoing sample. Map `active: false` with empty `rgb` to Inactive. A missing row is Unavailable. Clear all on empty layers, including calibration. |
| Stage Kit | Render an SVG from four logical 8-bit masks, bit 0 at the start of each ring, clockwise. Reuse [current coordinates](../../status_server.py) including the inner blue diamond, green pairs, outer yellow positions at 45° intervals from the top and red offset 22.5°. Fixed pod colors, ring plus filled center for on. Show `stagekit.fog` and `strobe_hz` as text. The masks can differ from output even during normal play. Label them “Logical pattern · buffered 200 ms”. |
| Activity | Tab-local, newest 200 changes to state, cue, strobe, test, output or alerts. Label receipt time and sampling limits. Add counted beats from push 2 with a filter. Show gaps and restarts. When expanded, hold the reader's place and offer “Show 4 new” instead of scrolling or announcing every row. |

**Read and preserve.** The [renderer](../../main.py) samples only with subscribers and at least 90 ms between captures. The page receives snapshots about every 100 ms. The pod gets one second of mask changes as `[t_ms,r,g,b,y]` in `stagekit.events`. Maintain the minimum of local receipt time minus `stagekit.now_ms`, allowing the previous estimate to rise 1 ms per update. Draw from a queue against this offset plus 200 ms, using animation frames. Process every change in order, including chases faster than SSE. Apply the [motion rules](#accessibility-and-motion) at display time. Feed the raw grid from the same masks. With no history use `zones_raw` as a static reading. Reset on stream invalidation, clock rollback or a missed window. Start with current masks after a gap and discard pre-gap events. Never rush through old changes to catch up.

**Health answers “where did it go wrong?”** Open at the highest current problem. Distinguish immediate renderer failure, then open alerts, warnings and information. Keep severity, source, plain-language summary, when it began, last known observation and the next check together. A cleared event retains its end time in history. Do not manufacture a resolution on disconnection. No dismiss button for active conditions.

| Path | Summary on Stage | Detail and useful next action |
|---|---|---|
| YARG | Packets/s and state | Two-second rate, total packets, last age, datagram version, scene and stuck inputs. For “Waiting” check sender data streaming. For “State unavailable” check version and completeness. |
| Renderer | Target FPS or stopped | Show alive, fatal error, restarts, frame budget, average/max work and gaps, counts rendered, skipped, stalled and idle. For growing gaps compare work with budget. Do not infer achieved FPS from the target. |
| DDP | Sending, no DDP or send errors | Use `ddp_frames_sent` for attempts and `render.ddp` for reported errors and timing. Before the first successful timing sample those stats can be all zeros even on errors. Say “No send timing yet”. Show new errors separately from cumulative totals. Reset deltas on counter rollback. If errors rise, check the output path. |
| WLED | Cached mode and reply status | Read `wled_power`, including available Wi-Fi quality, grace, idle elapsed, timeout, remaining and realtime timeout. Mark disabled timers. If there is no reply, check power and connection. Leave device operations to the operator. |

Use `anomalies.open`, `today`, `recent`, `song`, `errors` and `seq` from the same stream. Label `song` as a Gameplay session. A gap can split one song. Surface check failures even with no open issue. When detection is absent show “Detection unavailable” unless confirmed off. The summary keeps up to 15 recent items. **More history** reads `GET /api/anomalies?since=0` on demand, up to 500 retained events, then refreshes from the greatest sequence. Deduplicate, bound the local copy and restart on rollback. A 404 here indicates detection off on the current server. End with `version.label` and expandable build fields. Refresh identity on reconnect. Render remote strings as text, including log messages. No capture management or automatic extra probes.

## Look

**Dim the room.** From Stage tap **Brightness 92% · Party**. Put the outgoing sample, its state label, **Hide visuals**, exact brightness and adjustment in the first panel. Share visual preferences and protection with Stage. Dragging updates the proposed percentage immediately. Release to apply once, even if both pointer and change events fire. Cancel restores the current value. Use a native 0–255 range with a step of 1, Home/End and accessible value text such as “92%, 235 of 255”. The large − and + buttons move by 13, clamped. Group repeated keyboard changes through keyup, commit a native assistive change without requiring pointer events. Keep focus and the thumb in place through every reply. Zero sets live brightness to its minimum. Power and idle brightness are separate.

**Choose the look.** Put named palette buttons with four swatches and a selected check below brightness. Activating one applies it. Use `settings.palettes` for available keys and labels, `colors` for active colors. Generate inactive swatches from [the same palette registry](../../settings.py) at page assembly, safely encoded, with a text fallback. Keep names visible without hover. Do not fetch or generate samples for every option. Expose **Changes affect the live look** before the first edit.

| Group | Controls | Feedback |
|---|---|---|
| Color and motion | Palette strictness and blur amount as 0–100% controls over `0..1`, Blur and Mirror toggles | Explain strictness as influence on accents and gradients. When blur is off retain its amount and disable that adjustment. |
| Accents | Note Accents, Vocal Ribbon, Performer Highlight, Post-Processing Grade, Camera Cuts | Build from `effect_toggles` labels and descriptions and `effects` booleans. Never start calibration from this list. |
| Venue response | `venue_intensity` and `section_intensity` as percentages, Venue Chase Density toggle | Venue affects sparkle. Section affects hue and energy. Density changes on the next cue. Preserve the unchecked default. |
| Idle look | `idle.mode` preset / black / off, grace 0–300 s. For preset show effect and palette, RGB color with numeric alternative, independent brightness, speed and intensity (bytes). | “Runs on WLED after the input gap.” Black stays powered, Off skips the preset. Grace differs from the later idle power timeout. Show current device mode, no imagined idle preview. |

The first two columns on desktop are quick adjustments and detailed settings. On phones stack them with named disclosures. Keep inactive preset values when changing mode. Load **cached** effect and palette choices once on opening Idle look from `GET /api/wled`. Use the array index as ID, keep unavailable current IDs visible, and never substitute the first item on failure. Validate byte IDs. Offer Retry for missing choices. Explain that a new preset takes effect at the next idle handoff. Allow for the controller's realtime timeout before the idle look is visible.

### Feedback for every write

**Read.** The [current handlers](../../status_server.py) can clamp, ignore or partially apply values. Power work is deferred. Settings can take effect even when a disk save fails. HTTP success alone cannot establish persistence, renderer use or physical output.

1. Keep three values per field where needed, the latest snapshot, the local draft and the submitted value. No initialization writes. Preserve local focus, selection, expansion and draft while other fields update. Use stable keyed elements. Show **Applying…** immediately. Mark quick choices pending independently of the confirmed choice.
2. Validate finite values and known keys. Send same-origin JSON to `POST /api/settings`, one changed setting at a time, e.g. `{"brightness":184}`, `{"effects":{"blur":false}}` or `{"idle":{"speed":40}}`. Use one in-flight setting request and keep only the newest intent per field. Never send a whole snapshot back. Prioritize explicit stop actions over ordinary edits. Do not queue a start, power change or retry behind another action.
3. Check HTTP success **and** a parsed `{"status":"ok","message":"…"}`. For settings, require a matching field on a subsequent valid status within 3 s. **Applied** means observed in memory. Show the canonical value. For an accepted test or power change wait for the corresponding observed state, e.g. **Power requested** then **Mode · Off (cached)**. Allow a pending message if the change has no observable effect yet.
4. On a 5 s request timeout, rejection, malformed reply or mismatched confirmation, show the draft beside **Current** and **Could not confirm**. Retain the failure near the edit when navigating. For 400 show the reason, 403 explain refusal, 409 explain sender or override conflict. No automatic retry. For a competing edit offer **Use current** or explicit **Retry** of the single draft against fresh status. Use per-intent IDs and stream generation to ignore late replies. On disconnect cancel unsent work, mark outstanding effects uncertain and reconcile on fresh data. Leaving a page cannot undo a POST.

## Check

Lead with eligibility, then pattern and tempo. Put alignment and power in separate panels. Show what an action will do before it can change the room. Do not combine a test, strobe, calibration and power into a single action.

| Task | Gesture and request | Guard and exit |
|---|---|---|
| Test pattern | Choose from the existing pattern grid in a labeled picker. Set test tempo 60–240 BPM. **Start test** sends `POST /api/test` with `action: pattern`, the pattern key and BPM. While active, tempo uses `action: bpm`. | Every fresh sender locks test changes, even Menu, Practice or pause. New patterns can wake lights. Restarting a pattern restarts 10 minutes. Changing tempo does not. **Stop test** sends `action: stop` immediately. The server allows Stop during takeover. |
| Strobe | Off / Slow / Medium / Fast / Fastest. Require an active ordinary test and a confirmation naming the flashing effect for non-off. Send `action: strobe` and `level`. | Keep **Strobe off** immediately available when eligible, including for a standalone legacy strobe. Never present a sender's strobe as locally stoppable. Starting another pattern resets strobe. |
| Beat check, push 2 | **Start beat check** sends `action: beat_check` only when advertised. Show **Starting…** then cue and beat n of 24 at 120 BPM. | Require no fresh sender, ordinary test or flash. Explain the possible wake-up and the 12-second sequence. Keep Stop in view. No tempo edits or replay loop. See [schedule and handover](next-two-pushes.md#a-repeatable-check-with-an-end). |
| Alignment | Cue fade `cue_fade_ms` and Output delay `output_delay_ms`. Read the respective maxima from settings, currently 1000 and 500 ms. Offer 5 ms adjustments and exact integer input. | Explain fast cues snap, slow cues use 250 ms. Default to 0 ms, which bypasses delay. Preserve saved values, including non-step values. Delay only makes output later. Never apply a trim from the 200 ms pod buffer, preview age or beat check. |
| Calibration flash | Only offer start during fresh playing input with no other override. Confirm “Replace the show with white flashes on counted beats?” Send `effects.calibration` through settings. | Explain 60 ms at current brightness per counted beat. Nonpersistent, normally ends after 10 minutes of renderer operation. Keep **End flash** on all views while active even after pause or loss of input. Never rely on a local countdown as proof of ending. |
| Output and power | FPS from `fps_options`, direction Normal / Reverse. Separately confirm named On or Off through `POST /api/power` with explicit `action`. | Disable without a manager. Explain On can enter idle and new input can restore output after Off. Never call this a blackout latch. |

Keep all 21 current pattern choices. The additional `blackout_spotlight` key can remain API-only. The test API accepts 30–400 BPM. Show out-of-picker values from other clients without silently clamping them on load. For ordinary tests, show the active pattern and test tempo independently of the next selection. Report end reasons once per transition, e.g. “Test stopped · YARG is sending”, “Test ended · 10-minute limit”, “Beat check complete” or “Output unavailable”. A failed Stop stays visible with a retry path. A test ending cannot dismiss an independent calibration warning.

## Timing inspection

**Push 2 adds one line to the pod and one link.** Counted beats appear on screen only. Warm Automatic, Cool Automatic and Sweep already follow the tempo. Keep their speed curves and brightness unchanged. Keep the beat indication small and spatial. Add a mark to a short rail for each counted beat, tall for Measure, short for Strong. Let older marks move left one slot, with no flash or simulated pulse. Label **Last counted beat** with kind and age. Keep the sender's BPM next to Tempo even when beats are missing. For a pause freeze the prior marks and label **Paused**. For loss, testing or a source change clear live game marks. Distinguish local test marks. Never extrapolate beats from slider BPM, phase or elapsed time. Do not draw four slots as a claim about meter.

**Inspect timing** opens the last available eight seconds in this tab. The heading says **Frozen · Only this view is frozen. The bridge keeps running.** Default to the newest observation. Keep the still-live top status visually separate. If the stream has just started, show “2.4 s collected” and the available window. Do not pad with fake black frames. Allow the full page to scroll vertically, with no inner panning requirement.

| Lane | Encoding | Selected readout |
|---|---|---|
| Time | Relative seconds from the left edge, sparse ticks, first and last labels anchored inward | Cursor time from start of this view, never song time |
| Cue | Segments labeled by cue, compact A/B key with expanded names below when cramped | Cue in effect or “Unknown at this point” |
| Beat | Tall Measure and short Strong marks, synchronized to the buffered pod for live display | Last accepted kind and time |
| Next | Separate diamonds even between beats | Last accepted Next and time |
| Masks | Thin ticks on logical mask changes | Time and values of most recent change |
| Strip | Time left to right, first cell at top, last at bottom. Hatch missing columns. | Horizontal outgoing sample with **its own timestamp** and cell values available as text |

- Use the [timing feed](next-two-pushes.md#count-what-the-engine-accepted) and `stagekit.events`. Compare event sequences within a segment and mask stamps with ordered values. Keep a predecessor for each state only across continuous coverage. Trim to eight seconds and cap at 1,024 event records plus the preceding state. Indicate truncation. Insert a labeled break at source changes, missing windows, restarts and stream invalidation. Do not carry a cue, mask or beat through a gap. Without the new fields, omit the inspector and keep the existing pod.
- Use 80 display columns of 100 ms. Store at most one real sample per column, the latest stamp in that bin, up to 60 cells each (14,400 RGB bytes plus timestamps and metadata). Distinguish repeated delivery from a new identical sample. Use the latest retained sample **at or before** the cursor, show its true stamp, and show “No sample” across gaps or if older than 200 ms. A tap selects that column. Use a native time range with arrow, Home and End keys and **Previous event** / **Next event** as alternatives to dragging. Preserve millisecond precision for event stops even when marks share a pixel. Combine exact ties in sequence order. If a step button becomes unavailable, focus the range. Expand **How to read this · Event list** for names, numeric times and all marks in order.
- Freeze one copy while live collection continues within the same bounds. Never animate the frozen chart. Discard the copy on exit. **Back to Stage** returns focus to **Inspect timing**. History is local to this tab, with no recording, new controller reads or seek operation.

**Worked example from synthetic replay.** At 3.50 s the readout is **Strong + Mask change**. The last Next was at 1.75 s. The text can say “The masks changed without a new Next. A tempo fallback is possible.” Step once to 3.75 for **Next accepted**, again to 3.76 for **Mask change**. Both use the outgoing sample at 3.70. Warm Automatic begins at 4.00. The strip then glides between logical steps. This separates three observable times without claiming the 10 ms difference measures physical delay.

## Accessibility and motion

Aim for [WCAG 2.2 AA](https://www.w3.org/TR/WCAG22/), including keyboard operation, visible unobscured focus, zoom, contrast, status messages and alternatives to dragging. The 44 px target is a design choice. Calculated against the raised surface, main text exceeds 14:1, secondary exceeds 7.6:1, and the strong edge exceeds 4.6:1. Check actual rendered combinations, hover states, forced colors and focus rings separately. Use a dark inner ring on selected citron controls.

- Use real headings, labels, links, buttons, native ranges and checkboxes. Preserve a logical DOM order across breakpoints. Place the name and unit beside every numeric field. Use text or shape for selection, held state, problem severity and event type. Give diagrams accessible names plus expandable textual readings. Exclude decoration from the accessibility tree.
- Announce a state change or action result once in a small polite live region. Reserve assertive alerts for failures requiring immediate attention. Never announce packet rate, beat ticks, sample values, an entire changing card or each received snapshot. Maintain a visible, persistent message for each unresolved failure.

### Live previews and controls

- Keep ordinary samples live in Stage and Look. Paint the newest strip and visible layers on each fresh snapshot, about 10 times per second. The logical pod follows its own 200 ms buffer. Its ordered changes keep fast chases readable. A slower blanket refresh would hide short accents and make a glide look like a series of jumps.
- **Hide visuals** is the shared [pause control](https://www.w3.org/WAI/WCAG22/Understanding/pause-stop-hide.html) beside the Stage cue and the Look sample. It removes the moving samples, layers, pod, zone grid and beat rail from view and from the accessibility tree. Leave a neutral outline with “Visuals hidden”. Keep status, warnings, controls and bounded history current. **Show visuals** returns directly to the latest eligible reading. Preserve this tab’s choice across navigation and reconnection. Never change room output.
- Honor `prefers-reduced-motion: reduce` before first paint and on changes. Use **Static sample** and **Refresh sample** for a single still, with no automatic replay. Clear invalid readings immediately. An explicit Hide persists even if the preference changes. Follow [page visibility](https://developer.mozilla.org/en-US/docs/Web/API/Page_Visibility_API) for stream and paint suspension. The frozen inspector remains available by deliberate selection.

### Flash protection

A [flash is a pair of opposing transitions](https://www.w3.org/WAI/WCAG22/Techniques/general/G19). Ten updates in a second could display five flashes if black and white alternate. Hide and reduced motion serve the viewer, but neither prevents exposure before the first interaction. Use the following display rules even when no strobe is reported.

1. Show strobe rate and calibration as steady text. Suppress the animated previews during either, including the delayed tail. Never reproduce a strobe lamp, full-panel color change, beat pulse or screen flash. Keep the pod’s changing areas confined to the small indicators.
2. Check proposed screen changes **before painting**, including Look, raw zones, the beat rail and rapid inspector scrubbing. Keep a rolling second of display times per cell or indicator. Use the [WCAG definitions](https://www.w3.org/WAI/WCAG22/Understanding/three-flashes-or-below-threshold.html) for general and saturated-red transitions. Count a smooth ramp once in each direction, measuring cumulative change from the last extreme. Before a sixth qualifying transition, sum the affected area across all visible moving surfaces within any 341 × 256 CSS px window. At **10,912 square CSS pixels** (half the 21,824 limit), replace the previews with a stable neutral outline and **Rapid changes · preview hidden**. Reserve that transition for the replacement. Use rendered bounds at the current size and zoom, counting unknown geometry as over the limit. This combines small simultaneous changes while allowing narrow chases and gradients to remain visible. Counting each step of a smooth rise or suppressing an entire display for one small cell hides ordinary cues.
3. Keep processing data. Suppress automatic painting until the trigger has cleared and a full second of eligible input has passed. Check candidate changes while suppressed so repeated bursts cannot cycle the placeholder. Resume at the newest sample only. Never reset protection through a view change, a manual refresh or Show visuals. If protection cannot run, use text and the event list. No bypass.
4. **Verify the whole rendered page first.** Separate small changes can combine. A per-cell guard alone does not prove compliance. Require the [browser checks below](#acceptance) before accepting live motion in push 1 and repeat with the new elements in push 2. A failed or missing result blocks acceptance. Keep the affected preview static in development until corrected and verified. All these rules apply only to the screen.

## Acceptance

**Measured using self-contained prototypes and synthetic data in headless Chromium.** At 390 × 844, brightness started at y=159, the strip at about 307 and the pod occupied 593–727 above navigation at 775. At 375 × 812 the pod cleared navigation at 743. At 320 × 568 the pod requires scrolling. This is acceptable if status, brightness and the strip remain easy to reach. Six left-arrow steps retained focus through the simulated update and took brightness from 92% to 90%. The failure example preserved a draft with Retry and Use current.

**Motion controls verified at 390 × 844.** Hide on Stage hid both strip views and the pod. Show in Look restored both views. The simulated **Rapid changes** state hid previews while “Sending DDP” stayed visible. With reduced motion a palette edit left the still unchanged until Refresh. Document width stayed 390 px throughout. The mockup shows still frames and simulates suppression. It does not run the live protection algorithm.

The frozen view fit the chart, controls and selected reading within 900 px at desktop width. The two event steps above worked and a click three quarters across selected Warm Automatic. At 320 × 568 with doubled root text the final left column and time fit on one line each, with a 152 px chart and document width 320. At 390 × 844 the chart measured 266 px. Scans of the exercised views found no horizontal overflow, sub-44 px visible controls or external requests. These checks cover layouts and simulated interactions. They do not establish hardware behavior, assistive technology support, cross-browser compatibility or live motion safety.

**Require on the integrated page**

| Check | Pass condition |
|---|---|
| Script harness | Feed real tracker snapshots and deterministic timers through the [strict Node tests](../../tests/test_dashboard_js.py). Exercise all state rows, missing and legacy data, unchanged cue transitions, 2.999/3.000 s, reentry, rejected edits and timeouts. One subscription, bounded histories, no dangling callbacks. |
| Layout | At 320 × 568, 375 × 812, 390 × 844, 768 × 1024 and 1440 × 900, test idle → live → idle, all seven layers painted, long cue, problem banner and both stops. Repeat with doubled text, landscape, keyboard open and desktop 400% zoom. No sideways page scroll, clipped text or hidden focus. Verify the [flex automatic minimum](https://www.w3.org/TR/css-flexbox/#min-size-auto) fix on the populated canvases. |
| Input | Keyboard only and touch, then a screen reader. Change brightness repeatedly while snapshots arrive. Open a dialog, change eligibility from another tab, Escape and return. Lose the response after the server applies an edit. No duplicated request, missing draft, focus loss or false success. |
| Normal motion | In Chromium and WebKit, feed 30 distinct, low-contrast samples at 100 ms intervals. Require 30 ordered strip paints in Stage and Look separately, and the same cadence on expanded layers. Replay all 36 steps of an eight-position single-light chase at 12 Hz with 10 Hz snapshot delivery and 0–40 ms jitter. No reversal, skips or unnecessary suppression. |
| Viewer controls and stream | Hide in Stage, verify Look, return, reconnect and show. Test reduced motion before load and while running, manual refresh, background/resume, slow delivery, renderer restart, disabled detection and every output mode. Check stable focus, no catch-up paints and no writes from visual controls. |
| Flash protection | In automated offscreen runs analyze the **combined rendered viewport** with a [flash analysis tool](https://www.w3.org/WAI/WCAG22/Techniques/general/G15). Require a pass for both general and red flash thresholds in every sliding second. Include alternating black/white and saturated red with no flags, ramps, concurrent pod and layers, repeated bursts, strobe, calibration, delayed output, resizing, largest layouts and zoom. Test Stage and Look in push 1, then repeat with the rail, inspector scrubbing and beat check in push 2. No human viewing of untested flash sequences. |
| Guard behavior | Assert suppression precedes the triggering paint, the placeholder stays steady, Show and Refresh cannot override it, and recovery waits for one clear second. Include restarts and a missing guard. Verify the ordered history and actual output are unaffected. |
| Song output and alignment | Compare full replay frames for Warm Automatic, Cool Automatic and Sweep with the dashboard visible, hidden and disconnected at identical settings. No new accent or change in motion. Fresh settings use 0 ms. A saved 137 ms survives navigation, reconnect, restart and beat check. Only explicit delay edits change it. |
| Comprehension | Give a player two seconds with each of Paused, Signal lost with HELD, and Reconnecting. Ask what is still known about input and output. Ask a host to dim, find a send error, stop a test and explain Next versus mask versus strip. Record mistakes, time and accidental writes. Any mistaken live claim or accidental activation calls for another pass. |

Record the full test suite, browser interaction checks and whole-page flash analysis separately. Passing the mockup checks leaves the live motion checks outstanding.
