/* Core: API client, router, helpers, charts, markdown, drawer/modal/toast. */
const App = (() => {
  const pages = {};
  let timers = [], charts = [], cleanup = [];
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  async function api(path, opts = {}) {
    const o = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) { o.body = JSON.stringify(opts.body); o.headers['content-type'] = 'application/json'; }
    const r = await fetch('/api' + path, o);
    if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
    return r.json();
  }
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const n = (v, d = 0) => v == null || isNaN(v) ? '–' : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d });
  const big = v => v >= 1e6 ? (v / 1e6).toFixed(2) + 'M' : v >= 1e4 ? (v / 1e3).toFixed(1) + 'k' : n(v);
  const time = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const dt = ts => new Date(ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  const ago = ts => { const s = Date.now() / 1000 - ts; return s < 60 ? `${s | 0}s ago` : s < 3600 ? `${(s / 60) | 0}m ago` : s < 86400 ? `${(s / 3600) | 0}h ago` : `${(s / 86400) | 0}d ago`; };
  const pill = (s, label) => `<span class="pill s-${esc(s)}">${esc(label || String(s).replace(/_/g, ' '))}</span>`;
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const MODE = { inspect_reject: 'Inspect + reject', inspect_only: 'Inspect only', bypass: 'Bypass' };
  let META = null;
  const meta = async () => META || (META = await api('/meta'));
  const defectName = id => (META?.defects.find(d => d.id === id) || {}).name || id || '–';

  function every(ms, fn) { timers.push(setInterval(() => { if (!document.hidden) fn(); }, ms)); }
  function onLeave(fn) { cleanup.push(fn); }

  // ------------------------------------------------------------ router
  function route() {
    timers.forEach(clearInterval); timers = [];
    charts.forEach(c => { try { c.destroy(); } catch (e) {} }); charts = [];
    cleanup.forEach(f => { try { f(); } catch (e) {} }); cleanup = [];
    const [rawHash, qs] = location.hash.replace(/^#\/?/, '').split('?');
    const hash = rawHash || 'overview';
    App.query = new URLSearchParams(qs || '');
    const parts = hash.split('/');
    const key = parts[0];
    const page = pages[key] || pages.overview;
    $$('#navlist a').forEach(a => {
      const r = a.dataset.r;
      a.classList.toggle('active', r === hash || (r === key && !$(`#navlist a[data-r="${hash}"]`)) || (r === 'pdm' && key === 'pdm' && parts.length === 1));
    });
    $('#crumb').textContent = page.title;
    const view = $('#view');
    view.innerHTML = '<div class="empty">Loading…</div>';
    window.scrollTo(0, 0);
    Promise.resolve(page.render(view, parts.slice(1))).catch(e => { view.innerHTML = `<div class="card"><div class="empty">Could not load: ${esc(e.message)}</div></div>`; });
  }
  function register(key, def) { pages[key] = def; }

  // ------------------------------------------------------------ charts
  function baseOpts(extra = {}) {
    const ink = css('--muted'), grid = css('--line');
    return {
      responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
      plugins: { legend: { labels: { color: ink, boxWidth: 10, boxHeight: 10, font: { size: 11 } } }, tooltip: { padding: 8 } },
      scales: {
        x: { ticks: { color: ink, font: { size: 11 }, maxRotation: 0, autoSkipPadding: 12 }, grid: { display: false }, border: { color: grid } },
        y: { ticks: { color: ink, font: { size: 11 } }, grid: { color: grid }, border: { display: false } },
      }, ...extra,
    };
  }
  function chart(canvas, cfg) { const c = new Chart(canvas, cfg); charts.push(c); return c; }
  const palette = () => [1, 2, 3, 4, 5, 6, 7].map(i => css('--c' + i));

  // ------------------------------------------------------------ markdown (small, safe)
  function md(src) {
    const lines = String(src || '').split('\n');
    let out = '', i = 0;
    const inline = s => esc(s)
      .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/(^|[\s(])_(.+?)_(?=[\s).,]|$)/g, '$1<i>$2</i>')
      .replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\[(S\d+)\]/g, '<span class="cite" data-cite="$1">$1</span>');
    while (i < lines.length) {
      const l = lines[i];
      if (/^\s*\|/.test(l) && i + 1 < lines.length && /^\s*\|[-\s|:]+\|\s*$/.test(lines[i + 1])) {
        const row = r => r.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
        out += '<table><thead><tr>' + row(l).map(c => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>';
        i += 2;
        while (i < lines.length && /^\s*\|/.test(lines[i])) { out += '<tr>' + row(lines[i]).map(c => `<td>${inline(c)}</td>`).join('') + '</tr>'; i++; }
        out += '</tbody></table>'; continue;
      }
      if (/^\s*[-*] /.test(l)) {
        out += '<ul>';
        while (i < lines.length && /^\s*[-*] /.test(lines[i])) { out += `<li>${inline(lines[i].replace(/^\s*[-*] /, ''))}</li>`; i++; }
        out += '</ul>'; continue;
      }
      if (/^\s*\d+\. /.test(l)) {
        out += '<ol>';
        while (i < lines.length && /^\s*\d+\. /.test(lines[i])) { out += `<li>${inline(lines[i].replace(/^\s*\d+\. /, ''))}</li>`; i++; }
        out += '</ol>'; continue;
      }
      const h = l.match(/^(#{1,4})\s+(.*)/);
      if (h) { out += `<h3>${inline(h[2])}</h3>`; i++; continue; }
      if (l.trim()) out += `<p>${inline(l)}</p>`;
      i++;
    }
    return out;
  }

  // ------------------------------------------------------------ overlays
  function toast(msg, err) {
    const t = document.createElement('div'); t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg;
    $('#toasts').appendChild(t); setTimeout(() => t.remove(), 3500);
  }
  function drawer(title, html, onMount) {
    closeOverlay();
    const bg = document.createElement('div'); bg.className = 'drawer-bg'; bg.id = 'overlay';
    bg.innerHTML = `<aside class="drawer" role="dialog" aria-label="${esc(title)}"><header><h2>${title}</h2><button class="btn sm ghost x" aria-label="Close">✕</button></header><div class="body">${html}</div></aside>`;
    bg.addEventListener('click', e => { if (e.target === bg || e.target.closest('.x')) closeOverlay(); });
    document.body.appendChild(bg);
    if (onMount) onMount(bg.querySelector('.drawer'));
    return bg;
  }
  function modal(title, html, { ok = 'Save', onOk, onMount } = {}) {
    closeOverlay();
    const bg = document.createElement('div'); bg.className = 'modal-bg'; bg.id = 'overlay';
    bg.innerHTML = `<div class="modal" role="dialog" aria-label="${esc(title)}"><header><h2>${esc(title)}</h2><button class="btn sm ghost x" aria-label="Close">✕</button></header>
      <div class="body">${html}</div><footer><button class="btn" data-cancel>Cancel</button>${onOk ? `<button class="btn primary" data-ok>${esc(ok)}</button>` : ''}</footer></div>`;
    bg.addEventListener('click', async e => {
      if (e.target === bg || e.target.closest('.x') || e.target.closest('[data-cancel]')) return closeOverlay();
      if (e.target.closest('[data-ok]')) { try { if ((await onOk(bg.querySelector('.modal'))) !== false) closeOverlay(); } catch (er) { toast(er.message, true); } }
    });
    document.body.appendChild(bg);
    if (onMount) onMount(bg.querySelector('.modal'));
  }
  function closeOverlay() { const o = $('#overlay'); if (o) { o.dispatchEvent(new Event('close')); o.remove(); } }
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeOverlay(); });

  // ------------------------------------------------------------ device drawer (shared)
  async function deviceDrawer(id) {
    const d = await api('/health/device/' + encodeURIComponent(id));
    const m = d.live.metrics || {};
    const risk = (await api('/pdm/risk')).find(r => r.device === id);
    drawer(esc(d.device.name), `
      <div class="row">${pill(d.live.status || 'unknown')}<span class="muted small">${esc(d.device.model)}</span><span class="muted small">· ${esc(d.device.line || d.device.factory || '')}</span></div>
      <dl class="kv"><dt>Device ID</dt><dd class="mono">${esc(id)}</dd>${d.device.ip ? `<dt>Inspection point</dt><dd>${esc(d.device.ip)} ${d.device.ip === 'IP1' ? 'pre-stripping (upper floor)' : 'post-stripping (ground floor)'}</dd>` : ''}
      <dt>Last heartbeat</dt><dd>${d.live.ts ? ago(d.live.ts) : '–'}</dd>
      ${Object.entries(m).map(([k, v]) => `<dt>${esc(k)}</dt><dd class="num">${esc(v)}</dd>`).join('')}</dl>
      ${risk ? `<div class="card"><div class="body stack"><div class="row"><b>Predictive risk</b>${pill(risk.risk)}<span class="muted small">health ${n(risk.score)}</span></div><div class="small">${esc(risk.driver)}</div><div class="small muted">Recommended: ${esc(risk.action)}</div></div></div>` : ''}
      ${Object.keys(d.series).map(k => `<div><h3>${esc(k)} · 48 h</h3><div class="chart sm"><canvas data-m="${esc(k)}"></canvas></div></div>`).join('')}
      <div class="row"><a class="btn sm" href="#/pdm/graph/${encodeURIComponent(id)}">Open in knowledge graph</a><a class="btn sm" href="#/pdm/assistant?q=${encodeURIComponent('Status and maintenance risk of ' + id)}">Ask assistant</a></div>`,
      el => {
        const meta = META?.metrics?.[d.device.type] || {};
        $$('canvas[data-m]', el).forEach(cv => {
          const k = cv.dataset.m, s = d.series[k], spec = meta[k] || {};
          const ds = [{ label: k, data: s.map(p => p.v), borderColor: css('--brand'), borderWidth: 1.8, pointRadius: 0, tension: .25 }];
          if (spec.warn) ds.push({ label: 'warn', data: s.map(() => spec.warn), borderColor: css('--warn'), borderDash: [4, 4], borderWidth: 1, pointRadius: 0 });
          if (spec.crit) ds.push({ label: 'limit', data: s.map(() => spec.crit), borderColor: css('--crit'), borderDash: [4, 4], borderWidth: 1, pointRadius: 0 });
          const c = new Chart(cv, { type: 'line', data: { labels: s.map(p => time(p.ts)), datasets: ds }, options: baseOpts({ plugins: { legend: { display: false } } }) });
          el.closest('#overlay').addEventListener('close', () => c.destroy());
        });
      });
  }

  // ------------------------------------------------------------ shell
  async function heartbeat() {
    try {
      const a = await api('/alarms?open=1&limit=200');
      $('#alarmcount').textContent = a.length;
      $('#alarmcount').className = 'pill plain ' + (a.some(x => x.severity === 'critical') ? 's-critical' : a.length ? 's-warning' : 's-online');
      $('#live').classList.remove('stale'); $('#live span').textContent = 'Live';
    } catch (e) { $('#live').classList.add('stale'); $('#live span').textContent = 'Disconnected'; }
  }
  function start() {
    $('#theme').onclick = () => {
      const cur = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = cur;
      try { localStorage.setItem('itz-theme', cur); } catch (e) {}
      route();
    };
    if (!document.documentElement.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches) document.documentElement.dataset.theme = 'dark';
    setInterval(() => { $('#clock').textContent = new Date().toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' }); }, 1000);
    heartbeat(); setInterval(heartbeat, 10000);
    meta().then(() => { window.addEventListener('hashchange', route); route(); });
  }

  return { api, esc, n, big, time, dt, ago, pill, css, md, $, $$, register, every, onLeave, chart, baseOpts, palette, toast, drawer, modal,
    closeOverlay, deviceDrawer, meta, defectName, MODE, start, get META() { return META; } };
})();
