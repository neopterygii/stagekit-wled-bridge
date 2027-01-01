/*
 * One classic script. Register once with desk.register(render) in a view file.
 * render(model, reason) runs at startup, on 'snapshot', 'offline', 'view'
 * and 'paint'. Read desk.model, desk.view and desk.generation at action time.
 * model.data is the received snapshot or null. model.game is schema 1 or null.
 * model.online means fresh, model.writable also requires a supported schema
 * or legacy status. model.state, connected, test, calibration, held, headline,
 * context, output, cue and stopped have already been resolved. Only 'snapshot'
 * confirms a write. Discard callbacks from an old generation. desk.paint()
 * asks for a local redraw. desk.message(text) posts a polite result.
 * Look and Check own #look and #check including #look-heading, #check-heading,
 * #look-summary, #check-summary and #brightness-slider (quick-link target).
 * Keep #look-canvas, #lookSource, #lookVisuals and #refreshLook. The service in
 * preview.js owns these, shares the Stage sample and paints after render().
 * desk.actions.stopTest and .endFlash are zero-argument callbacks owned by
 * the controls. The shell owns the override bars and their focus restoration.
 * Other view scripts can use byId(id) and put(id, text). Use unique IDs.
 */
const byId = id => document.getElementById(id);
function put(id, value) {
  const el = byId(id);
  const text = String(value ?? '—');
  if (el.textContent !== text) el.textContent = text;
}
const desk = {
  model: null, view: 'stage', generation: 0, actions: {},
  register(render) { this.views.push(render); },
  views: [],
  message(text) { put('message', text); },
  paint() { renderPage('paint'); },
};

const headlines = {
  playing:'Playing', paused:'Paused', menu:'Menu', score:'Score', calibration:'Calibration',
  waiting:'Waiting for YARG', signal_lost:'Signal lost', test:'Test mode', unknown:'State unavailable',
  connected:'Connected', disconnected:'Disconnected', connecting:'Connecting…', reconnecting:'Reconnecting…'
};
const objectBlock = value => value && typeof value === 'object' && !Array.isArray(value);
const labelCase = value => typeof value === 'string' && value ?
  value.toLowerCase().replace(/[_-]+/g, ' ').replace(/\b[a-z]/g, letter => letter.toUpperCase()) : '—';

function normalize(data, offline, previous) {
  const d = data || {};
  const online = !!data;
  const legacy = online && !('game_state' in d);
  const g = d.game_state;
  const supported = g?.schema_version === 1 && ['playing','paused','test','menu','score',
    'calibration','waiting','signal_lost','unknown'].includes(g.state);
  const game = supported ? g : null;
  const connected = game ? game.connected === true : d.connected === true;
  const test = game ? game.state === 'test' : d.test_active === true;
  let state = game?.state || 'unknown';
  if (!online) state = offline;
  if (legacy) state = test ? 'test' : connected ? 'connected' : 'disconnected';
  const song = state === 'playing' || state === 'paused';
  const held = (legacy || state === 'signal_lost') && !connected && !test && d.cue_held === true;
  const bridgeCue = d.cue_id === 32 ? 'No cue' : labelCase(d.cue);
  const cue = song ? labelCase(game.cue?.name) :
    state === 'signal_lost' && !held ? 'No cue' : bridgeCue;
  const scene = typeof game?.scene === 'string' ? game.scene : '';
  const contexts = {
    waiting: 'No packets yet', signal_lost: Number.isFinite(game?.packet_age_ms) ?
      'Last packet ' + Math.floor(game.packet_age_ms / 1000) + ' s ago' : 'Last packet age unknown',
    test: connected ? 'YARG is taking over' : labelCase(d.test_pattern),
    connecting:'Waiting for bridge status', reconnecting:'Bridge status unavailable',
    unknown: scene || (connected ? 'Receiving packets' : 'Check packet version'),
  };
  const context = legacy ? 'Limited status' : contexts[state] || 'YARG / ' + (scene || headlines[state]);
  const render = d.render;
  const stopped = render?.alive === false || !!render?.fatal_error ||
    !!(Array.isArray(d.anomalies?.open) && d.anomalies.open.some(e => e?.kind === 'render_dead'));
  const errors = render?.ddp?.send_errors;
  const old = previous?.errors ?? 0;
  const delta = Number.isFinite(errors) && Number.isFinite(old) && errors > old ? errors - old : 0;
  const sendError = delta > 0 || d.signal_path?.send?.incomplete > 0 || (Array.isArray(d.anomalies?.open) &&
    d.anomalies.open.some(e => e?.kind === 'ddp_errors'));
  const live = game ? game.output_live : d.output_live;
  const mode = game?.wled?.mode ?? d.wled_power?.mode;
  const output = stopped ? 'Renderer stopped' : sendError ? 'Send errors' :
    live === true ? 'Sending DDP' : live === false ? 'No DDP' : 'Output unavailable';
  const reason = mode === 'idle' ? 'Idle look' : mode === 'off' ? 'Power off' : 'Output starting or stopped';
  return {data, game, online, writable: legacy || supported, legacy, connected, test, state,
          headline: headlines[state], context, song, held, bridgeCue, cue, stopped, errors, delta,
          live, mode, output, sendError, reason, calibration: d.settings?.effects?.calibration === true};
}

