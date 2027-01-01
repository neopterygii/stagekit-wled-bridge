// Loads the dashboard's page script against stand-in browser objects and feeds
// it status snapshots. Driven by tests/test_dashboard_js.py:
//
//   node dashboard_stub.js <script.js> <page.html> <input.json>
//
// Smoke mode: {snapshots: [{name, data}], routes: {url: body}} dumps the DOM
// by snapshot name, exercises the controls and records after_error.
// Scripted mode: pass steps instead of snapshots. No automatic time or events.
//   steps: [{source: 0, event: "open"}, {source: 0, event: "message", data: snapshot},
//           {hidden: true}, {hidden: false}, {source: 1, event: "error", closed: true},
//           {id: "brightness-slider", event: "input", value: "42"},
//           {advance: 80, save: "sent"}]
// advance is relative ms (frames every 16 ms). Sources are zero-based, default
// to the latest, and ignore events after close unless late:true explicitly
// invokes an old callback. Use raw for non-JSON data, closed:true for fatal
// errors, and {event:"close", source:0} to close without firing an error.
// responses: {url: [{status: 409, body: {...}}, {reject: "offline"}, {raw: "{"}]}
// queues outcomes in request order. Add delay in ms for late replies. Unscripted
// URLs use routes or {ok:true}. Each save records elements, now, focus, hidden,
// sources and requests (including method and body) under that name on stdout.
// Exits non-zero if the script throws at load, on a snapshot, on an animation
// frame, in a control's event handler, or in a promise.
//
// The stand-ins are deliberately strict. An element has only the members
// listed in `El`, so a typo such as `el.clasList` throws here as it would in a
// browser, and getElementById returns null for an id the page does not define.
'use strict';
const fs = require('fs');
const vm = require('vm');

const [scriptPath, htmlPath, inputPath] = process.argv.slice(2);
const script = fs.readFileSync(scriptPath, 'utf8');
const html = fs.readFileSync(htmlPath, 'utf8');
const input = JSON.parse(fs.readFileSync(inputPath, 'utf8'));

const byId = new Map();
const trace = [];
const listening = [];

class Target {
  addEventListener(type, fn) { listening.push({ el: this, type, fn }); }
  removeEventListener(type, fn) {
    const index = listening.findIndex(h => h.el === this && h.type === type && h.fn === fn);
    if (index >= 0) listening.splice(index, 1);
  }
  dispatchEvent(event) {
    const { type } = event;
    Object.assign(event, { target: this, currentTarget: this, preventDefault() {} });
    for (const h of listening.slice()) {
      if (h.el === this && h.type === type) h.fn.call(this, event);
    }
    this['on' + type]?.(event);
  }
}

class ClassList {
  constructor() { this.names = new Set(); }
  add(...n) { n.forEach(x => this.names.add(x)); }
  remove(...n) { n.forEach(x => this.names.delete(x)); }
  contains(n) { return this.names.has(n); }
  toggle(n, force) {
    const on = force === undefined ? !this.names.has(n) : !!force;
    if (on) this.names.add(n); else this.names.delete(n);
    return on;
  }
}

