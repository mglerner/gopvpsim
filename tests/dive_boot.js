/* Boot a rendered dive page's real inlined engine under node, with a stub
 * DOM (no jsdom in this repo), and drive it like a reader.
 *
 *   node tests/dive_boot.js PAGE HASH STORED ACTIONS_JSON
 *
 * HASH is location.hash ('' for none), STORED the localStorage 'pgd.play'
 * value ('' for none). ACTIONS is a list of
 *   {set: selectId, to: value}  -- the select changes; 'policy-sel' goes
 *       through window.playChanged, as the page's inline onchange does (so
 *       a missing window export fails here), every other select through
 *       updateView;
 *   {ev: 'expr'}                -- evaluated INSIDE the engine's closure
 *       (state, getScores, computeYValues, ... are in scope).
 * Prints one JSON object: {errors, booted, snaps: [...]}, a snapshot at
 * boot and after each action. Used by tests/test_play_toggle.py.
 *
 * Every element the page declares (id="...") resolves: its selects to a
 * small Sel, the Play notes / methodology / opponent filter to recorders,
 * anything else to a catch-all proxy. Plotly is a no-op. */
'use strict';
const fs = require('fs'), vm = require('vm');
const page = fs.readFileSync(process.argv[2], 'utf8');
const hash = process.argv[3] || '', stored = process.argv[4] || '';
const actions = JSON.parse(process.argv[5] || '[]');
const scripts = [...page.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)]
  .filter(m => !/src=|application\/json/.test(m[1])).map(m => m[2]);

function generic(name) {
  const store = {};
  return new Proxy(function() {}, {
    get(t, k) {
      if (k === Symbol.toPrimitive || k === 'toString' || k === 'valueOf') return () => '';
      if (k === 'length') return 0;
      if (k === 'then') return undefined;
      if (k in store) return store[k];
      if (k === 'style' || k === 'classList' || k === 'dataset') return (store[k] = generic(name + '.' + String(k)));
      if (k === 'options' || k === 'children' || k === 'childNodes') return [];
      if (k === 'querySelectorAll' || k === 'getElementsByClassName' || k === 'getElementsByTagName') return () => [];
      if (k === 'querySelector' || k === 'closest' || k === 'getAttribute') return () => null;
      if (k === 'getBoundingClientRect') return () => ({left: 0, top: 0, width: 800, height: 600, right: 800, bottom: 600});
      if (['clientWidth', 'offsetWidth', 'clientHeight', 'offsetHeight'].includes(k)) return 800;
      if (['value', 'textContent', 'innerHTML', 'title', 'className', 'id'].includes(k)) return '';
      if (k === 'checked') return true;
      if (k === 'parentElement' || k === 'parentNode' || k === 'offsetParent') return null;
      return generic(name + '.' + String(k));
    },
    set(t, k, v) { store[k] = v; return true; },
    apply() { return generic(name + '()'); },
    has() { return true; },
  });
}
const noop = () => {};
const classList = () => ({add: noop, remove: noop, toggle: noop, contains: () => false});
function Sel(id, html) {
  const opts = [...html.matchAll(/<option value="([^"]*)"( selected)?[^>]*>([^<]*)/g)];
  this.id = id;
  this.options = opts.map(o => ({value: o[1], text: o[3]}));
  const s = opts.find(o => o[2]);
  this._v = s ? s[1] : (opts[0] ? opts[0][1] : '');
  Object.defineProperty(this, 'value', {get: () => this._v,
    set: v => { if (this.options.some(o => o.value === v)) this._v = v; }});
  Object.defineProperty(this, 'selectedIndex', {get: () => this.options.findIndex(o => o.value === this._v)});
  this.style = {}; this.classList = classList(); this.disabled = false; this.parentElement = null;
  this.addEventListener = noop; this.appendChild = noop;
  this.closest = () => null; this.getAttribute = () => null;
}
function Rec(id) {
  this.id = id; this.textContent = ''; this.innerHTML = ''; this.title = ''; this.style = {};
  this.classList = classList(); this.children = [];
  this.addEventListener = noop; this.appendChild = noop;
  this.querySelectorAll = () => []; this.querySelector = () => null;
  this.closest = () => null; this.getAttribute = () => null;
}
const els = {};
const markup = page.replace(/<script\b[\s\S]*?<\/script>/g, '');
for (const m of markup.matchAll(/<select id="([^"]+)"[^>]*>([\s\S]*?)<\/select>/g)) els[m[1]] = new Sel(m[1], m[2]);
for (const id of ['play-view-note', 'methodology', 'summary', 'opp-filter-list']) {
  if (markup.includes('id="' + id + '"')) els[id] = new Rec(id);
}
let marks = [], boxes = [];
if (els['opp-filter-list']) {
  Object.defineProperty(els['opp-filter-list'], 'innerHTML', {
    set(v) {
      this._h = v;
      marks = [...v.matchAll(/class="dd-play-row" data-oi="(\d+)"/g)].map(m => ({
        oi: m[1], textContent: '', title: '', getAttribute() { return this.oi; }}));
      boxes = [...v.matchAll(/type="checkbox" checked data-oi="(\d+)"/g)].map(m => ({
        checked: true, getAttribute() { return m[1]; }, dataset: {oi: m[1]}}));
    },
    get() { return this._h || ''; }});
  els['opp-filter-list'].querySelectorAll = q => (/dd-play-row/.test(q) ? marks : boxes);
}
const ls = {};
if (stored) ls['pgd.play'] = stored;
const errors = [];
const document = {
  getElementById(id) {
    if (id in els) return els[id];
    return markup.includes('id="' + id + '"') ? (els[id] = generic('#' + id)) : null;
  },
  querySelectorAll(q) {
    if (/dd-play-row/.test(q)) return marks;
    if (/opp-filter-list/.test(q)) return boxes;
    return [];
  },
  querySelector: () => null, addEventListener: noop, createElement: () => generic('created'),
  documentElement: generic('html'), body: generic('body'),
};
const location = {hash, pathname: '/x', search: '', href: 'http://x/x' + hash};
const localStorage = {getItem: k => (k in ls ? ls[k] : null), setItem: (k, v) => { ls[k] = String(v); },
                      removeItem: k => { delete ls[k]; }};
