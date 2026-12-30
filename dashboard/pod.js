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
const SK_DELAY_MS = 200;

const stageKit = (() => {
  const names = ['red','green','blue','yellow'];
  const lights = [];
  const dark = [32,39,43];
  function svg(parent, tag, attributes) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key,value] of Object.entries(attributes)) node.setAttribute(key,value);
    parent.appendChild(node);
    return node;
  }
  for (let i=0; i<64; i++) {
    svg(byId('ticks'), 'path', {
      d:'M0 -155V-' + (i%8 ? 159 : 166), transform:'rotate(' + i*360/64 + ')',
    });
  }
  for (const name of names) {
    const row = document.createElement('div');
    row.className = 'zone';
    const title = document.createElement('b');
    title.textContent = labelCase(name);
    row.appendChild(title);
    const mask = document.createElement('code');
    mask.id = 'mask-'+name;
    SK_LAYOUT[name].forEach(([x,y],i) => {
      const cell = document.createElement('span');
      cell.textContent = i;
      cell.setAttribute('aria-hidden','true');
      row.appendChild(cell);
      const group = svg(byId('sk-leds'),'g',{transform:'translate('+x.toFixed(1)+' '+y.toFixed(1)+')'});
      const edge = svg(group,'circle',{r:14, stroke:SK_COLORS[name], 'stroke-width':1.6, fill:'none'});
      const lamp = svg(group,'circle',{r:10, stroke:'#394449', fill:'#20272b'});
      const color = SK_COLORS[name].slice(1).match(/../g).map(x => parseInt(x,16));
      lights.push({edge, lamp, cell, color});
    });
    row.appendChild(mask);
    byId('zones').appendChild(row);
  }

  // Overlapping one-second histories are ordered. Count equal-time records
  // within their timestamp so rounding never turns A-B-A into A-B.
  let offset, lastNow, lastReceipt, masks, frame, lastFrame;
  let queue = [], buffered = false, current, floor, seen = 0;
  function reset() {
    cancelAnimationFrame(frame);
    frame = lastFrame = offset = lastNow = lastReceipt = masks = current = floor = null;
    seen = 0;
    queue = [];
    buffered = false;
  }
  const valid = v => visuals.bytes(v,4);
  function ingest(d, timingBatch) {
    const kit = d?.stagekit;
    const now = kit?.now_ms;
    const rows = kit?.events;
    const time = performance.now();
    const raw = valid(d?.zones_raw) ? d.zones_raw : null;
    if (!Number.isSafeInteger(now) || !Array.isArray(rows) || rows.length > 256 ||
        !rows.every((e,i) => Array.isArray(e) && Number.isSafeInteger(e[0]) &&
          (!i || e[0] >= rows[i-1][0]) && valid(e.slice(1)))) {
      reset();
      current = masks = raw;
      return;
    }
    const gap = lastNow !== null && (now < lastNow || now-lastNow >= 1000 || time-lastReceipt >= 1000);
    const discontinuity = gap || timingBatch.gap;
    if (discontinuity || (!rows.length && !timingBatch.enabled)) {
      reset();
      masks = raw;
      floor = now;
    }
    current = raw || rows.at(-1)?.slice(1);
    if (!rows.length && !queue.length) masks = current;
    buffered = rows.length > 0;
    const estimate = time-now;
    offset = offset === null ? estimate : Math.min(estimate, offset+1);
    lastNow = now;
    lastReceipt = time;
    let occurrence = 0;
    for (let i=0; i<rows.length; i++) {
      const row = rows[i];
      occurrence = row[0] === rows[i-1]?.[0] ? occurrence+1 : 1;
      if (row[0] < floor || (row[0] === floor && occurrence <= seen)) continue;
      floor = row[0];
      seen = occurrence;
      if (!discontinuity && row[0] >= now-SK_DELAY_MS) queue.push({ms:row[0], masks:row.slice(1)});
      else if (!discontinuity && !queue.length) masks = row.slice(1);
    }
    if (discontinuity) floor = Math.max(now, floor);
    for (const beat of timingBatch.beats) {
      if (!gap && beat.ms >= now-SK_DELAY_MS) queue.push(beat);
      else timing.accept(beat);
    }
    if (timingBatch.beats.length) queue.sort((a,b) => a.ms-b.ms);
    if (queue.length && !frame && !document.hidden) {
      lastFrame = time;
      frame = requestAnimationFrame(tick);
    }
  }
  function tick() {
    frame = null;
    if (!desk.model.online || document.hidden) return;
    const now = performance.now();
    const due = now-offset-SK_DELAY_MS;
    if (now-lastReceipt >= 1000 || (lastFrame !== null && now-lastFrame > SK_DELAY_MS)) {
      queue = [];
      masks = current;
      floor = lastNow;
    } else if (queue.length && queue[0].ms <= due) {
      // Share the presentation instant without collapsing equal-time masks.
      let changed = false;
      const ms = queue[0].ms;
      while (queue.length && queue[0].ms === ms) {
        if (queue[0].masks && changed) break;
        const event = queue.shift();
        if (event.masks) {
          masks = event.masks;
          changed = true;
        } else timing.accept(event);
      }
    } else {
      lastFrame = now;
      if (queue.length) frame = requestAnimationFrame(tick);
      return;
    }
    lastFrame = now;
    visuals.paint(desk.model,'frame');
    if (queue.length) frame = requestAnimationFrame(tick);
  }
  function samples(m,reason) {
    if (!m.online) reset();
    if (reason === 'snapshot') ingest(m.data,timing.ingest(m));
    const raw = byId('details').open;
    const values = matchMedia('(prefers-reduced-motion: reduce)').matches ? current : masks;
    const rgb = [], zones = [];
    if (values) {
      names.forEach((name,z) => {
        const palette = m.data?.settings?.colors?.[name];
        for (let bit=0; bit<8; bit++) {
          const on = values[z] & (1 << bit);
          rgb.push(...(on ? lights[z*8+bit].color : dark));
          if (raw) zones.push(...(on && visuals.bytes(palette,3) ? palette : dark));
        }
      });
    }
    const pod = byId('pod');
    const reading = (values || []).map(v => v.toString(2).padStart(8,'0'));
    return [{
      key:'pod', rgb, bounds:i => visuals.bounds(lights[i].edge,0,1),
      draw() {
        lights.forEach(({edge,lamp},i) => {
          const on = values[i>>3] & (1 << (i%8));
          edge.setAttribute('visibility', on ? 'visible' : 'hidden');
          lamp.setAttribute('fill',on ? SK_COLORS[names[i>>3]] : '#20272b');
        });
        pod.setAttribute('aria-label','Logical masks · ' + reading.join(', '));
        pod.hidden = false;
      },
      clear() { pod.hidden = true; }
    },{
      key:'zones', rgb:zones, bounds:i => visuals.bounds(lights[i].cell,0,1),
      draw() {
        for (let i=0; i<lights.length; i++) {
          const cell = lights[i].cell;
          const on = values[i>>3] & (1 << (i%8));
          cell.style.background = 'rgb('+zones.slice(i*3,i*3+3).join(',')+')';
          cell.classList.toggle('set',!!on);
        }
        byId('zones').hidden = false;
      },
      clear() { byId('zones').hidden = true; }
    },{
      key:'binary', bounds:i => visuals.bounds(byId('mask-'+names[i>>3]), i%8,8), rgb:rgb.map((_,i) => values[i/3>>3] & (1 << (Math.floor(i/3)%8)) ? 174 : 32),
      draw() { names.forEach((name,i) => put('mask-'+name,reading[i])); },
      clear() { names.forEach(name => put('mask-'+name,'—')); }
    }];
  }
  return {samples, buffered:() => buffered};
})();
