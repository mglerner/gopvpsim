/* A small fake DOM for driving the meta-report page under node (no jsdom in
 * this repo): an HTML parser for the page's own markup, the selector subset
 * the page uses (tag, #id, .class, [attr], [attr="v"], descendant and child
 * combinators, comma lists), closest / querySelector(All), innerHTML and
 * outerHTML both ways, focus, attributes, dataset, classList, and event
 * dispatch that bubbles to the document (capture listeners first).
 * Unknown selector syntax throws, so a selector the page starts using that
 * this file does not understand fails a test instead of matching nothing.
 * Used by tests/test_meta_report_app.py. */
'use strict';

const VOID = new Set(['area', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'wbr']);
const decode = s => s.replace(/&(quot|#39|lt|gt|amp|#(\d+));/g, (m, n, d) =>
  ({ quot: '"', '#39': "'", lt: '<', gt: '>', amp: '&' })[n] || (d ? String.fromCharCode(+d) : m));
const escText = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const escAttr = s => escText(s).replace(/"/g, '&quot;');

class Text {
  constructor(text) { this.nodeType = 3; this.text = text; this.parent = null; }
  get textContent() { return decode(this.text); }
}

class Element {
  constructor(doc, tag, attrs) {
    this.nodeType = 1; this.doc = doc; this.tag = tag.toLowerCase(); this.attrs = attrs || new Map();
    this.childNodes = []; this.parent = null; this.listeners = {}; this.style = {};
  }
  get tagName() { return this.tag.toUpperCase(); }
  get parentElement() { return this.parent; }
  get children() { return this.childNodes.filter(n => n.nodeType === 1); }
  get id() { return this.getAttribute('id') || ''; }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  removeAttribute(k) { this.attrs.delete(k); }
  hasAttribute(k) { return this.attrs.has(k); }
  _flag(k, v) { if (v) this.attrs.set(k, ''); else this.attrs.delete(k); }
  get hidden() { return this.attrs.has('hidden'); }
  set hidden(v) { this._flag('hidden', v); }
  get open() { return this.attrs.has('open'); }
  set open(v) { this._flag('open', v); }
  get disabled() { return this.attrs.has('disabled'); }
  get checked() { return this.attrs.has('checked'); }
  get value() {
    if (this.tag === 'select') {
      const opts = this.querySelectorAll('option');
      const sel = opts.find(o => o.attrs.has('selected')) || opts[0];
      return sel ? (sel.getAttribute('value') !== null ? sel.getAttribute('value') : sel.textContent) : '';
    }
    return this.getAttribute('value') || '';
  }
  set value(v) {
    if (this.tag === 'select') {
      for (const o of this.querySelectorAll('option')) o._flag('selected', o.getAttribute('value') === v);
    } else this.attrs.set('value', String(v));
  }
  get dataset() {
    const el = this, key = k => 'data-' + k.replace(/[A-Z]/g, c => '-' + c.toLowerCase());
    return new Proxy({}, { get: (t, k) => (typeof k === 'string' ? (el.getAttribute(key(k)) ?? undefined) : undefined),
      set: (t, k, v) => { el.setAttribute(key(k), v); return true; } });
  }
  get classList() {
    const el = this, list = () => (el.getAttribute('class') || '').split(/\s+/).filter(Boolean);
    const put = l => el.setAttribute('class', l.join(' '));
    return { contains: c => list().includes(c), add: c => { if (!list().includes(c)) put(list().concat(c)); },
      remove: c => put(list().filter(x => x !== c)),
      toggle: (c, on) => { const has = list().includes(c); const want = on === undefined ? !has : !!on;
        if (want && !has) put(list().concat(c)); if (!want && has) put(list().filter(x => x !== c)); return want; } };
  }
  get textContent() { return this.childNodes.map(n => n.textContent).join(''); }
  set textContent(v) { this._setKids([new Text(escText(String(v)))]); }
  get innerHTML() { return this.childNodes.map(serialize).join(''); }
  set innerHTML(html) { this._setKids(parse(this.doc, String(html))); }
  set outerHTML(html) {
    const p = this.parent;
    if (!p) return;
    const kids = parse(this.doc, String(html)), at = p.childNodes.indexOf(this);
    p.childNodes.splice(at, 1, ...kids);
    for (const k of kids) k.parent = p;
    this.parent = null;
  }
  get outerHTML() { return serialize(this); }
  _setKids(kids) {
    for (const k of this.childNodes) k.parent = null;
    this.childNodes = kids;
    for (const k of kids) k.parent = this;
    if (this.doc.activeElement && !this.doc.body.contains(this.doc.activeElement)) this.doc.activeElement = this.doc.body;
  }
  appendChild(n) { n.parent = this; this.childNodes.push(n); return n; }
  remove() { if (this.parent) { this.parent.childNodes.splice(this.parent.childNodes.indexOf(this), 1); this.parent = null; } }
  contains(n) { for (let x = n; x; x = x.parent) if (x === this) return true; return false; }
  closest(sel) { const m = compile(sel); for (let x = this; x; x = x.parent) if (x.nodeType === 1 && m(x)) return x; return null; }
  matches(sel) { return compile(sel)(this); }
  querySelectorAll(sel) {
    const m = compile(sel), out = [];
    const walk = n => { for (const k of n.childNodes) if (k.nodeType === 1) { if (m(k)) out.push(k); walk(k); } };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  addEventListener(t, f, capture) { (this.listeners[t] = this.listeners[t] || []).push({ f, capture: !!capture }); }
  focus() { this.doc.activeElement = this; this.doc.focusLog.push(this); }
  blur() { if (this.doc.activeElement === this) this.doc.activeElement = this.doc.body; }
  getBoundingClientRect() { return { top: 0, left: 0, bottom: 20, right: 20, width: 20, height: 20 }; }
  scrollIntoView() { this.doc.scrolled.push(this); }
  showModal() { this.open = true; }
  close() { this.open = false; }
}

function serialize(n) {
  if (n.nodeType === 3) return n.text;
  const a = Array.from(n.attrs, ([k, v]) => (v === '' && k !== 'value' && k !== 'alt' ? ` ${k}` : ` ${k}="${escAttr(v)}"`)).join('');
  if (VOID.has(n.tag)) return `<${n.tag}${a}>`;
  return `<${n.tag}${a}>${n.childNodes.map(serialize).join('')}</${n.tag}>`;
}

const TOKEN = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s=/>]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|[^<]+|</g;
const ATTR = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
function parse(doc, html) {
  const root = new Element(doc, '#root'), stack = [root];
  let m;
  TOKEN.lastIndex = 0;
  while ((m = TOKEN.exec(html))) {
    const top = stack[stack.length - 1];
    if (m[0].startsWith('<!--')) continue;
    if (m[1]) {                              // a close tag: pop to its opener, ignore a stray one
      const t = m[1].toLowerCase();
      for (let i = stack.length - 1; i > 0; i--) if (stack[i].tag === t) { stack.length = i; break; }
    } else if (m[2]) {
      const attrs = new Map();
      let a;
      ATTR.lastIndex = 0;
      while ((a = ATTR.exec(m[3] || ''))) attrs.set(a[1].toLowerCase(), decode(a[2] ?? a[3] ?? a[4] ?? ''));
      const el = top.appendChild(new Element(doc, m[2], attrs));
      if (!VOID.has(el.tag) && !m[4]) stack.push(el);
    } else top.appendChild(new Text(m[0]));
  }
  const kids = root.childNodes;
  for (const k of kids) k.parent = null;
  return kids;
}

// ---- selectors --------------------------------------------------------
const cache = new Map();
function splitTop(s, ch) {
  const out = []; let depth = 0, q = null, cur = '';
  for (const c of s) {
    if (q) { if (c === q) q = null; cur += c; continue; }
    if (c === '"' || c === "'") q = c;
    else if (c === '[' || c === '(') depth++;
    else if (c === ']' || c === ')') depth--;
    if (c === ch && depth === 0) { out.push(cur); cur = ''; } else cur += c;
  }
  out.push(cur);
  return out;
}
function compound(src) {
  const tests = [];
  const re = /^(\*|[a-zA-Z][\w-]*)|^#([\w-]+)|^\.([\w-]+)|^\[([\w-]+)(?:([~^$*|]?=)\s*(?:"([^"]*)"|'([^']*)'|([^\]\s]+)))?\]|^:not\(([^)]*)\)/;
  let s = src;
  while (s.length) {
    const m = re.exec(s);
    if (!m) throw new Error(`fakedom: unsupported selector "${src}"`);
    s = s.slice(m[0].length);
    if (m[1]) { const t = m[1].toLowerCase(); if (t !== '*') tests.push(e => e.tag === t); }
    else if (m[2]) tests.push(e => e.getAttribute('id') === m[2]);
    else if (m[3]) tests.push(e => (e.getAttribute('class') || '').split(/\s+/).includes(m[3]));
    else if (m[4]) {
      const k = m[4], op = m[5], v = m[6] ?? m[7] ?? m[8];
      tests.push(e => {
        const got = e.getAttribute(k);
        if (got === null) return false;
        if (!op) return true;
        if (op === '=') return got === v;
        if (op === '~=') return got.split(/\s+/).includes(v);
        if (op === '^=') return got.startsWith(v);
        if (op === '$=') return got.endsWith(v);
        if (op === '*=') return got.includes(v);
        throw new Error(`fakedom: unsupported operator ${op}`);
      });
    } else if (m[9] !== undefined) { const inner = compile(m[9]); tests.push(e => !inner(e)); }
  }
  return e => tests.every(t => t(e));
}
function compile(sel) {
  if (cache.has(sel)) return cache.get(sel);
  const alts = splitTop(sel, ',').map(alt => {
    // left to right: [{m, comb}], comb = how this compound relates to the previous one
    const parts = alt.trim().replace(/\s*>\s*/g, ' > ').split(/\s+/);
    const seq = [];
    let comb = ' ';
    for (const p of parts) {
      if (p === '>') { comb = '>'; continue; }
      seq.push({ m: compound(p), comb });
      comb = ' ';
    }
    const isEl = x => x && x.nodeType === 1 && x.tag !== '#root';
    const match = (e, k) => {                 // does e match seq[k], with seq[0..k-1] above it?
      if (!seq[k].m(e)) return false;
      if (k === 0) return true;
      if (seq[k].comb === '>') return isEl(e.parent) && match(e.parent, k - 1);
      for (let p = e.parent; isEl(p); p = p.parent) if (match(p, k - 1)) return true;
      return false;
    };
    return e => match(e, seq.length - 1);
  });
  const f = e => e.nodeType === 1 && e.tag !== '#root' && alts.some(a => a(e));
  cache.set(sel, f);
  return f;
}

// ---- the document -------------------------------------------------------
function makeDocument(bodyHtml) {
  const doc = { listeners: {}, focusLog: [], scrolled: [] };
  const html = new Element(doc, 'html');
  doc.body = html.appendChild(new Element(doc, 'body'));
  doc.body.innerHTML = bodyHtml;
  doc.documentElement = html;
  doc.activeElement = doc.body;
  doc.getElementById = id => html.querySelector(`#${id}`);
  doc.querySelector = s => html.querySelector(s);
  doc.querySelectorAll = s => html.querySelectorAll(s);
  doc.addEventListener = (t, f, capture) => { (doc.listeners[t] = doc.listeners[t] || []).push({ f, capture: !!capture }); };
  /** Dispatch: capture listeners on the document, then the target's
   *  ancestors' listeners innermost first, then the document's bubble ones. */
  doc.dispatch = (type, target, extra) => {
    const ev = Object.assign({ type, target, defaultPrevented: false, bubbles: type !== 'error',
      preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; } }, extra || {});
    for (const l of doc.listeners[type] || []) if (l.capture) l.f(ev);
    if (ev.bubbles) {
      for (let x = target; x && x.nodeType === 1 && !ev.stopped; x = x.parent) {
        for (const l of x.listeners[type] || []) l.f(ev);
      }
      if (!ev.stopped) for (const l of doc.listeners[type] || []) if (!l.capture) l.f(ev);
    }
    return ev;
  };
  return doc;
}

/** Run a built page (its HTML file) in a fresh vm context: the body becomes
 *  the fake document, every inline <script> without a type runs in order.
 *  opts: {search, hash, width, dataDir (where 'data/...' fetches resolve),
 *  storage (initial localStorage object)}. -> {doc, win, urls, fetched,
 *  copied, until(pred, what), settle()}. */
function loadPage(htmlPath, opts) {
  const fs = require('fs'), path = require('path'), vm = require('vm');
  const html = fs.readFileSync(htmlPath, 'utf8');
  const body = /<body[^>]*>([\s\S]*)<\/body>/.exec(html)[1];
  const scripts = [...html.matchAll(/<script(\s[^>]*)?>([\s\S]*?)<\/script>/g)]
    .filter(m => !/type=|src=/.test(m[1] || '')).map(m => m[2]);
  const doc = makeDocument(body.replace(/<script[\s\S]*?<\/script>/g, (m) => (/id="meta-config"/.test(m) ? m : '')));
  const cfgEl = doc.getElementById('meta-config');
  const cfgText = /<script[^>]*id="meta-config"[^>]*>([\s\S]*?)<\/script>/.exec(html)[1];
  cfgEl.childNodes = [];
  Object.defineProperty(cfgEl, 'textContent', { get: () => cfgText });
  const urls = [], fetched = [], copied = [], store = Object.assign({}, opts.storage || {});
  const loc = { search: opts.search || '', hash: opts.hash || '', pathname: '/meta/',
    get href() { return 'http://localhost:8765/meta/' + this.search + this.hash; } };
  const win = {
    location: loc, innerWidth: opts.width || 1350, listeners: {},
    history: { replaceState: (a, b, u) => { urls.push(u); const i = u.indexOf('#');
      loc.search = i < 0 ? u : u.slice(0, i); loc.hash = i < 0 ? '' : u.slice(i); } },
    localStorage: { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); },
      removeItem: k => { delete store[k]; } },
    navigator: { clipboard: { writeText: t => { copied.push(t); return Promise.resolve(); } } },
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
    matchMedia: () => ({ matches: false, addEventListener() {} }),
  };
  const fetch = async p => {
    fetched.push(p);
    const file = path.join(opts.dataDir, p.replace(/^data\//, ''));
    if (!fs.existsSync(file)) return { ok: false, status: 404 };
    const b = fs.readFileSync(file);
    return { ok: true, status: 200, json: async () => JSON.parse(b),
      arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.length) };
  };
  Object.assign(win, { document: doc, window: win, fetch, console, setTimeout, clearTimeout, setInterval, clearInterval,
    DecompressionStream, Blob, Response, TextDecoder, TextEncoder, performance, queueMicrotask, URLSearchParams, URL });
  win.localStorage = win.localStorage;
  const ctx = vm.createContext(win);
  for (const src of scripts) vm.runInContext(src, ctx, { filename: htmlPath });
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  async function until(pred, what) {
    for (let t = 0; t < 2400; t++) { if (pred()) return; await sleep(5); }
    throw new Error('timed out waiting for ' + what);
  }
  return { doc, win, urls, fetched, copied, store, until, sleep };
}

module.exports = { makeDocument, parse, compile, Element, loadPage };
