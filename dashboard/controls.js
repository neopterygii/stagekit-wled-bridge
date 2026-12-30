// One coordinator for Look and Check. Each job object is a distinct intent.
// Only the latest job for a field can change its feedback or confirm on SSE.
const edits = (() => {
  const fields = new Map();
  const queue = new Map();
  // Stops bypass the edit queue. Wait for all outstanding settings replies
  // (including a preempting End flash) before sending the next ordinary patch.
  const sending = new Set();

  function post(route, options) {
    switch (route) {
      case 'settings': return fetch('/api/settings', { method: 'POST', ...options });
      case 'test': return fetch('/api/test', { method: 'POST', ...options });
      case 'power': return fetch('/api/power', { method: 'POST', ...options });
    }
    throw Error('Unknown control route');
  }

  function add(id, options) {
    const slot = byId(id + '-result');
    const status = document.createElement('p');
    status.id = id + '-status';
    status.setAttribute('role', 'status');
    slot.appendChild(status);
    const field = {id, status, format: String, ...options};
    fields.set(id, field);
    if (field.path) {
      for (const [suffix, label, handler] of [
        ['retry', 'Retry', () => submit(field, field.draft, true)],
        ['current', 'Use current', () => reset(field)],
      ]) {
        const button = document.createElement('button');
        button.id = id + '-' + suffix;
        button.textContent = label;
        button.onclick = handler;
        slot.appendChild(button);
        if (suffix === 'current') field.discard = button;
        else field.retry = button;
        button.hidden = true;
      }
    }
    return field;
  }

  function eligible(field, value) {
    const m = desk.model;
    return m.writable && (!field.path || field.valid(field.current)) &&
      (!field.guard || field.guard(m, value));
  }

  function display(field, value) {
    return value == null ? '—' : field.format(value);
  }

  function draw(field) {
    const {job, draft, current, error, status} = field;
    const currentText = display(field, current);
    const enabled = eligible(field, draft);
    field.draw?.(draft ?? current, enabled);
    let text = field.result || '';
    if (job) text = job.accepted ? job.pending : 'Applying…';
    if (error) {
      text = 'Could not confirm · ' + error;
      if (field.path) text += ' · Draft ' + display(field, draft);
    }
    if (field.path && (job || error || draft != null)) text += ' · Current ' + currentText;
    put(status.id, text);
    status.className = error ? 'error' : job ? 'amber' : 'accent';
    if (field.path) {
      field.retry.hidden = !error;
      field.discard.hidden = !error;
      field.retry.disabled = field.editing || !enabled || sending.size > 0 || !field.valid(draft);
      field.discard.disabled = !desk.model.writable || !field.valid(current);
    }
  }

  function reset(field) {
    field.editing = false;
    field.draft = field.error = field.result = null;
    draw(field);
  }

  function redraw() {
    for (const field of fields.values()) draw(field);
  }

  function finish(job, error) {
    clearTimeout(job.timer);
    const field = job.field;
    if (field.job !== job) return;
    field.job = null;
    field.error = error;
    field.result = '';
    if (!error) {
      field.result = field.path ? 'Applied · ' + display(field, field.current) : job.done;
      field.draft = null;
    }
    draw(field);
    if (error && job.stop) desk.message('Could not confirm · ' + job.name + '. Retry in Check.');
    if (error && job.shortCheck && desk.model.writable) desk.paint();
  }

  function release(job) {
    if (!sending.delete(job) || sending.size) return;
    for (const [field, next] of queue) {
      queue.delete(field);
      if (eligible(field, next.value) && field.valid(next.value)) {
        send(next);
        break;
      }
      finish(next, 'Review the latest status before retrying.');
    }
    redraw();
  }

  async function send(job) {
    const {field, route, generation} = job;
    if (route === 'settings') sending.add(job);
    const active = () => field.job === job && generation === desk.generation;
    if (typeof AbortController === 'function') job.controller = new AbortController();
    job.timer = setTimeout(() => {
      job.controller?.abort();
      if (active()) finish(job, 'Request timed out. Check the current state.');
      release(job);
    }, 5000);
    try {
      const response = await post(route, {signal:job.controller?.signal, headers: {'Content-Type':'application/json'},
        body: JSON.stringify(job.body)});
      const j = await response.json().catch(() => null);
      if (!active()) return;
      const reason = {400: 'Invalid value', 403: 'Bridge refused the request. Check the page origin.',
        409: 'Sender or override conflict. Check current activity.'}[response.status];
      if (!response.ok || j?.status !== 'ok' || typeof j.message !== 'string') {
        const detail = typeof j?.message === 'string' ? j.message : '';
        finish(job, [reason || (response.ok ? 'Invalid reply' : 'HTTP ' + response.status), detail].join(' '));
        return;
      }
      clearTimeout(job.timer);
      job.accepted = true;
      // A short check can end between snapshots, even before the POST reply.
      if (field.path || job.shortCheck) {
        job.timer = setTimeout(() => {
          if (active()) finish(job, 'Status did not match within 3 s.');
        }, 3000);
      }
      draw(field);
    } catch {
      if (active()) finish(job, 'Reply lost. Check the connection and current state.');
    } finally {
      release(job);
    }
  }

  function begin(field, intent) {
    if (field.job && !sending.has(field.job)) {
      clearTimeout(field.job.timer);
      field.job.controller?.abort();
    }
    const job = {field, generation: desk.generation, pending:'Applying…', ...intent};
    field.error = field.result = null;
    field.job = job;
    draw(field);
    if (job.route === 'settings' && sending.size && !job.stop) queue.set(field, job);
    else send(job);
  }

  function submit(field, value, retry = false) {
    if (!eligible(field, value)) return;
    if (!field.valid(value)) {
      field.error = 'Check the allowed values.';
      draw(field);
      return;
    }
    if (retry && sending.size) return;
    if (field.job && same(field.job.value, value)) return;
    if (!retry && !field.job && same(value, field.current)) {
      reset(field);
      return;
    }
    field.draft = value;
    const body = field.path.split('.').reverse().reduce((part, key) => ({[key]: part}), value);
    begin(field, {route:'settings', value, body, matches: () => same(field.current, value)});
  }

  function command(field, intent) {
    if (!desk.model.writable || (!intent.stop && field.job)) return;
    if (intent.stop && field.job?.stop && !field.job.accepted) return;
    if (intent.route === 'settings' && sending.size && !intent.stop) {
      field.error = 'Another edit is sending. Try again when it finishes.';
      draw(field);
      return;
    }
    begin(field, intent);
  }

  const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  function update(m, reason) {
    if (reason !== 'snapshot' && reason !== 'offline') return;
    const settings = m.data?.settings;
    if (!m.writable) {
      queue.clear();
      for (const job of sending) {
        clearTimeout(job.timer);
        job.controller?.abort();
      }
      sending.clear();
    }
    for (const field of fields.values()) {
      if (field.path) {
        const value = field.path.split('.').reduce((part, key) => part?.[key], settings);
        field.current = field.valid(value) ? value : null;
      }
      const job = field.job;
      if (!m.writable) {
        if (field.editing) {
          field.interrupt?.();
          field.editing = false;
          field.draft = field.readDraft ? field.readDraft() :
            field.input.value === '' ? null : Number(field.input.value) / (field.scale || 1);
          field.error = 'Edit interrupted. Review before retrying.';
        }
        if (job) {
          job.controller?.abort();
          finish(job, 'Status unavailable. Check again after reconnecting.');
        }
        field.result = '';
      } else if (job?.accepted && reason === 'snapshot' && job.matches(m)) {
        finish(job);
      } else if (field.path && field.result && !same(field.last, field.current)) {
        field.result = '';
      }
      field.last = field.current;
    }
  }
  return {add, draw, redraw, reset, submit, command, update, eligible, same};
})();