class El extends Target {
  constructor(tag) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.style = { setProperty() {} };
    this.dataset = {};
    this.classList = new ClassList();
    this.children = [];
    this.options = this.children;
    this.attrs = {};
    this.found = new Map();
    this._text = '';
    this.value = '50';
    this.checked = false;
    this.disabled = false;
    this.title = '';
    this.width = 300;
    this.height = 20;
    this.clientWidth = 300;
    this.clientHeight = 20;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.lit = null;      // pixels with colour in the last putImageData
    this._html = '';
    this._id = '';
  }
  get textContent() { return this._text; }
  set textContent(value) {
    this._text = String(value);
    this.children.length = 0;
    if (input.trace?.includes(this.id)) trace.push([clock,this.id,this._text]);
  }
  get id() { return this._id; }
  set id(v) {
    if (v && byId.has(v) && byId.get(v) !== this) throw new Error('duplicate id: ' + v);
    this._id = v;
    byId.set(v, this);
  }
  get className() { return [...this.classList.names].join(' '); }
  set className(v) { this.classList.names = new Set(String(v).split(/\s+/).filter(Boolean)); }
  get innerHTML() { return this._html; }
  set innerHTML(v) {
    this._html = String(v);
    this.children.length = 0;
    this.found.clear();
    for (const m of this._html.matchAll(/<(\w+)[^>]*?\bid="([^"]+)"/g)) {
      const el = new El(m[1]);
      el.id = m[2];
      el.view = this.view;
    }
  }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  appendChild(c) { this.children.push(c); c.view ??= this.view; return c; }
  prepend(c) { this.children.unshift(c); }
  removeChild(c) {
    const i = this.children.indexOf(c);
    if (i < 0) throw new Error('removeChild: not a child');
    this.children.splice(i, 1);
    return c;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  showModal() {
    if (this.open) throw new Error('dialog already open');
    this.open = true;
  }
  close() {
    if (!this.open) throw new Error('dialog already closed');
    this.open = false;
    this.dispatchEvent({ type: 'close' });
  }
  focus() {
    if (document.activeElement === this) return;
    document.activeElement.blur();
    document.activeElement = this;
    this.dispatchEvent({ type: 'focus' });
  }
  blur() {
    if (document.activeElement !== this) return;
    document.activeElement = root;
    this.dispatchEvent({ type: 'blur' });
  }
  // No selector engine: one stand-in per selector, so the code after a lookup
  // runs. A selector that should match nothing is not modelled.
  querySelector(sel) {
    if (/^#[\w-]+$/.test(sel)) return byId.get(sel.slice(1)) || null;
    if (!this.found.has(sel)) this.found.set(sel, new El('div'));
    return this.found.get(sel);
  }
  querySelectorAll(sel) {
    const el = this.querySelector(sel);
    return el ? [el] : [];
  }
  // The 2D context: only the two calls the page makes.
  getContext() {
    const canvas = this;
    return {
      createImageData: (w, h) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }),
      putImageData(img) {
        canvas.lit = 0;
        for (let p = 0; p < img.data.length; p += 4) {
          if (img.data[p] || img.data[p + 1] || img.data[p + 2]) canvas.lit++;
        }
      },
    };
  }
  getBoundingClientRect() {
    // Like a browser, anything inside a hidden view has no box.
    if (this.view?.hidden) return {left:0, top:0, width:0, height:0};
    const rect = input.rects?.[this.id];
    if (rect) return rect;
    if (this.tagName === 'CANVAS') return {left:0, top:0, width:600, height:64};
    return {left:0, top:0, width:16, height:16};
  }
}

const root = new El('html');
const document = Object.assign(new Target(), {
  body: root,
  documentElement: root,
  hidden: false,
  visibilityState: 'visible',
  activeElement: root,
  getElementById: id => byId.get(id) || null,
  createElement: tag => new El(tag),
  createElementNS: (ns, tag) => new El(tag),
  querySelector: sel => root.querySelector(sel),
  querySelectorAll: sel => root.querySelectorAll(sel),
});

// Bind inline controls to their actual targets for both smoke and scripted clicks.
const inline = [];
let view;               // the top-level view section being parsed
for (const m of html.replace(/<script>[\s\S]*?<\/script>/g, '').matchAll(/<(\w+)\b[^>]*>/g)) {
  const id = m[0].match(/\sid="([^"]+)"/);
  const el = new El(m[1]);
  if (id && byId.has(id[1])) throw new Error('duplicate id: ' + id[1]);
  if (id) el.id = id[1];
  if (m[1] === 'section' && html.includes('href="#' + el.id + '"')) view = el;
  el.view = view;
  if (/\shidden\b/.test(m[0])) el.hidden = true;
  if (input.expanded?.includes(el.id)) el.open = true;
  if (m[0].includes('class="')) el.className = m[0].match(/class="([^"]*)"/)[1];
  for (const [, key, value] of m[0].matchAll(/ data-(\w+)="([^"]*)"/g)) el.dataset[key] = value;
  for (const [, type, code] of m[0].matchAll(/\son(\w+)="([^"]+)"/g)) {
    inline.push({ el, type, code });
  }
}

