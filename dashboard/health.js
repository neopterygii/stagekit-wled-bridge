// Open episodes come only from the stream. Retained history is user initiated,
// independent of the live summary and bounded to the server's retention limit.
const healthView = (() => {
  const routes = {
    bridge: 'Compare renderer work and gaps with the frame budget.',
    yarg: 'Check YARG streaming, packet version and input state.',
    transport: 'Check the output connection and WLED realtime reply.',
    config: 'Check for a second output sender or conflicting configuration.',
    device: 'Check controller power and Wi-Fi quality.',
    chart: 'Compare the venue cues with the bridge cue in Signal details.',
  };
  const messages = {
    bridge_down: ['Bridge silent', 'The status stream stopped updating.'],
    render_dead: ['Renderer stopped', 'The bridge cannot draw new frames until the renderer restarts.'],
    dark_playing: ['No output during play', 'The game is playing but the bridge has stopped sending frames.'],
    parser_garbage: ['Unreadable game data', 'Packet fields are outside the expected range. Check the sender version.'],
    yarg_lost: ['Game signal interrupted', 'Packets stopped arriving during a song.'],
    wled_down: ['Controller not replying', 'WLED did not respond to the latest status check.'],
    wled_not_live: ['Controller missing frames', 'The bridge is sending frames but WLED has not entered realtime mode.'],
    second_sender: ['Two lighting senders', 'Another sender can overwrite the frames from this bridge.'],
    wled_latched: ['Controller stuck in realtime mode', 'WLED still expects live frames after output stopped.'],
    pids_high: ['Bridge process limit near', 'The bridge has few free slots for new processes.'],
    black_strip: ['Unexpected black output', 'The outgoing sample is black during a cue that normally lights the strip.'],
    frozen_strip: ['Preview stopped changing', 'The outgoing sample stays lit and unchanged during play.'],
    flicker: ['Unexpected flicker', 'Brightness swings rapidly during a steady cue.'],
    strobe_stuck: ['Strobe running too long', 'The strobe has outlasted the expected cue duration.'],
    strobe_outside: ['Strobe outside play', 'The strobe is still running after leaving gameplay.'],
    beat_stalled: ['Beat updates stopped', 'The game is playing but counted beats have stopped arriving.'],
    render_stutter: ['Renderer missing frames', 'The renderer skipped frames or took too long between them.'],
    ddp_errors: ['Frame send failed', 'The bridge reported errors while sending lighting data.'],
    low_pps: ['Slow game stream', 'Packets are arriving well below the usual game rate.'],
    idle_failed: ['Idle look did not start', 'The sender stopped but the bridge has not handed control back to WLED.'],
    held_orphan: ['Lighting cue still held', 'The bridge kept a cue long after the last packet.'],
    wled_heap_low: ['Controller memory low', 'WLED has little working memory left.'],
    wled_weak_wifi: ['Weak controller signal', 'WLED reported a weak Wi-Fi connection.'],
    wled_slow_http: ['Slow controller reply', 'WLED is taking longer than usual to answer status requests.'],
    bridge_restart: ['Bridge restarted', 'Bridge counters reset or the running build changed.'],
    bridge_start: ['Bridge started', 'The bridge began a new run.'],
    wled_reboot: ['Controller restarted', 'Cached power information may be out of date.'],
    no_cues: ['No lighting cues received', 'A gameplay session ended without any lighting cue.'],
    long_blackout: ['Extended blackout', 'The current cue has held the output dark. Check the authored lighting.'],
  };
  const list = input => Array.isArray(input) ? input.filter(objectBlock) : [];
  const text = value => typeof value === 'string' ? value : '';
  const num = (n,unit='') => Number.isFinite(n) ? n+unit : '—';
  const flag = b => b === true ? 'Yes' : b === false ? 'No' : '—';
  const lines = values => values.filter(Boolean).join('\n');
  const eventName = e => Object.hasOwn(messages,e.kind) ? messages[e.kind][0] :
    labelCase(text(e.kind).replace(/_/g,' '));
  const explanation = e => Object.hasOwn(messages,e.kind) ? messages[e.kind][1] : '';
  const plural = (n,label) => num(n)+' '+label+(n===1 ? '' : 's');
  const advice = e => Object.hasOwn(routes,e.cls) ? routes[e.cls] : 'Compare the four steps in Signal path.';
  function timestamp(t) {
    if (!Number.isFinite(t)) return '—';
    const date = new Date(t*1000);
    return Number.isFinite(+date) ? date.toLocaleString() : '—';
  }
  function logEntry(e) {
    const end = e.phase === 'end' || ['CLEAR','END'].includes(e.level);
    return [end ? 'Ended' : text(e.level), display(e.time || timestamp(e.t)), text(e.cls),
      eventName(e), text(e.kind), text(e.msg), e.song && 'Gameplay session · '+text(e.song),
      text(e.evidence_file)].filter(Boolean).join(' · ');
  }

  const history = new Map();
  let cursor = 0, seq, off = false, busy = false, token = 0;
  const button = byId('more-history');
  function resetHistory() {
    ++token;
    busy = off = false;
    cursor = 0;
    history.clear();
    put('retained','');
    put('history-status','');
    put('more-history','More history');
  }
  button.onclick = async () => {
    if (busy || !desk.model.online) return;
    const request = ++token;
    const generation = desk.generation;
    const valid = () => request === token && generation === desk.generation;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(),5000);
    busy = button.disabled = true;
    put('history-status','Loading history…');
    try {
      const response = await fetch('/api/anomalies?since='+cursor,{signal:controller.signal});
      if (!valid()) return;
      if (response.status === 404) {
        off = true;
        put('history-status','Detection off');
        desk.paint();
        return;
      }
      if (!response.ok) throw Error('Unavailable');
      const report = await response.json();
      if (!valid()) return;
      if (!Array.isArray(report?.events) || !Number.isSafeInteger(report.seq)) throw Error('Bad history');
      if (report.seq < cursor) {
        resetHistory();
        button.disabled = false;
        put('history-status','History restarted. Load again.');
        return;
      }
      for (const event of list(report.events)) {
        if (Number.isSafeInteger(event.seq)) history.set(event.seq,event);
      }
      const events = [...history.values()].sort((a,b) => b.seq-a.seq);
      for (const old of events.splice(500)) history.delete(old.seq);
      cursor = Math.max(report.seq,events[0]?.seq || 0);
      put('retained',events.map(logEntry).join('\n\n'));
      put('history-status',events.length ? events.length + ' retained events' : 'No retained events');
      put('more-history','Refresh history');
    } catch {
      if (valid()) {
        put('history-status','History unavailable');
        put('more-history','Retry');
      }
    } finally {
      clearTimeout(timeout);
      if (valid()) {
        busy = false;
        button.disabled = off;
      }
    }
  };

  function path(m) {
    const d = m.data || {}, g = m.game, r = d.render, p = d.wled_power;
    const input = num(d.packets_per_sec,' packets/s');
    const age = num(g?.packet_age_ms,' ms');
    const version = num(g?.datagram_version);
    const ddp = r?.ddp;
    const power = m.mode ? labelCase(m.mode)+' · cached' : 'No controller data';
    const reachable = g?.wled?.reachable ?? p?.reachable;
    const reply = reachable === true ? 'Reply cached' :
      reachable === false ? 'No reply yet or check failed' : 'Reply unknown';
    const target = m.stopped ? 'Stopped' : num(r?.fps,' FPS target');
    put('inputRate',input);
    put('inputStatus',m.online ? m.headline : 'Unavailable');
    put('target',target);
    put('renderStatus',m.stopped ? 'Check restarts' : r ? num(r.stalls,' stalls') : 'Unavailable');
    put('frames',m.live === false ? 'No DDP' : m.output);
    put('ddpStatus',num(d.ddp_frames_sent,' attempts'));
    put('device',m.online ? power : '—');
    put('reply',m.online ? reply : 'Unavailable');
    if (!m.online) {
      for (const id of ['packets','renderer-timing','network','timers']) put(id,'Status unavailable');
      return;
    }
    const stuck = Array.isArray(d.stuck_inputs) ? d.stuck_inputs.map(v =>
      objectBlock(v) ? JSON.stringify(v) : display(v)).join(', ') || 'None' : '—';
    const inputHint = m.state === 'unknown' ? 'Check the packet version and declared length.' :
      m.state === 'waiting' || !m.connected ? 'Check data streaming on the sender.' :
      'Check stuck inputs if cues stop responding.';
    put('packets',lines([
      m.headline+' · '+input+' over 2 s · '+num(d.packets_received)+' total',
      'Last age '+age+' · Version '+version+' · Scene '+display(g?.scene),
      'Stuck inputs · '+stuck, inputHint]));
    put('renderer-timing',r ? lines([
      'Alive · '+flag(r.alive)+' · '+target+' · Restarts '+num(r.restarts),
      r.fatal_error && 'Fatal error · '+text(r.fatal_error),
      'Budget '+num(r.target_ms,' ms')+' · Average / maximum',
      'Work '+num(r.work_ms_avg)+' / '+num(r.work_ms_max,' ms')+
      ' · Gap '+num(r.gap_ms_avg)+' / '+num(r.gap_ms_max,' ms'),
      'Rendered '+num(r.rendered)+' · Skipped '+num(r.skipped)+' · Stalls '+num(r.stalls)+' · Idle '+num(r.idle),
      m.stopped ? 'Check the fatal error and whether the restart count increases.' : routes.bridge,
    ]) : 'Renderer data unavailable');
    const timing = ddp?.send_us_avg > 0 || ddp?.send_us_max > 0;
    put('network',lines([
      num(d.ddp_frames_sent,' attempts')+' · '+m.output,
      'New errors '+num(m.delta)+' · Total reported '+num(m.errors),
      timing ? 'Average / maximum '+num(ddp.send_us_avg)+' / '+num(ddp.send_us_max,' µs') : 'No send timing yet',
      'If errors increase, check the output path. Send attempts cannot confirm delivery.',
    ]));
    const wifi = p?.wifi;
    const timeout = p?.realtime_timeout_ms;
    put('timers',p ? lines([
      power+' · '+reply,
      wifi && 'Wi-Fi '+num(wifi.signal,'%')+' · '+num(wifi.rssi,' dBm')+' · Channel '+num(wifi.channel),
      'Grace '+num(p.grace,' s')+' · Idle elapsed '+num(p.idle_seconds,' s'),
      p.enabled === false ? 'Auto-off disabled' :
        'Timeout '+num(p.timeout,' s')+' · Remaining '+num(p.remaining,' s'),
      'Realtime timeout '+(timeout === 0 ? 'disabled' : num(timeout,' ms')),
      reachable === false && 'Check controller power and connection.',
    ]) : 'No controller data');
  }

  const activity = [];
  let last, additions = 0, gap = false;
  function refresh() {
    additions = 0;
    byId('new-items').hidden = true;
    put('activity-log',activity.join('\n') || 'Listening for changes');
  }
  byId('new-items').onclick = refresh;
  byId('activity').ontoggle = refresh;
  function record(m,restart,issues) {
    const d = m.data || {};
    const fields = {
      State:m.headline, Cue:m.cue + (m.held ? ' · HELD' : ''),
      Strobe:num(d.strobe_hz,' Hz'), Test:m.test ? labelCase(d.test_pattern) : 'Off',
      Output:m.output, Alerts:issues,
    };
    const changes = [];
    if (restart) changes.push('Bridge restarted');
    if (!m.online && last) changes.push('Gap · bridge status unavailable');
    if (m.online) {
      if (gap) changes.push('Status resumed');
      for (const [key,value] of Object.entries(fields)) {
        if (last?.[key] !== value) changes.push(key + ' · ' + value);
      }
    }
    if (m.online || last) gap = !m.online;
    last = m.online ? fields : null;
    for (const change of changes) {
      activity.unshift(new Date().toLocaleTimeString()+'  '+change);
      if (activity.length > 200) activity.pop();
    }
    if (!byId('activity').open) refresh();
    else if (changes.length) {
      additions = Math.min(200, additions+changes.length);
      put('new-items','Show '+additions+' new');
      byId('new-items').hidden = false;
    }
  }
  let previousLabel, previousPackets;
  function update(m, reason) {
    const d = m.data || {}, a = d.anomalies, version = d.version;
    const rollback = Number.isSafeInteger(a?.seq) && a.seq < seq;
    const restart = rollback || d.packets_received < previousPackets ||
      (previousLabel && version?.label && previousLabel !== version.label);
    if (restart) resetHistory();
    if (reason === 'offline') {
      ++token;
      busy = off = false;
      put('history-status',history.size ? 'Saved history · status unavailable' : '');
    }
    if (Number.isSafeInteger(a?.seq)) seq = a.seq;
    if (m.online) {
      previousLabel = version?.label;
      previousPackets = d.packets_received;
    }
    const open = list(a?.open);
    const errors = a?.errors > 0;
    const unavailable = !Array.isArray(a?.open);
    const message = !m.online ? 'Status unavailable' : unavailable ? off ? 'Detection off' :
      'Detection unavailable' : errors ? 'Checks incomplete' : 'No open alerts';
    const summaries = [];
    if (m.stopped) summaries.push('Renderer stopped · No outgoing frames');
    if (m.delta > 0) summaries.push('Send errors · ' + m.delta + ' new');
    for (const e of open) {
      if (m.stopped && e.kind === 'render_dead') continue;
      summaries.push(eventName(e));
    }
    if (errors) summaries.push('Checks incomplete');
    const highest = summaries[0];
    byId('alarm').hidden = !highest || desk.view === 'health';
    put('problem',highest ? highest + (summaries.length>1 ? ' · +' + (summaries.length-1) + ' more' : '') : '');
    put('healthLink',highest ? summaries.length + ' open · View Health →' : message + ' →');
    byId('healthLink').className = 'text ' + (highest ? 'error' : 'status');
    byId('anomaly-card').className = 'panel ' + (m.stopped || open.some(e=>e.level==='ALERT') ?
      'alert' : highest ? 'warn' : '');
    put('anomaly-state',highest || message);
    const problems = [];
    if (m.stopped) problems.push('ALERT · Renderer stopped · Bridge\n' +
      (d.render?.fatal_error || 'No outgoing frames') + '\nCheck the renderer restart count below.');
    for (const e of open) {
      problems.push(lines([text(e.level)+' · '+eventName(e)+' · '+text(e.cls),
        explanation(e), text(e.kind)+' · '+text(e.msg), 'Since '+timestamp(e.since)+' · Last observed at receipt',
        advice(e)]));
    }
    if (m.delta) problems.push('DDP · '+m.delta+' new send errors. Check the output path.');
    if (errors) problems.push('Checks incomplete · '+num(a.errors)+' detector errors. Check bridge logs.');
    if (unavailable) problems.push(message);
    put('anomaly-open',problems.join('\n\n'));
    const today = a?.today;
    put('anomaly-today',today ? 'Today · '+plural(today.alerts,'alert')+' · '+plural(today.warnings,'warning')+
      (a.song ? ' · Gameplay session · '+text(a.song)+' (a gap can split a song)' : '') : '');
    put('anomaly-recent',!m.online ? 'Status unavailable' : !Array.isArray(a?.recent) ?
        'Recent history unavailable' : list(a.recent).map(logEntry).join('\n\n') || 'No recent episodes');
    button.disabled = !m.online || busy || off;
    put('build-label',text(version?.label));
    put('build-info',objectBlock(version) ? Object.entries(version).map(([k,v]) => labelCase(k)+' · '+display(v)).join('\n') : '');
    path(m);
    if (reason === 'snapshot' || reason === 'offline') record(m, restart, summaries.join(', ') || message);
  }
  return update;
})();
desk.register(healthView);
