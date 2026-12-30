function togglePower() {
  fetch('/api/power', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'toggle' }) });
}

// Brightness slider — sends raw 0-255 with light debouncing so we don't
// flood the bridge while dragging.
const brightnessSlider = document.getElementById('brightness-slider');
const brightnessPct = document.getElementById('brightness-pct');
let brightnessSendTimer = null;
let brightnessUserDragging = false;

function showBrightness(raw) {
  const pct = Math.round(raw / 255 * 100);
  brightnessPct.textContent = pct + '%';
}

function sendBrightness(raw) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ brightness: raw }) });
}

brightnessSlider.addEventListener('input', () => {
  brightnessUserDragging = true;
  const raw = parseInt(brightnessSlider.value);
  showBrightness(raw);
  clearTimeout(brightnessSendTimer);
  brightnessSendTimer = setTimeout(() => sendBrightness(raw), 80);
});
brightnessSlider.addEventListener('change', () => {
  brightnessUserDragging = false;
  // Final send to ensure the latest value lands even if a timer was queued.
  clearTimeout(brightnessSendTimer);
  sendBrightness(parseInt(brightnessSlider.value));
});

// Blur-amount slider — sends 0.0-1.0 (percent / 100) with the same debounce
// as brightness. Fog lifts the blur further on top of this at render time.
const blurSlider = document.getElementById('blur-slider');
const blurPct = document.getElementById('blur-pct');
let blurSendTimer = null;
let blurUserDragging = false;

function sendBlur(pct) {
  fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ blur_amount: pct / 100 }) });
}

blurSlider.addEventListener('input', () => {
  blurUserDragging = true;
  const pct = parseInt(blurSlider.value);
  blurPct.textContent = pct + '%';
  clearTimeout(blurSendTimer);
  blurSendTimer = setTimeout(() => sendBlur(pct), 80);
});
blurSlider.addEventListener('change', () => {
  blurUserDragging = false;
  clearTimeout(blurSendTimer);
  sendBlur(parseInt(blurSlider.value));
});

// Intensity sliders (venue sparkle, section bias) — same debounced POST as
// blur. `scale` divides the slider position to get the value sent: 100 for the
// 0-100% → 0.0-1.0 knobs, 1 for one sent in its own raw units (cue fade, in
// ms). Each returns its dragging-flag getter so the live update() poll can skip
// syncing the slider back while the user drags it.
function wireIntensitySlider(sliderId, pctId, settingsKey, scale = 100, unit = '%') {
  const slider = document.getElementById(sliderId);
  const pctEl = document.getElementById(pctId);
  let sendTimer = null;
  let dragging = false;
  const send = (pct) => fetch('/api/settings',
    { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ [settingsKey]: pct / scale }) });
  slider.addEventListener('input', () => {
    dragging = true;
    const pct = parseInt(slider.value);
    pctEl.textContent = pct + unit;
    clearTimeout(sendTimer);
    sendTimer = setTimeout(() => send(pct), 80);
  });
  slider.addEventListener('change', () => {
    dragging = false;
    clearTimeout(sendTimer);
    send(parseInt(slider.value));
  });
  return { slider, pctEl, isDragging: () => dragging, scale, unit };
}
const venueIntensity = wireIntensitySlider(
  'venue-intensity-slider', 'venue-intensity-pct', 'venue_intensity');
const sectionIntensity = wireIntensitySlider(
  'section-intensity-slider', 'section-intensity-pct', 'section_intensity');
const paletteStrictness = wireIntensitySlider(
  'palette-strictness-slider', 'palette-strictness-pct', 'palette_strictness');
const cueFade = wireIntensitySlider(
  'cue-fade-slider', 'cue-fade-ms', 'cue_fade_ms', 1, ' ms');
const outputDelay = wireIntensitySlider(
  'output-delay-slider', 'output-delay-ms', 'output_delay_ms', 1, ' ms');
