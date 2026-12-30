desk.register(m => {
  const d = m.data;
  updateAnomalies(d?.anomalies);
  put('build-label',d?.version?.label || '');
  put('kitdata',m.online ? 'Strobe ' + (d.strobe_hz || 'Off') : '');
  put('facts',m.song ? m.game.section : '');
});
