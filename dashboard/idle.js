function validRGB(value) {
  return Array.isArray(value) && value.length === 3 && value.every(v => integerBetween(v,255));
}

const idleEditor = (() => {
  let choices = {}, loading = false, attempted = false;
  const details = byId('idle-look');
  const mode = choiceControl('idle-mode','Mode','idle.mode', () => {
    const names = {preset:'WLED preset',black:'Black · stay on',off:'Off at grace'};
    const modes = currentSettings()?.idle_modes;
    if (!Array.isArray(modes)) return {};
    return Object.fromEntries(modes.filter(k => Object.hasOwn(names,k)).map(k => [k,names[k]]));
  });
  const preset = () => mode.current === 'preset' && (mode.draft ?? mode.current) === 'preset';
  numberControl('idle-grace','Grace period','idle.grace_seconds',{max:300, unit:' s'});
  for (const key of ['brightness','speed','intensity']) {
    numberControl('idle-'+key,'Idle '+key,'idle.'+key,{guard:preset});
  }

  for (const key of ['effect','palette']) {
    const field = choiceControl('idle-'+key, labelCase(key), 'idle.'+key, () => {
      const items = {...choices[key+'s']};
      const id = currentSettings()?.idle?.[key];
      if (integerBetween(id,255) && !Object.hasOwn(items,id)) items[id] = id + ' · Unlisted';
      return items;
    },true);
    field.guard = (_, value) => preset() && !!choices[key+'s'] &&
      (value == null || Object.hasOwn(choices[key+'s'],value));
    const draw = field.draw;
    field.draw = (value, enabled) => {
      draw(value,enabled);
      put(field.label.id, labelCase(key) + ' · ' + (value == null ? '—' : field.format(value)));
    };
  }

  const color = settingField('idle-color', 'Color', {path:'idle.color', valid:validRGB, guard:preset});
  color.input.type = 'color';
  const channels = ['Red','Green','Blue'].map(name => {
    const id = 'idle-' + name.toLowerCase();
    const el = controlElement(byId('idle-color-line'),'input',id);
    el.setAttribute('aria-label', 'Idle ' + name + ' (0 to 255)');
    el.type = 'number';
    el.min = '0';
    el.max = '255';
    el.oninput = () => { color.editing = true; };
    el.onchange = () => {
      const rgb = color.readDraft();
      color.editing = false;
      edits.submit(color,rgb);
    };
    return el;
  });
  color.readDraft = () => channels.map(c => c.value === '' ? null : Number(c.value));
  color.input.onchange = () => {
    const hex = color.input.value;
    if (/^#[0-9a-f]{6}$/i.test(hex)) {
      edits.submit(color,[1,3,5].map(i => parseInt(hex.slice(i,i+2),16)));
    }
  };
  color.draw = (value, enabled) => {
    color.input.disabled = !enabled;
    channels.forEach((c,i) => {
      c.disabled = !enabled;
      if (!color.editing && validRGB(value) && c.value !== String(value[i])) c.value = String(value[i]);
    });
    if (validRGB(value)) {
      const hex = '#' + value.map(v => v.toString(16).padStart(2,'0')).join('');
      if (color.input.value !== hex) color.input.value = hex;
    }
  };

  async function load() {
    if (loading || !desk.model.online || !details.open) return;
    const generation = desk.generation;
    loading = attempted = true;
    put('choices-state','Loading choices…');
    byId('choices-retry').hidden = true;
    try {
      const response = await fetch('/api/wled');
      if (!response.ok) throw Error();
      const caps = await response.json();
      if (generation !== desk.generation) return;
      for (const key of ['effects','palettes']) {
        if (!Array.isArray(caps?.[key])) continue;
        const names = {};
        caps[key].slice(0,256).forEach((name,i) => {
          if (typeof name === 'string' && name.trim()) names[i] = i + ' · ' + name;
        });
        if (Object.keys(names).length) choices[key] = names;
      }
    } catch {
      // Leave current IDs in place. The operator can request the cache again.
    } finally {
      if (generation === desk.generation) {
        loading = false;
        const complete = choices.effects && choices.palettes;
        byId('choices-retry').hidden = !!complete;
        put('choices-state', complete ? '' : 'Choices unavailable');
        edits.redraw();
      }
    }
  }
  details.ontoggle = () => { if (!attempted && details.open) load(); };
  byId('choices-retry').onclick = load;
  return (m,reason) => {
    if (!m.online && loading) {
      loading = attempted = false;
      put('choices-state','');
    }
    if (reason !== 'paint' && details.open && !attempted && currentSettings()?.idle) load();
    byId('idle-preset').hidden = (mode.draft ?? mode.current) !== 'preset';
    put('idle-mode-text', 'Mode · ' + labelCase(m.mode) + ' (cached)');
  };
})();
