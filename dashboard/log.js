function addLog(msg) {
  const log = document.getElementById('log');
  const now = new Date().toLocaleTimeString();
  const el = document.createElement('div');
  el.className = 'log-entry';
  el.innerHTML = '<span class="ts">[' + now + ']</span> ' + msg;
  log.prepend(el);
  while (log.children.length > 200) log.removeChild(log.lastChild);
}
