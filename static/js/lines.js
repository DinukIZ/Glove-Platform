/* Line management: list + detail */
App.register('lines', {
  title: 'Line management',
  async render(view, parts) {
    if (parts[0]) return this.detail(view, decodeURIComponent(parts[0]));
    const { esc, n, big, pill } = App;
    const meta = await App.meta();
    let filt = { factory: App.query.get('factory') || '', status: '', q: '' };
    view.innerHTML = `
      <div class="page-head"><div><h1>Line management</h1><p>Status, inspection mode and equipment for every glove production line</p></div>
        <div class="actions"><button class="btn primary" id="add">Add line</button></div></div>
      <div class="card"><header>
        <div class="seg" id="fac"><button data-v="">All factories</button>${meta.factories.map(f => `<button data-v="${f.id}">${esc(f.name.split(' ')[0])}</button>`).join('')}</div>
        <select id="st"><option value="">Any status</option><option value="running">Running</option><option value="maintenance">Maintenance</option><option value="stopped">Stopped</option></select>
        <input id="q" placeholder="Search line…" style="width:180px">
        <span class="tools small muted" id="count"></span></header>
        <div class="body flush scroll"><table class="t"><thead><tr><th>Line</th><th>Former</th><th>Product</th><th>Status</th><th>Inspection mode</th>
          <th class="num">/1,000 · 1 h</th><th class="num">/1,000 · 24 h</th><th class="num">Reject %</th><th class="num">Gloves 24 h</th><th>Top defect</th><th>Devices</th></tr></thead><tbody id="rows"></tbody></table></div></div>`;
    const draw = async () => {
      const lines = await App.api('/lines');
      const rows = lines.filter(l => (!filt.factory || l.factory === filt.factory) && (!filt.status || l.status === filt.status) && (!filt.q || (l.id + l.name).toLowerCase().includes(filt.q.toLowerCase())));
      App.$('#count').textContent = `${rows.length} of ${lines.length} lines`;
      App.$('#rows').innerHTML = rows.map(l => `<tr class="click" data-id="${l.id}">
        <td><b class="mono">${l.id}</b><div class="small muted">${esc(l.name)}</div></td><td>${l.former}${l.former === 'double' ? ' <span class="muted small">(A+B)</span>' : ''}</td>
        <td class="small">${esc(l.product)}</td><td>${pill(l.status)}</td><td class="small">${App.MODE[l.mode]}</td>
        <td class="num" style="${l.per1000_1h > 18 ? 'color:var(--crit);font-weight:600' : ''}">${l.status === 'running' ? n(l.per1000_1h, 1) : '–'}</td>
        <td class="num">${n(l.per1000_24h, 1)}</td><td class="num">${n(l.reject_rate_24h, 2)}</td><td class="num">${big(l.gloves_24h)}</td>
        <td class="small">${esc(App.defectName(l.top_class))}</td>
        <td>${l.devices_bad ? pill(l.device_health, `${l.devices_bad} alerts`) : pill('online', `${l.devices} ok`)}</td></tr>`).join('') || '<tr><td colspan="11" class="empty">No lines match</td></tr>';
    };
    const segs = () => App.$$('#fac button').forEach(b => b.classList.toggle('active', b.dataset.v === filt.factory));
    App.$('#fac').onclick = e => { const b = e.target.closest('button'); if (!b) return; filt.factory = b.dataset.v; segs(); draw(); };
    App.$('#st').onchange = e => { filt.status = e.target.value; draw(); };
    App.$('#q').oninput = e => { filt.q = e.target.value; draw(); };
    App.$('#rows').onclick = e => { const tr = e.target.closest('tr[data-id]'); if (tr) location.hash = '#/lines/' + tr.dataset.id; };
    App.$('#add').onclick = () => App.modal('Add production line', `
      <div class="form-grid">
        <label class="field">Factory<select name="factory">${meta.factories.map(f => `<option value="${f.id}">${esc(f.name)}</option>`).join('')}</select></label>
        <label class="field">Former type<select name="former"><option value="single">Single former (1 glove line)</option><option value="double">Double former (2 glove lines)</option></select></label>
        <label class="field">Display name<input name="name" placeholder="optional"></label>
        <label class="field">Product<input name="product" value="Nitrile examination glove"></label></div>
      <p class="small muted">Creates the line with its edge device(s), 6 cameras per glove line (IP1 ×2, IP2 ×4), PLC and 4 rejection actuators per glove line, and inserts everything into the knowledge graph. New lines start stopped in inspect-only mode.</p>`,
      { ok: 'Create line', onOk: async m => {
        const b = Object.fromEntries(App.$$('[name]', m).map(i => [i.name, i.value]));
        const l = await App.api('/lines', { method: 'POST', body: b });
        App.toast(`${l.id} created`); location.hash = '#/lines/' + l.id;
      } });
    segs(); await draw(); App.every(10000, draw);
  },

  async detail(view, id) {
    const { esc, n, big, pill, time } = App;
    let sel = 'gel_oven_temp', pchart, tchart;
    view.innerHTML = '<div class="empty">Loading…</div>';
    const draw = async (first) => {
      const d = await App.api('/lines/' + id);
      const l = d.line, st = d.state;
      if (first) {
        view.innerHTML = `
          <div class="page-head"><div><div class="small"><a href="#/lines">← All lines</a></div><h1 class="mono">${l.id} <span class="muted" style="font-family:var(--font);font-weight:500">· ${esc(l.name)}</span></h1>
            <p>${l.former} former · ${l.units.length} glove line${l.units.length > 1 ? 's' : ''} · factory ${l.factory}</p></div>
            <div class="actions">
              <label class="field">Status<select id="status">${['running', 'maintenance', 'stopped'].map(s => `<option ${s === st.status ? 'selected' : ''} value="${s}">${s}</option>`).join('')}</select></label>
              <label class="field">Inspection mode<select id="mode">${Object.entries(App.MODE).map(([k, v]) => `<option ${k === st.mode ? 'selected' : ''} value="${k}">${v}</option>`).join('')}</select></label>
              <label class="field">Product<input id="product" value="${esc(st.product || l.product)}"></label>
              <a class="btn" style="align-self:flex-end" href="#/pdm/assistant?q=${encodeURIComponent('Tell me about ' + l.id)}">Ask assistant</a>
            </div></div>
          <div class="grid g6" id="lk"></div>
          <div class="card"><header><h2>Process parameters</h2><span class="sub">green band = setpoint ± tolerance · click for trend</span></header><div class="body">
            <div class="grid g6" id="params"></div><div class="chart" style="margin-top:14px"><canvas id="pc"></canvas></div></div></div>
          <div class="grid g2">
            <div class="card"><header><h2>Defect rate · 24 h</h2></header><div class="body"><div class="chart"><canvas id="tc"></canvas></div></div></div>
            <div class="card"><header><h2>Defects by class · 24 h</h2></header><div class="body flush" id="bc"></div></div></div>
          <div class="card"><header><h2>Inspection equipment</h2><span class="sub">click any device for health &amp; trends</span><div class="tools legend"><span><i class="dot s-online"></i> online</span><span><i class="dot s-warning"></i> warning</span><span><i class="dot s-critical"></i> critical / offline</span><span><i class="dot s-idle"></i> idle</span></div></header><div class="body" id="units"></div></div>
          <div class="grid g2">
            <div class="card"><header><h2>Recent detections</h2></header><div class="body flush scroll" style="max-height:360px" id="ev"></div></div>
            <div class="card"><header><h2>Batches · 12 h</h2></header><div class="body flush scroll" style="max-height:360px" id="bt"></div></div></div>
          <div class="card"><header><h2>Shift notes</h2></header><div class="body stack"><div class="row"><input id="note" placeholder="Add a note for this line (e.g. former change, maintenance done)…" style="flex:1"><button class="btn" id="addnote">Add note</button></div><div id="notes" class="list"></div></div></div>`;
        const patch = async body => { try { await App.api('/lines/' + id, { method: 'PATCH', body }); App.toast('Line updated'); draw(); } catch (e) { App.toast(e.message, true); } };
        App.$('#status').onchange = e => patch({ status: e.target.value });
        App.$('#mode').onchange = e => patch({ mode: e.target.value });
        App.$('#product').onchange = e => patch({ product: e.target.value });
        App.$('#addnote').onclick = () => { const v = App.$('#note').value.trim(); if (v) { App.$('#note').value = ''; patch({ note: v }); } };
        App.$('#params').onclick = e => { const p = e.target.closest('[data-p]'); if (p) { sel = p.dataset.p; drawParam(d); App.$$('#params .param').forEach(x => x.classList.toggle('sel', x.dataset.p === sel)); } };
        App.$('#units').onclick = e => { const c = e.target.closest('[data-dev]'); if (c) App.deviceDrawer(c.dataset.dev); };
      }
      App.$('#lk').innerHTML = [['Status', pill(st.status)], ['Mode', `<span style="font-size:16px">${App.MODE[st.mode]}</span>`], ['Defects /1,000 · 1 h', n(l.per1000_1h, 1)], ['Defects /1,000 · 24 h', n(l.per1000_24h, 1)],
        ['Gloves · 24 h', big(l.gloves_24h)], ['Reject rate · 24 h', n(l.reject_rate_24h, 2) + '<small>%</small>']].map(([a, b]) => `<div class="card kpi"><div class="label">${a}</div><div class="value">${b}</div></div>`).join('');
      App.$('#params').innerHTML = d.params.map(p => {
        const lo = p.setpoint - p.tolerance * 2.5, hi = p.setpoint + p.tolerance * 2.5, pos = v => Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
        const r = Math.abs(p.value - p.setpoint) / p.tolerance;
        return `<div class="param ${r > 1 ? 'bad' : r > .6 ? 'near' : ''} ${p.id === sel ? 'sel' : ''}" data-p="${p.id}"><div class="small muted">${esc(p.name)}</div>
          <div class="v">${n(p.value, p.unit === 'pH' ? 2 : 1)} <small class="muted" style="font-size:12px">${esc(p.unit)}</small></div>
          <div class="gauge"><div class="band" style="left:${pos(p.setpoint - p.tolerance)}%;right:${100 - pos(p.setpoint + p.tolerance)}%"></div><div class="sp" style="left:${pos(p.setpoint)}%"></div><div class="mark" style="left:${pos(p.value)}%"></div></div>
          <div class="small muted">SP ${p.setpoint} ± ${p.tolerance} · ${p.value - p.setpoint >= 0 ? '+' : ''}${n(p.value - p.setpoint, 2)}</div></div>`;
      }).join('');
      if (first) drawParam(d);
      const labels = d.trend.map(p => time(p.ts)), vals = d.trend.map(p => p.per1000);
      if (!tchart) tchart = App.chart(App.$('#tc'), { type: 'line', data: { labels, datasets: [{ label: 'Defects / 1,000', data: vals, borderColor: App.css('--brand'), backgroundColor: App.css('--brand-soft'), fill: true, pointRadius: 0, borderWidth: 2, tension: .3 }] }, options: App.baseOpts({ plugins: { legend: { display: false } } }) });
      else { tchart.data.labels = labels; tchart.data.datasets[0].data = vals; tchart.update(); }
      const tot = d.by_class.reduce((a, b) => a + b.n, 0) || 1;
      App.$('#bc').innerHTML = `<table class="t"><thead><tr><th>Defect</th><th>IP</th><th class="num">Count</th><th style="width:34%">Share</th></tr></thead><tbody>${d.by_class.map(c => `<tr><td>${esc(c.name)}</td><td>${c.ip}</td><td class="num">${n(c.n)}</td><td><div class="bar"><i style="width:${c.n / tot * 100}%"></i></div></td></tr>`).join('')}</tbody></table>`;
      const byUnit = {};
      d.devices.forEach(x => { (byUnit[x.unit || 'line'] = byUnit[x.unit || 'line'] || []).push(x); });
      const chip = (x, label) => `<span class="chip s-${x.status}" data-dev="${x.id}" title="${esc(x.name)} · ${x.status}">${label}</span>`;
      App.$('#units').innerHTML = `<div class="matrix">${l.units.map(u => {
        const ds = byUnit[u] || [], f = t => ds.filter(x => x.type === t);
        const cams1 = ds.filter(x => x.ip === 'IP1'), cams2 = ds.filter(x => x.ip === 'IP2');
        return `<div class="mrow"><div class="lbl">Glove line ${u.split('-').at(-1)}</div><div class="chips">
          <span class="small muted">IP1</span>${cams1.map((x, i) => chip(x, 'C' + (i + 1))).join('')}<span class="sep"></span>
          <span class="small muted">IP2</span>${cams2.map((x, i) => chip(x, 'C' + (i + 1))).join('')}<span class="sep"></span>
          <span class="small muted">Edge</span>${f('edge').map(x => chip(x, 'AI')).join('')}<span class="sep"></span>
          <span class="small muted">PLC</span>${f('plc').map(x => chip(x, 'P')).join('')}<span class="sep"></span>
          <span class="small muted">Reject</span>${f('actuator').map((x, i) => chip(x, 'R' + (i + 1))).join('')}</div></div>`;
      }).join('')}<div class="mrow"><div class="lbl">Line</div><div class="chips"><span class="small muted">HMI</span>${(byUnit.line || []).map(x => chip(x, 'H')).join('')}</div></div></div>
      ${d.devices.filter(x => ['warning', 'critical', 'offline'].includes(x.status)).map(x => `<div class="small" style="margin-top:8px">${pill(x.status)} <span class="mono">${x.id}</span> — ${Object.entries(x.metrics).map(([k, v]) => `${k} ${v}`).join(', ')}</div>`).join('')}`;
      App.$('#ev').innerHTML = `<table class="t"><thead><tr><th>Time</th><th>Defect</th><th>Camera</th><th class="num">Conf.</th><th>Action</th></tr></thead><tbody>${d.events.map(e => `<tr><td class="num small">${time(e.ts)}</td><td>${esc(App.defectName(e.cls))}</td><td class="mono small">${e.camera ? e.camera.split('-').slice(-3).join('-') : e.ip}</td><td class="num">${(e.confidence * 100).toFixed(1)}%</td><td>${e.rejected ? pill('critical', 'rejected') : pill('idle', 'logged')}</td></tr>`).join('') || '<tr><td colspan="5" class="empty">No detections yet</td></tr>'}</tbody></table>`;
      App.$('#bt').innerHTML = `<table class="t"><thead><tr><th>Batch</th><th class="num">Gloves</th><th class="num">Defects</th><th class="num">/1,000</th><th class="num">Gel oven max Δ</th></tr></thead><tbody>${d.batches.map(b => `<tr><td class="mono small">${b.batch}</td><td class="num">${n(b.gloves)}</td><td class="num">${n(b.defects)}</td><td class="num">${n(b.per1000, 1)}</td><td class="num">${n(b.process.gel_oven_temp?.max_dev, 1)} °C</td></tr>`).join('')}</tbody></table>`;
      App.$('#notes').innerHTML = (st.notes || []).map(x => `<div class="item"><div class="grow"><div class="t1">${esc(x.text)}</div><div class="t2">${App.dt(x.ts)}</div></div></div>`).join('') || '<div class="small muted">No notes yet</div>';
    };
    const drawParam = async d => {
      const p = d.params.find(x => x.id === sel);
      const s = await App.api(`/process/${id}/${sel}?hours=24`);
      const labels = s.map(x => time(x.ts));
      const ds = [{ label: p.name, data: s.map(x => x.v), borderColor: App.css('--brand'), borderWidth: 2, pointRadius: 0, tension: .2 },
        { label: 'Upper limit', data: s.map(() => p.setpoint + p.tolerance), borderColor: App.css('--crit'), borderDash: [5, 4], borderWidth: 1, pointRadius: 0 },
        { label: 'Setpoint', data: s.map(() => p.setpoint), borderColor: App.css('--ok'), borderWidth: 1, pointRadius: 0 },
        { label: 'Lower limit', data: s.map(() => p.setpoint - p.tolerance), borderColor: App.css('--crit'), borderDash: [5, 4], borderWidth: 1, pointRadius: 0 }];
      if (pchart) pchart.destroy();
      pchart = App.chart(App.$('#pc'), { type: 'line', data: { labels, datasets: ds }, options: App.baseOpts() });
    };
    await draw(true);
    App.every(8000, () => draw(false));
  },
});
