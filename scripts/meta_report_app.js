/* meta_report_app.js -- the page's DOM controller (startPage). Loaded last:
 * it reads MR (meta_report_engine.js) and MRV (meta_report_common.js plus
 * the views). State comes from the URL (the meta keys via parseQuery, the
 * view keys via parseView) and is written back with history.replaceState;
 * every click, key and input is delegated from the document to the
 * renderers' data-* hooks. It starts only when a document with the page's
 * config block exists; node: require() returns {startPage} for the tests.
 * See docs/meta_report_page.md.
 */
(function (MR, MRV) {
  'use strict';
  const APP = {};
  const { createSession, emptyView, mapOldHash, metaIndex, monKey, pairFacts, parseMonToken, parseQuery, parseView,
    runMeta, serializeQuery, serializeView, summarizeReport } = MR;
  const { esc, renderPickerHtml } = MRV;

  const IVS_KEY = 'pogo-meta-ivs';          // localStorage: {"{league}|{monKey}": ["2-14-7", ...]}
  const SPLIT_KEY = 'pogo-meta-split';      // localStorage: the matrix column's width in px (wide screens)
  const PHONE = 600;                        // px; the CSS breakpoint of every view
  const HOOKS = '[data-action],[data-setting],[data-play],[data-hist],[data-bin],[data-pair],[data-mon],[data-focus]';

  function startPage(doc, win) {
    const cfg = JSON.parse(doc.getElementById('meta-config').textContent);
    const head = doc.getElementById('meta-head');
    const pickerEl = doc.getElementById('meta-app');
    const status = doc.getElementById('meta-status');
    const main = doc.getElementById('meta-report');
    const pop = doc.getElementById('meta-pop');
    MRV.sprites = cfg.sprites || {};
    const metas = new Map(cfg.metas.map(m => [m.id, m]));
    if (typeof DecompressionStream === 'undefined') {
      status.innerHTML = '<p class="err">This browser is too old for this page (it has no DecompressionStream). ' +
        'Any current version of Chrome, Edge, Firefox or Safari works.</p>';
      return;
    }
    const session = createSession({
      dataPath: cfg.dataPath, damageData: cfg.damageData || null,
      fetchJson: async p => { const r = await fetch(p, { cache: 'no-cache' }); if (!r.ok) throw new Error(`${p}: HTTP ${r.status}`); return r.json(); },
      fetchBytes: async p => {
        const r = await fetch(p);
        if (!r.ok) throw new Error(`${p}: HTTP ${r.status} (the data may have been updated; reload the page)`);
        return new Uint8Array(await r.arrayBuffer());
      },
    });

    let gen = 0, timer = null;
    let model = null, index = null, facts = null, summary = null;
    let state = null;                       // {meta: id|null, league, mons: [parsed], errors}
    let view = emptyView();
    let viewErrors = [], loadingNote = '';
    let pendingSearch = win.location.search, pendingHash = win.location.hash || '';
    // the play asked for by the address (query or the dive pages' #play=), read once
    const urlPlay = MR.playWanted(win.location.search, win.location.hash, null, null);
    let pickerOpen = false, glossFrom = null, pendingFocus = null;
    let mine = { error: null, scores: null, sel: null, zoom: 'top' };
    let hover = null;                       // [a, b]: the matrix cell under the pointer (a preview, not in the URL)

    // ---- the meta (picker) state, as before the redesign -----------------
    function stateFromUrl() {
      const q = parseQuery(win.location.search);
      // a bare address opens the first named meta instead of an empty picker
      if (q.meta === null && !q.mons.length && !/[?&](league|mons)=/.test(win.location.search) && cfg.metas.length) {
        q.meta = cfg.metas[0].id;
      }
      if (q.meta !== null) {
        const nm = metas.get(q.meta);
        if (!nm) return { meta: null, league: 'great', cup: null, mons: [], errors: [`unknown named meta "${q.meta}"`] };
        return { meta: nm.id, league: nm.league, cup: nm.cup || null, errors: [], mons: nm.entries.map(e => parseMonToken(e.mon)) };
      }
      return { meta: null, league: q.league || 'great', cup: q.cup, mons: q.mons, errors: q.errors, fromUrl: true };
    }
    // picker rows still being typed (empty) stay in `state` so row indices
    // line up with the DOM, but never reach the URL or the report
    function committed() {
      const keep = state.mons.map((m, i) => i).filter(i => !(state.mons[i].error && state.mons[i].token.trim() === ''
        && !state.fromUrl));
      return { meta: state.meta, league: state.league, cup: state.cup || null, errors: state.errors || [],
        mons: keep.map(i => state.mons[i]) };
    }
    function writeUrl() {
      const s = state.meta ? { meta: state.meta } : committed();
      win.history.replaceState(null, '', serializeQuery(s) + (index ? serializeView(view, index) : ''));
    }
    // chip names: the named meta's entries, else the report's names, else the export index, else the id
    function chipNames() {
      const nm = state.meta && metas.get(state.meta);
      const ix = (session.index && session.index[MR.scopeKey(state.league, state.cup)]) || {};
      return state.mons.map((m, i) => {
        if (m.error) return null;
        const suf = m.moveset ? ` (m${m.moveset})` : '';
        if (nm && nm.entries[i]) return nm.entries[i].species + (nm.entries[i].shadow ? ' (Shadow)' : '') + suf;
        const r = model && model.mons.find(x => x.id === m.id && x.name);
        if (r) return r.name + suf;
        const e = ix[monKey(m.id, m.moveset)] || ix[monKey(m.id, 0)];
        return e ? e.species + (e.shadow ? ' (Shadow)' : '') + suf : null;
      });
    }
    // the picker is shown when there is no report to show, and on "Change
    // meta"; it is re-rendered only when asked (force), so a re-render of the
    // page never drops what the reader is typing into it
    function renderPicker(force) {
      const open = pickerOpen || !model || !index;
      pickerEl.hidden = !open;
      const cur = pickerEl.querySelector('details.picker');
      if (!open || (cur && !force)) return;
      pickerEl.innerHTML = renderPickerHtml({ state, metas: cfg.metas, known: session.leagueMons(state.league, state.cup),
        moveNames: cfg.moveNames, names: chipNames(), open: cur ? cur.open : true });
    }
    function readPicker() {
      const ids = Array.from(pickerEl.querySelectorAll('.mon-id')).map(x => x.value);
      // an edited named meta stays in its cup; picking a league leaves the cup
      const league = pickerEl.querySelector('#pick-league').value;
      state = { meta: null, league, cup: league === state.league ? state.cup || null : null, fromUrl: false,
        mons: ids.map(parseMonToken), errors: [] };
    }
    function metaChanged(rerenderPicker) {
      view = Object.assign(emptyView(), { setting: view.setting, hist: view.hist, play: view.play });
      viewErrors = [];
      writeUrl();
      if (rerenderPicker) {
        const a = doc.activeElement;
        const row = a && a.closest && pickerEl.contains && pickerEl.contains(a) ? a.closest('.mon-row') : null;
        renderPicker(true);
        if (row) {
          const el = pickerEl.querySelector(`.mon-row[data-i="${row.dataset.i}"] .mon-id`);
          if (el && el.focus) el.focus();
        }
      }
      clearTimeout(timer);
      timer = setTimeout(rebuild, 300);
    }

    // ---- rendering ---------------------------------------------------------
    const width = () => (typeof win.innerWidth === 'number' && win.innerWidth > 0 ? win.innerWidth : 1350);
    const hasA = () => view.pair[0] !== null, hasPair = () => view.pair[0] !== null && view.pair[1] !== null;
    /** Ladder width: under the matrix (inNav, a pair is pinned) or in the side panel. */
    function ladderWidth(inNav) {
      const w = width();
      if (w < 1000) return w - 32;
      return inNav ? 600 : Math.max(480, Math.min(w, 1712) - 32 - 20 - 620);
    }
    function savedIvs() {
      if (view.mon === null) return [];
      try {
        const all = JSON.parse(win.localStorage.getItem(IVS_KEY) || '{}');
        const list = all[`${MR.scopeKey(model.league, model.cup)}|${index.mons[view.mon].key}`];
        return Array.isArray(list) ? list : [];
      } catch (e) { return []; }
    }
    function saveIvs() {
      try {
        const all = JSON.parse(win.localStorage.getItem(IVS_KEY) || '{}');
        const k = `${MR.scopeKey(model.league, model.cup)}|${index.mons[view.mon].key}`;
        if (view.ivs.length) all[k] = view.ivs.map(v => v.join('-')); else delete all[k];
        win.localStorage.setItem(IVS_KEY, JSON.stringify(all));
      } catch (e) { /* storage unavailable (private mode): copies stay in the URL only */ }
    }
    function ctxNow() {
      const w = width();
      return { model, index, facts, summary, view, cfg, query: state, pickerOpen,
        mine: { error: mine.error, saved: view.ivs.length ? 0 : savedIvs().length, scores: mine.scores, sel: mine.sel,
          zoom: mine.zoom, width: w < PHONE ? w - 32 : Math.min(w, 1712) - 64 } };
    }
    function waiting() { return '<p class="muted" aria-busy="true">Loading the simulation results...</p>'; }

    function bodyHtml(ctx) {
      if (view.mode === 'mine') {
        if (view.mon !== null && !model.report) return waiting();
        return MRV.renderMine(ctx);
      }
      // one layout with or without a pair, so the matrix never moves under the pointer:
      // left = selection bar + matrix (+ the ladder once a pair is pinned), right = the side panel
      const sw = splitWidth() && Math.max(280, Math.min(splitWidth(), width() - 420));
      return `<div class="pp${hasPair() ? ' has-pair' : ''}"${sw ? ` style="--navw:${sw}px"` : ''}><div class="pp-bar">${MRV.renderSelectionBar(ctx)}</div>` +
        `<div class="pp-card" id="pp-side">${sideHtml(ctx)}</div>` +
        '<div class="pp-split" role="separator" aria-orientation="vertical" tabindex="0" ' +
        'aria-label="Resize the matrix column: drag, or arrow keys; double-click fits the whole matrix, again resets" ' +
        'title="Drag to resize. Double-click: fit the whole matrix / reset."></div>' +
        `<div class="pp-nav">${MRV.renderMatrix(ctx)}<div id="pp-ladder">${navLadderHtml(ctx)}</div></div></div>` +
        (hasPair() ? '' : MRV.renderTiles(ctx) + MRV.renderStorylines(ctx));
    }
    /** ctx for the pair under the pointer when it is not the pinned one, else null. */
    function previewCtx(ctx) {
      if (!hover || (hasPair() && hover[0] === view.pair[0] && hover[1] === view.pair[1])) return null;
      return Object.assign({}, ctx, { view: Object.assign({}, view, { pair: hover, cell: null }) });
    }
    /** The right-hand panel: the card of the pair under the pointer (a
     *  preview), else of the pinned pair, else the attack ladder. */
    function sideHtml(ctx) {
      const pv = previewCtx(ctx);
      if (pv) return '<p class="pp-preview">Preview: click the cell to keep this pair open.</p>' + MRV.renderPairCard(pv);
      return hasPair() ? MRV.renderPairCard(ctx) : MRV.renderLadder(ctx, ladderWidth(false));
    }
    /** Under the matrix: the ladder for the pair the side panel shows (the
     *  panel holds the ladder itself when it shows no pair). */
    function navLadderHtml(ctx) {
      const pv = previewCtx(ctx);
      return pv || hasPair() ? MRV.renderLadder(pv || ctx, ladderWidth(true)) : '';
    }
    function paintSide() {
      const el = doc.getElementById('pp-side'), lad = doc.getElementById('pp-ladder');
      if (!model || !index) return;
      const ctx = ctxNow();
      if (el) el.innerHTML = sideHtml(ctx);
      if (lad) lad.innerHTML = navLadderHtml(ctx);
    }

    /** A selector that finds "the same" control after a re-render. */
    function focusKey(el) {
      if (!el || !el.getAttribute) return null;
      if (el.id) return '#' + el.id;
      const keys = ['data-action', 'data-pair', 'data-cell', 'data-mon', 'data-focus', 'data-setting', 'data-play', 'data-hist',
        'data-copy', 'data-zoom', 'data-line', 'data-mode'];
      const sel = keys.filter(k => el.getAttribute(k) !== null).map(k => `[${k}="${el.getAttribute(k)}"]`).join('');
      // a matrix cell shares data-pair with rule rows and ladder marks: keep the focus in the matrix
      return sel ? (el.closest && el.closest('.mx') ? '.mx ' : '') + sel : null;
    }
    function inPage(el) { return el && el.closest && el.closest('#meta-head, #meta-report'); }

    function paint() {
      if (!model || !index) return;
      const a = doc.activeElement;
      const fk = pendingFocus || (inPage(a) ? focusKey(a) : null);
      pendingFocus = null;
      const ctx = ctxNow();
      // the matrix leads: the headline tiles sit under the board (bodyHtml); My Pokemon keeps their one-line form
      head.innerHTML = MRV.renderMasthead(ctx) + (view.mode === 'mine' ? MRV.renderTiles(ctx) : '');
      main.innerHTML = bodyHtml(ctx) + MRV.renderDetail(ctx);
      renderPicker();
      showStatus();
      if (fk) {
        const el = doc.querySelector ? doc.querySelector(fk) : null;
        if (el && el.focus) el.focus({ preventScroll: true });
      }
    }
    /** No report to draw (no export file, or files that cannot be combined):
     *  the picker, the meta table and the refusal. */
    function paintShell(m) {
      head.innerHTML = '<header class="mh"><p class="mh-crumb"><a href="../index.html">pogodives</a> / meta explorer</p>' +
        `<h1 class="mh-title">${esc(state.meta && metas.get(state.meta) ? metas.get(state.meta).title : 'Custom meta')}</h1></header>`;
      let msg = '';
      if (m && m.errors.length) msg += `<div class="err">${m.errors.map(esc).join('<br>')}</div>`;
      if (m && m.refusal) {
        msg += '<div class="err"><b>These files cannot be combined in one report:</b><ul>' +
          m.refusal.map(p => `<li>${esc(p)}</li>`).join('') + '</ul></div>';
      } else if (m) {
        msg += '<p class="muted">No Pokemon in this meta has an export file, so there is no report.</p>';
      }
      main.innerHTML = m ? msg + MRV.renderDetail({ model: m, index: null, summary: null, cfg }) : '';
      renderPicker();
    }
    function showStatus() {
      status.innerHTML = viewErrors.map(e => `<p class="err">${esc(e)}</p>`).join('') + esc(loadingNote);
    }

    // ---- the pipeline ------------------------------------------------------
    async function rebuild() {
      const my = ++gen;
      const stale = () => my !== gen;
      const meta = committed();
      model = null; index = null; facts = null; summary = null;
      if (!meta.mons.length) {
        paintShell(null);
        status.innerHTML = meta.errors.map(e => `<p class="err">${esc(e)}</p>`).join('') + 'Add Pokemon to build a report.';
        return;
      }
      status.textContent = 'Loading...';
      let stored = null;
      try { stored = win.localStorage.getItem(MR.PLAY_STORE_KEY); } catch (e) { /* private mode */ }
      await runMeta(session, meta, {
        isStale: stale,
        play: view.play || urlPlay || MR.playWanted('', '', stored, null),
        onCores: () => { if (!stale()) status.textContent = 'Analyzing...'; },
        onPairs: m => {
          if (stale()) return;
          model = m; index = metaIndex(m); facts = pairFacts(m); summary = null;
          if (pendingSearch !== null) {
            const pv = parseView(pendingSearch, index);
            view = pv.view; viewErrors = pv.errors;
            pendingSearch = null;
            const old = pendingHash.length > 1 ? mapOldHash(pendingHash, m) : null;
            if (old && old.pair) view = Object.assign(emptyView(), { setting: view.setting, pair: old.pair });
            if (old && old.mon !== null) view = Object.assign(emptyView(), { setting: view.setting, mode: 'mine', mon: old.mon });
            if (!view.play && urlPlay) view.play = urlPlay;
            pendingHash = old && old.scroll ? old.scroll : '';
            if (view.mode === 'mine' && view.mon === null) view.ivs = [];
          }
          loadingNote = 'Loading the simulation results...';
          writeUrl();
          paint();
        },
        onReport: m => {
          if (stale()) return;
          loadingNote = '';
          if (m.refusal || !m.files.length) { model = null; index = null; paintShell(m); status.innerHTML = ''; return; }
          model = m; facts = pairFacts(m); summary = summarizeReport(m.report);
          paint();
          const pk = pickerEl.querySelector('details.picker');
          if (!pk || !pk.open) renderPicker(true);          // chips get the report's names
          if (pendingHash) {
            const el = doc.getElementById(pendingHash);
            pendingHash = '';
            for (let e = el; e; e = e.parentElement) if (e.tagName === 'DETAILS') e.open = true;
            if (el && el.scrollIntoView) el.scrollIntoView();
          }
        },
      }).catch(e => { if (!stale()) status.innerHTML = `<p class="err">${esc(e.message)}</p>`; });
    }

    // ---- view changes ------------------------------------------------------
    function setView(patch, opts) {
      Object.assign(view, patch);
      if (view.pair[0] === null && view.pair[1] !== null) view.pair = [view.pair[1], null];
      if (!hasPair()) view.cell = null;
      if (view.mon === null) { view.ivs = []; view.cmp = null; }
      viewErrors = [];
      writeUrl();
      paint();
      if (opts && opts.scrollCard && width() < PHONE) {
        const card = doc.getElementById('pair');
        if (card && card.scrollIntoView) card.scrollIntoView({ block: 'start' });
      }
    }
    /** The play switch: remembered across the site (the dive pages' key),
     *  put in the address, and the report recompiled on that play. */
    function setPlay(p) {
      if (!model || model.play === p || !model.playInfo || model.playInfo.plays.indexOf(p) < 0) return;
      try { win.localStorage.setItem(MR.PLAY_STORE_KEY, p); } catch (e) { /* private mode */ }
      view.play = p;
      resetMine();
      writeUrl();
      rebuild();
    }
    function resetMine() { mine = { error: null, scores: null, sel: null, zoom: mine.zoom }; }
    function openPair(spec, cell) {
      const ids = String(spec).split(',').map(Number);
      const pair = [ids[0], ids.length > 1 ? ids[1] : null];
      setView({ pair, cell: pair[1] !== null && cell ? cell : null, mode: 'board', mon: null }, { scrollCard: pair[1] !== null });
    }
    function openMine(i) {
      resetMine();
      setView({ mode: 'mine', mon: i, ivs: [], cmp: null, pair: [null, null] });
    }
    function copyText(text, done) {
      const nav = win.navigator;
      if (nav && nav.clipboard && nav.clipboard.writeText) nav.clipboard.writeText(text).then(done, () => {});
    }

    function showGloss(btn) {
      const html = MRV.glossPopHtml(btn.getAttribute('data-gloss'));
      if (!html || !pop) return;
      glossFrom = btn;
      pop.innerHTML = html;
      pop.hidden = false;
      if (btn.getBoundingClientRect && pop.style) {
        const r = btn.getBoundingClientRect();
        pop.style.top = `${Math.round(r.bottom + 6)}px`;
        pop.style.left = `${Math.round(Math.max(8, Math.min(r.left, width() - 328)))}px`;
      }
      const x = pop.querySelector && pop.querySelector('[data-action="gloss-close"]');
      if (x && x.focus) x.focus();
    }
    function closeGloss() {
      if (!pop || pop.hidden) return false;
      pop.hidden = true;
      pop.innerHTML = '';
      if (glossFrom && glossFrom.focus) glossFrom.focus();
      glossFrom = null;
      return true;
    }

    function addIvs() {
      const inp = doc.getElementById('mine-iv-in');
      const got = MRV.parseIvList(inp ? inp.value : '');
      const have = new Set(view.ivs.map(v => v.join('-')));
      const ivs = view.ivs.slice();
      for (const v of got.ivs) if (ivs.length < MRV.MAX_COPIES && !have.has(v.join('-'))) { ivs.push(v); have.add(v.join('-')); }
      mine.error = got.errors.length ? got.errors : null;
      pendingFocus = '#mine-iv-in';
      setView({ ivs });
      saveIvs();
    }
    function exactScores() {
      const m = model, fi = index.mons[view.mon].fi;
      mine.scores = 'loading';
      paint();
      MR.loadFocalScores(session, m, fi).then(got => {
        if (got === null || m !== model) return;
        mine.scores = null;
        paint();
      }, e => {
        if (m !== model) return;
        mine.scores = { error: e.message };
        paint();
      });
    }

    function act(el) {
      const action = el.getAttribute('data-action');
      if (action) {
        const copy = el.getAttribute('data-copy');
        switch (action) {
          case 'mode':
            if (el.getAttribute('data-mode') === 'mine') {
              resetMine();
              setView({ mode: 'mine', mon: null, pair: [null, null] });
            }
            else setView({ mode: 'board', mon: null });
            return;
          case 'copy-link':
            copyText(win.location.href, () => { status.textContent = 'Link copied.'; });
            return;
          case 'change-meta':
            pickerOpen = !pickerOpen;
            renderPicker(pickerOpen);
            el.setAttribute('aria-expanded', String(pickerOpen));
            return;
          case 'gloss': showGloss(el); return;
          case 'gloss-close': closeGloss(); return;
          case 'swap': {
            const c = view.cell ? view.cell.split('v').reverse().join('v') : null;
            setView({ pair: [view.pair[1], view.pair[0]], cell: c });
            return;
          }
          case 'clear': setView({ pair: [null, null], cell: null }); return;
          case 'add-ivs': addIvs(); return;
          case 'remove-copy': {
            const k = copy.charCodeAt(0) - 65;
            setView({ ivs: view.ivs.filter((v, j) => j !== k), cmp: null });
            saveIvs();
            return;
          }
          case 'restore-ivs': {
            const ivs = savedIvs().map(t => t.split('-').map(Number)).filter(v => v.length === 3 && v.every(x => x >= 0 && x <= 15))
              .slice(0, MRV.MAX_COPIES);
            setView({ ivs });
            return;
          }
          case 'compare': setView({ cmp: copy }); return;
          case 'exact-scores': exactScores(); return;
          case 'zoom': mine.zoom = el.getAttribute('data-zoom') === 'all' ? 'all' : 'top'; paint(); return;
          case 'line': mine.sel = +el.getAttribute('data-line'); pendingFocus = focusKey(el); paint(); return;
          default: break;
        }
      }
      if (el.getAttribute('data-setting') !== null) { setView({ setting: el.getAttribute('data-setting') }); return; }
      if (el.getAttribute('data-play') !== null) { setPlay(el.getAttribute('data-play')); return; }
      if (el.getAttribute('data-hist') !== null) { setView({ hist: el.getAttribute('data-hist') }); return; }
      if (el.getAttribute('data-bin') !== null) {
        const box = el.closest('.pc-hist');
        const out = box && box.querySelector('.pc-readout');
        if (out) out.textContent = el.getAttribute('data-readout');
        return;
      }
      if (el.getAttribute('data-pair') !== null) {
        // a second click on the pinned matrix cell releases it
        if (el.closest('.mx') && hasPair() && el.getAttribute('data-pair') === view.pair.join(',')) {
          setView({ pair: [null, null], cell: null });
          return;
        }
        openPair(el.getAttribute('data-pair'), el.getAttribute('data-cell'));
        return;
      }
      if (el.getAttribute('data-mon') !== null) { openMine(+el.getAttribute('data-mon')); return; }
      if (el.getAttribute('data-focus') !== null) { setView({ pair: [+el.getAttribute('data-focus'), null], cell: null }); }
    }

    function applyTypeahead(inp) {
      const res = MRV.resolveTypeahead(inp.value, index);
      if (res.unresolved.length || res.a === null) { onTypeahead(inp); return; }
      openPair(res.b === null ? String(res.a) : `${res.a},${res.b}`, null);
    }
    function onTypeahead(inp) {
      const box = inp.closest('.ta');
      const list = box && box.querySelector('#ta-list'), msg = box && box.querySelector('.ta-msg');
      const out = MRV.renderTypeaheadList(MRV.resolveTypeahead(inp.value, index), index);
      if (list) { list.innerHTML = out.options; list.hidden = !out.options; }
      if (msg) msg.innerHTML = out.message;
      inp.setAttribute('aria-expanded', String(!!out.options));
    }

    // ---- the matrix column's width (the divider between it and the card) ------
    function splitWidth() {
      try { const v = Number(win.localStorage.getItem(SPLIT_KEY)); return v > 0 ? v : 0; } catch (e) { return 0; }
    }
    /** Set (px) or clear (0) the matrix column's width, clamped so the card keeps 360 px. */
    function setSplit(px) {
      const pp = doc.querySelector('.pp');
      if (!pp) return;
      const w = px ? Math.round(Math.max(280, Math.min(px, pp.getBoundingClientRect().width - 380))) : 0;
      if (w) pp.style.setProperty('--navw', w + 'px'); else pp.style.removeProperty('--navw');
      try { if (w) win.localStorage.setItem(SPLIT_KEY, String(w)); else win.localStorage.removeItem(SPLIT_KEY); } catch (e) { /* private mode */ }
    }
    /** Double-click: the width that shows the whole matrix at full-size cells (its row
     *  names plus 36 px a column), or back to the default. */
    function toggleFit() {
      const rh = doc.querySelector('.pp-nav .mx-rh');
      if (!rh || !facts) return;
      const full = rh.getBoundingClientRect().width + 36 * facts.n + 12;
      setSplit(splitWidth() && Math.abs(splitWidth() - full) < 4 ? 0 : full);
    }
    let drag = null;
    doc.addEventListener('pointerdown', ev => {
      const t = ev.target && ev.target.closest && ev.target.closest('.pp-split');
      if (!t || ev.button !== 0) return;
      const nav = doc.querySelector('.pp-nav');
      drag = { x0: ev.clientX, w0: nav.getBoundingClientRect().width };
      if (t.setPointerCapture) t.setPointerCapture(ev.pointerId);
      doc.documentElement.classList.add('pp-dragging');
      ev.preventDefault();
    });
    doc.addEventListener('pointermove', ev => { if (drag) setSplit(drag.w0 + ev.clientX - drag.x0); });
    const endDrag = () => { if (drag) { drag = null; doc.documentElement.classList.remove('pp-dragging'); } };
    doc.addEventListener('pointerup', endDrag);
    doc.addEventListener('pointercancel', endDrag);
    doc.addEventListener('dblclick', ev => { if (ev.target && ev.target.closest && ev.target.closest('.pp-split')) toggleFit(); });

    // ---- events ------------------------------------------------------------
    doc.addEventListener('click', ev => {
      const t = ev.target;
      if (!t || !t.closest) return;
      if (pop && !pop.hidden && !t.closest('#meta-pop') && !t.closest('[data-action="gloss"]')) closeGloss();
      if (t.closest('#meta-app') || !model || !index) return;
      const el = t.closest(HOOKS);
      if (!el || el.disabled) return;
      act(el);
    });
    // matrix hover previews a pair in the side panel; only the panel is redrawn
    const canHover = () => width() >= 1000 && view.mode !== 'mine';
    doc.addEventListener('mouseover', ev => {
      const c = ev.target && ev.target.closest && ev.target.closest('.mx [data-pair]');
      if (!c || !canHover()) return;
      const p = c.getAttribute('data-pair').split(',').map(Number);
      if (hover && hover[0] === p[0] && hover[1] === p[1]) return;
      hover = p;
      paintSide();
    });
    doc.addEventListener('mouseout', ev => {
      if (!hover || !ev.target || !ev.target.closest || !ev.target.closest('.mx')) return;
      const to = ev.relatedTarget;
      if (to && to.closest && to.closest('.mx')) return;
      hover = null;
      paintSide();
    });
    doc.addEventListener('keydown', ev => {
      const t = ev.target;
      if (ev.key === 'Escape') { if (closeGloss()) return; }
      if (!model || !index || !t || !t.getAttribute) return;
      if (t.classList && t.classList.contains('pp-split') && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight')) {
        ev.preventDefault();
        const nav = doc.querySelector('.pp-nav');
        setSplit(nav.getBoundingClientRect().width + (ev.key === 'ArrowRight' ? 40 : -40));
        return;
      }
      if (t.classList && t.classList.contains('pp-split') && ev.key === 'Enter') { ev.preventDefault(); toggleFit(); return; }
      if (t.id === 'ta-input' && ev.key === 'Enter') { ev.preventDefault(); applyTypeahead(t); return; }
      if (t.id === 'mine-iv-in' && ev.key === 'Enter') { ev.preventDefault(); addIvs(); return; }
      const pr = t.getAttribute('data-pair');
      const grid = pr !== null && t.closest ? t.closest('table.mx') : null;
      if (grid) {
        const [r, c] = pr.split(',').map(Number);
        const to = MRV.gridMove(ev.key, r, c, facts.n);
        if (to) {
          ev.preventDefault();
          const next = grid.querySelector(`[data-pair="${to[0]},${to[1]}"]`);
          if (next) { t.setAttribute('tabindex', '-1'); next.setAttribute('tabindex', '0'); if (next.focus) next.focus(); }
        }
        return;
      }
      // SVG rows and markers with role="button": Enter / Space act like a click
      if ((ev.key === 'Enter' || ev.key === ' ') && t.getAttribute('role') === 'button' && t.tagName !== 'BUTTON') {
        ev.preventDefault();
        act(t);
      }
    });
    doc.addEventListener('input', ev => {
      const t = ev.target;
      if (t && t.id === 'ta-input' && index) onTypeahead(t);
    });
    // a sprite that fails to load: its disc shows the species' first letters
    doc.addEventListener('error', ev => {
      const t = ev.target;
      if (!t || !t.tagName) return;
      const sp = t.tagName === 'IMG' && t.closest ? t.closest('.spr') : null;
      if (sp) t.outerHTML = `<span class="spr-fb" aria-hidden="true">${esc(sp.getAttribute('data-fb') || '')}</span>`;
      else if (t.tagName.toLowerCase() === 'image' && t.remove) t.remove();
    }, true);
    let lastPhone = width() < PHONE;
    if (win.addEventListener) {
      win.addEventListener('resize', () => {
        clearTimeout(win.__mrResize);
        win.__mrResize = setTimeout(() => {
          if ((width() < PHONE) !== lastPhone) { lastPhone = width() < PHONE; paint(); }
        }, 200);
      });
    }

    pickerEl.addEventListener('change', ev => {
      const t = ev.target;
      if (t.id === 'pick-meta') {
        const nm = metas.get(t.value);
        if (nm) state = { meta: nm.id, league: nm.league, cup: nm.cup || null, errors: [], mons: nm.entries.map(e => parseMonToken(e.mon)) };
        else state = Object.assign({}, state, { meta: null });
        metaChanged(true);
      } else if (t.id === 'pick-league') {
        readPicker(); metaChanged(true);
      } else if (t.classList.contains('mon-id')) {
        // an edit turns a named meta into a custom one: re-render the picker
        // (select back to "(custom)", no Source line), keeping focus in place
        const wasNamed = state.meta !== null;
        readPicker(); metaChanged(wasNamed);
      }
    });
    pickerEl.addEventListener('click', ev => {
      const t = ev.target;
      if (t.dataset.action === 'add') { readPicker(); state.mons.push(parseMonToken('')); renderPicker(true); }
      else if (t.dataset.action === 'remove') { readPicker(); state.mons.splice(+t.dataset.i, 1); metaChanged(true); }
    });

    state = stateFromUrl();
    status.textContent = 'Loading the data index...';
    session.loadManifest().then(() => {
      status.textContent = '';
      if (state.mons.length) { renderPicker(true); rebuild(); }
      else {
        paintShell(null);
        status.innerHTML = (state.errors || []).map(e => `<p class="err">${esc(e)}</p>`).join('') +
          'Pick a named meta or add Pokemon to build a report.';
      }
    }, e => {
      status.innerHTML = `<p class="err">Could not load the data index (${esc(e.message)}). ` +
        'If you opened the file directly: this page must be served over HTTP to fetch its data.</p>';
    });
  }
  APP.startPage = startPage;

  if (typeof module !== 'undefined' && module.exports) module.exports = APP;
  if (typeof document !== 'undefined' && document.getElementById && document.getElementById('meta-config')) {
    startPage(document, window);
  }
})(typeof module !== 'undefined' ? require('./meta_report_engine.js') : window.MetaReport,
  typeof module !== 'undefined'
    ? (require('./meta_report_landing.js'), require('./meta_report_pair.js'), require('./meta_report_mine.js'))
    : window.MetaReportView);
