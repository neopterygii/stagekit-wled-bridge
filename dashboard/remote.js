const actionDialog = byId('confirm-action');
let confirmation;
function confirmControl(id,title,body,accept,eligible,run) {
  if (actionDialog.open || !eligible(desk.model)) return;
  confirmation = {id,eligible,run,generation:desk.generation};
  put('confirm-title',title);
  put('confirm-body',body);
  put('accept-action',accept);
  actionDialog.showModal();
  byId('cancel-action').focus();
}
function dismissControl() {
  if (!actionDialog.open) return;
  const source = byId(confirmation.id);
  actionDialog.close();
  confirmation = null;
  if (!source.disabled) source.focus();
  else byId('check-heading').focus();
}
byId('cancel-action').onclick = dismissControl;
actionDialog.oncancel = e => {
  e.preventDefault();
  dismissControl();
};
byId('accept-action').onclick = () => {
  if (!actionDialog.open) return;
  const intent = confirmation;
  dismissControl();
  if (intent.generation === desk.generation && intent.eligible(desk.model)) intent.run();
};

desk.register((m,reason) => {
  if (reason === 'paint' && !desk.model) return;
  byId('remote').disabled = !m.writable;
  const s = m.data?.settings;
  const warning = !m.online ? 'Status unavailable. A test or flash may still be running.' :
    !m.writable ? 'Read only · Unsupported bridge status' : '';
  put('look-state', warning || (!s ? 'Look settings unavailable' : ''));
  put('check-state', warning);
  if (reason === 'snapshot' || reason === 'offline') {
    buildEffects(s);
    buildPalettes(s);
  }
  edits.update(m,reason);
  edits.redraw();
  idleEditor(m,reason);
  showPower(m);
  checks(m,reason);
  if (confirmation && (confirmation.generation !== desk.generation ||
      !confirmation.eligible(m) || desk.view !== 'check')) {
    dismissControl();
    desk.message('Status changed. Review the action again.');
  }
});