// Local edits are independent of a previously submitted value even if that
// value is confirmed during a drag, keyboard repeat or numeric entry.
function controlElement(parent, tag, id, text) {
  const el = document.createElement(tag);
  if (id) el.id = id;
  if (text) el.textContent = text;
  parent.appendChild(el);
  return el;
}

function settingField(id, title, options = {}) {
  const slot = byId(id + '-field');
  slot.classList.add('edit');
  const label = controlElement(slot, 'label', id + '-label', title);
  label.setAttribute('for', id);
  const line = controlElement(slot, 'div', id + '-line');
  const input = controlElement(line, options.select ? 'select' : 'input', id);
  controlElement(slot, 'div', id + '-result');
  const field = edits.add(id, {input, label, path:id, ...options});
  return field;
}

function integerBetween(value, limit) {
  return Number.isInteger(value) && value >= 0 && value <= limit;
}

function bindRange(input, preview, commit, cancel) {
  let gesture = '';
  const keys = ['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End','PageUp','PageDown'];
  input.onpointerdown = () => { gesture = 'pointer'; };
  input.onkeydown = e => {
    if (keys.includes(e.key)) gesture = 'key';
    if (e.key === 'Escape') reset();
  };
  function reset() {
    gesture = '';
    cancel();
  }
  function finish() {
    gesture = '';
    commit(Number(input.value));
  }
  input.oninput = () => preview(Number(input.value));
  input.onchange = () => { if (!gesture) finish(); };
  input.onkeyup = e => { if (gesture === 'key' && keys.includes(e.key)) finish(); };
  input.onblur = () => { if (gesture === 'key') finish(); };
  input.onpointerup = () => { if (gesture === 'pointer') finish(); };
  input.onpointercancel = reset;
  return () => { gesture = ''; };
}

