/* Overview dashboard */
App.register('overview', {
  title: 'Overview',
  async render(view) {
    const { esc, n, big, pill, time, ago } = App;
    view.innerHTML = `
      <div class="page-head"><div><h1>Plant overview</h1><p>18 glove lines · 3 factories · AI inspection, rejection and device health in real time</p></div>
        <div class="actions"><a class="btn" href="#/pdm/assistant">Ask the assistant</a><a class="btn primary" href="#/lines">Manage lines</a></div></div>
      <div class="grid g6" id="kpis"></div>
      <div class="grid g-main">
        <div class="stack">
          <div class="card"><header><h2>Defect rate · last 24 h</h2><span class="sub">defects per 1,000 gloves, all lines</span></header><div class="body"><div class="chart"><canvas id="trend"></canvas></div></div></div>
          <div class="grid g2">
            <div class="card"><header><h2>Defects by class · 24 h</h2></header><div class="body"><div class="chart"><canvas id="classes"></canvas></div></div></div>
            <div class="card"><header><h2>Factories</h2></header><div class="body flush" id="factories"></div></div>
          </div>
          <div class="card"><header><h2>Lines</h2><span class="sub">defects per 1,000 · last hour</span><div class="tools legend"><span><i class="dot s-online"></i> running</span><span><i class="dot s-warning"></i> maintenance</span><span><i class="dot s-idle"></i> stopped</span></div></header><div class="body"><div class="tiles" id="tiles"></div></div></div>
        </div>
        <div class="stack">
          <div class="card"><header><h2>Maintenance watchlist</h2><div class="tools"><a class="btn sm" href="#/pdm/risk">All assets</a></div></header><div class="list" id="risk"></div></div>
          <div class="card"><header><h2>Quality risk</h2><span class="sub">process deviation → defects</span></header><div class="list" id="quality"></div></div>
          <div class="card"><header><h2>Live defect feed</h2><span class="sub">camera detections</span></header><div class="list scroll" style="max-height:340px" id="events"></div></div>
        </div>
      </div>`;
    let trend, classes;
    const draw = async () => {
      const d = await App.api('/overview');
      const k = d.kpis;
      const alarms = (k.alarms.critical || 0) + (k.alarms.warning || 0);
      App.$('#kpis').innerHTML = [
        ['Lines running', `${k.lines_running}<small> / ${k.lines_total}</small>`, `${k.lines_total - k.lines_running} stopped or in maintenance`],
        ['Gloves inspected · 24 h', big(k.gloves_24h), `${big(k.rejected_24h)} rejected`],
        ['Defects per 1,000', `${n(k.per1000_1h, 1)}<small> 1 h</small>`, `${n(k.per1000_24h, 1)} over 24 h`],
        ['Reject rate · 24 h', `${n(k.reject_rate_24h, 2)}<small>%</small>`, 'success target: false reject ≤ 5%'],
        ['Devices reporting', `${k.devices_online}<small> / ${k.devices_total}</small>`, `${k.edge_devices} edge · ${k.cameras} cameras`],
        ['Open alarms', alarms, `${k.alarms.critical || 0} critical · ${k.alarms.warning || 0} warning`],
      ].map(([l, v, s], i) => `<div class="card kpi ${i === 2 ? 'accent' : ''}"><div class="label">${l}</div><div class="value">${v}</div><div class="delta">${s}</div></div>`).join('');

      const labels = d.trend.map(p => time(p.ts)), vals = d.trend.map(p => p.per1000);
      if (!trend) {
        trend = App.chart(App.$('#trend'), { type: 'line', data: { labels, datasets: [
          { label: 'Defects / 1,000', data: vals, borderColor: App.css('--brand'), backgroundColor: App.css('--brand-soft'), fill: true, borderWidth: 2, pointRadius: 0, tension: .3 },
          { label: 'Alarm threshold', data: vals.map(() => 25), borderColor: App.css('--crit'), borderDash: [5, 4], borderWidth: 1, pointRadius: 0 }] },
          options: App.baseOpts() });
      } else { trend.data.labels = labels; trend.data.datasets[0].data = vals; trend.data.datasets[1].data = vals.map(() => 25); trend.update(); }
      const pal = App.palette();
      if (!classes) {
        classes = App.chart(App.$('#classes'), { type: 'bar', data: { labels: d.by_class.map(c => c.name.replace(/ \(.*/, '')), datasets: [{ label: 'Defects', data: d.by_class.map(c => c.n), backgroundColor: d.by_class.map((c, i) => pal[i % 7]), borderRadius: 4, barThickness: 16 }] },
          options: App.baseOpts({ indexAxis: 'y', plugins: { legend: { display: false } } }) });
      } else { classes.data.datasets[0].data = d.by_class.map(c => c.n); classes.update(); }

      App.$('#factories').innerHTML = `<table class="t"><thead><tr><th>Factory</th><th class="num">Running</th><th class="num">Gloves 24 h</th><th class="num">/1,000</th></tr></thead><tbody>` +
        d.factories.map(f => `<tr class="click" onclick="location.hash='#/lines?factory=${f.id}'"><td><b>${esc(f.name)}</b><div class="small muted">${f.single} single · ${f.double} double former</div></td><td class="num">${f.running}/${f.lines}</td><td class="num">${big(f.gloves_24h)}</td><td class="num">${n(f.per1000_24h, 1)}</td></tr>`).join('') + '</tbody></table>';

      App.$('#tiles').innerHTML = d.lines.map(l => {
        const st = l.status === 'running' ? 'online' : l.status === 'maintenance' ? 'warning' : 'idle';
        const hot = l.per1000_1h > 18;
        return `<div class="tile" onclick="location.hash='#/lines/${l.id}'" title="${esc(l.name)}"><span class="st dot s-${st}"></span>
          <div class="id">${l.id}</div><div class="v" style="${hot ? 'color:var(--crit)' : ''}">${l.status === 'running' ? n(l.per1000_1h, 1) : '–'}<small> /1k</small></div>
          <div class="small muted">${l.former} · ${l.devices_bad ? `<span style="color:var(--warn)">${l.devices_bad} device alerts</span>` : 'devices ok'}</div></div>`;
      }).join('');

      App.$('#risk').innerHTML = d.risk.length ? d.risk.map(r => `<div class="item" style="cursor:pointer" onclick="App.deviceDrawer('${r.device}')">
          ${pill(r.risk)}<div class="grow"><div class="t1 mono">${esc(r.device)}</div><div class="t2">${esc(r.driver)}</div></div></div>`).join('') : '<div class="empty">No assets at high risk</div>';
      App.$('#quality').innerHTML = d.quality.length ? d.quality.map(q => `<div class="item" style="cursor:pointer" onclick="location.hash='#/lines/${q.line}'">
          <div class="grow"><div class="t1">${q.line} · <span class="num">${n(q.per1000_1h, 1)}</span>/1k <span class="muted small">(24 h ${n(q.per1000_24h, 1)})</span></div>
          <div class="t2">${q.deviations.map(v => `${esc(v.name)} ${v.dev > 0 ? '+' : ''}${n(v.dev, 2)} ${esc(v.unit)} (${v.ratio}× tol)`).join(' · ') || 'no process deviation'}</div></div></div>`).join('') : '<div class="empty">All lines within tolerance</div>';
      App.$('#events').innerHTML = d.events.map(e => `<div class="item"><span class="pill plain ${e.rejected ? 's-critical' : 's-idle'}">${e.rejected ? 'Rejected' : 'Logged'}</span>
          <div class="grow"><div class="t1">${esc(App.defectName(e.cls))} <span class="muted small">· ${(e.confidence * 100).toFixed(1)}%</span></div>
          <div class="t2 mono">${e.line} · ${e.camera || e.ip} · ${time(e.ts)}</div></div></div>`).join('') || '<div class="empty">Waiting for detections…</div>';
    };
    await draw();
    App.every(8000, draw);
  },
});
