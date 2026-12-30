// ── Health: the bridge's anomaly feed (anomalies.py) ──────────────────────
function escHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
}
let anomalySeq = -1;
function updateAnomalies(a) {
  const card = document.getElementById('anomaly-card');
  const state = document.getElementById('anomaly-state');
  if (!a) {
    card.className = 'card health-card';
    state.innerHTML = '<span style="color:var(--dim);font-weight:400">Anomaly detection is off (ANOMALY_DETECTION=0)</span>';
    return;
  }
  const open = Array.isArray(a.open) ? a.open.filter(Boolean) : [];
  const alerts = open.filter(e => e.level === 'ALERT').length;
  const warns = open.filter(e => e.level === 'WARN').length;
  card.className = 'card health-card' + (alerts ? ' alert' : warns ? ' warn' : '');
  if (alerts) {
    state.innerHTML = '<span class="status-dot off"></span>' + alerts + ' problem' + (alerts > 1 ? 's' : '') + ' right now';
  } else if (warns) {
    state.innerHTML = '<span class="status-dot" style="background:var(--yellow)"></span>' + warns + ' thing' + (warns > 1 ? 's' : '') + ' look' + (warns > 1 ? '' : 's') + ' off';
  } else {
    state.innerHTML = '<span class="status-dot on"></span>All clear';
  }
  document.getElementById('anomaly-open').innerHTML = open.map(e =>
    '<div class="health-item"><span class="pill lvl-' + e.level + '">' + e.level + '</span>' +
    '<span class="kind">' + escHtml(e.kind) + '</span>' +
    '<span class="msg">' + escHtml(e.msg) + ' &middot; ' + escHtml(e.cls) + '</span></div>').join('');
  const t = a.today || {};
  document.getElementById('anomaly-today').textContent =
    'today: ' + (t.alerts || 0) + ' alerts · ' + (t.warnings || 0) + ' warnings' +
    (a.song ? ' · ' + a.song : '') + (a.errors ? ' · detector errors ' + a.errors : '');
  if (a.seq === anomalySeq) return;   // the list only changes when an event arrives
  anomalySeq = a.seq;
  const recent = Array.isArray(a.recent) ? a.recent.filter(Boolean) : [];
  document.getElementById('anomaly-recent').innerHTML = recent.length ? recent.map(e =>
    '<div class="health-item"><span class="ts">' + escHtml(e.time) + '</span>' +
    '<span class="pill lvl-' + e.level + '">' + e.level + '</span>' +
    '<span class="kind">' + escHtml(e.kind) + '</span>' +
    '<span class="msg">' + escHtml(e.msg) + (e.song ? ' &middot; ' + escHtml(e.song) : '') + '</span>' +
    (e.evidence_file ? '<span class="ev">' + escHtml(e.evidence_file) + '</span>' : '') +
    '</div>').join('') : '<div class="health-item msg">Nothing yet today.</div>';
}