function numberControl(id, title, path, {max=255, step=1, unit='', percent=false, guard, exact=false} = {}) {
  const field = id === 'brightness' ?
    edits.add(id, {path, input:byId('brightness-slider')}) : settingField(id, title, {path, guard});
  const {input} = field;
  const readMax = () => typeof max === 'function' ? max() : max;
  const scale = percent ? 100 : 1;
  field.scale = scale;
  const position = value => Math.round(value * scale);
  field.valid = v => percent ? Number.isFinite(v) && v >= 0 && v <= 1 : integerBetween(v, readMax());
  field.format = v => id === 'brightness' ? Math.round(100*v/255) + '%, ' + v + ' of 255' :
    percent ? position(v) + '%' : exact ? v + ' ms' : String(v) + unit;
  input.type = exact ? 'number' : 'range';
  input.min = '0';
  input.step = '1';
  if (field.label) {
    const line = byId(id + '-line');
    line.className = exact ? 'range exact' : 'range';
    line.removeChild(input);
    const less = controlElement(line, 'button', id + '-less', '−');
    line.appendChild(input);
    const more = controlElement(line, 'button', id + '-more', '+');
    for (const [button, action] of [[less,'Decrease'], [more,'Increase']]) {
      button.setAttribute('aria-label', action + ' ' + title + ' by ' + step);
    }
  }

  const less = byId(id + '-less'), more = byId(id + '-more');
  function clear() {
    field.editing = false;
    edits.draw(field);
  }
  function commit(raw) {
    if (input.value === '' || !integerBetween(raw, readMax())) {
      field.editing = true;
      field.error = 'Enter a whole number from 0 to ' + readMax() + '.';
      edits.draw(field);
      return;
    }
    field.editing = false;
    edits.submit(field, raw / scale);
  }
  if (exact) {
    input.oninput = () => { field.editing = true; };
    input.onchange = () => commit(Number(input.value));
    input.onkeydown = e => { if (e.key === 'Escape') clear(); };
  } else {
    field.interrupt = bindRange(input, () => {
      field.editing = true;
      edits.draw(field);
    }, commit, clear);
  }
  function shift(delta) {
    if (input.disabled) return;
    const value = Math.min(readMax(), Math.max(0, Number(input.value) + delta));
    input.value = String(value);
    commit(value);
  }
  less.onclick = () => shift(-step);
  more.onclick = () => shift(step);
  field.draw = (value, enabled) => {
    input.disabled = less.disabled = more.disabled = !enabled;
    const limit = readMax();
    if (Number.isInteger(limit)) input.max = String(limit);
    if (!field.editing && value != null && input.value !== String(position(value))) {
      input.value = String(position(value));
    }
    const shown = field.editing && input.value !== '' ? Number(input.value)/scale : value;
    const text = field.valid(shown) ? field.format(shown) : '—';
    if (!exact) input.setAttribute('aria-valuetext', text);
    if (id === 'brightness') {
      const parts = text.split(', ');
      put('brightness-value', parts[0]);
      put('brightness-raw', parts[1] || '');
    }
    else put(id+'-label', title + (exact ? ' · 0–' + (limit ?? '—') + ' ms' : ' ' + text));
  };
  return field;
}

function choiceControl(id, title, path, options, numeric=false) {
  const field = settingField(id, title, {path, select:true});
  const {input} = field;
  const entries = () => Object.entries(options() || {});
  field.valid = value => (numeric ? Number.isInteger(value) : typeof value === 'string') &&
    entries().some(([key]) => key === String(value));
  field.format = value => options()?.[value] || String(value);
  input.onchange = () => edits.submit(field, numeric ? Number(input.value) : input.value);
  field.draw = (value, enabled) => {
    input.disabled = !enabled;
    const items = entries();
    const signature = JSON.stringify(items);
    if (signature !== field.signature) {
      input.innerHTML = '';
      for (const [key, name] of items) controlElement(input, 'option', '', name).value = key;
      field.signature = signature;
    }
    if (input.value !== String(value)) input.value = value == null ? '' : String(value);
  };
  return field;
}
