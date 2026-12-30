// All preview writes go through this service. A surface has a stable key,
// RGB bytes and draw()/clear() functions. Stage and Look share the strip key.
// Stage extensions supply the buffered pod, raw cells and intermediate layers.
const visuals = (() => {
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const linear = Array.from({length:256}, (_, i) => {
    const v = i / 255;
    return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4;
  });
  // WCAG 2.2 general and red flash thresholds. Count either direction,
  // including changes across a ramp, without assuming a minimum flash area.
  function color(r, g, b) {
    const R = linear[r], G = linear[g], B = linear[b];
    const X = .4124564*R + .3575761*G + .1804375*B;
    const Y = .2126*R + .7152*G + .0722*B;
    const Z = .0193339*R + .119192*G + .9503041*B;
    const denominator = X + 15*Y + 3*Z || 1;
    return {Y, red:R > 0 && R >= .8*(R+G+B), u:4*X/denominator, v:9*Y/denominator};
  }
  const neutral = color(0,0,0);
  function transition(a,b) {
    return (Math.min(a.Y,b.Y) < .8 && Math.abs(a.Y-b.Y) >= .1) ||
      ((a.red || b.red) && Math.hypot(a.u-b.u, a.v-b.v) > .2);
  }

  // Retain turning points since the last qualifying transition. Comparing
  // only adjacent samples misses a slow ramp or a small initial reversal.
  function observe(cell, sample, now) {
    cell.times = cell.times.filter(t => now-t < 1000);
    if (cell.ramp.some(c => transition(c, sample))) {
      cell.times.push(now);
      cell.ramp = [sample];
    } else if (cell.ramp.at(-1) !== sample) {
      cell.ramp.push(sample);
      if (cell.ramp.length > 128) {
        // A steady smooth gradient must not consume unbounded memory.
        // Treat a long unresolved ramp as a transition conservatively.
        cell.times.push(now);
        cell.ramp = [sample];
      }
    }
    return cell.times.length;
  }

  function guard() {
    const tracks = new Map();
    let blockedUntil = 0;
    function inspect(surfaces, now, eligible) {
      const pending = new Map();
      for (const {key, rgb} of surfaces) {
        if (!tracks.has(key)) tracks.set(key, []);
        const cells = tracks.get(key);
        for (let i = 0; i < rgb.length; i += 3) {
          const cell = cells[i/3] ||= {ramp:[neutral], times:[], code:-1, shown:neutral};
          const code = rgb[i]*65536 + rgb[i+1]*256 + rgb[i+2];
          if (cell.code !== code) {
            cell.sample = color(rgb[i], rgb[i+1], rgb[i+2]);
            cell.code = code;
          }
          pending.set(cell,cell.sample);
        }
      }
      // Observe incoming changes even under the outline. Never discard a
      // displayed transition when a control, source or page changes.
      let hazard = false;
      for (const cells of tracks.values()) {
        for (const cell of cells) {
          const next = pending.get(cell) || neutral;
          cell.candidate ||= {times:[], ramp:[neutral]};
          if (observe(cell.candidate,next,now) >= 6) hazard = true;
          cell.times = cell.times.filter(t => now-t < 1000);
          if (eligible && now >= blockedUntil && cell.times.length >= 5 &&
              cell.ramp.some(c => transition(c,next))) hazard = true;
        }
      }
      if (hazard) blockedUntil = now + 1000;
      const allowed = eligible && now >= blockedUntil;
      for (const cells of tracks.values()) {
        for (const cell of cells) {
          cell.shown = allowed && pending.get(cell) || neutral;
          observe(cell, cell.shown, now);
        }
      }
      return now < blockedUntil;
    }
    return inspect;
  }

  let inspect, failed = false;
  try { inspect = guard(); } catch { failed = true; }
  let hidden = false, tail = 0, extension, staticKey;
  const bytes = (rgb, n) => Array.isArray(rgb) && rgb.length === n &&
    rgb.every(x => Number.isInteger(x) && x >= 0 && x <= 255);
  function band(key, canvas, rgb) {
    return {
      key, rgb, clear() {
        canvas.hidden = true;
        if (canvas.width) canvas.width = 0;
      },
      draw() {
        const n = rgb.length/3;
        if (canvas.width !== n) canvas.width = n;
        const ctx = canvas.getContext('2d');
        const image = ctx.createImageData(n, 1);
        for (let i = 0; i < n; i++) {
          image.data.set(rgb.slice(i*3, i*3+3), i*4);
          image.data[i*4+3] = 255;
        }
        ctx.putImageData(image,0,0);
        canvas.hidden = false;
      },
    };
  }
  function sampleOf(m) {
    const p = m.data?.preview;
    if (!m.online) return 'Status unavailable';
    if (m.stopped) return 'No frames · renderer stopped';
    if (m.live === false && ['idle','off'].includes(m.mode)) return m.reason + ' · no DDP';
    if (m.live !== true || p?.source !== 'live' || !Number.isInteger(p.cells) ||
        p.cells < 1 || p.cells > 4096 || !bytes(p.strip, 3*p.cells)) return 'Sample unavailable';
    return p.strip;
  }

  function paint(m, reason) {
    const now = performance.now();
    const d = m.data;
    const delay = d?.settings?.output_delay_ms;
    const sample = sampleOf(m);
    const valid = Array.isArray(sample);
    const stage = desk.view === 'stage';
    const look = desk.view === 'look';
    const reduced = motion.matches;
    const live = m.online && !document.hidden;
    if (m.calibration || d?.strobe_hz > 0) tail = now + Math.max(200, Number.isFinite(delay) ? delay : 500);
    const blocked = now < tail || m.calibration || d?.strobe_hz > 0;
    const strip = band('strip',byId(look ? 'look-canvas' : 'strip-canvas'),valid ? sample : []);
    const surfaces = valid && (stage || look) ? [strip] : [];
    const extra = extension?.samples(m,reason) || [];
    if (stage) surfaces.push(...extra.filter(s => s.rgb.length));
    const key = surfaces.map(s => s.key).join('/');
    const still = reduced && key === staticKey && reason !== 'refresh';
    let rapid = false;
    try {
      if (!inspect) throw Error('No preview protection');
      if (!still || blocked || hidden || !live) {
        rapid = inspect(surfaces, now, live && !hidden && !blocked);
      }
    } catch {
      failed = true;
    }
    const show = live && !failed && !hidden && !rapid && !blocked;
    if (!show || !still) {
      staticKey = show ? key : null;
      for (const item of [strip, ...extra]) {
        if (show && surfaces.includes(item)) item.draw();
        else item.clear();
      }
    }
    for (const [id, button, refresh, label] of [
      ['strip-canvas','visuals','refreshStage','strip-note'],
      ['look-canvas','lookVisuals','refreshLook','lookSource']
    ]) {
      const active = (id === 'strip-canvas' ? stage : look);
      if (!active || !valid || !show) byId(id).hidden = true;
      byId(button).hidden = !live;
      put(button, hidden ? 'Show visuals' : 'Hide visuals');
      byId(refresh).hidden = !show || !reduced || !active;
      const source = hidden ? 'Visuals hidden' : rapid ? 'Rapid changes · preview hidden' :
        failed ? 'Preview unavailable' : blocked ? 'Flashing effect · preview hidden' :
        !valid ? sample : reduced ? 'Static sample' :
        sample.some(Boolean) ? 'Outgoing sample' : 'Outgoing sample · black';
      put(label, source);
      byId(id).setAttribute('aria-label',source);
    }
    byId('strip').setAttribute('aria-hidden',String(!show || !valid));
    put('delay', valid && Number.isFinite(delay) ? 'Delay ' + delay + ' ms' : '');
    extension?.status(show, reduced, rapid);
  }
  for (const id of ['visuals','lookVisuals']) {
    byId(id).onclick = () => {
      hidden = !hidden;
      paint(desk.model,'toggle');
    };
  }
  for (const id of ['refreshStage','refreshLook']) byId(id).onclick = () => paint(desk.model,'refresh');
  motion.addEventListener('change', () => {
    staticKey = null;
    paint(desk.model,'motion');
  });
  return {paint, bytes, band, extend(service) { extension = service; }};
})();
