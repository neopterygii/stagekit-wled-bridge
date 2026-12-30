initZones();
initStageKit();

const evtSource = new EventSource('/events');
evtSource.onmessage = function(e) { update(JSON.parse(e.data)); };
evtSource.onerror = function() {
  document.getElementById('dot').className = 'status-dot off';
  document.getElementById('conn').textContent = 'Reconnecting...';
};