// One timeline for timer deadlines, frame boundaries and delayed responses.
// Map iteration preserves registration order for ties.
let clock = 0;
let nextId = 1;
const tasks = new Map();
function schedule(fn, delay) {
  const id = nextId++;
  tasks.set(id, { fn, due: clock + Math.max(0, Number(delay) || 0) });
  return id;
}

class ClockDate extends Date {
  constructor(...args) { super(...(args.length ? args : [ClockDate.now()])); }
  static now() { return 1700000000000 + clock; }
}

// Yield a turn so even nested promise reactions finish before the next task.
const settle = () => new Promise(resolve => setImmediate(resolve));

async function advance(ms) {
  if (!Number.isFinite(ms) || ms < 0) throw new Error('invalid advance: ' + ms);
  const end = clock + ms;
  for (let count = 0; ; count++) {
    let next;
    for (const [id, task] of tasks) {
      if (task.due <= end && (!next || task.due < next.due)) next = { id, ...task };
    }
    if (!next) break;
    if (count >= 10000) throw new Error('too many tasks in one advance');
    tasks.delete(next.id);
    clock = next.due;
    next.fn();
    await settle();
  }
  clock = end;
}

const requests = [];
function fetch(url, options = {}) {
  requests.push({ url, method: options.method || 'GET', body: options.body, cache: options.cache, at: clock });
  const queue = input.responses?.[url];
  if (queue && !queue.length) throw new Error('no scripted response left for ' + url);
  const reply = queue ? queue.shift() : { body: input.routes?.[url] ?? { ok: true } };
  return new Promise((resolve, reject) => {
    function finish() {
      if ('reject' in reply) return reject(new TypeError(reply.reject));
      const status = reply.status ?? 200;
      const text = reply.raw ?? JSON.stringify(reply.body ?? null);
      resolve({
        ok: status >= 200 && status < 300, status,
        json: async () => JSON.parse(text),
        text: async () => text,
      });
    }
    if (reply.delay) schedule(finish, reply.delay);
    else finish();
  });
}

const sources = [];
class EventSource extends Target {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  constructor(url) {
    super();
    this.url = url;
    this.readyState = EventSource.CONNECTING;
    sources.push(this);
  }
  close() { this.readyState = EventSource.CLOSED; }
  deliver({ event, data, raw, closed, late }) {
    if (this.readyState === EventSource.CLOSED && !late) return;
    if (event === 'close') return this.close();
    if (!['open', 'error', 'message'].includes(event)) throw new Error('unknown stream event: ' + event);
    if (!late && event === 'open') this.readyState = EventSource.OPEN;
    if (!late && event === 'error') this.readyState = closed ? EventSource.CLOSED : EventSource.CONNECTING;
    this.dispatchEvent({ type: event, data: raw ?? JSON.stringify(data) });
  }
}

const motion = Object.assign(new Target(), {matches: !!input.reduced});
const sandbox = Object.assign(new Target(), {
  console, Math, JSON, Date: ClockDate, Promise, AbortController, document, fetch, EventSource,
  performance: { now: () => clock },
  location: {hash: input.hash || ''}, matchMedia: () => motion, scrollTo() {},
  requestAnimationFrame: fn => schedule(() => fn(clock), 16 - clock % 16),
  cancelAnimationFrame: id => tasks.delete(id),
  setTimeout: (fn, delay, ...args) => schedule(() => fn(...args), delay),
  clearTimeout: id => tasks.delete(id),
});
sandbox.window = sandbox;
const ctx = vm.createContext(sandbox);
for (const { el, type, code } of inline) {
  el['on' + type] = vm.runInContext('(function(event){' + code + '})', ctx,
                                   { filename: 'inline-on' + type });
}