const matchMedia = () => ({matches: false, addEventListener: noop});
const getComputedStyle = () => ({getPropertyValue: () => ''});
const Plotly = {newPlot: async () => generic('gd'), react: async () => generic('gd'),
                restyle: async () => {}, relayout: async () => {}, purge: noop, Plots: {resize: noop}};
const win = {document, localStorage, location, Plotly, matchMedia, getComputedStyle,
             addEventListener: noop, innerWidth: 1200, innerHeight: 800,
             requestAnimationFrame: () => 0, setTimeout, clearTimeout};
function Obs() { this.observe = noop; this.disconnect = noop; }
const ctx = {
  window: win, document, location, localStorage, Plotly, matchMedia, getComputedStyle,
  console: {log: noop, info: noop, debug: noop,
            warn: (...a) => errors.push('WARN ' + a.join(' ')),
            error: (...a) => errors.push('ERR ' + a.join(' '))},
  history: {replaceState(a, b, url) { location.hash = url.slice(url.indexOf('#')); }},
  navigator: {userAgent: 'node', clipboard: {}},
  setTimeout, clearTimeout, setInterval: () => 0, clearInterval: noop, requestAnimationFrame: () => 0,
  atob, btoa, TextDecoder, TextEncoder, DecompressionStream, Response, Blob,
  Uint8Array, Uint16Array, Int16Array, Int32Array, Float32Array, Float64Array,
  MutationObserver: Obs, ResizeObserver: Obs, IntersectionObserver: Obs,
};
ctx.self = win; ctx.globalThis = ctx;
vm.createContext(ctx);

// Expose the engine's closure right after its boot sequence. The anchor is
// the boot itself (initOppFilter ... updateView), so a reordered or
// removed boot call is a harness failure, not a silent pass.
let engine = scripts[scripts.length - 1];
const anchor = engine.match(/\ninitOppFilter\(\);\n(?:[A-Za-z_]+\(\);\n)*?updateView\(\);\n/);
if (!anchor) { console.log(JSON.stringify({errors: ['no boot anchor'], booted: false})); process.exit(0); }
const at = anchor.index + anchor[0].length;
engine = engine.slice(0, at)
  + 'window.__probe = {state: state, ev: function(s) { return eval(s); }};\n'
  + engine.slice(at);

process.on('unhandledRejection', e => errors.push('REJ ' + String(e && e.stack || e).slice(0, 300)));
(async () => {
  for (let i = 0; i < scripts.length - 1; i++) {
    try { vm.runInContext(scripts[i], ctx); } catch (e) { errors.push('S' + i + ' ' + e.message); }
  }
  // Page scripts assign window.X; the engine reads them as bare globals.
  const sync = () => { for (const k of Object.keys(win)) if (!(k in ctx)) ctx[k] = win[k]; };
  sync();
  try { vm.runInContext(engine, ctx); } catch (e) { errors.push('ENG ' + String(e.stack).slice(0, 300)); }
  for (let t = 0; t < 200 && !win.__probe && errors.length === 0; t++) await new Promise(r => setTimeout(r, 25));
  sync();
  const P = win.__probe;
  const out = {errors: errors.slice(0, 6), booted: !!P, snaps: []};
  function snap(label, val) {
    const s = P.state;
    return {label, val, mode: s.oppIvMode, yAxisMode: s.yAxisMode,
            sels: Object.fromEntries(Object.entries(els).filter(([k, v]) => v instanceof Sel).map(([k, v]) => [k, v.value])),
            note: els['play-view-note'] ? els['play-view-note'].textContent : null,
            marks: marks.map(m => [Number(m.oi), m.textContent, m.title]),
            methodology: els['methodology'] ? String(els['methodology'].innerHTML) : null,
            hash: location.hash, stored: ls['pgd.play'] || null};
  }
  if (P) {
    out.snaps.push(snap('boot'));
    for (const a of actions) {
      try {
        let val = null;
        if (a.set) {
          els[a.set].value = a.to;
          if (a.set === 'policy-sel') {
            if (typeof win.playChanged !== 'function') throw new Error('window.playChanged missing');
            win.playChanged();
          } else {
            P.ev('updateView()');
          }
        } else {
          val = P.ev(a.ev);
          if (val && typeof val === 'object' && typeof val.length === 'number') val = Array.from(val);
        }
        out.snaps.push(snap(JSON.stringify(a), val));
      } catch (e) {
        out.snaps.push({label: JSON.stringify(a), error: String(e.stack).slice(0, 400)});
      }
    }
  }
  // Exit only once the write has drained: stdout to a pipe is asynchronous
  // on macOS, so an exit right after console.log cut output past 64 KB.
  process.stdout.write(JSON.stringify(out) + '\n', () => process.exit(0));
})();
