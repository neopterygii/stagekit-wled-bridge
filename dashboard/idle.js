// ── Idle look editor ─────────────────────────────────────────────
// The effect and palette lists come from the device itself (/api/wled), not
// from a table baked in here: this firmware carries 220 effects and 72
// palettes, and both lists move with the WLED version.
const IDLE_FIELDS = ['mode', 'grace', 'effect', 'palette', 'color',
                     'brightness', 'speed', 'intensity'];
const idleEls = {};
for (const f of IDLE_FIELDS) idleEls[f] = document.getElementById('idle-' + f);
let idleCapsLoaded = false;
let idleTouchedAt = 0;
let idleSendTimer = null;

function idleHex(rgb) {
  if (!rgb || rgb.length !== 3) return '#000000';
  return '#' + rgb.map(c => Math.max(0, Math.min(255, c)).toString(16).padStart(2, '0')).join('');
}

function idleRgb(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || '');
  if (!m) return [0, 0, 0];
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function sendIdle() {
  const body = {
    mode: idleEls.mode.value,
    grace_seconds: parseInt(idleEls.grace.value) || 0,
    effect: parseInt(idleEls.effect.value) || 0,
    palette: parseInt(idleEls.palette.value) || 0,
    color: idleRgb(idleEls.color.value),
    brightness: parseInt(idleEls.brightness.value) || 0,
    speed: parseInt(idleEls.speed.value) || 0,
    intensity: parseInt(idleEls.intensity.value) || 0,
  };
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ idle: body }) });
}

for (const f of IDLE_FIELDS) {
  const el = idleEls[f];
  const handler = () => {
    // Hold off the status poll's sync for a moment so a half-finished edit is
    // not overwritten by the value the server still has.
    idleTouchedAt = Date.now();
    if (f === 'mode') syncIdleMode(idleEls.mode.value);
    if (f === 'brightness' || f === 'speed' || f === 'intensity') {
      document.getElementById('idle-' + f + '-val').textContent = el.value;
    }
    clearTimeout(idleSendTimer);
    idleSendTimer = setTimeout(sendIdle, 120);
  };
  el.addEventListener('input', handler);
  el.addEventListener('change', handler);
}

function syncIdleMode(mode) {
  document.getElementById('idle-panel').classList.toggle('mode-off', mode === 'off');
  const note = document.getElementById('idle-note');
  if (mode === 'off') {
    note.textContent = 'The strip powers down when the grace period expires, '
      + 'rather than waiting out the idle timeout.';
  } else if (mode === 'black') {
    note.textContent = 'The strip stays powered and owned but shows nothing.';
  } else {
    note.textContent = 'WLED renders this itself while the bridge is quiet. '
      + 'It appears a couple of seconds after the last frame — the device holds '
      + 'the final DDP frame until its own realtime timeout lapses.';
  }
}

function fillIdleSelect(el, names, selected) {
  el.innerHTML = '';
  names.forEach((name, i) => {
    const opt = document.createElement('option');
    opt.value = i;
    opt.textContent = i + '  ' + name;
    el.appendChild(opt);
  });
  el.value = selected;
}

function loadWledCaps(idle) {
  if (idleCapsLoaded) return;
  idleCapsLoaded = true;
  fetch('/api/wled').then(r => r.json()).then(caps => {
    if (!caps.effects || !caps.effects.length) {
      // Device unreachable at startup: leave the selects empty rather than
      // inventing ids, and let the next page load try again.
      idleCapsLoaded = false;
      return;
    }
    fillIdleSelect(idleEls.effect, caps.effects, idle.effect);
    fillIdleSelect(idleEls.palette, caps.palettes, idle.palette);
  }).catch(() => { idleCapsLoaded = false; });
}

function updateIdle(idle) {
  if (!idle) return;
  loadWledCaps(idle);
  // Do not fight an operator mid-edit.
  if (Date.now() - idleTouchedAt < 2000) return;
  idleEls.mode.value = idle.mode;
  idleEls.grace.value = idle.grace_seconds;
  if (idleEls.effect.options.length) idleEls.effect.value = idle.effect;
  if (idleEls.palette.options.length) idleEls.palette.value = idle.palette;
  idleEls.color.value = idleHex(idle.color);
  for (const f of ['brightness', 'speed', 'intensity']) {
    idleEls[f].value = idle[f];
    document.getElementById('idle-' + f + '-val').textContent = idle[f];
  }
  syncIdleMode(idle.mode);
}
