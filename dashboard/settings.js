const paletteColors = /*PALETTE_COLORS*/{};
const currentSettings = () => desk.model?.data?.settings;
const isSwitch = value => typeof value === 'boolean';
const brightnessEdit = numberControl('brightness', 'Brightness', 'brightness', {step:13});
for (const [id, title, key] of [
  ['strictness','Palette strictness','palette_strictness'],
  ['venue','Venue sparkle','venue_intensity'],
  ['section-bias','Section bias','section_intensity'],
]) numberControl(id, title, key, {percent:true, max:100});
numberControl('blur','Blur amount','blur_amount', {percent:true, max:100,
  guard: m => m.data.settings?.effects?.blur === true});

const paletteButtons = new Map();
const paletteEdit = edits.add('palette', {
  path:'palette',
  valid: key => typeof key === 'string' && typeof currentSettings()?.palettes?.[key] === 'string',
  format: key => currentSettings()?.palettes?.[key] || key,
  draw(value, enabled) {
    for (const [key, item] of paletteButtons) {
      const selected = key === this.current;
      item.button.disabled = !enabled;
      item.button.setAttribute('aria-pressed', String(selected));
      put(item.name.id, (selected ? '✓ ' : '') + this.format(key));
      item.button.classList.toggle('awaiting', !!this.job && key === value);
    }
  },
});

function buildPalettes(s) {
  const entries = Object.entries(s?.palettes || {}).filter(([,name]) => typeof name === 'string');
  for (const [key] of entries) {
    if (paletteButtons.has(key)) continue;
    const button = controlElement(byId('palettes'), 'button', 'palette-' + key);
    const swatch = controlElement(button, 'span');
    swatch.className = 'swatch';
    swatch.setAttribute('aria-hidden','true');
    const name = controlElement(button, 'span', 'palette-label-' + key);
    const colors = Array.from({length:4}, () => controlElement(swatch, 'i'));
    button.onclick = () => edits.submit(paletteEdit, key);
    paletteButtons.set(key, {button, swatch, name, colors});
  }
  for (const [key, item] of paletteButtons) {
    item.button.hidden = !paletteEdit.valid(key);
    const colors = Object.values(key === s?.palette ? s.colors || {} : paletteColors[key] || {});
    const rgb = colors.length === 4 && colors.every(validRGB);
    item.swatch.hidden = !rgb;
    if (rgb) colors.forEach((c,i) => { item.colors[i].style.backgroundColor = 'rgb(' + c.join(',') + ')'; });
  }
}

const effectFields = new Map();
const bandParts = {drums:'Drums', guitar:'Guitar', bass:'Bass', keys:'Keys', vocals:'Vocals'};

function bandOrder(s) {
  if (s.direction !== 'normal' && s.direction !== 'reverse') return '';
  if (s.effects?.mirror === true) {
    return 'Mirror is on. Both ends combine Drums and Vocals. Guitar and Keys also overlap.';
  }
  if (s.effects?.mirror !== false) return '';
  const order = Object.values(bandParts);
  if (s.direction === 'reverse') order.reverse();
  return order.join(' · ');
}

function buildEffects(s) {
  const registry = s?.effect_toggles || {};
  for (const [key, meta] of Object.entries(registry)) {
    if (key === 'calibration' || !/^[a-z][a-z0-9_]*$/.test(key) || typeof meta?.label !== 'string') continue;
    const id = 'effect-' + key;
    if (!effectFields.has(key)) {
      const target = ['blur','mirror'].includes(key) ? 'motion-effects' :
        key === 'venue_patterns' ? 'venue-effects' : 'effect-toggles';
      const slot = controlElement(byId(target), 'div', id + '-field');
      const field = settingField(id, meta.label, {path:'effects.' + key, valid:isSwitch,
        guard: () => typeof currentSettings()?.effect_toggles?.[key]?.label === 'string',
        format: v => v ? 'On' : 'Off',
      });
      field.input.type = 'checkbox';
      field.input.onchange = () => edits.submit(field, field.input.checked);
      field.draw = (value, enabled) => {
        field.input.checked = !!value;
        field.input.disabled = !enabled;
        slot.hidden = !field.guard() && !field.error && !field.job;
      };
      slot.classList.add('switch-row');
      controlElement(slot, 'small', id+'-help');
      if (key === 'band_layout') {
        controlElement(slot, 'small', id+'-order').className = 'accent';
        field.input.setAttribute('aria-describedby',id+'-help '+id+'-order');
      } else field.input.setAttribute('aria-describedby',id+'-help');
      effectFields.set(key, field);
    }
    put(id+'-label', meta.label);
    if (key === 'band_layout') {
      put(id+'-help','Group chart accents with their camera positions. Pitch travels inside Vocals. Try Band check in Check.');
      put(id+'-order',bandOrder(s));
    } else put(id+'-help', typeof meta.description === 'string' ? meta.description : '');
  }
}