function renderPage(reason) {
  const m = desk.model;
  const d = m.data;
  const s = d?.settings;
  const conn = document.getElementById('conn');
  if (conn.textContent !== m.headline) {
    conn.textContent = m.headline;
    const play = m.state === 'playing';
    const pause = m.state === 'paused';
    const mark = byId('mark');
    mark.hidden = m.headline.length > 12;
    mark.className = 'mark ' + (play ? 'play' : m.state);
    mark.innerHTML = '<svg viewBox="0 0 24 24" class="ic" aria-hidden="true"><path d="' +
      (play ? 'M6 3v18l14-9z' : pause ? 'M8 5v14m8-14v14' : m.state === 'test' ?
        'M3 12l6 6L21 6' : 'M12 5v8m0 4v2') + '"/></svg>';
  }
  put('eyebrow', m.context);
  put('send', m.output);
  byId('send').classList.toggle('error', m.stopped || m.sendError);
  put('cue', m.cue);
  put('cueLabel', m.song ? 'Lighting cue' : 'Bridge cue');
  byId('held').hidden = !m.held;
  const level = Number.isFinite(s?.brightness) ? Math.round(s.brightness * 100 / 255) + '%' : '—';
  put('level', 'Brightness ' + level);
  put('lookName', s?.palettes?.[s.palette] || s?.palette || 'Look');
  for (const name of ['look','check','health']) put(name+'-summary', m.headline + ' · ' + m.output);
  put('note', m.held ? 'The bridge still holds the last lighting cue.' :
    m.state === 'waiting' ? 'Start YARG with data streaming enabled or open Check.' :
    m.state === 'unknown' ? 'Check the packet version and layout in Health.' :
    m.live === false && !m.stopped ? m.reason : '');
  byId('note').classList.toggle('show', !!byId('note').textContent);
  byId('connection').hidden = m.state !== 'reconnecting';
  put('warning', !m.online ? 'Bridge status unavailable. Overrides may still be running.' : '');
  // Check publishes the specific outcome during this render. Focus it once
  // instead of announcing a generic end before the reason is known.
  const focusOutcome = m.online && !m.test && document.activeElement === byId('stop');
  for (const [bar, button, visible, ended] of [
    ['testbar','stop',m.test,'Test ended'], ['flashbar','end-flash',m.calibration,'Calibration flash ended']
  ]) {
    if (!visible && !focusOutcome && document.activeElement === byId(button)) {
      desk.message(m.online ? ended : 'Status unavailable. Override may still be running.');
      byId('message').focus();
    }
    byId(bar).hidden = !visible;
    byId(button).disabled = !m.writable;
  }
  put('patternText', m.test ? 'Test mode · ' + labelCase(d.test_pattern) : '');
  for (const render of desk.views) render(m, reason);
  if (focusOutcome) byId('message').focus();
  visuals.paint(m, reason);
  // A reload at #timing cannot resolve the fragment until the first feed.
  if (reason === 'snapshot' && desk.view === 'stage' && location.hash === '#timing' &&
      timing.available()) navigate(false);
}

const pages = ['stage','look','check','health'];
let returnTarget;
function navigate(focus) {
  const hash = location.hash.slice(1);
  const next = hash === 'timing' && timing.available() ? 'timing' :
    pages.includes(hash) ? hash : 'stage';
  const from = desk.view;
  desk.view = next;
  byId('timing').hidden = next !== 'timing';
  if (from === 'timing') returnTarget = next === 'stage' ? 'inspect' : null;
  for (const name of pages) {
    byId(name).hidden = name !== next;
    const link = byId('nav-' + name);
    if (name === next) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  renderPage('view');
  if (!focus) return;
  if (next === 'stage' && returnTarget && !byId(returnTarget).hidden) {
    byId(returnTarget).focus();
  } else {
    window.scrollTo(0, 0);
    const heading = next === 'stage' ? 'stateLine' : next + '-heading';
    byId(next === 'look' && from === 'stage' && returnTarget === 'quick' ?
         'brightness-slider' : heading).focus();
  }
  if (next === 'stage') returnTarget = null;
}
for (const id of ['quick','open-health','inspect']) {
  byId(id).addEventListener('click', () => { if (desk.view === 'stage') returnTarget = id; });
}
window.addEventListener('hashchange', () => navigate(true));
byId('stop').onclick = () => desk.actions.stopTest();
byId('end-flash').onclick = () => desk.actions.endFlash();