function dump() {
  const out = {};
  for (const [id, el] of byId) {
    out[id] = { text: String(el.textContent), cls: el.className, html: el.innerHTML, lit: el.lit,
                hidden: !!el.hidden, attrs: el.attrs,
                kids: el.children.length, value: el.value, checked: el.checked, disabled: el.disabled };
    if (input.inspectChildren?.includes(id)) {
      out[id].children = el.children.map(c => ({ cls: c.className, title: c.title }));
    }
  }
  return out;
}

function dispatch(step) {
  const el = byId.get(step.id);
  if (!el) throw new Error('missing element: ' + step.id);
  if ('value' in step) el.value = String(step.value);
  if ('checked' in step) el.checked = step.checked;
  if ('open' in step) el.open = step.open;
  if (step.event === 'focus') el.focus();
  else if (step.event === 'blur') el.blur();
  else if (step.key === 'Escape' && el.tagName === 'DIALOG' && el.open) {
    el.dispatchEvent({ type: 'cancel' });
    if (el.open) el.close();
  } else el.dispatchEvent({ type: step.event, key: step.key });
}

async function scenario() {
  const result = {};
  for (const step of input.steps) {
    if ('advance' in step) await advance(step.advance);
    if ('hidden' in step && step.hidden !== document.hidden) {
      document.hidden = step.hidden;
      document.visibilityState = step.hidden ? 'hidden' : 'visible';
      document.dispatchEvent({ type: 'visibilitychange' });
    }
    if ('hash' in step) {
      sandbox.location.hash = step.hash;
      vm.runInContext("window.dispatchEvent({type: 'hashchange'})", ctx);
    }
    if ('reduced' in step) {
      motion.matches = step.reduced;
      motion.dispatchEvent({type: 'change'});
    }
    if ('id' in step) dispatch(step);
    else if (step.event) {
      const source = sources[step.source ?? sources.length - 1];
      if (!source) throw new Error('missing EventSource: ' + step.source);
      source.deliver(step);
    }
    await settle();
    if (step.save) {
      result[step.save] = {
        now: clock, elements: dump(), trace: trace.slice(), focus: document.activeElement.id, hidden: document.hidden,
        requests: requests.slice(), sources: sources.map(({ url, readyState }) => ({ url, readyState })),
      };
    }
  }
  return result;
}

async function smoke() {
  if (sources.length !== 1 || typeof sources[0].onmessage !== 'function') {
    throw new Error('the page did not open one EventSource with an onmessage handler');
  }
  const result = {};
  sources[0].deliver({ event: 'open' });
  for (const snap of input.snapshots) {
    await advance(100);
    sources[0].deliver({ event: 'message', data: snap.data });
    await settle();
    await advance(48);
    result[snap.name] = dump();
  }
  // Exercise every registered handler once, including dynamically built controls.
  for (const { el, type, fn } of listening.slice()) {
    if (!(el instanceof El)) continue;
    fn.call(el, { type, target: el, currentTarget: el, preventDefault() {} });
    await settle();
    await advance(128);
  }
  if (!inline.length) throw new Error('no inline handlers found; has the markup changed?');
  for (const { el, type } of inline) {
    el.dispatchEvent({ type });
    await settle();
    await advance(128);
  }
  sources[0].deliver({ event: 'error' });
  await settle();
  result.after_error = dump();
  return result;
}

(async () => {
  vm.runInContext(script, ctx, { filename: 'dashboard.js' });
  await settle();
  const result = input.steps ? await scenario() : await smoke();
  process.stdout.write(JSON.stringify(result));
})().catch(err => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
