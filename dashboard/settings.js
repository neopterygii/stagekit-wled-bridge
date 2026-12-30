// Palette select
const paletteSelect = document.getElementById('palette-select');
let palettesPopulated = false;
paletteSelect.addEventListener('change', () => {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ palette: paletteSelect.value }) });
});

function updatePalettePreview(colors) {
  const preview = document.getElementById('palette-preview');
  preview.innerHTML = '';
  if (!colors) return;
  for (const [name, rgb] of Object.entries(colors)) {
    const swatch = document.createElement('div');
    swatch.style.cssText = 'flex:1;background:rgb(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ')';
    swatch.title = name;
    preview.appendChild(swatch);
  }
}

// Effect-layer toggles — built once from the registry the server sends, then
// their checked state is synced from each snapshot.
let effectsPopulated = false;
function setEffect(id, on) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ effects: { [id]: on } }) });
}
function buildEffectToggles(toggles, states) {
  const container = document.getElementById('effect-toggles');
  container.innerHTML = '';
  for (const [id, meta] of Object.entries(toggles)) {
    const on = !states || states[id] !== false;
    const item = document.createElement('div');
    item.className = 'toggle-item';
    item.innerHTML = '<div class="toggle-text"><div class="toggle-label">' + meta.label +
      '</div><div class="toggle-desc">' + meta.description + '</div></div>' +
      '<label class="switch"><input type="checkbox" data-effect="' + id + '"' +
      (on ? ' checked' : '') + '><span class="slider-sw"></span></label>';
    const input = item.querySelector('input');
    input.addEventListener('change', () => setEffect(id, input.checked));
    container.appendChild(item);
  }
}

// FPS buttons
let fpsPopulated = false;
function setFps(val) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ fps: val }) });
  highlightFps(val);
}
function highlightFps(val) {
  document.querySelectorAll('#fps-btns .test-btn').forEach(b => {
    b.classList.toggle('active', parseInt(b.dataset.fps) === val);
  });
  document.getElementById('fps-val').textContent = val;
}

// Direction toggle
function toggleDirection() {
  const current = document.getElementById('direction-val').textContent.toLowerCase();
  const next = current === 'normal' ? 'reverse' : 'normal';
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ direction: next }) });
}

function updateSettings(s) {
  if (!s) return;
  // Sync brightness slider from server value (skip while user is dragging
  // so our updates don't fight their input).
  if (typeof s.brightness === 'number' && !brightnessUserDragging) {
    if (parseInt(brightnessSlider.value) !== s.brightness) {
      brightnessSlider.value = s.brightness;
    }
    showBrightness(s.brightness);
  }
  // Sync blur slider from server value (skip while the user is dragging).
  if (typeof s.blur_amount === 'number' && !blurUserDragging) {
    const pct = Math.round(s.blur_amount * 100);
    if (parseInt(blurSlider.value) !== pct) {
      blurSlider.value = pct;
    }
    blurPct.textContent = pct + '%';
  }
  // Sync the intensity sliders from server values (skip while dragging).
  for (const [knob, key] of [[venueIntensity, 'venue_intensity'],
                             [sectionIntensity, 'section_intensity'],
                             [paletteStrictness, 'palette_strictness'],
                             [cueFade, 'cue_fade_ms'],
                             [outputDelay, 'output_delay_ms']]) {
    if (typeof s[key] === 'number' && !knob.isDragging()) {
      const pct = Math.round(s[key] * knob.scale);
      if (parseInt(knob.slider.value) !== pct) knob.slider.value = pct;
      knob.pctEl.textContent = pct + knob.unit;
    }
  }
  updateIdle(s.idle);
  // Populate palette dropdown once
  if (!palettesPopulated && s.palettes) {
    paletteSelect.innerHTML = '';
    for (const [key, label] of Object.entries(s.palettes)) {
      const opt = document.createElement('option');
      opt.value = key;
      opt.textContent = label;
      paletteSelect.appendChild(opt);
    }
    palettesPopulated = true;
  }
  if (paletteSelect.value !== s.palette) {
    paletteSelect.value = s.palette;
  }
  // Update color preview from palette colors
  if (s.colors) {
    updatePalettePreview(s.colors);
    updateZoneColors(s.colors);
  }
  // Populate FPS buttons once
  if (!fpsPopulated && s.fps_options) {
    const container = document.getElementById('fps-btns');
    container.innerHTML = '';
    for (const f of s.fps_options) {
      const btn = document.createElement('button');
      btn.className = 'test-btn';
      btn.dataset.fps = f;
      btn.textContent = f;
      btn.onclick = () => setFps(f);
      container.appendChild(btn);
    }
    fpsPopulated = true;
  }
  if (s.fps) highlightFps(s.fps);
  // Effect toggles — build once, then keep the switches in sync with server state
  if (!effectsPopulated && s.effect_toggles) {
    buildEffectToggles(s.effect_toggles, s.effects);
    effectsPopulated = true;
  }
  if (s.effects) {
    for (const [id, on] of Object.entries(s.effects)) {
      const input = document.querySelector('#effect-toggles input[data-effect="' + id + '"]');
      if (input && input.checked !== on) input.checked = on;
    }
  }
  // Sync direction
  if (s.direction) {
    const label = s.direction === 'reverse' ? 'Reverse' : 'Normal';
    document.getElementById('direction-val').textContent = label;
    document.getElementById('btn-direction').textContent = s.direction === 'reverse' ? 'Normal' : 'Reverse';
  }
}
