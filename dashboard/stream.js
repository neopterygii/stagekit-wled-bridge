let subscription, deadline, retryTimer, backoff = 1000;

function clearLive() {
  if (!desk.model?.online && desk.model?.state === 'reconnecting') return;
  ++desk.generation;
  desk.model = normalize(null, 'reconnecting');
  renderPage('offline');
}
function disconnect() {
  clearTimeout(deadline);
  clearTimeout(retryTimer);
  subscription?.close();
  subscription = null;
  clearLive();
}
function replaceStream() {
  disconnect();
  if (document.hidden) return;
  retryTimer = setTimeout(connect, backoff);
  backoff = Math.min(8000, backoff * 2);
}
function armDeadline() {
  clearTimeout(deadline);
  deadline = setTimeout(replaceStream, 3000);
}
function connect() {
  if (document.hidden || subscription) return;
  const source = subscription = new EventSource('/events');
  armDeadline();
  source.onmessage = event => {
    if (subscription !== source) return;
    let data;
    try { data = JSON.parse(event.data); } catch { clearLive(); return; }
    if (!objectBlock(data) || typeof data.connected !== 'boolean' || typeof data.test_active !== 'boolean') {
      clearLive();
      return;
    }
    clearTimeout(retryTimer);
    backoff = 1000;
    armDeadline();
    desk.model = normalize(data, null, desk.model);
    renderPage('snapshot');
  };
  source.onerror = () => {
    if (subscription !== source) return;
    if (source.readyState === EventSource.CLOSED) replaceStream();
    else clearLive();
  };
}
byId('retry-stream').onclick = () => {
  disconnect();
  connect();
};
document.addEventListener('visibilitychange', () => document.hidden ? disconnect() : connect());
desk.model = normalize(null, 'connecting');
navigate(false);
connect();
