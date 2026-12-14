/* Predictive maintenance: RAG assistant, knowledge graph, asset risk */
const PDM = {
  chat: (() => { try { return JSON.parse(sessionStorage.getItem('itz-chat') || '[]'); } catch (e) { return []; } })(),
  saveChat() { try { sessionStorage.setItem('itz-chat', JSON.stringify(this.chat.slice(-40))); } catch (e) {} },
  COLORS: { Platform: '--brand', Factory: '--nav', Line: '--brand', GloveLine: '--logo', InspectionPoint: '--c5', Camera: '--accent', EdgeDevice: '--c4',
    PLC: '--c3', RejectActuator: '--c7', HMI: '--idle', ProcessParameter: '--c6', ParameterType: '--c6', DefectClass: '--crit', CorrectiveAction: '--ok', Product: '--muted' },
  DEFAULT_LABELS: ['Platform', 'Factory', 'Line', 'GloveLine', 'EdgeDevice', 'PLC', 'DefectClass', 'ParameterType', 'CorrectiveAction', 'Product'],
  color(label) { const v = this.COLORS[label]; return v ? App.css(v) : App.css('--faint'); },
  cy(container, data, { layout = 'cose', onTap } = {}) {
    const S = { online: App.css('--ok'), warning: App.css('--warn'), critical: App.css('--crit'), offline: App.css('--crit'), maintenance: App.css('--warn'), stopped: App.css('--idle') };
    const els = [
      ...data.nodes.map(n => ({ data: { id: n.id, label: n.name.length > 26 ? n.id : n.name, type: n.label, color: this.color(n.label), status: n.status || '',
        border: S[n.status] || App.css('--surface'), size: { Platform: 44, Factory: 38, Line: 30, DefectClass: 26, ParameterType: 24, GloveLine: 22 }[n.label] || 16 } })),
      ...data.edges.map(e => ({ data: { id: e.id, source: e.source, target: e.target, rel: e.rel } })),
    ];
    const cy = cytoscape({
      container, elements: els, wheelSensitivity: 0.25, minZoom: 0.1, maxZoom: 3,
      style: [
        { selector: 'node', style: { 'background-color': 'data(color)', width: 'data(size)', height: 'data(size)', label: 'data(label)', 'font-size': 9, color: App.css('--ink'),
          'text-valign': 'bottom', 'text-margin-y': 3, 'text-background-color': App.css('--surface'), 'text-background-opacity': .75, 'text-background-padding': 1,
          'border-width': 2, 'border-color': 'data(border)', 'min-zoomed-font-size': 7 } },
        { selector: 'node[status="critical"], node[status="offline"]', style: { 'border-width': 4 } },
        { selector: 'edge', style: { width: 1, 'line-color': App.css('--line-strong'), 'target-arrow-color': App.css('--line-strong'), 'target-arrow-shape': 'triangle', 'arrow-scale': .6, 'curve-style': 'bezier',
          label: 'data(rel)', 'font-size': 7, color: App.css('--faint'), 'text-rotation': 'autorotate', 'min-zoomed-font-size': 9 } },
        { selector: '.hl', style: { 'border-width': 4, 'border-color': App.css('--brand'), 'z-index': 10 } },
        { selector: 'edge.hl', style: { width: 2.5, 'line-color': App.css('--brand'), 'target-arrow-color': App.css('--brand') } },
        { selector: '.dim', style: { opacity: .18 } },
        { selector: ':selected', style: { 'border-width': 5, 'border-color': App.css('--brand') } },
      ],
      layout: { name: layout, animate: false, nodeRepulsion: 9000, idealEdgeLength: 70, padding: 20, fit: true },
    });
    if (cy.zoom() > 1.3) { cy.zoom(1.3); cy.center(); }
    if (onTap) cy.on('tap', 'node', e => onTap(e.target.id()));
    App.onLeave(() => cy.destroy());
    return cy;
  },
};

