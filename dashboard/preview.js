// ── Live strip + per-layer preview ──────────────────────────────
const LAYER_LABELS = { wash: 'Wash', motion: 'Motion', sparkle: 'Sparkle',
  flash: 'Flash', bonus: 'Bonus', note: 'Notes', vocal: 'Vocals' };
let layerRowsBuilt = false;

function drawStripCanvas(canvas, cells, rgb) {
  if (!canvas) return;
  if (canvas.width !== cells) canvas.width = cells;
  const ctx = canvas.getContext('2d');
  const img = ctx.createImageData(cells, 1);
  for (let i = 0; i < cells; i++) {
    const o = i * 3, p = i * 4;
    img.data[p]     = rgb && rgb.length ? (rgb[o] || 0) : 0;
    img.data[p + 1] = rgb && rgb.length ? (rgb[o + 1] || 0) : 0;
    img.data[p + 2] = rgb && rgb.length ? (rgb[o + 2] || 0) : 0;
    img.data[p + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
}

function buildLayerRows(layers, cells) {
  const container = document.getElementById('layer-rows');
  container.innerHTML = '';
  for (const L of layers) {
    const row = document.createElement('div');
    row.className = 'layer-row';
    row.id = 'layer-row-' + L.name;
    const label = LAYER_LABELS[L.name] || L.name;
    row.innerHTML = '<span class="layer-name">' + label + '</span>' +
      '<canvas class="layer-canvas" id="layer-canvas-' + L.name + '" width="' + cells + '" height="1"></canvas>';
    container.appendChild(row);
  }
  layerRowsBuilt = true;
}

// The preview is a picture of the strip, not of the render buffer. When the
// bridge is not sending, the server sends empty pixel lists and a `source` of
// "idle" or "off" — the canvases below then draw black, which is what the
// strip is actually doing. The layer rows are kept (dimmed and blanked) rather
// than removed so the panel does not collapse and reflow every time a song
// ends.
function updatePreview(p) {
  if (!p) return;
  const cells = p.cells;
  const live = p.source === undefined || p.source === 'live';
  drawStripCanvas(document.getElementById('strip-canvas'), cells, live ? p.strip : null);
  if (!layerRowsBuilt && p.layers && p.layers.length) buildLayerRows(p.layers, cells);
  const rows = document.querySelectorAll('.layer-row');
  if (!live) {
    rows.forEach(row => {
      row.classList.add('idle');
      drawStripCanvas(row.querySelector('.layer-canvas'), cells, null);
    });
    return;
  }
  if (p.layers) {
    for (const L of p.layers) {
      const row = document.getElementById('layer-row-' + L.name);
      if (row) row.classList.toggle('idle', !L.active);
      drawStripCanvas(document.getElementById('layer-canvas-' + L.name), cells,
                      L.active ? L.rgb : null);
    }
  }
}

function updateBeat(d) {
  const dot = document.getElementById('beat-dot');
  const num = document.getElementById('beat-num');
  // beat_phase ramps 0→1 within each beat; (1-phase) gives a decaying pulse
  // that flashes on each beat and fades toward the next.
  const bp = typeof d.beat_phase === 'number' ? d.beat_phase : 1;
  const pulse = 1 - bp;
  const live = (d.connected || d.test_active) && d.bpm > 0;
  dot.style.opacity = live ? (0.25 + 0.75 * pulse).toFixed(2) : '0.2';
  dot.style.transform = 'scale(' + (live ? (0.75 + 0.45 * pulse) : 0.75).toFixed(2) + ')';
  num.textContent = live ? ((d.bar_beat || 0) + 1) : '\u2014';
}
