/* Configuration & plans */
App.register('config', {
  title: 'Configuration & plans',
  async render(view, parts) {
    const { esc, n, pill } = App;
    const tab = parts[0] || 'plan';
    let cfg = await App.api('/config');
    const boq = await App.api('/plan/boq');
    const meta = await App.meta();
    const tabs = [['plan', 'Deployment plan'], ['inspection', 'Inspection & rejection'], ['process', 'Process setpoints'], ['assistant', 'Assistant (RAG / LLM)'], ['system', 'System']];
    view.innerHTML = `
      <div class="page-head"><div><h1>Configuration &amp; plans</h1><p>Deployment roadmap, inspection rules, process limits and assistant settings</p></div>
        <div class="actions"><button class="btn primary" id="save">Save changes</button></div></div>
      <div class="tabs">${tabs.map(([k, l]) => `<button class="${k === tab ? 'active' : ''}" onclick="location.hash='#/config/${k}'">${l}</button>`).join('')}</div>
      <div id="pane"></div>`;
    const pane = App.$('#pane');
    const set = (path, v) => { const ks = path.split('.'); let o = cfg; ks.slice(0, -1).forEach(k => o = o[k]); o[ks.at(-1)] = v; };
    pane.addEventListener('input', e => {
      const el = e.target.closest('[data-k]'); if (!el) return;
      let v = el.type === 'checkbox' ? el.checked : el.value;
      if (el.type === 'number' || el.type === 'range') v = parseFloat(v);
      set(el.dataset.k, v);
      if (el.type === 'range') { const o = el.parentElement.querySelector('output'); if (o) o.textContent = v + '%'; }
    });
    App.$('#save').onclick = async () => {
      try { cfg = await App.api('/config', { method: 'PUT', body: cfg }); App.toast('Configuration saved'); } catch (e) { App.toast(e.message, true); }
    };
    const stageColor = ['var(--nav)', 'var(--accent)', 'var(--ok)'];

    if (tab === 'plan') {
      const p = cfg.plan;
      const fac = meta.factories;
      pane.innerHTML = `<div class="stack">
        <div class="grid g3">${p.stages.map((s, i) => `<div class="stage">
          <div class="row"><span class="n" style="background:${stageColor[i]}">0${s.id}</span><div><b>${esc(s.name)}</b><div class="small muted">Stage ${s.id}</div></div>
            <select style="margin-left:auto" data-k="plan.stages.${i}.status">${['planned', 'in_progress', 'complete'].map(o => `<option value="${o}" ${o === s.status ? 'selected' : ''}>${o.replace('_', ' ')}</option>`).join('')}</select></div>
          <div>${esc(s.scope)}</div><ul>${s.goals.map(g => `<li>${esc(g)}</li>`).join('')}</ul></div>`).join('')}</div>
        <div class="grid g2">
          <div class="card"><header><h2>Implementation timeline</h2><span class="sub">6-month plan</span></header><div class="body stack">
            ${p.tasks.map((t, i) => `<div><div class="row"><b>${t.id}. ${esc(t.name)}</b><span class="muted small" style="margin-left:auto"><output>${t.progress}%</output></span></div>
              <div class="small muted">${esc(t.notes)}</div><input type="range" min="0" max="100" step="5" value="${t.progress}" data-k="plan.tasks.${i}.progress" style="width:100%"></div>`).join('')}
          </div></div>
          <div class="stack">
            <div class="card"><header><h2>Factory line configuration</h2><span class="sub">live topology vs proposal</span></header><div class="body flush">
              <table class="t"><thead><tr><th>Factory</th><th class="num">Single former</th><th class="num">Double former</th><th class="num">Total</th></tr></thead><tbody>
              ${fac.map(f => `<tr><td>${esc(f.name)}</td><td class="num">${f.single}</td><td class="num">${f.double}</td><td class="num"><b>${f.single + f.double}</b></td></tr>`).join('')}
              <tr><td><b>Total</b></td><td class="num">${boq.single}</td><td class="num">${boq.double}</td><td class="num"><b>${boq.lines}</b></td></tr></tbody></table></div></div>
            <div class="card"><header><h2>Connected equipment</h2><span class="sub">derived from line configuration</span></header><div class="body flush">
              <table class="t"><thead><tr><th>Item</th><th class="num">Configured</th><th class="num">Proposal BOQ</th><th></th></tr></thead><tbody>
              ${[['Industrial cameras (Basler ace 2)', 'cameras'], ['Edge AI (Jetson AGX Orin 64GB)', 'edge'], ['Omron PLC', 'plc'], ['Servo rejection actuators', 'actuators'], ['HMI', 'hmi']].map(([l, k]) =>
                `<tr><td>${l}</td><td class="num">${boq[k]}</td><td class="num">${boq.proposal[k]}</td><td>${boq[k] === boq.proposal[k] ? pill('online', 'matches') : pill('warning', 'differs')}</td></tr>`).join('')}
              </tbody></table></div></div>
          </div>
        </div>
        <div class="card"><header><h2>Dashboard hosting</h2></header><div class="body grid g2">
          ${[['A', 'Option A — ItZorix hosted server', 'Dedicated ItZorix-managed server, secure remote access via firewall port configuration and VPN. Manual model retraining by ItZorix.', 'USD 200 / month (storage + web hosting + LLM)'],
             ['B', 'Option B — AWS cloud', 'Scalable, globally accessible hosting on AWS with periodic cloud-based model retraining.', 'USD 1,800 / month AWS + USD 584 / month LLM · USD 6,000 one-time local image storage']].map(([k, t, d, c]) =>
            `<label class="option ${p.hosting === k ? 'sel' : ''}"><input type="radio" name="host" value="${k}" data-k="plan.hosting" ${p.hosting === k ? 'checked' : ''}><div><b>${t}</b><div class="small muted" style="margin:4px 0">${d}</div><div class="small">${c}</div></div></label>`).join('')}
        </div></div>
        <div class="card"><header><h2>Success criteria</h2><span class="sub">used for trial acceptance</span></header><div class="body form-grid">
          <label class="field">Detection accuracy ≥ (%)<input type="number" step="0.5" value="${p.success_criteria.detection_accuracy_min}" data-k="plan.success_criteria.detection_accuracy_min"></label>
          <label class="field">False rejection ≤ (% of production)<input type="number" step="0.5" value="${p.success_criteria.false_reject_max}" data-k="plan.success_criteria.false_reject_max"></label>
          <label class="field">Dashboard uptime ≥ (%)<input type="number" step="0.5" value="${p.success_criteria.dashboard_uptime_min}" data-k="plan.success_criteria.dashboard_uptime_min"></label>
        </div></div></div>`;
      App.$$('input[name=host]', pane).forEach(r => r.addEventListener('change', () => App.$$('.option', pane).forEach(o => o.classList.toggle('sel', o.querySelector('input').checked))));
    }

    if (tab === 'inspection') {
      const ins = cfg.inspection;
      pane.innerHTML = `<div class="stack">
        <div class="card"><header><h2>Defect classes</h2><span class="sub">model output → rejection mechanism</span></header><div class="body flush scroll">
          <table class="t"><thead><tr><th>Defect</th><th>Category</th><th>Area</th><th>Inspection point</th><th>Detect</th><th>Auto-reject</th><th>Min confidence</th></tr></thead><tbody>
          ${meta.defects.map(d => { const c = ins.defects[d.id]; return `<tr><td><b>${esc(d.name)}</b><div class="small muted">${esc(d.desc)}</div></td>
            <td>${pill(d.category === 'Critical' ? 'critical' : 'warning', d.category)}</td><td>${esc(d.area)}</td><td>${d.ip === 'IP1' ? 'IP1 · pre-stripping' : 'IP2 · post-stripping'}</td>
            <td><input type="checkbox" ${c.enabled ? 'checked' : ''} data-k="inspection.defects.${d.id}.enabled"></td>
            <td><input type="checkbox" ${c.reject ? 'checked' : ''} data-k="inspection.defects.${d.id}.reject"></td>
            <td><input type="number" min="0.5" max="0.99" step="0.01" value="${c.confidence}" style="width:84px" data-k="inspection.defects.${d.id}.confidence"></td></tr>`; }).join('')}
          </tbody></table></div></div>
        <div class="card"><header><h2>Alarms &amp; image logging</h2></header><div class="body form-grid">
          <label class="field">Defect-rate alarm (per 1,000 gloves)<input type="number" step="1" value="${ins.alarm_defects_per_1000}" data-k="inspection.alarm_defects_per_1000"></label>
          <label class="field">Store images<select data-k="inspection.store_images">${[['defects_only', 'Defects only'], ['sampled', 'Defects + 1% sample'], ['none', 'None']].map(([v, l]) => `<option value="${v}" ${ins.store_images === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
          <label class="field">Image retention (days)<input type="number" min="1" value="${ins.image_retention_days}" data-k="inspection.image_retention_days"></label>
        </div></div></div>`;
    }

    if (tab === 'process') {
      pane.innerHTML = `<div class="card"><header><h2>Process parameter setpoints</h2><span class="sub">manually entered today · SCADA in Stage 3 · drives deviation alarms and root-cause analysis</span></header><div class="body flush">
        <table class="t"><thead><tr><th>Parameter</th><th>Unit</th><th>Setpoint</th><th>Tolerance (±)</th><th>Influences</th></tr></thead><tbody>
        ${meta.params.map(p => `<tr><td><b>${esc(p.name)}</b><div class="small muted mono">${p.id}</div></td><td>${esc(p.unit)}</td>
          <td><input type="number" step="0.1" value="${cfg.process[p.id].setpoint}" style="width:100px" data-k="process.${p.id}.setpoint"></td>
          <td><input type="number" step="0.05" value="${cfg.process[p.id].tolerance}" style="width:100px" data-k="process.${p.id}.tolerance"></td>
          <td class="small muted">${({ gel_oven_temp: 'Finger damage, stripping damage', curing_oven_temp: 'Holes, stripping damage', dip_tank_ph: 'Scum, dirt', latex_tank_temp: 'Holes', coagulant_conc: 'Holes, scum', conveyor_speed: 'Bead damage' })[p.id]}</td></tr>`).join('')}
        </tbody></table></div></div>`;
    }

    if (tab === 'assistant') {
      const r = cfg.rag;
      const show = () => App.$$('[data-prov]', pane).forEach(el => el.style.display = el.dataset.prov === cfg.rag.provider ? '' : 'none');
      pane.innerHTML = `<div class="grid g2">
        <div class="card"><header><h2>Language model</h2><span class="sub">the retrieval layer always runs locally</span></header><div class="body stack">
          <label class="field">Provider<select data-k="rag.provider" id="prov">${[['builtin', 'Built-in analyst (offline, no LLM)'], ['ollama', 'Ollama (local LLM)'], ['openai', 'OpenAI-compatible API (vLLM, LM Studio, OpenAI…)'], ['anthropic', 'Anthropic Claude API']].map(([v, l]) => `<option value="${v}" ${r.provider === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
          <div data-prov="builtin" class="small muted">Answers are composed from the historian tools and retrieved graph facts without an LLM. Good for air-gapped plants.</div>
          <div data-prov="ollama" class="form-grid"><label class="field">Ollama URL<input value="${esc(r.ollama_url)}" data-k="rag.ollama_url"></label><label class="field">Model<input value="${esc(r.ollama_model)}" data-k="rag.ollama_model"></label></div>
          <div data-prov="openai" class="form-grid"><label class="field">Base URL<input value="${esc(r.openai_base_url)}" data-k="rag.openai_base_url"></label><label class="field">Model<input value="${esc(r.openai_model)}" data-k="rag.openai_model"></label><label class="field">API key<input type="password" value="${esc(r.openai_api_key)}" data-k="rag.openai_api_key" autocomplete="off"></label></div>
          <div data-prov="anthropic" class="form-grid"><label class="field">Model<input value="${esc(r.anthropic_model)}" data-k="rag.anthropic_model"></label><label class="field">API key<input type="password" value="${esc(r.anthropic_api_key)}" data-k="rag.anthropic_api_key" autocomplete="off"></label></div>
          <div class="row"><button class="btn" id="test">Save &amp; test connection</button><span id="testres" class="small muted"></span></div>
        </div></div>
        <div class="card"><header><h2>Retrieval</h2></header><div class="body stack">
          <div class="form-grid">
            <label class="field">Top-k documents<input type="number" min="3" max="20" value="${r.top_k}" data-k="rag.top_k"></label>
            <label class="field">Graph expansion hops<input type="number" min="0" max="2" value="${r.graph_hops}" data-k="rag.graph_hops"></label>
            <label class="field">Temperature<input type="number" min="0" max="1" step="0.1" value="${r.temperature}" data-k="rag.temperature"></label>
          </div>
          <div class="small muted">Corpus: knowledge-graph fact sheets, live line status, device health, open alarms and domain knowledge from the proposal. Intent tools compute batch deviations, asset risk, device health, defect statistics and ontology-based root cause directly from the historian before the LLM writes the answer.</div>
        </div></div></div>`;
      show();
      App.$('#prov').addEventListener('change', show);
      App.$('#test').onclick = async () => {
        App.$('#testres').textContent = 'Testing…';
        try { cfg = await App.api('/config', { method: 'PUT', body: cfg }); const t = await App.api('/rag/test', { method: 'POST' });
          App.$('#testres').innerHTML = `${pill(t.ok ? 'online' : 'critical', t.ok ? 'connected' : 'failed')} ${esc(t.detail)}${t.latency_ms ? ` · ${t.latency_ms} ms` : ''}`;
        } catch (e) { App.$('#testres').textContent = e.message; }
      };
    }

    if (tab === 'system') {
      const audit = await App.api('/audit?limit=60');
      pane.innerHTML = `<div class="grid g2">
        <div class="stack">
          <div class="card"><header><h2>Shifts &amp; batches</h2></header><div class="body form-grid">
            <label class="field">Shifts per day<input type="number" min="1" max="3" value="${cfg.shifts.count}" data-k="shifts.count"></label>
            <label class="field">First shift starts (hour)<input type="number" min="0" max="23" value="${cfg.shifts.start_hour}" data-k="shifts.start_hour"></label>
            <label class="field">Batch window (hours)<input type="number" min="1" max="12" value="${cfg.batch_hours}" data-k="batch_hours"></label>
          </div></div>
          <div class="card"><header><h2>Data ingest</h2></header><div class="body stack">
            <label class="row"><input type="checkbox" ${cfg.simulator.enabled ? 'checked' : ''} data-k="simulator.enabled"> Simulated edge/SCADA feed enabled</label>
            <label class="field" style="max-width:200px">Tick interval (s)<input type="number" min="2" max="60" value="${cfg.simulator.tick_seconds}" data-k="simulator.tick_seconds"></label>
            <div class="small muted">Replace the simulator with MQTT / OPC-UA / REST ingest from the Jetson devices and PLCs; the historian schema stays the same.</div>
          </div></div>
          <div class="card"><header><h2>Knowledge graph data</h2></header><div class="body row">
            <a class="btn" href="/api/graph/export">Export graph JSON</a>
            <button class="btn danger" id="reseed">Reset graph to plant topology</button></div></div>
        </div>
        <div class="card"><header><h2>Audit log</h2><span class="sub">configuration, line and graph changes</span></header><div class="body flush scroll" style="max-height:520px">
          <table class="t"><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Detail</th></tr></thead><tbody>
          ${audit.map(a => `<tr><td class="small num">${App.dt(a.ts)}</td><td class="small">${esc(a.actor)}</td><td class="mono small">${esc(a.action)}</td><td class="small">${esc(a.detail)}</td></tr>`).join('') || '<tr><td colspan="4" class="empty">No changes yet</td></tr>'}
          </tbody></table></div></div></div>`;
      App.$('#reseed').onclick = async () => {
        App.modal('Reset knowledge graph', '<p>This replaces every node and relationship with the plant topology and ontology. Nodes you added manually will be removed. Export first if you want to keep them.</p>',
          { ok: 'Reset graph', onOk: async () => { const s = await App.api('/graph/reseed', { method: 'POST' }); App.toast(`Graph reset: ${s.nodes} nodes`); } });
      };
    }
  },
});
