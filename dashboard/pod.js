// ── Stage Kit visualizer ─────────────────────────────────────────────
// Pod geometry: LED i of each colour sits at the position the physical pod
// gives it, LED 0 at 12 o'clock and running clockwise (bit i of the engine's
// mask is LED i, as in YALCY's StageKitTalker). Coordinates centred on 0.
const SK_COLORS = { red: '#ff453a', green: '#32d74b', blue: '#3d8bff', yellow: '#ffd60a' };
function skRing(radius, startDeg) {
  const pts = [];
  for (let i = 0; i < 8; i++) {
    const a = (startDeg + 45 * i) * Math.PI / 180;
    pts.push([radius * Math.sin(a), -radius * Math.cos(a)]);
  }
  return pts;
}
const SK_LAYOUT = {
  // inner diamond: tips at the cardinals, edge midpoints between them
  blue: [[0,-68],[34,-34],[68,0],[34,34],[0,68],[-34,34],[-68,0],[-34,-34]],
  // a pair either side of each diamond tip, further out
  green: [[35,-88],[88,-35],[88,35],[35,88],[-35,88],[-88,35],[-88,-35],[-35,-88]],
  // outer ring of 16: yellow on the cardinals/diagonals, red between
  yellow: skRing(128, 0),
  red: skRing(128, 22.5),
};
const SK_DELAY_MS = 200;   // > one SSE period plus delivery jitter
let skOffset = null;       // page clock minus bridge clock, min-filtered
let skLastEventT = -Infinity, skLastNow = null;
let skQueue = [];
let skMasks = [-1, -1, -1, -1];
let skStrobeHz = 0;
const skEls = { red: [], green: [], blue: [], yellow: [] };

function initStageKit() {
  const g = document.getElementById('sk-leds');
  const ns = 'http://www.w3.org/2000/svg';
  for (const name of ZONE_NAMES) {
    SK_LAYOUT[name].forEach(([x, y], i) => {
      const c = document.createElementNS(ns, 'circle');
      c.setAttribute('cx', x.toFixed(1));
      c.setAttribute('cy', y.toFixed(1));
      c.setAttribute('r', name === 'blue' || name === 'green' ? 10 : 11);
      c.setAttribute('class', 'sk-led');
      const t = document.createElementNS(ns, 'title');
      t.textContent = name + ' ' + i;
      c.appendChild(t);
      g.appendChild(c);
      skEls[name].push(c);
    });
  }
  requestAnimationFrame(skFrame);
}

// One set of masks, in engine zone order [red, green, blue, yellow], drives
// both the pod and the bitmask rows so the two can never disagree.
function skApply(masks) {
  ZONE_NAMES.forEach((name, z) => {
    const mask = masks[z];
    if (mask === skMasks[z]) return;
    for (let i = 0; i < 8; i++) {
      const on = (mask >> i) & 1;
      const c = skEls[name][i];
      c.classList.toggle('on', !!on);
      c.style.fill = on ? SK_COLORS[name] : '';
      document.getElementById('led-' + name + '-' + i).style.background =
        on ? ZONE_COLORS[name] : ZONE_OFF;
    }
    skMasks[z] = mask;
  });
}

function skIngest(d) {
  const sk = d.stagekit;
  if (!sk) { skApply(d.zones_raw); return; }
  // The bridge restarted (its monotonic clock went backwards): start over.
  if (skLastNow !== null && sk.now_ms < skLastNow - 1000) {
    skOffset = null; skLastEventT = -Infinity; skQueue = [];
  }
  skLastNow = sk.now_ms;
  // Min-filter the clock offset: the fastest-delivered snapshot is the
  // truest. Let it creep up 1 ms per snapshot (10 ms/s — far above real
  // clock drift, far below delivery jitter) so a lucky early minimum cannot
  // pin it forever without the timeline wobbling with every delivery.
  const off = performance.now() - sk.now_ms;
  skOffset = skOffset === null ? off : Math.min(off, skOffset + 1);
  if (skLastEventT === -Infinity && !sk.events.length) skApply(d.zones_raw);
  for (const ev of sk.events) {
    if (ev[0] > skLastEventT) { skQueue.push(ev); skLastEventT = ev[0]; }
  }
  skStrobeHz = d.strobe_hz || 0;
  document.getElementById('sk-strobe-text').textContent =
    skStrobeHz > 0 ? skStrobeHz.toFixed(1) + ' Hz' : 'off';
  document.getElementById('sk-fog-lamp').classList.toggle('on', !!sk.fog);
  document.getElementById('sk-haze').classList.toggle('on', !!sk.fog);
  document.getElementById('sk-fog-text').textContent = sk.fog ? 'on' : 'off';
  document.getElementById('sk-cue').textContent = d.cue;
}

function skFrame(now) {
  if (skOffset !== null) {
    const due = now - skOffset - SK_DELAY_MS;   // bridge time to show now
    if (skQueue.length > 240) {                 // tab was hidden: skip ahead
      skApply(skQueue[skQueue.length - 1].slice(1));
      skQueue = [];
    }
    while (skQueue.length && skQueue[0][0] <= due) skApply(skQueue.shift().slice(1));
  }
  const flash = skStrobeHz > 0 && ((now / 1000) * skStrobeHz) % 1 < 0.3;
  document.getElementById('sk-strobe').classList.toggle('on', flash);
  document.getElementById('sk-strobe-lamp').classList.toggle('on', flash);
  requestAnimationFrame(skFrame);
}
