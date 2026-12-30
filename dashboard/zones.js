const ZONE_NAMES = ['red','green','blue','yellow'];
let ZONE_COLORS = { red: '#f85149', green: '#3fb950', blue: '#58a6ff', yellow: '#d29922' };
const ZONE_OFF = '#21262d';
let lastCue = '', lastStrobe = -1, lastBeat = -1, activePattern = '';
// Written once, on the first snapshot. The build cannot change under a
// running process, and rewriting it at 10 Hz would defeat text selection
// for anyone trying to copy the commit out of the page.
let buildShown = false;

function rgbToHex(r, g, b) {
  return '#' + ((1<<24)+(r<<16)+(g<<8)+b).toString(16).slice(1);
}

function updateZoneColors(colors) {
  if (!colors) return;
  for (const name of ZONE_NAMES) {
    if (colors[name]) {
      ZONE_COLORS[name] = rgbToHex(colors[name][0], colors[name][1], colors[name][2]);
    }
  }
  // Update zone swatches to match palette
  document.querySelectorAll('.zone-section').forEach(sec => {
    const label = sec.querySelector('.zone-label');
    if (!label) return;
    const zone = label.dataset.zone;
    if (zone && ZONE_COLORS[zone]) {
      const swatch = label.querySelector('.zone-swatch');
      if (swatch) swatch.style.background = ZONE_COLORS[zone];
    }
  });
  // The rows repaint only on a mask change, so recolour lit cells now.
  if (typeof skMasks !== 'undefined' && skMasks[0] !== -1) {
    const cur = skMasks.slice();
    skMasks = [-1, -1, -1, -1];
    skApply(cur);
  }
}

function initZones() {
  const container = document.getElementById('zones');
  for (const name of ['red','green','blue','yellow']) {
    const sec = document.createElement('div');
    sec.className = 'zone-section';
    const idx = ZONE_NAMES.indexOf(name) + 1;
    sec.innerHTML = '<div class="zone-label" data-zone="' + name + '"><span class="zone-swatch" style="background:' + ZONE_COLORS[name] + '"></span>Zone ' + idx + '</div><div class="led-row" id="zone-' + name + '"></div>';
    const row = sec.querySelector('.led-row');
    for (let i = 0; i < 8; i++) {
      const led = document.createElement('div');
      led.className = 'led';
      led.id = 'led-' + name + '-' + i;
      led.style.background = ZONE_OFF;
      row.appendChild(led);
    }
    container.appendChild(sec);
  }
}
