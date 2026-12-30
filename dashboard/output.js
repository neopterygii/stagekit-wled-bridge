for (const [id,label,key] of [
  ['cue-fade','Cue fade','cue_fade_ms'], ['output-delay','Output delay','output_delay_ms']
]) {
  numberControl(id,label,key, {step:5, exact:true, max: () => currentSettings()?.[key+'_max']});
}
choiceControl('fps','Target FPS','fps', () => {
  const options = currentSettings()?.fps_options;
  return Array.isArray(options) ? Object.fromEntries(options.filter(n => Number.isInteger(n) && n > 0)
    .map(n => [n,n + ' FPS'])) : {};
},true);
choiceControl('direction','Direction','direction', () => ({normal:'Normal', reverse:'Reverse'}));

const powerEdit = edits.add('power', {});
const managerAvailable = m => m.writable && typeof m.data?.wled_power?.on === 'boolean';
function powerRequest(action) {
  const on = action === 'on';
  const name = on ? 'On' : 'Off';
  const allowed = m => managerAvailable(m) && m.data.wled_power.on !== on && !powerEdit.job;
  confirmControl('power-'+action, 'Power ' + name + '?',
    on ? 'WLED may show the idle look until input arrives.' : 'This turns off the lights. New activity can turn them back on.',
    'Power ' + name, allowed, () => {
      edits.command(powerEdit, {route:'power', body:{action}, pending:'Power requested · ' + name,
        matches: m => m.data.wled_power?.on === on, done:'Power · ' + name + ' (cached)'});
    });
}
byId('power-on').onclick = () => powerRequest('on');
byId('power-off').onclick = () => powerRequest('off');

function showPower(m) {
  const power = m.data?.wled_power;
  const available = managerAvailable(m);
  byId('power-on').disabled = !available || power.on || !!powerEdit.job;
  byId('power-off').disabled = !available || !power.on || !!powerEdit.job;
  const mode = labelCase(power?.mode);
  put('power-state', power ? mode + ' (cached) · ' +
    (power.reachable ? 'WLED replied' : 'No reply yet or probe failed') : 'Power manager unavailable');
  const seconds = power?.remaining;
  const duration = seconds >= 60 ? Math.ceil(seconds / 60) + ' min' : Math.ceil(seconds) + ' s';
  put('power-timer', !power ? '' : power.enabled === false ? 'Auto-off disabled' :
    power.on && Number.isFinite(seconds) ? 'Auto-off in ' + duration : '');
  const w = power?.wifi;
  const info = [
    Number.isFinite(w?.signal) && 'Wi-Fi ' + w.signal + '%',
    Number.isFinite(w?.rssi) && w.rssi + ' dBm',
    Number.isInteger(w?.channel) && 'channel ' + w.channel,
    w?.bssid,
  ];
  put('wifi-info', info.filter(Boolean).join(' · '));
}
