/* System health: services, device fleets, alarms */
App.register('health', {
  title: 'System health',
  async render(view, parts) {
    const { esc, n, pill, ago, dt } = App;
    const tab = parts[0] || 'overview';
    const tabs = [['overview', 'Services & alarms'], ['edge', 'Edge AI devices'], ['camera', 'Cameras'], ['control', 'PLCs & rejection actuators']];
    const meta = await App.meta();
    let filt = { factory: '', status: '' };
    view.innerHTML = `
      <div class="page-head"><div><h1>System health</h1><p>Platform services, edge computers, cameras and rejection control across all lines</p></div>
        <div class="actions"><select id="hf"><option value="">All factories</option>${meta.factories.map(f => `<option value="${f.id}">${esc(f.name)}</option>`).join('')}</select>
        <select id="hs"><option value="">Any status</option>${['online', 'warning', 'critical', 'offline', 'idle'].map(s => `<option>${s}</option>`).join('')}</select></div></div>
      <div class="grid g6" id="sum"></div>
      <div class="tabs">${tabs.map(([k, l]) => `<button class="${k === tab ? 'active' : ''}" onclick="location.hash='#/health/${k}'">${l}</button>`).join('')}</div>
      <div id="pane"></div>`;
    App.$('#hf').onchange = e => { filt.factory = e.target.value; draw(); };
    App.$('#hs').onchange = e => { filt.status = e.target.value; draw(); };
    App.$('#pane').addEventListener('click', async e => {
      const dv = e.target.closest('[data-dev]'); if (dv) return App.deviceDrawer(dv.dataset.dev);
      const ak = e.target.closest('[data-ack]'); if (ak) { await App.api(`/alarms/${ak.dataset.ack}/ack`, { method: 'POST' }); App.toast('Alarm acknowledged'); draw(); }
    });
    const typeName = { edge: 'Edge AI', camera: 'Cameras', plc: 'PLCs', actuator: 'Reject actuators', hmi: 'HMIs' };
    const draw = async () => {
      const h = await App.api('/health');
      const devs = h.devices.filter(d => (!filt.factory || d.factory === filt.factory) && (!filt.status || d.status === filt.status));
      App.$('#sum').innerHTML = `<div class="card kpi accent"><div class="label">Fleet availability</div><div class="value">${n(h.uptime_pct, 1)}<small>%</small></div><div class="delta">target ≥ 95% uptime</div></div>` +
        Object.entries(typeName).map(([t, l]) => { const c = h.counts[t] || {}; const tot = Object.values(c).reduce((a, b) => a + b, 0);
          const bad = (c.warning || 0) + (c.critical || 0) + (c.offline || 0);
          return `<div class="card kpi"><div class="label">${l}</div><div class="value">${tot - bad}<small> / ${tot} ok</small></div><div class="delta">${bad ? `<span style="color:var(--crit)">${(c.critical || 0) + (c.offline || 0)} critical/offline</span> · ${c.warning || 0} warning` : 'all healthy'}${c.idle ? ` · ${c.idle} idle` : ''}</div></div>`; }).join('');
      const pane = App.$('#pane');
      if (tab === 'overview') {
        const alarms = await App.api('/alarms?open=1');
        const bad = devs.filter(d => ['warning', 'critical', 'offline'].includes(d.status));
        pane.innerHTML = `<div class="stack">
          <div class="grid g3">${h.services.map(s => `<div class="card"><div class="body row" style="align-items:flex-start"><span class="dot s-${s.status}" style="margin-top:5px"></span><div class="grow"><b>${esc(s.name)}</b><div class="small muted">${esc(s.detail)}</div></div>${pill(s.status)}</div></div>`).join('')}</div>
          <div class="grid g2">
            <div class="card"><header><h2>Open alarms</h2><span class="sub">${alarms.length}</span></header><div class="body flush scroll" style="max-height:460px"><table class="t"><thead><tr><th>Time</th><th>Severity</th><th>Source</th><th>Message</th><th></th></tr></thead><tbody>
              ${alarms.map(a => `<tr><td class="small num">${dt(a.ts)}</td><td>${pill(a.severity)}</td><td class="mono small">${esc(a.source)}</td><td class="small">${esc(a.message)}</td><td><button class="btn sm" data-ack="${a.id}">Ack</button></td></tr>`).join('') || '<tr><td colspan="5" class="empty">No open alarms</td></tr>'}</tbody></table></div></div>
            <div class="card"><header><h2>Devices needing attention</h2><span class="sub">${bad.length}</span></header><div class="body flush scroll" style="max-height:460px"><table class="t"><thead><tr><th>Device</th><th>Type</th><th>Status</th><th>Metrics</th></tr></thead><tbody>
              ${bad.map(d => `<tr class="click" data-dev="${d.id}"><td class="mono small">${d.id}</td><td class="small">${d.type}</td><td>${pill(d.status)}</td><td class="small">${Object.entries(d.metrics).map(([k, v]) => `${k} ${v}`).join(' · ')}</td></tr>`).join('') || '<tr><td colspan="4" class="empty">Everything is healthy</td></tr>'}</tbody></table></div></div>
          </div></div>`;
      }
      if (tab === 'edge') {
        const e = devs.filter(d => d.type === 'edge'), m = meta.metrics.edge;
        const cell = (d, k, dec = 1) => { const v = d.metrics[k], s = m[k]; const c = v >= s.crit ? 'var(--crit)' : v >= s.warn ? 'var(--warn)' : ''; return `<td class="num" style="${c ? `color:${c};font-weight:600` : ''}">${n(v, dec)}</td>`; };
        pane.innerHTML = `<div class="card"><div class="body flush scroll"><table class="t"><thead><tr><th>Edge device</th><th>Line</th><th>Status</th><th class="num">GPU °C</th><th class="num">GPU util %</th><th class="num">Memory %</th><th class="num">Inference ms</th><th class="num">Disk %</th><th>Heartbeat</th></tr></thead><tbody>
          ${e.map(d => `<tr class="click" data-dev="${d.id}"><td><b class="mono">${d.id}</b><div class="small muted">${esc(d.model)}</div></td><td class="mono small">${d.line}</td><td>${pill(d.status)}</td>${cell(d, 'gpu_temp')}${cell(d, 'gpu_util')}${cell(d, 'mem_used')}${cell(d, 'inference_ms')}${cell(d, 'disk_used')}<td class="small muted">${d.ts ? ago(d.ts) : '–'}</td></tr>`).join('')}</tbody></table></div></div>`;
      }
      if (tab === 'camera' || tab === 'control') {
        const units = {};
        devs.filter(d => tab === 'camera' ? d.type === 'camera' : ['plc', 'actuator'].includes(d.type)).forEach(d => { (units[d.unit || d.factory + ' master'] = units[d.unit || d.factory + ' master'] || []).push(d); });
        const keys = Object.keys(units).sort();
        pane.innerHTML = `<div class="card"><header><h2>${tab === 'camera' ? 'Camera matrix · IP1 pre-stripping (2) + IP2 post-stripping (4) per glove line' : 'PLC and servo rejection actuators per glove line'}</h2>
          <div class="tools legend"><span><i class="dot s-online"></i> online</span><span><i class="dot s-warning"></i> warning</span><span><i class="dot s-critical"></i> critical/offline</span><span><i class="dot s-idle"></i> idle</span></div></header>
          <div class="body"><div class="grid g2">${keys.map(u => `<div class="mrow"><div class="lbl">${esc(u)}</div><div class="chips">${units[u].map(d => {
            const lbl = d.type === 'camera' ? `${d.ip === 'IP1' ? '1' : '2'}${d.id.slice(-1)}` : d.type === 'plc' ? 'P' : 'R' + d.id.slice(-1);
            const sep = d.type === 'camera' && d.id.endsWith('IP2-C1') ? '<span class="sep"></span>' : '';
            return `${sep}<span class="chip s-${d.status}" data-dev="${d.id}" title="${esc(d.name)} · ${d.status} · ${Object.entries(d.metrics).map(([k, v]) => `${k} ${v}`).join(', ')}">${lbl}</span>`; }).join('')}</div></div>`).join('') || '<div class="empty">No devices match</div>'}</div></div></div>`;
      }
    };
    await draw();
    App.every(8000, draw);
  },
});
