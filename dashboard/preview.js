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
  // including cumulative changes over a ramp.
  function color(r, g, b) {
    const R = linear[r], G = linear[g], B = linear[b];
    const X = .4124564*R + .3575761*G + .1804375*B;
    const Y = .2126*R + .7152*G + .0722*B;
    const Z = .0193339*R + .119192*G + .9503041*B;
    const denominator = X + 15*Y + 3*Z || 1;
    return {Y, red:R > 0 && R >= .8*(R+G+B), u:4*X/denominator, v:9*Y/denominator};
  }
  const neutral = color(0,0,0);
  // Follow the extreme in the current direction. A ramp can accumulate to
  // one transition. Only a qualifying reversal starts the opposite one.
  function track() {
    return {low:0, high:0, direction:0, red:neutral, general:[], saturated:[]};
  }
  function observe(cell, sample, now) {
    const y = sample.Y;
    const up = cell.direction <= 0 && cell.low < .8 && y-cell.low >= .1;
    const down = cell.direction >= 0 && y < .8 && cell.high-y >= .1;
    if (up || down) {
      cell.direction = up ? 1 : -1;
      cell.low = cell.high = y;
      cell.general.push(now);
    } else {
      cell.low = Math.min(cell.low,y);
      cell.high = Math.max(cell.high,y);
    }
    const ref = cell.red;
    const redStep = sample.red !== ref.red && Math.hypot(sample.u-ref.u,sample.v-ref.v) > .2;
    if (redStep) cell.saturated.push(now);
    if (redStep || sample.red === ref.red) cell.red = sample;
    for (const times of [cell.general,cell.saturated]) {
      while (times.length && now-times[0] >= 1000) times.shift();
    }
    return cell.general.length >= 6 || cell.saturated.length >= 6;
  }

  // Sum whole indicator bounds even for a partial intersection. A window
  // covering a set can move its top and left edges up to the first such
  // bottom/right edge without losing any of them. This bounds all positions.
  function hazardousArea(boxes) {
    const limit = 10912;
    if (boxes.reduce((a,b) => a + b.area,0) < limit) return false;
    for (const right of new Set(boxes.map(b => b.right))) {
      const column = boxes.filter(b => b.right >= right && b.left < right+341);
      if (column.reduce((a,b) => a+b.area,0) < limit) continue;
      const changes = [];
      for (const b of column) {
        changes.push([b.top-256,b.area], [b.bottom,-b.area]);
      }
      changes.sort(([a,x],[b,y]) => a-b || x-y);
      let total = 0;
      for (const [,area] of changes) {
        total += area;
        if (total >= limit) return true;
      }
    }
    return false;
  }
  function bounds(node, i, count) {
    const {left,top,width,height} = node.getBoundingClientRect();
    if (![left,top,width,height].every(Number.isFinite) || width<=0 || height<=0) {
      throw Error('Preview dimensions unavailable');
    }
    const step = width/count;
    return {left:left+i*step, right:left+(i+1)*step, top, bottom:top+height, area:step*height};
  }

  function guard() {
    const tracks = new Map();
    let blockedUntil = 0;
    function inspect(surfaces, now, eligible) {
      const pending = new Map();
      for (const item of surfaces) {
        const {key,rgb} = item;
        if (!tracks.has(key)) tracks.set(key, []);
        const cells = tracks.get(key);
        for (let i=0; i<rgb.length; i+=3) {
          const cell = cells[i/3] ||= {shown:track(), candidate:track(), code:-1};
          const code = rgb[i]*65536 + rgb[i+1]*256 + rgb[i+2];
          if (cell.code !== code) {
            cell.sample = color(rgb[i], rgb[i+1], rgb[i+2]);
            cell.code = code;
          }
          const geometry = item.bounds;
          cell.box = () => geometry(i/3);
          pending.set(cell,cell.sample);
        }
      }
      const hot = [];
      // The large, static history bitmap can be absent for a whole song.
      // Keep both tracks across navigation. Once a second at neutral has
      // elapsed, further neutral observations cannot add any transitions.
      const active = [];
      for (const cells of tracks.values()) {
        if (pending.has(cells[0])) cells.absentSince = undefined;
        else if (now-cells.absentSince > 1000) continue;
        else cells.absentSince ??= now;
        active.push(cells);
        for (const cell of cells) {
          const next = pending.get(cell) || neutral;
          const candidate = observe(cell.candidate,next,now);
          // Test a copy before committing. If suppressed, the change actually
          // shown is the drop to the neutral outline, never the rejected input.
          const proposed = {...cell.shown, general:[...cell.shown.general], saturated:[...cell.shown.saturated]};
          const triggered = observe(proposed,next,now);
          // A cell absent from this paint covers no screen area and may have no
          // box, for example after a view change. Its history is still kept.
          if ((candidate || triggered) && pending.has(cell)) hot.push(cell);
          cell.proposed = proposed;
        }
      }
      if (hot.length) {
        // Read the next layout even under a placeholder. This class makes
        // hidden boxes measurable but invisible, within this synchronous task.
        document.body.classList.add('preview-layout');
        try {
          if (hazardousArea(hot.map(cell => cell.box()))) blockedUntil = now+1000;
        } finally {
          document.body.classList.remove('preview-layout');
        }
      }
      const allowed = eligible && now >= blockedUntil;
      for (const cells of active) {
        for (const cell of cells) {
          if (allowed) cell.shown = cell.proposed;
          else observe(cell.shown,neutral,now);
        }
      }
      return now < blockedUntil;
    }
    return inspect;
  }
  let inspect, failed = false;
  try { inspect = guard(); } catch { failed = true; }
  let hidden = false, tail = 0, flashing = false, extension, staticKey;
  const bytes = (rgb, n) => Array.isArray(rgb) && rgb.length === n &&
    rgb.every(x => Number.isInteger(x) && x >= 0 && x <= 255);
  function band(key, canvas, rgb, rows=1, missing=null) {
    const n = rgb.length/(3*rows);
    return {
      key, rgb, bounds:i => {
        const box = bounds(canvas,i%n,n);
        const height = (box.bottom-box.top)/rows;
        const top = box.top + Math.floor(i/n)*height;
        return {...box, top, bottom:top+height, area:box.area/rows};
      }, clear() {
        canvas.hidden = true;
        if (canvas.width) canvas.width = 0;
      },
      draw() {
        if (canvas.width !== n) canvas.width = n;
        if (canvas.height !== rows) canvas.height = rows;
        const ctx = canvas.getContext('2d');
        const image = ctx.createImageData(n, rows);
        for (let i = 0; i < n*rows; i++) {
          if (missing?.[i%n]) continue;
          image.data[i*4] = rgb[i*3];
          image.data[i*4+1] = rgb[i*3+1];
          image.data[i*4+2] = rgb[i*3+2];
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
    // A quiet receipt starts the delayed tail and then one full clear
    // second. Pod frames, local controls and outages cannot advance it.
    if (reason === 'snapshot') {
      const trigger = m.calibration || d.strobe_hz > 0;
      if (trigger || flashing) {
        const buffer = Math.max(200, Number.isFinite(delay) ? delay : 500);
        tail = Math.max(tail, now + buffer + 1000);
      }
      flashing = trigger;
    }
    const blocked = flashing || now < tail;
    const strip = band('strip',byId(look ? 'look-canvas' : 'strip-canvas'),valid ? sample : []);
    const surfaces = valid && (stage || look) ? [strip] : [];
    const extra = extension?.samples(m,reason,reduced) || [];
    if (stage) surfaces.push(...extra.filter(s => s.rgb.length));
    if (desk.view === 'timing') {
      const frozen = timing.surfaces();
      extra.push(...frozen);
      surfaces.push(...frozen.filter(s => s.rgb.length));
    }
    const key = surfaces.map(s => s.key).join('/');
    const still = (reduced || desk.view === 'timing') && key === staticKey &&
      reason !== 'refresh' && reason !== 'scrub';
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
    if (desk.view === 'timing') {
      put('timingVisuals', hidden ? 'Show visuals' : 'Hide visuals');
      put('timing-note', show ? '' : byId('strip-note').textContent);
    }
  }
  for (const id of ['visuals','lookVisuals','timingVisuals']) {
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
  return {paint, bytes, band, bounds, extend(service) { extension = service; }};
})();
