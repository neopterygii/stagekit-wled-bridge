let activePattern = "";
function sendTest(action, extra) {
  const body = { action: action };
  if (extra) Object.assign(body, extra);
  body.bpm = parseInt(document.getElementById('test-bpm').value);
  return fetch('/api/test', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify(body) })
    .then(r => r.json().then(j => {
      testRefused = r.ok ? '' : (j.message || 'Request refused');
      showTestNote();
      return r.ok;
    }))
    .catch(() => false);
}

let testRefused = '';
let testEnded = '';
function showTestNote() {
  const ended = { timeout: 'Test pattern stopped after 10 minutes.',
                  yarg: 'Test pattern stopped: YARG started sending.' }[testEnded] || '';
  const el = document.getElementById('test-note');
  el.textContent = testRefused || ended;
  el.style.display = el.textContent ? '' : 'none';
}

function highlightActivePattern(pattern) {
  document.querySelectorAll('#cue-btns .test-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.pattern === pattern);
  });
  activePattern = pattern;
}

// Wire up cue buttons
document.querySelectorAll('#cue-btns .test-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    sendTest('pattern', { pattern: btn.dataset.pattern }).then(ok => {
      if (ok) highlightActivePattern(btn.dataset.pattern);
    });
  });
});

// Wire up strobe buttons
document.querySelectorAll('#strobe-btns .test-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    sendTest('strobe', { level: btn.dataset.strobe }).then(ok => {
      if (!ok) return;
      document.querySelectorAll('#strobe-btns .test-btn').forEach(b => b.classList.remove('active'));
      if (btn.dataset.strobe !== 'off') btn.classList.add('active');
    });
  });
});

// BPM slider
const bpmSlider = document.getElementById('test-bpm');
const bpmVal = document.getElementById('test-bpm-val');
bpmSlider.addEventListener('input', () => {
  bpmVal.textContent = bpmSlider.value;
  sendTest('bpm', { bpm: parseInt(bpmSlider.value) });
});
