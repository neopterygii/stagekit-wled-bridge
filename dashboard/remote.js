// Control synchronization and override commands.
desk.actions.stopTest = () => sendTest('stop');
desk.actions.endFlash = () => setEffect('calibration', false);
desk.register((model, reason) => {
  const d = model.data;
  byId('remote').disabled = byId('look-fields').disabled = !model.writable;
  if (!d) {
    for (const id of ['power-state', 'power-timer', 'wifi-info', 'test-note']) put(id, '');
    return;
  }
  if (reason === 'view' && desk.view === 'look') updatePalettePreview(d.settings?.colors);
  if (reason !== 'snapshot') return;
  if (!d.connected && testRefused.indexOf('YARG') === 0) testRefused = '';
  testEnded = d.test_ended || '';
  showTestNote();
  byId('btn-stop').style.display = model.test ? '' : 'none';
  if ((model.test ? d.test_pattern : '') !== activePattern) {
    highlightActivePattern(model.test ? d.test_pattern : '');
  }
  byId('btn-power').disabled = !d.wled_power;
  updatePower(d.wled_power);
  updateSettings(d.settings);
});
