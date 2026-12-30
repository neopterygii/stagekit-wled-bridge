function display(value, suffix='') {
  if (typeof value === 'string' && value) return value + suffix;
  return Number.isFinite(value) ? value + suffix : '—';
}

function performers(mask) {
  if (!Number.isInteger(mask) || mask < 0 || mask > 255) return '—';
  const labels = ['Guitar','Bass','Drums','Vocals','Keyboard'].filter((_, i) => mask & 1<<i);
  if (mask & 224) labels.push('Other');
  return labels.join(', ') || 'None';
}

function facts(m) {
  const d = m.data || {};
  const g = m.song ? m.game : null;
  const star = g?.star_power;
  const who = g?.performers;
  const active = Number.isInteger(star?.active_count) ? star.active_count + ' active' : '—';
  const tempo = m.test ? d.bpm : g?.bpm;
  byId('facts').hidden = !g && !m.test;
  put('section-term',m.test ? 'Source' : 'Section');
  put('section',m.test ? 'Local test' : display(g?.section));
  put('tempo-term',m.test ? 'Test tempo' : 'Tempo');
  put('tempo',Number.isFinite(tempo) && tempo > 0 ? +tempo.toFixed(1) + ' BPM' : '—');
  put('star',active);
  put('spotlight',performers(who?.spotlight));
  for (const id of ['star','spotlight']) byId(id+'-group').hidden = m.test;
  const bridge = m.song && m.cue !== m.bridgeCue ? 'Bridge cue · ' + m.bridgeCue : '';
  const info = [];
  if (g) {
    const camera = g.datagram_version >= 3 && d.camera_subject_id > 0 ?
      labelCase(d.camera_subject) + (d.camera_directed === true ? ' (directed)' :
        d.camera_directed === false ? '' : ' (priority unknown)') : '—';
    const meter = Number.isFinite(star?.charge) && star.charge >= 0 && star.charge <= 1 ?
      Math.round(100*star.charge) + '%' : '—';
    const venue = d.venue_size_id > 0 ? labelCase(d.venue_size) : '—';
    const auto = typeof d.auto_gen === 'boolean' ? d.auto_gen ? 'On' : 'Off' : '—';
    info.push('Spotlight ' + performers(who?.spotlight), 'Fullest meter ' + meter,
              'Singalong ' + performers(who?.singalong), 'Camera ' + camera,
              'Venue ' + venue, 'AUTO ' + auto);
  }
  put('context',info.join(' · ') || 'No song details');
  const diagnostic = [bridge];
  if (m.state === 'playing' && m.connected) {
    if (Number.isFinite(d.beat_phase)) diagnostic.push('Engine phase ' + d.beat_phase);
    if (Number.isFinite(d.bar_beat)) diagnostic.push('Engine bar beat ' + d.bar_beat);
  }
  put('diagnostic',diagnostic.filter(Boolean).join(' · '));
  put('strobe',Number.isFinite(d.strobe_hz) ? (d.strobe_hz ? d.strobe_hz + ' Hz' : 'Off') : '—');
  const fog = d.stagekit?.fog;
  put('fog',typeof fog === 'boolean' ? fog ? 'On' : 'Off' : '—');
}

const layerKeys = ['wash','motion','sparkle','flash','bonus','note','vocal'];
for (const key of layerKeys) {
  const row = document.createElement('div');
  const name = document.createElement('b');
  name.textContent = labelCase(key);
  row.appendChild(name);
  const value = document.createElement('small');
  value.id = 'level-'+key;
  row.appendChild(value);
  const canvas = document.createElement('canvas');
  canvas.id = 'layer-'+key;
  canvas.height = 1;
  canvas.hidden = true;
  canvas.setAttribute('role','img');
  canvas.setAttribute('aria-label',name.textContent + ' contribution');
  row.appendChild(canvas);
  byId('bands').appendChild(row);
}

function contributions(m) {
  const preview = m.data?.preview;
  const n = preview?.cells;
  const captured = m.live && !m.stopped && !m.calibration && preview?.source === 'live' &&
    Number.isInteger(n) && n > 0 && n <= 4096 && visuals.bytes(preview.strip,n*3);
  const layers = captured && Array.isArray(preview.layers) ? preview.layers : [];
  const visible = byId('details').open && byId('layers').open;
  return layerKeys.map(key => {
    const layer = layers.find(x => x?.name === key);
    const active = layer?.active === true && visuals.bytes(layer.rgb,3*n);
    const idle = layer?.active === false && visuals.bytes(layer.rgb,0);
    put('level-'+key,active ? 'Active · peak ' + Math.round(Math.max(...layer.rgb)*100/255) + '%' :
        idle ? 'Inactive' : 'Unavailable');
    return visuals.band(key,byId('layer-'+key),visible && active ? layer.rgb : []);
  });
}

desk.register(facts);
visuals.extend({
  samples(m,reason,reduced) {
    return [...stageKit.samples(m,reason), ...contributions(m),
            ...timing.rail(reduced)];
  },
  status(show,reduced,rapid) {
    const pod = byId('pod');
    const visible = show && !pod.hidden && desk.view === 'stage';
    pod.setAttribute('aria-hidden',String(!visible));
    if (visible) pod.removeAttribute('hidden');
    else pod.setAttribute('hidden','');
    byId('zones').hidden = !visible || !byId('details').open;
    byId('bands').hidden = !show;
    put('logic', !desk.model.online ? 'Unavailable' : !show ? byId('strip-note').textContent :
      !visible ? 'No sample' : reduced ? 'Static pattern' : stageKit.buffered() ?
        'Logical pattern · buffered 200 ms' : 'Logical pattern · static');
  }
});
for (const id of ['details','layers']) byId(id).ontoggle = () => desk.paint();
