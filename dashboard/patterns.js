const checks = (() => {
  const pattern = edits.add('pattern',{});
  const tempo = edits.add('tempo',{});
  const strobe = edits.add('strobe',{});
  const flash = edits.add('flash',{});
  const picker = byId('pattern');
  const bpm = byId('test-bpm');
  const choices = {
    default:'Default',
    verse:'Verse',
    chorus:'Chorus',
    intro:'Intro',
    warm_automatic:'Warm Auto',
    warm_manual:'Warm Manual',
    cool_automatic:'Cool Auto',
    cool_manual:'Cool Manual',
    big_rock_ending:'Big Rock Ending',
    frenzy:'Frenzy',
    searchlights:'Searchlights',
    sweep:'Sweep',
    harmony:'Harmony',
    dischord:'Dischord',
    stomp:'Stomp',
    flare_slow:'Flare Slow',
    flare_fast:'Flare Fast',
    silhouettes:'Silhouettes',
    silhouettes_spotlight:'Silhouettes Spot',
    menu:'Menu',
    score:'Score',
  };
  for (const [key,name] of Object.entries(choices)) {
    controlElement(picker,'option','',name).value = key;
  }
  picker.value = 'default';
  bpm.value = '120';
  let previous = null;
  let endNote = '';
  let target = 120;
  let draftTempo = false;
  let nextChosen = false;
  const levels = {slow:1, medium:2, fast:4, fastest:8};
  const isTest = m => m.test && m.data.test_active === true &&
    typeof m.data.test_pattern === 'string' && !!m.data.test_pattern;
  const local = m => m.writable && !m.connected && m.data.connected === false &&
    (!m.game || m.game.connected === false) && typeof m.data.test_active === 'boolean';
  const checking = m => m.data?.beat_check_supported === true && !!m.data.beat_check;
  const available = m => local(m) && !checking(m) && pattern.job?.body.action !== 'beat_check' &&
    !m.calibration && !flash.job && !m.stopped;
  const active = m => available(m) && isTest(m);
  const canFlash = m => m.writable && m.connected && m.state === 'playing' && !m.test &&
    m.data?.connected && m.data.test_active === false && !m.stopped && !m.calibration &&
    m.data.settings?.effects?.calibration === false && m.data.strobe_hz === 0 && !flash.job;
  const validTempo = n => Number.isInteger(n) && n >= 60 && n <= 240;
  const rateMatches = (m,level) => {
    const hz = m.data.strobe_hz;
    if (level === 'off') return hz === 0;
    return isTest(m) && Number.isFinite(hz) && hz > 0 &&
      Math.abs(hz - m.data.bpm * levels[level] / 60) < 0.11;
  };

  const canCheck = m => available(m) && m.data.beat_check_supported === true &&
    !m.test && !m.data.test_active && m.data.strobe_hz === 0 &&
    m.data.settings?.effects?.calibration === false && !pattern.job && !strobe.job && !tempo.job;

  byId('start-beat-check').onclick = () => {
    if (!canCheck(desk.model)) return;
    edits.command(pattern, {route:'test',body:{action:'beat_check'},pending:'Starting…',
      matches:checking, done:''});
    desk.paint();
  };

  function start() {
    const m = desk.model;
    const name = picker.value;
    if (!available(m) || !validTempo(target) || !name || pattern.job || strobe.job || tempo.job ||
        !Object.hasOwn(choices,name)) return;
    const requested = target;
    edits.command(pattern, {route:'test',body:{action:'pattern',pattern:name,bpm:requested},
      pending:'Start requested · ' + labelCase(name),
      matches: next => isTest(next) && next.data.test_pattern === name &&
        next.data.bpm === requested && next.data.strobe_hz === 0, done:'Running · ' + labelCase(name)});
    desk.paint();
  }

  function stop() {
    if (!desk.model.test || !desk.model.writable) return;
    edits.command(pattern, {route:'test',body:{action:'stop'},stop:true,name:'Stop test',
      pending:'Stop requested', matches:m => !m.test && m.data.test_active === false,done:'Test stopped'});
    desk.paint();
  }
  desk.actions.stopTest = stop;
  byId('start-test').onclick = start;
  picker.onchange = () => { nextChosen = true; };
  function previewTempo(value) {
    if (!validTempo(value)) return;
    draftTempo = true;
    put('tempo-value',value + ' BPM');
  }
  const interruptTempo = bindRange(bpm,previewTempo,value => {
    if (!available(desk.model) || !validTempo(value)) return;
    draftTempo = false;
    target = value;
    nextChosen = true;
    put('tempo-value',value + ' BPM');
    if (active(desk.model) && !pattern.job && !tempo.job) {
      edits.command(tempo, {route:'test',body:{action:'bpm',bpm:value},pending:'Tempo requested',
        matches:m => isTest(m) && m.data.bpm === value,done:'Test tempo · ' + value + ' BPM'});
    }
  }, () => {
    draftTempo = false;
    bpm.value = String(target);
    put('tempo-value',target + ' BPM');
  });

  function setStrobe(level) {
    const off = level === 'off';
    const source = desk.model.data?.test_pattern;
    const allowed = m => off ? local(m) && !checking(m) &&
      (m.test || m.data.strobe_hz > 0 || !!strobe.job) :
      active(m) && m.data.test_pattern === source && !pattern.job && !strobe.job;
    if (!allowed(desk.model)) return;
    const apply = () => {
      edits.command(strobe, {route:'test',body:{action:'strobe',level},stop:off,name:'Strobe off',
        pending:'Strobe requested · ' + labelCase(level), matches:m => !m.connected && rateMatches(m,level),
        done:'Test strobe · ' + labelCase(level)});
      desk.paint();
    };
    if (off) apply();
    else confirmControl('strobe-'+level, 'Start ' + labelCase(level) + ' strobe?',
      'The lights will flash repeatedly at the test tempo. Strobe off ends the flashes.',
      'Start strobe',allowed,apply);
  }
  for (const level of Object.keys(levels)) byId('strobe-'+level).onclick = () => setStrobe(level);
  byId('strobe-off').onclick = () => setStrobe('off');

  function setFlash(on) {
    if (on ? !canFlash(desk.model) : !desk.model.writable || !desk.model.calibration) return;
    edits.command(flash, {route:'settings',body:{effects:{calibration:on}},stop:!on,name:'End flash',
      matches:m => m.data.settings?.effects?.calibration === on, done:on ? 'Calibration active' : 'Flash ended'});
    desk.paint();
  }
  desk.actions.endFlash = () => setFlash(false);
  byId('end-here').onclick = desk.actions.endFlash;
  byId('start-flash').onclick = () => confirmControl('start-flash',
    'Replace the show with white flashes on counted beats?',
    'Each flash lasts 60 ms at the current brightness. End flash is available across all views.',
    'Start flash',canFlash,() => setFlash(true));

  return (m,reason) => {
    const d = m.data || {};
    const focus = document.activeElement;
    if (!m.test && focus === byId('stop-here')) {
      if (!m.online) endNote = 'Status unavailable. Test may still be running.';
      put('test-note',endNote || 'Test ended');
      byId('test-note').focus();
    }
    if (!m.calibration && focus === byId('end-here')) {
      put('flash-note', m.online && d.settings?.effects?.calibration === false ?
        'Calibration flash ended' : 'Status unavailable. Flash may still be running.');
      byId('flash-note').focus();
    } else if (m.calibration) put('flash-note','');
    if (reason === 'snapshot') {
      if (previous && !m.test) {
        endNote = {timeout:'Test ended · 10-minute limit',yarg:'Test stopped · YARG is sending',
          complete:'Beat check complete', unavailable:'Output unavailable', output:'Output unavailable'
        }[d.test_ended] || 'Test stopped';
        desk.message(endNote);
        tempo.result = strobe.result = pattern.result = '';
      } else if (m.test) endNote = '';
      previous = m.test;
      if (m.test && !checking(m) && !nextChosen && !draftTempo && validTempo(d.bpm)) target = d.bpm;
      if (!m.calibration && !flash.job && flash.result === 'Calibration active') flash.result = '';
    }
    if (!available(m)) {
      interruptTempo();
      draftTempo = false;
    }
    if (!draftTempo) {
      if (bpm.value !== String(target)) bpm.value = String(target);
      put('tempo-value',target + ' BPM');
    }
    const busy = !!pattern.job || !!strobe.job;
    picker.disabled = bpm.disabled = byId('start-test').disabled = !available(m) || busy || !!tempo.job;
    byId('beat-check').hidden = d.beat_check_supported !== true;
    byId('start-beat-check').disabled = !canCheck(m);
    put('beat-check-reason', m.test && !checking(m) ? 'Stop the current test first.' :
      !m.connected && d.strobe_hz > 0 ? 'Turn strobe off first.' : '');
    byId('stop-here').hidden = !m.test;
    byId('stop-here').disabled = !m.writable;
    put('test-reason', !m.writable ? 'Waiting for fresh, supported status.' :
      m.connected ? 'YARG is sending. Test changes are locked until packets stop.' :
      m.calibration ? 'End the calibration flash first.' : m.stopped ? 'Output unavailable' :
      'No fresh sender. YARG takes over when packets return.');
    const check = checking(m) && d.beat_check;
    const progress = check?.phase === 'running' ?
      check.cue + ' · Beat ' + check.beat + ' of 24 · 120 BPM' : 'Starting…';
    put('active-test',check ? 'Test mode · Beat check · ' + progress :
      m.test ? 'Running · ' + labelCase(d.test_pattern) + ' · ' +
      (Number.isFinite(d.bpm) ? d.bpm + ' BPM' : 'Tempo unavailable') : '');
    put('test-note', endNote);
    byId('strobe-off').disabled = checking(m) || !local(m) || !(m.test || d.strobe_hz > 0 || strobe.job);
    for (const level of Object.keys(levels)) byId('strobe-'+level).disabled = !active(m) || busy;
    put('strobe-info', m.connected ? 'YARG controls strobe.' :
      'Start a pattern before enabling flashes. Rate · ' + (Number.isFinite(d.strobe_hz) ? d.strobe_hz + ' Hz' : '—'));
    byId('start-flash').disabled = !canFlash(m);
    byId('end-here').hidden = !m.calibration;
    byId('end-here').disabled = !m.writable;
    put('flash-reason', m.calibration ? 'Calibration flash active' :
      canFlash(m) ? 'Playing · ready for calibration' : 'Requires fresh playing input with no test or strobe.');
  };
})();