App.register('pdm', {
  title: 'Predictive maintenance',
  async render(view, parts) {
    const sub = parts[0] || 'assistant';
    const tabs = [['assistant', 'Assistant (RAG)'], ['graph', 'Knowledge graph'], ['risk', 'Asset risk']];
    view.innerHTML = `<div class="page-head"><div><h1>Predictive maintenance</h1><p>Ask questions across sensor data, camera-detected defects, edge devices and connected equipment — grounded on the plant knowledge graph</p></div></div>
      <div class="tabs">${tabs.map(([k, l]) => `<button class="${k === sub ? 'active' : ''}" onclick="location.hash='#/pdm/${k}'">${l}</button>`).join('')}</div><div id="pdm"></div>`;
    const el = App.$('#pdm');
    if (sub === 'graph') return this.graph(el, parts[1] ? decodeURIComponent(parts[1]) : null);
    if (sub === 'risk') return this.risk(el);
    return this.assistant(el);
  },

  // ============================================================ assistant
  async assistant(el) {
    const { esc, md, pill } = App;
    const cfg = await App.api('/config');
    const sugg = await App.api('/chat/suggestions');
    el.innerHTML = `<div class="grid g-main">
      <div class="card chat"><header><h2>Plant assistant</h2><span class="sub">GraphRAG over historian + knowledge graph</span>
        <div class="tools">${pill(cfg.rag.provider === 'builtin' ? 'info' : 'brand', cfg.rag.provider === 'builtin' ? 'Built-in analyst' : 'LLM: ' + cfg.rag.provider)}<a class="btn sm" href="#/config/assistant">Model settings</a><button class="btn sm" id="clear">Clear</button></div></header>
        <div class="msgs" id="msgs"></div>
        <div class="suggest" id="sugg">${sugg.map(s => `<button>${esc(s)}</button>`).join('')}</div>
        <form class="composer" id="form"><textarea id="qin" rows="1" placeholder="Ask about lines, defects, sensors, edge devices, cameras, maintenance…"></textarea><button class="btn primary" type="submit">Ask</button></form></div>
      <div class="stack">
        <div class="card"><header><h2>Answer context</h2><span class="sub" id="ctxsub">entities the answer used</span><div class="tools"><a class="btn sm" id="opengraph" href="#/pdm/graph">Open graph</a></div></header><div class="cy sm" id="cyctx"></div></div>
        <div class="card"><header><h2>Retrieved sources</h2></header><div class="body sources" id="srcs"><div class="small muted">Sources appear after you ask a question.</div></div></div>
      </div></div>`;
    const msgs = App.$('#msgs');
    let cyc = null;
    const renderMsg = m => m.role === 'user' ? `<div class="msg user">${esc(m.content)}</div>` :
      `<div class="msg bot">${md(m.content)}<div class="meta">${pill('brand', (m.intent || 'answer').replace('_', ' '))}<span>${m.provider || ''}</span><span>${m.latency_ms != null ? m.latency_ms + ' ms' : ''}</span>${m.warning ? `<span style="color:var(--warn)">${esc(m.warning)}</span>` : ''}</div></div>`;
    const renderAll = () => {
      msgs.innerHTML = PDM.chat.length ? PDM.chat.map(renderMsg).join('') :
        `<div class="empty"><b>Ask anything about the 18 lines.</b><br><span class="small">e.g. which batches had gel oven deviation &gt; 5 °C with higher defects, which servos are wearing, which cameras are dropping frames.</span></div>`;
      msgs.scrollTop = msgs.scrollHeight;
    };
    const showContext = async res => {
      App.$('#srcs').innerHTML = res.sources.map(s => `<div class="src" id="src-${s.id}"><b>${s.id}</b><span class="pill plain s-idle">${s.kind}</span> <b style="color:var(--ink);font-family:var(--font)">${esc(s.title)}</b><div class="muted" style="margin-top:4px">${esc(s.snippet)}…</div></div>`).join('');
      const ids = res.graph_nodes || [];
      App.$('#ctxsub').textContent = `${ids.length} entities · intent ${res.intent}`;
      App.$('#opengraph').href = ids[0] ? '#/pdm/graph/' + encodeURIComponent(ids[0]) : '#/pdm/graph';
      if (!ids.length) return;
      const g = await App.api('/graph?depth=1&focus=' + encodeURIComponent(ids.slice(0, 12).join(',')) + '&labels=' + PDM.DEFAULT_LABELS.filter(l => l !== 'Platform').join(','));
      if (cyc) cyc.destroy();
      cyc = PDM.cy(App.$('#cyctx'), g, { layout: 'cose', onTap: id => location.hash = '#/pdm/graph/' + encodeURIComponent(id) });
      cyc.nodes().filter(n => ids.includes(n.id())).addClass('hl');
    };
    const ask = async q => {
      q = q.trim(); if (!q) return;
      PDM.chat.push({ role: 'user', content: q }); renderAll();
      msgs.insertAdjacentHTML('beforeend', '<div class="msg bot" id="typing"><span class="typing"><i></i><i></i><i></i></span> <span class="small muted">retrieving from graph & historian…</span></div>');
      msgs.scrollTop = msgs.scrollHeight;
      try {
        const res = await App.api('/chat', { method: 'POST', body: { question: q, history: PDM.chat.slice(-8, -1).map(m => ({ role: m.role, content: m.content })) } });
        PDM.chat.push({ role: 'assistant', content: res.answer, intent: res.intent, provider: res.provider, latency_ms: res.latency_ms, warning: res.warning, _res: res });
        PDM.saveChat(); renderAll(); showContext(res);
      } catch (e) { PDM.chat.push({ role: 'assistant', content: 'Request failed: ' + e.message }); renderAll(); }
    };
    App.$('#form').onsubmit = e => { e.preventDefault(); const v = App.$('#qin').value; App.$('#qin').value = ''; ask(v); };
    App.$('#qin').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); App.$('#form').requestSubmit(); } };
    App.$('#sugg').onclick = e => { const b = e.target.closest('button'); if (b) ask(b.textContent); };
    App.$('#clear').onclick = () => { PDM.chat = []; PDM.saveChat(); renderAll(); };
    msgs.onclick = e => { const c = e.target.closest('.cite'); if (c) { const s = App.$('#src-' + c.dataset.cite); if (s) { s.scrollIntoView({ block: 'nearest' }); s.style.borderColor = 'var(--brand)'; setTimeout(() => s.style.borderColor = '', 1500); } } };
    renderAll();
    const last = [...PDM.chat].reverse().find(m => m._res); if (last) showContext(last._res);
    const pre = App.query.get('q'); if (pre) { history.replaceState(null, '', '#/pdm/assistant'); ask(pre); }
  },

  // ============================================================ knowledge graph
  async graph(el, focusId) {
    const { esc, pill } = App;
    const meta = await App.meta();
    const stats = await App.api('/graph/stats');
    const allLabels = Object.keys(stats.labels);
    let labels = new Set(focusId ? allLabels : PDM.DEFAULT_LABELS.filter(l => allLabels.includes(l)).concat(allLabels.filter(l => !PDM.COLORS[l])));
    let state = { factory: '', focus: focusId, depth: 1, layout: 'cose' };
    let cy = null, selected = null;
    el.innerHTML = `<div class="graph-wrap">
      <div class="card"><header style="flex-wrap:wrap">
        <input id="gsearch" list="gids" placeholder="Find node (line, device, defect…)" style="width:220px"><datalist id="gids"></datalist>
        <select id="gfac"><option value="">All factories</option>${meta.factories.map(f => `<option value="${f.id}">${esc(f.name)}</option>`).join('')}</select>
        <select id="glayout"><option value="cose">Force layout</option><option value="concentric">Concentric</option><option value="breadthfirst">Hierarchy</option><option value="circle">Circle</option></select>
        <span id="gfocus"></span>
        <div class="tools"><button class="btn sm" id="gfit">Fit</button><button class="btn sm" id="gaddn">+ Node</button><button class="btn sm" id="gadde">+ Relationship</button><button class="btn sm" id="gimp">Import</button><a class="btn sm" href="/api/graph/export">Export</a></div>
      </header>
      <div style="padding:8px 16px;border-bottom:1px solid var(--line)" class="legend" id="glegend"></div>
      <div class="cy" id="cy"></div></div>
      <div class="card" style="align-self:start"><header><h2>Node details</h2><span class="sub">${stats.nodes} nodes · ${stats.edges} relationships</span></header><div class="body" id="gside"><div class="small muted">Click a node to see its properties, live status and relationships. Double-click to expand its neighbourhood.</div></div></div>
    </div>`;
    const ids = Object.keys(stats.labels);
    App.api('/graph').then(g => { App.$('#gids').innerHTML = g.nodes.slice(0, 1500).map(n => `<option value="${esc(n.id)}">${esc(n.label)} · ${esc(n.name)}</option>`).join(''); });
    const legend = () => {
      App.$('#glegend').innerHTML = allLabels.map(l => `<label><input type="checkbox" data-l="${l}" ${labels.has(l) ? 'checked' : ''}><span class="sw" style="background:${PDM.color(l)}"></span>${l} <span class="faint">${stats.labels[l]}</span></label>`).join('');
      App.$('#gfocus').innerHTML = state.focus ? `<span class="pill s-brand plain">focus: ${esc(state.focus)} <button class="btn sm ghost" id="gunfocus" style="height:18px;padding:0 4px">✕</button></span>` : '';
      const u = App.$('#gunfocus'); if (u) u.onclick = () => { state.focus = null; labels = new Set(PDM.DEFAULT_LABELS.filter(l => allLabels.includes(l)).concat(allLabels.filter(l => !PDM.COLORS[l]))); history.replaceState(null, '', '#/pdm/graph'); load(); };
    };
    const load = async () => {
      legend();
      const qs = new URLSearchParams({ depth: state.focus ? 1 : 0 });
      if (state.focus) qs.set('focus', state.focus);
      else if (state.factory) qs.set('factory', state.factory);
      qs.set('labels', [...labels].join(','));
      const g = await App.api('/graph?' + qs);
      if (cy) cy.destroy();
      cy = PDM.cy(App.$('#cy'), g, { layout: state.layout, onTap: showNode });
      cy.on('dbltap', 'node', e => { state.focus = e.target.id(); labels = new Set(allLabels); load(); });
      if (state.focus) { const n = cy.getElementById(state.focus); n.addClass('hl'); n.select(); showNode(state.focus); }
    };
    const showNode = async id => {
      selected = id;
      const d = await App.api('/graph/node/' + encodeURIComponent(id));
      const n = d.node;
      if (cy) { cy.elements().removeClass('dim hl'); const nn = cy.getElementById(id); if (nn.length) { cy.elements().addClass('dim'); nn.closedNeighborhood().removeClass('dim').addClass('hl'); } }
      const groups = {};
      d.neighbors.forEach(x => { const k = (x.edge.source === id ? '→ ' : '← ') + x.edge.rel; (groups[k] = groups[k] || []).push(x); });
      const live = d.live ? (d.live.metrics || Object.fromEntries(Object.entries(d.live).filter(([k]) => k !== 'ts'))) : null;
      App.$('#gside').innerHTML = `<div class="stack">
        <div class="row"><span class="sw" style="width:12px;height:12px;border-radius:50%;background:${PDM.color(n.label)};display:inline-block"></span><b>${esc(n.label)}</b>${n.status ? pill(n.status) : ''}</div>
        <div><h2 style="word-break:break-word">${esc(n.name)}</h2><div class="mono small muted">${esc(n.id)}</div></div>
        ${Object.keys(n.props).length ? `<dl class="kv">${Object.entries(n.props).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</dd>`).join('')}</dl>` : ''}
        ${live ? `<div><h3>Live data</h3><dl class="kv">${Object.entries(live).map(([k, v]) => `<dt>${esc(k)}</dt><dd class="num">${esc(typeof v === 'number' ? Math.round(v * 1000) / 1000 : v)}</dd>`).join('')}</dl></div>` : ''}
        <div><h3>Relationships (${d.neighbors.length})</h3>${Object.entries(groups).map(([k, xs]) => `<div style="margin-top:6px"><div class="small muted mono">${esc(k)}</div><div class="row" style="gap:4px;margin-top:3px">${xs.slice(0, 24).map(x => `<button class="btn sm" data-go="${esc(x.node.id)}" title="${esc(x.node.label)}">${esc(x.node.id.length > 22 ? x.node.id.slice(-22) : x.node.id)}</button>`).join('')}${xs.length > 24 ? `<span class="small muted">+${xs.length - 24}</span>` : ''}</div></div>`).join('')}</div>
        <div class="row"><button class="btn sm" data-focus>Focus neighbourhood</button><button class="btn sm" data-edit>Edit</button><button class="btn sm" data-rel>+ Relationship</button>
          <a class="btn sm" href="#/pdm/assistant?q=${encodeURIComponent('Tell me about ' + n.id)}">Ask assistant</a>
          ${d.live && d.live.metrics ? `<button class="btn sm" data-dev>Device trends</button>` : ''}
          <button class="btn sm danger" data-del>Delete</button></div></div>`;
      const side = App.$('#gside');
      side.onclick = async e => {
        const go = e.target.closest('[data-go]'); if (go) { const t = go.dataset.go; if (cy.getElementById(t).length) { cy.$(':selected').unselect(); cy.getElementById(t).select(); } showNode(t); return; }
        if (e.target.closest('[data-focus]')) { state.focus = id; labels = new Set(allLabels); load(); }
        if (e.target.closest('[data-dev]')) App.deviceDrawer(id);
        if (e.target.closest('[data-rel]')) addEdge(id);
        if (e.target.closest('[data-edit]')) App.modal('Edit node ' + id, `<label class="field">Name<input name="name" value="${esc(n.name)}"></label><label class="field">Properties (JSON)<textarea name="props" rows="8" class="mono">${esc(JSON.stringify(n.props, null, 2))}</textarea></label>`,
          { onOk: async m => { await App.api('/graph/node/' + encodeURIComponent(id), { method: 'PATCH', body: { name: App.$('[name=name]', m).value, props: JSON.parse(App.$('[name=props]', m).value || '{}') } }); App.toast('Node updated'); showNode(id); } });
        if (e.target.closest('[data-del]')) App.modal('Delete node', `<p>Delete <b class="mono">${esc(id)}</b> and its ${d.neighbors.length} relationships? This cannot be undone.</p>`,
          { ok: 'Delete', onOk: async () => { await App.api('/graph/node/' + encodeURIComponent(id), { method: 'DELETE' }); App.toast('Node deleted'); App.$('#gside').innerHTML = '<div class="small muted">Node deleted.</div>'; load(); } });
      };
    };
    const labelOpts = () => `<datalist id="lbls">${allLabels.concat(['Sensor', 'Batch', 'Operator', 'MaintenanceEvent', 'SparePart', 'WorkOrder']).map(l => `<option value="${l}">`).join('')}</datalist>`;
    const addEdge = (src = '') => App.modal('Add relationship', `
      <label class="field">Source node id<input name="source" list="gids2" value="${esc(src)}"></label>
      <label class="field">Relationship type<input name="rel" placeholder="e.g. MONITORS, LOCATED_AT, CAUSED_BY" list="rels"></label>
      <label class="field">Target node id<input name="target" list="gids2"></label>
      <datalist id="rels">${Object.keys(stats.rels).map(r => `<option value="${r}">`).join('')}</datalist><datalist id="gids2">${App.$('#gids').innerHTML}</datalist>`,
      { ok: 'Add', onOk: async m => { const b = Object.fromEntries(App.$$('[name]', m).map(i => [i.name, i.value.trim()])); await App.api('/graph/edge', { method: 'POST', body: b }); App.toast('Relationship added'); load(); if (selected) showNode(selected); } });
    App.$('#gadde').onclick = () => addEdge(selected || '');
    App.$('#gaddn').onclick = () => App.modal('Add node to knowledge graph', `
      <div class="form-grid"><label class="field">Label (type)<input name="label" list="lbls" placeholder="Sensor"></label>
      <label class="field">ID (optional)<input name="id" placeholder="auto"></label></div>
      <label class="field">Name<input name="name" placeholder="e.g. Gel oven zone 2 thermocouple"></label>
      <label class="field">Properties — one per line, key = value<textarea name="props" rows="4" class="mono" placeholder="unit = °C&#10;range = 0-200&#10;installed = 2026-09-01"></textarea></label>
      <div class="form-grid"><label class="field">Relationship<input name="rel" list="rels" placeholder="e.g. INSTALLED_ON"></label>
      <label class="field">Direction<select name="dir"><option value="out">new node → target</option><option value="in">target → new node</option></select></label></div>
      <label class="field">Related node id<input name="target" list="gids2" value="${esc(selected || '')}" placeholder="e.g. BIY-L03"></label>
      ${labelOpts()}<datalist id="rels">${Object.keys(stats.rels).map(r => `<option value="${r}">`).join('')}</datalist><datalist id="gids2">${App.$('#gids').innerHTML}</datalist>`,
      { ok: 'Add node', onOk: async m => {
        const v = k => App.$(`[name=${k}]`, m).value.trim();
        const props = Object.fromEntries(v('props').split('\n').filter(l => l.includes('=')).map(l => { const [a, ...b] = l.split('='); const val = b.join('=').trim(); return [a.trim(), isNaN(val) || val === '' ? val : Number(val)]; }));
        const body = { label: v('label'), id: v('id'), name: v('name'), props, relations: v('rel') && v('target') ? [{ rel: v('rel'), target: v('target'), direction: v('dir') }] : [] };
        const n = await App.api('/graph/node', { method: 'POST', body });
        App.toast(`${n.label} ${n.id} added`);
        if (!allLabels.includes(n.label)) { allLabels.push(n.label); stats.labels[n.label] = 1; }
        labels.add(n.label); state.focus = n.id; load();
      } });
    App.$('#gimp').onclick = () => App.modal('Import nodes & relationships', `
      <p class="small muted">Paste JSON with <code>nodes</code> and <code>edges</code>, or choose a file. Existing ids are merged.</p>
      <input type="file" accept=".json,application/json" name="file">
      <textarea name="json" rows="12" class="mono">${esc(JSON.stringify({ nodes: [{ id: 'SEN-BIY-L03-GO-Z2', label: 'Sensor', name: 'BIY-L03 gel oven zone 2 thermocouple', props: { unit: '°C', type: 'K-type' } }, { id: 'WO-2026-0931', label: 'WorkOrder', name: 'Recalibrate BIY-L03 gel oven zone 2', props: { status: 'open', priority: 'high' } }], edges: [{ source: 'SEN-BIY-L03-GO-Z2', target: 'BIY-L03:gel_oven_temp', rel: 'MEASURES' }, { source: 'WO-2026-0931', target: 'SEN-BIY-L03-GO-Z2', rel: 'TARGETS' }] }, null, 2))}</textarea>`,
      { ok: 'Import', onMount: m => { App.$('[name=file]', m).onchange = async e => { const f = e.target.files[0]; if (f) App.$('[name=json]', m).value = await f.text(); }; },
        onOk: async m => { const r = await App.api('/graph/import', { method: 'POST', body: JSON.parse(App.$('[name=json]', m).value) }); App.toast(`Imported ${r.nodes} nodes, ${r.edges} relationships${r.errors.length ? ` (${r.errors.length} skipped)` : ''}`); setTimeout(() => location.reload(), 600); } });
    App.$('#glegend').onchange = e => { const c = e.target.closest('[data-l]'); if (!c) return; c.checked ? labels.add(c.dataset.l) : labels.delete(c.dataset.l); load(); };
    App.$('#gfac').onchange = e => { state.factory = e.target.value; state.focus = null; load(); };
    App.$('#glayout').onchange = e => { state.layout = e.target.value; load(); };
    App.$('#gfit').onclick = () => cy && cy.fit(undefined, 20);
    App.$('#gsearch').onchange = e => { const v = e.target.value.trim(); if (!v) return; state.focus = v; labels = new Set(allLabels); load(); };
    await load();
  },

  // ============================================================ asset risk
  async risk(el) {
    const { esc, n, pill } = App;
    const [risk, quality] = await Promise.all([App.api('/pdm/risk'), App.api('/pdm/quality')]);
    let type = '', level = '';
    const c = t => risk.filter(r => r.risk === t).length;
    el.innerHTML = `<div class="stack">
      <div class="grid g4">${[['critical', 'Critical — act now'], ['high', 'High — within 7 days'], ['medium', 'Medium — within 30 days'], ['low', 'Low — healthy']].map(([k, l]) => `<div class="card kpi" style="cursor:pointer" data-lvl="${k}"><div class="label">${l}</div><div class="value">${c(k)}</div><div class="delta">${pill(k)}</div></div>`).join('')}</div>
      <div class="grid g-main">
        <div class="card"><header><h2>Asset health &amp; remaining useful life</h2>
          <div class="tools"><select id="rt"><option value="">All asset types</option><option value="actuator">Rejection actuators</option><option value="edge">Edge AI devices</option><option value="camera">Cameras</option></select></div></header>
          <div class="body flush scroll" style="max-height:620px"><table class="t"><thead><tr><th>Asset</th><th>Risk</th><th style="width:120px">Health</th><th>Leading signal</th><th class="num">Trend /h</th><th class="num">Time to limit</th><th>Recommended action</th></tr></thead><tbody id="rrows"></tbody></table></div></div>
        <div class="stack">
          <div class="card"><header><h2 id="rct">Trend</h2></header><div class="body"><div class="chart"><canvas id="rc"></canvas></div><div class="small muted" id="rcn" style="margin-top:8px">Select an asset to see its signal with the projected path to its limit.</div></div></div>
          <div class="card"><header><h2>Predictive quality</h2><span class="sub">process drift linked to defects</span></header><div class="list">${quality.map(q => `<div class="item" style="cursor:pointer" onclick="location.hash='#/pdm/assistant?q=${encodeURIComponent('Root cause for defects on ' + q.line)}'">
            <div class="grow"><div class="t1 mono">${q.line} <span style="font-family:var(--font)" class="muted small">· ${n(q.per1000_1h, 1)}/1k now vs ${n(q.per1000_24h, 1)} 24 h</span></div>
            <div class="t2">${q.deviations.map(v => `${esc(v.name)} ${v.dev > 0 ? '+' : ''}${n(v.dev, 2)} ${esc(v.unit)}`).join(' · ') || 'elevated defects without process deviation'} → ${esc(App.defectName(q.top_class))}</div></div></div>`).join('') || '<div class="empty">No drift detected</div>'}</div></div>
        </div></div></div>`;
    let ch;
    const rows = () => {
      const rs = risk.filter(r => (!type || r.type === type) && (!level || r.risk === level));
      App.$('#rrows').innerHTML = rs.slice(0, 300).map(r => {
        const rul = r.rul_h === 0 ? 'now' : r.rul_h == null ? 'no upward trend' : r.rul_h < 72 ? `${n(r.rul_h)} h` : `${n(r.rul_h / 24, 1)} days`;
        const col = r.score < 25 ? 'var(--crit)' : r.score < 60 ? 'var(--warn)' : 'var(--ok)';
        return `<tr class="click" data-d="${r.device}" data-m="${r.metric}"><td><b class="mono small">${r.device}</b><div class="small muted">${esc(r.type)} · ${r.line || ''}</div></td><td>${pill(r.risk)}</td>
          <td><div class="bar"><i style="width:${r.score}%;background:${col}"></i></div><span class="small num">${n(r.score)}</span></td>
          <td class="small">${esc(r.metric)} ${r.value != null ? `<b class="num">${n(r.value, 2)}</b> <span class="muted">/ ${r.crit ?? ''}</span>` : ''}</td>
          <td class="num small">${r.slope_h ? (r.slope_h > 0 ? '+' : '') + n(r.slope_h, 3) : '–'}</td><td class="num">${rul}</td><td class="small">${esc(r.action)}</td></tr>`;
      }).join('') || '<tr><td colspan="7" class="empty">No assets match</td></tr>';
    };
    App.$('#rt').onchange = e => { type = e.target.value; rows(); };
    el.querySelectorAll('[data-lvl]').forEach(k => k.onclick = () => { level = level === k.dataset.lvl ? '' : k.dataset.lvl; el.querySelectorAll('[data-lvl]').forEach(x => x.style.outline = x.dataset.lvl === level ? '2px solid var(--brand)' : ''); rows(); });
    App.$('#rrows').onclick = async e => {
      const tr = e.target.closest('tr[data-d]'); if (!tr) return;
      const r = risk.find(x => x.device === tr.dataset.d);
      if (r.metric === 'connectivity') { App.deviceDrawer(r.device); return; }
      const d = await App.api('/health/device/' + encodeURIComponent(r.device));
      const s = d.series[r.metric] || [];
      const labels = s.map(p => App.dt(p.ts)), vals = s.map(p => p.v);
      const proj = []; const projLabels = [];
      if (r.slope_h > 0 && r.rul_h && s.length) {
        const last = s.at(-1), steps = 12, horizon = Math.min(r.rul_h, 24 * 14);
        for (let i = 1; i <= steps; i++) { const t = last.ts + horizon * 3600 * i / steps; projLabels.push(App.dt(t)); proj.push(last.v + r.slope_h * horizon * i / steps); }
      }
      const allL = labels.concat(projLabels);
      const ds = [{ label: r.metric, data: vals.concat(projLabels.map(() => null)), borderColor: App.css('--brand'), borderWidth: 2, pointRadius: 0, tension: .2 },
        { label: 'projection', data: labels.map((_, i) => i === labels.length - 1 ? vals.at(-1) : null).concat(proj), borderColor: App.css('--brand'), borderDash: [3, 3], borderWidth: 1.5, pointRadius: 0 },
        { label: 'warn', data: allL.map(() => r.warn), borderColor: App.css('--warn'), borderDash: [5, 4], borderWidth: 1, pointRadius: 0 },
        { label: 'limit', data: allL.map(() => r.crit), borderColor: App.css('--crit'), borderDash: [5, 4], borderWidth: 1, pointRadius: 0 }];
      if (ch) ch.destroy();
      ch = App.chart(App.$('#rc'), { type: 'line', data: { labels: allL, datasets: ds }, options: App.baseOpts({ scales: { x: { ticks: { maxTicksLimit: 6, color: App.css('--muted'), font: { size: 10 } }, grid: { display: false } }, y: { ticks: { color: App.css('--muted') }, grid: { color: App.css('--line') } } } }) });
      App.$('#rct').textContent = `${r.device} · ${r.metric}`;
      App.$('#rcn').innerHTML = `${esc(r.driver)}<br><b>Action:</b> ${esc(r.action)} · <a href="#" onclick="App.deviceDrawer('${r.device}');return false">all metrics</a>`;
    };
    rows();
    const first = risk.find(r => r.metric !== 'connectivity' && r.slope_h > 0); if (first) App.$(`#rrows tr[data-d="${first.device}"]`)?.click();
  },
});
