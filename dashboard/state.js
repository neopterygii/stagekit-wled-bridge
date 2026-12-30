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

  document.getElementById('bpm').textContent = d.bpm || '\u2014';
  document.getElementById('pps').textContent = d.packets_per_sec;
  document.getElementById('ddp').textContent = d.ddp_frames_sent.toLocaleString();

  if (d.cue !== lastCue) {
    document.getElementById('cue').textContent = d.cue;
    addLog('<span class="cue">CUE \u2192 ' + d.cue + '</span>');
    lastCue = d.cue;
  }

  // Build identity — see `buildShown`. `version` is absent from a snapshot
  // produced by an older bridge, so the line stays empty rather than reading
  // "undefined" at the operator during exactly the deploy they are checking.
  if (!buildShown && d.version && d.version.label) {
    const b = document.getElementById('build-label');
    b.textContent = d.version.label;
    b.title = 'commit ' + (d.version.commit || 'unknown')
            + (d.version.built ? '\nbuilt ' + d.version.built : '')
            + '\nsource: ' + d.version.source;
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
    d.song_section_id > 0 ? d.song_section.toUpperCase() : '—';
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
