function fmtTime(s) {
  if (s <= 0) return '';
  const m = Math.floor(s / 60);
  const sec = s % 60;
  return m > 0 ? m + 'm ' + sec + 's' : sec + 's';
}

function updateRender(r) {
  if (!r) return;
  const fps = document.getElementById('render-fps');
  const gap = document.getElementById('render-gap');
  const work = document.getElementById('render-work');
  const stalls = document.getElementById('render-stalls');

  fps.textContent = r.fps + ' FPS';
  gap.textContent = 'gap ' + r.gap_ms_avg.toFixed(1) + '/' + r.gap_ms_max.toFixed(1) + 'ms';
  work.textContent = 'work ' + r.work_ms_avg.toFixed(1) + '/' + r.work_ms_max.toFixed(1) + 'ms';

  const restarts = r.restarts || 0;
  const stall_text = r.stalls + ' stalls, ' + r.skipped + ' skips' +
    (restarts ? ', ' + restarts + (restarts === 1 ? ' restart' : ' restarts') : '');
  stalls.textContent = stall_text;
  stalls.style.color = (r.stalls > 0 || r.skipped > 0 || restarts > 0) ? 'var(--red)' : 'var(--dim)';

  // Flag the card if gap max exceeds 2x target
  const card = document.getElementById('render-card');
  if (r.gap_ms_max > r.target_ms * 2) {
    card.style.borderColor = 'var(--red)';
  } else {
    card.style.borderColor = '';
  }

  // DDP send stats
  const ddp = r.ddp;
  if (ddp) {
    const sendEl = document.getElementById('ddp-send-time');
    const errEl = document.getElementById('ddp-errors');
    sendEl.textContent = 'send ' + ddp.send_us_avg.toFixed(0) + '/' + ddp.send_us_max.toFixed(0) + 'µs';
    if (ddp.send_errors > 0) {
      errEl.textContent = ' · ' + ddp.send_errors + ' errors';
      errEl.style.color = 'var(--red)';
      document.getElementById('ddp-card').style.borderColor = 'var(--red)';
    } else {
      errEl.textContent = '';
      errEl.style.color = 'var(--dim)';
      document.getElementById('ddp-card').style.borderColor = '';
    }
  }
}

function updatePower(p) {
  if (!p) return;
  const dot = document.getElementById('power-dot');
  const state = document.getElementById('power-state');
  const timer = document.getElementById('power-timer');
  const btn = document.getElementById('btn-power');
  const wifiEl = document.getElementById('wifi-info');
  // WiFi info (updated every ~30s)
  const w = p.wifi;
  if (w && w.signal) {
    const sigColor = w.signal >= 60 ? 'var(--green)' : w.signal >= 30 ? 'var(--yellow)' : 'var(--red)';
    wifiEl.innerHTML = 'WiFi: <span style="color:' + sigColor + '">' + w.signal + '%</span> (' + w.rssi + ' dBm) &middot; ch' + w.channel + ' &middot; ' + w.bssid;
  } else if (p.reachable) {
    wifiEl.textContent = 'WiFi: polling...';
  } else {
    wifiEl.textContent = '';
  }
  if (!p.reachable) {
    dot.className = 'status-dot off';
    state.textContent = 'Unreachable';
    btn.textContent = 'Turn On';
    timer.textContent = 'WLED device not responding';
    return;
  }
  if (p.on) {
    dot.className = 'status-dot on';
    // Powered is not the same as driven. "Live" means our DDP frames own the
    // pixels; "Idle" means the strip is powered and owned but WLED is
    // rendering the idle look itself.
    // `mode` is absent only if the page outlives a bridge upgrade mid-session;
    // "On" is the honest answer when we cannot tell live from idle.
    state.textContent = p.mode ? (p.mode === 'live' ? 'Live' : 'Idle') : 'On';
    btn.textContent = 'Turn Off';
    if (p.enabled && p.remaining > 0) {
      timer.textContent = 'Auto-off in ' + fmtTime(p.remaining);
    } else {
      timer.textContent = p.enabled ? 'Waiting for timeout...' : 'Auto-off disabled';
    }
  } else {
    dot.className = 'status-dot off';
    state.textContent = 'Off';
    btn.textContent = 'Turn On';
    timer.textContent = p.enabled ? 'Will auto-on when YARG starts' : 'Auto-off disabled';
  }
}
