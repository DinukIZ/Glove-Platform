"""GraphRAG assistant for predictive maintenance & quality.

Pipeline per question:
  1. Entity linking   – lines, factories, devices, defect classes, process parameters, device types
  2. Intent tools     – structured analytics over the historian (batches/deviations, asset risk,
                        device health, defect stats, root cause via the ontology, alarms)
  3. Retrieval        – BM25 over a live corpus (graph fact sheets, line status, device health,
                        alarms, domain knowledge) + graph expansion around linked entities
  4. Generation       – pluggable LLM (Ollama / OpenAI-compatible / Anthropic) grounded on the
                        retrieved context; falls back to a deterministic built-in composer offline
"""
from __future__ import annotations

import json
import math
import re
import time
import urllib.request
from collections import Counter

from . import analytics, store
from .topology import DEFECT_CLASSES, PROCESS_PARAMS

KNOWLEDGE = [
    ("kb-defects", "Defect classes and categories",
     "Primary defect classes: Stripping damage (cuts/tears from stripping, critical), Bead damage (incomplete rolling in bead/cuff, "
     "critical), Oil marks (surface oil contamination, major), Dirt (dirt marks, stains, dust, major), Finger damage (oven process / "
     "former contact, critical), Scum (foreign particles or coating defects, major), Holes (>=3 mm single, or >=7 small holes, critical)."),
    ("kb-ips", "Inspection points",
     "Each line has two inspection points per glove line. IP1 pre-stripping on the upper floor visual inspection area targets finger "
     "damage, internal stains and defects visible before stripping (2 cameras). IP2 post-stripping on the ground floor targets pinholes, "
     "tears, stripping damage, bead damage, oil marks, dirt and scum (4 cameras). A rejection mechanism is installed downstream."),
    ("kb-hw", "Hardware per line",
     "Each glove line unit has one NVIDIA Jetson AGX Orin 64GB edge device, 6 Basler ace 2 cameras with LED panel lighting in a detection "
     "enclosure, one Omron PLC and 4 Mitsubishi servo-driven rejection actuators. Single former lines have one glove line; double former "
     "lines have two parallel glove lines. Totals: 18 lines, 24 edge devices, 144 cameras, 27 PLCs, 96 servos, 18 HMIs."),
    ("kb-success", "Project success criteria",
     "Defect detection accuracy >= 95% on trained classes; false rejection rate <= 5% of total production; dashboard uptime >= 95% during "
     "trial; complete rejection logging."),
    ("kb-rootcause", "Process-to-defect relationships",
     "Gel oven temperature deviation drives finger damage and stripping damage. Latex dip tank pH deviation drives scum and dirt. Former "
     "chain (conveyor) overspeed drives bead damage. Curing oven temperature and coagulant concentration drive holes. Oil marks usually "
     "come from chain lubrication drip points."),
    ("kb-pdm", "Predictive maintenance signals",
     "Rejection actuator response time and current draw trend upward with servo/linkage wear; failure limit 60 ms response. Jetson GPU "
     "temperature above 80 C causes thermal throttling and higher inference latency. Camera dropped-frame percentage above 1% indicates "
     "GigE cable, switch or heat issues. Edge disk usage above 80% risks image log loss."),
]

STOP = set("a an the of in on at to for and or is are was were be by with from what which who how many much did do does "
           "have has show me list give tell about any all there this that it its as than then last today now please".split())
TYPE_WORDS = {"camera": "camera", "cameras": "camera", "cam": "camera", "edge": "edge", "jetson": "edge", "orin": "edge",
              "gpu": "edge", "plc": "plc", "plcs": "plc", "actuator": "actuator", "actuators": "actuator", "servo": "actuator",
              "servos": "actuator", "rejection": "actuator", "hmi": "hmi"}


def tok(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", s.lower()) if w not in STOP]


class BM25:
    def __init__(self, docs: list[dict], k1=1.4, b=0.7):
        self.docs, self.k1, self.b = docs, k1, b
        self.toks = [tok(d["title"] + " " + d["text"]) + d["id"].lower().split() for d in docs]
        self.avg = sum(len(t) for t in self.toks) / max(1, len(self.toks))
        df = Counter()
        for t in self.toks:
            df.update(set(t))
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.tf = [Counter(t) for t in self.toks]

    def search(self, query: str, k=8, boost: set[str] | None = None) -> list[tuple[float, dict]]:
        q = tok(query)
        res = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            L = len(self.toks[i])
            for w in q:
                if w in tf:
                    f = tf[w]
                    s += self.idf.get(w, 0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * L / self.avg))
            if boost and self.docs[i].get("entity") in boost:
                s += 4.0
            if s > 0:
                res.append((s, self.docs[i]))
        res.sort(key=lambda x: -x[0])
        return res[:k]


class Assistant:
    def __init__(self, sim, graph):
        self.sim, self.graph = sim, graph
        self._index = None
        self._index_ts = 0

    # ------------------------------------------------------------------ corpus
    def corpus(self) -> list[dict]:
        docs = [{"id": i, "title": t, "text": x, "kind": "knowledge"} for i, t, x in KNOWLEDGE]
        for nid, n in self.graph.nodes.items():
            if n["label"] in ("ProcessParameter",):
                continue
            docs.append({"id": f"graph:{nid}", "title": f"{n['label']} {n['name']}", "text": self.graph.describe(nid),
                         "kind": "graph", "entity": nid})
        stats = analytics.line_stats(1)
        stats24 = analytics.line_stats(24)
        cfg = store.load_config()
        for lid, line in self.sim.lines.items():
            st = self.sim.state.get(lid, {})
            p = self.sim.latest_process.get(lid, {})
            devs = []
            for pt in PROCESS_PARAMS:
                if pt["id"] in p:
                    d = p[pt["id"]] - cfg["process"][pt["id"]]["setpoint"]
                    devs.append(f"{pt['name']} {p[pt['id']]:.2f} {pt['unit']} (deviation {d:+.2f}, tolerance ±{cfg['process'][pt['id']]['tolerance']})")
            s1, s24 = stats.get(lid, {}), stats24.get(lid, {})
            top = ", ".join(f"{analytics.DEFECT_NAME[c]} {n}" for c, n in sorted(s24.get("by_class", {}).items(), key=lambda x: -x[1])[:3])
            docs.append({"id": f"line:{lid}", "title": f"Line status {lid} {line['name']}", "kind": "live", "entity": lid,
                         "text": f"Line {lid} ({line['name']}, {line['former']} former, factory {line['factory']}) is {st.get('status')} in "
                                 f"mode {st.get('mode')}. Last hour defects per 1000 gloves {s1.get('per1000', 0)}, last 24h {s24.get('per1000', 0)} "
                                 f"with {s24.get('gloves', 0)} gloves inspected and reject rate {s24.get('reject_rate', 0)}%. Top defects 24h: {top}. "
                                 f"Process now: " + "; ".join(devs) + "."})
        for did, h in self.sim.latest_health.items():
            if h["status"] in ("online", "idle"):
                continue
            d = self.sim.devices[did]
            m = ", ".join(f"{k} {v}" for k, v in h["metrics"].items())
            docs.append({"id": f"health:{did}", "title": f"Device health {did}", "kind": "live", "entity": did,
                         "text": f"{d['name']} ({d['model']}) on line {d.get('line')} status {h['status']}. Metrics: {m}."})
        for a in store.q("SELECT * FROM alarms WHERE ack=0 ORDER BY ts DESC LIMIT 60"):
            docs.append({"id": f"alarm:{a['id']}", "title": f"Alarm {a['severity']} {a['source']}", "kind": "alarm", "entity": a["source"],
                         "text": f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(a['ts']))} {a['severity']} alarm on {a['source']}: {a['message']}"})
        return docs

    def index(self) -> BM25:
        if self._index is None or time.time() - self._index_ts > 30:
            self._index = BM25(self.corpus())
            self._index_ts = time.time()
        return self._index

    # ------------------------------------------------------------------ entity linking
    def link(self, q: str) -> dict:
        ql = q.lower()
        ents = {"lines": [], "factories": [], "devices": [], "defects": [], "params": [], "types": set()}
        for m in re.findall(r"\b(awi|kat|biy)[- ]?l?(\d{1,2})(?:[- ]([ab]))?", ql):
            lid = f"{m[0].upper()}-L{int(m[1]):02d}"
            if lid in self.sim.lines:
                ents["lines"].append(lid)
        for fid, words in (("AWI", ["awissawella", "seethawaka", "awi"]), ("KAT", ["katunayake", "kat"]), ("BIY", ["biyagama", "biy"])):
            for w in words:
                for m in re.finditer(rf"\b{w}\b(?:\s+line\s+(\d{{1,2}}))?", ql):
                    if m.group(1):
                        lid = f"{fid}-L{int(m.group(1)):02d}"
                        if lid in self.sim.lines:
                            ents["lines"].append(lid)
                    elif fid not in ents["factories"]:
                        ents["factories"].append(fid)
        for did in self.sim.devices:
            if did.lower() in ql:
                ents["devices"].append(did)
        for d in DEFECT_CLASSES:
            key = d["name"].split(" (")[0].lower()
            if key in ql or d["id"].replace("_", " ") in ql or (d["id"] == "holes" and re.search(r"\bholes?\b|pinhole", ql)):
                ents["defects"].append(d["id"])
        pwords = {"gel_oven_temp": ["gel oven"], "curing_oven_temp": ["curing oven", "cure oven"], "dip_tank_ph": ["ph", "dip tank"],
                  "latex_tank_temp": ["latex tank temp", "latex temperature"], "coagulant_conc": ["coagulant"],
                  "conveyor_speed": ["conveyor", "chain speed", "line speed"]}
        for pid, ws in pwords.items():
            if any(re.search(rf"\b{re.escape(w)}\b", ql) for w in ws):
                ents["params"].append(pid)
        for w in tok(q):
            if w in TYPE_WORDS:
                ents["types"].add(TYPE_WORDS[w])
        ents["lines"] = list(dict.fromkeys(ents["lines"]))
        ents["types"] = sorted(ents["types"])
        return ents

    def intent(self, q: str, e: dict) -> str:
        ql = q.lower()
        if re.search(r"deviat|exceed|out of (spec|tolerance)|[>≥]\s*\d", ql) and (e["params"] or "batch" in ql):
            return "deviation"
        if re.search(r"root cause|why|cause|reason|explain.*(defect|spike)", ql):
            return "root_cause"
        if re.search(r"predict|maintenance|fail|rul|remaining|wear|at risk|risk|degrad|replace|service", ql):
            return "maintenance"
        if re.search(r"offline|online|health|status|down|connected|heartbeat|temperature|latency|fps|dropp", ql) and (e["types"] or e["devices"] or "device" in ql):
            return "device_health"
        if re.search(r"alarm|alert|warning", ql):
            return "alarms"
        if re.search(r"defect|reject|quality|per 1000|worst|top|most common|yield", ql):
            return "defects"
        if e["lines"] or e["devices"]:
            return "entity"
        return "overview"

    # ------------------------------------------------------------------ tools
    def tool(self, intent: str, q: str, e: dict) -> tuple[str, dict, list[str]]:
        """Return (markdown summary, raw data, related node ids)."""
        cfg = store.load_config()
        hours = 24
        m = re.search(r"(\d+)\s*(h|hour|hours|hrs)\b", q.lower())
        if m:
            hours = min(168, int(m.group(1)))
        elif re.search(r"\bweek\b|7 days", q.lower()):
            hours = 168
        elif re.search(r"shift", q.lower()):
            hours = 12
        if intent == "deviation":
            param = e["params"][0] if e["params"] else "gel_oven_temp"
            pt = analytics.PARAM[param]
            thr_m = re.search(r"[>≥]\s*(\d+(?:\.\d+)?)", q)
            thr = float(thr_m.group(1)) if thr_m else cfg["process"][param]["tolerance"]
            bs = analytics.batches(line=e["lines"][0] if len(e["lines"]) == 1 else None, hours=hours, param=param)
            if e["factories"]:
                bs = [b for b in bs if b["line"].split("-")[0] in e["factories"]]
            overall = sum(b["defects"] for b in bs) * 1000 / max(1, sum(b["gloves"] for b in bs))
            hits = [b for b in bs if b["process"].get(param, {}).get("max_dev", 0) > thr]
            higher = [b for b in hits if b["per1000"] > overall]
            rows = sorted(higher or hits, key=lambda b: -b["per1000"])[:12]
            md = [f"**{len(hits)} batches** in the last {hours} h had {pt['name'].lower()} deviation > {thr:g} {pt['unit']}; "
                  f"**{len(higher)}** of them also had a defect rate above the fleet average of **{overall:.1f} per 1,000**."]
            if rows:
                md.append("\n| Batch | Line | Max deviation | Avg | Defects /1000 | Gloves |\n|---|---|---|---|---|---|")
                for b in rows:
                    pp = b["process"][param]
                    md.append(f"| {b['batch']} | {b['line']} | {pp['max_dev']:.2f} {pt['unit']} | {pp['avg']:.2f} | **{b['per1000']}** | {b['gloves']:,} |")
            lines = sorted({b["line"] for b in rows})
            return "\n".join(md), {"param": param, "threshold": thr, "batches": rows, "fleet_per1000": round(overall, 2)}, lines + [f"PT-{param}"]
        if intent == "maintenance":
            risk = analytics.asset_risk(self.sim)
            if e["types"]:
                risk = [r for r in risk if r["type"] in e["types"]]
            if e["lines"]:
                risk = [r for r in risk if r["line"] in e["lines"]]
            if e["factories"]:
                risk = [r for r in risk if (r["line"] or "").split("-")[0] in e["factories"]]
            if e["devices"]:
                risk = [r for r in risk if r["device"] in e["devices"]] or risk
            top = [r for r in risk if r["risk"] in ("critical", "high", "medium")][:10] or risk[:5]
            counts = Counter(r["risk"] for r in risk)
            md = [f"Assessed **{len(risk)} assets**: {counts.get('critical', 0)} critical, {counts.get('high', 0)} high, "
                  f"{counts.get('medium', 0)} medium risk."]
            if top:
                md.append("\n| Asset | Risk | Health | Signal | Est. time to limit | Recommended action |\n|---|---|---|---|---|---|")
                for r in top:
                    rul = "now" if r["rul_h"] == 0 else ("under 1 h" if r["rul_h"] is not None and r["rul_h"] < 1 else f"{r['rul_h']:.0f} h" if r["rul_h"] is not None and r["rul_h"] < 72 else
                                                          (f"{r['rul_h']/24:.1f} days" if r["rul_h"] else "no trend"))
                    val = f"{r['metric']} {r['value']}" if r["value"] is not None else "no heartbeat"
                    md.append(f"| {r['device']} | **{r['risk']}** | {r['score']:.0f} | {val} | {rul} | {r['action']} |")
            return "\n".join(md), {"assets": top}, [r["device"] for r in top]
        if intent == "device_health":
            devs = [d for d in self.sim.devices.values()
                    if (not e["types"] or d["type"] in e["types"]) and (not e["lines"] or d.get("line") in e["lines"])
                    and (not e["factories"] or d.get("factory") in e["factories"]) and (not e["devices"] or d["id"] in e["devices"])]
            by = Counter(self.sim.latest_health.get(d["id"], {}).get("status", "unknown") for d in devs)
            bad = [d for d in devs if self.sim.latest_health.get(d["id"], {}).get("status") not in ("online", "idle")]
            md = [f"**{len(devs)} devices** in scope: " + ", ".join(f"{v} {k}" for k, v in by.most_common()) + "."]
            if bad:
                md.append("\n| Device | Type | Line | Status | Metrics |\n|---|---|---|---|---|")
                for d in bad[:15]:
                    h = self.sim.latest_health[d["id"]]
                    md.append(f"| {d['id']} | {d['type']} | {d.get('line') or '-'} | **{h['status']}** | " +
                              ", ".join(f"{k} {v}" for k, v in h["metrics"].items()) + " |")
            else:
                md.append("All devices in scope are healthy.")
            if len(devs) <= 12:
                md.append("\n" + "\n".join(f"- {d['id']}: {self.sim.latest_health.get(d['id'], {}).get('status')} — " +
                                           ", ".join(f"{k} {v}" for k, v in self.sim.latest_health.get(d['id'], {}).get('metrics', {}).items())
                                           for d in devs if d not in bad))
            return "\n".join(md), {"status_counts": dict(by), "problem_devices": [d["id"] for d in bad]}, [d["id"] for d in bad[:15]] or [d["id"] for d in devs[:10]]
        if intent == "alarms":
            al = store.q("SELECT * FROM alarms WHERE ack=0 ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END, ts DESC LIMIT 15")
            md = [f"**{len(al)} open alarms** (showing most severe first)."]
            for a in al:
                md.append(f"- **{a['severity']}** · {time.strftime('%H:%M', time.localtime(a['ts']))} · {a['source']}: {a['message']}")
            return "\n".join(md), {"alarms": al}, [a["source"] for a in al if a["source"] in self.graph.nodes]
        if intent == "root_cause":
            targets = e["lines"] or [r["line"] for r in analytics.line_quality_risk(self.sim)[:3]]
            md = []
            related = []
            for lid in targets[:3]:
                s = analytics.line_stats(min(hours, 6)).get(lid, {})
                by = s.get("by_class", {})
                proc = self.sim.latest_process.get(lid, {})
                md.append(f"### {lid} — {s.get('per1000', 0)} defects per 1,000 (last {min(hours, 6)} h)")
                cand = []
                for pid, pt in analytics.PARAM.items():
                    dev = proc.get(pid, 0) - cfg["process"][pid]["setpoint"]
                    ratio = abs(dev) / cfg["process"][pid]["tolerance"]
                    drives = [(ed["target"][3:], ed["props"].get("gain", 1)) for ed in self.graph.edges.values()
                              if ed["source"] == f"PT-{pid}" and ed["rel"] == "INFLUENCES"]
                    affected = [(c, by.get(c, 0)) for c, _ in drives]
                    if ratio > 0.6:
                        cand.append((ratio, pid, pt, dev, affected))
                cand.sort(key=lambda x: -x[0])
                if not cand:
                    top = sorted(by.items(), key=lambda x: -x[1])[:2]
                    md.append("No process parameter is outside 60% of its tolerance. Top defects: " +
                              ", ".join(f"{analytics.DEFECT_NAME[c]} ({n})" for c, n in top) + ". Check formers, stripping station and camera health.")
                for ratio, pid, pt, dev, affected in cand[:3]:
                    acts = [self.graph.nodes[ed["target"]]["name"] for c, _ in affected for ed in self.graph.edges.values()
                            if ed["source"] == f"DC-{c}" and ed["rel"] == "MITIGATED_BY"]
                    md.append(f"- **{pt['name']}** at {proc[pid]:.2f} {pt['unit']} ({dev:+.2f}, {ratio:.1f}× tolerance) → drives " +
                              ", ".join(f"{analytics.DEFECT_NAME[c]} ({n} recent)" for c, n in affected) +
                              (f". Suggested: {'; '.join(dict.fromkeys(acts))}." if acts else "."))
                    related += [f"{lid}:{pid}", f"PT-{pid}"] + [f"DC-{c}" for c, _ in affected]
                related.append(lid)
            return "\n".join(md), {"lines": targets}, related
        if intent == "defects" or intent == "overview":
            scope_line = e["lines"][0] if len(e["lines"]) == 1 else None
            scope_f = e["factories"][0] if len(e["factories"]) == 1 else None
            bc = analytics.defects_by_class(hours, line=scope_line, factory=scope_f)
            ls = analytics.line_stats(hours)
            if scope_f:
                ls = {k: v for k, v in ls.items() if k.startswith(scope_f)}
            g = sum(v["gloves"] for v in ls.values()) if not scope_line else ls.get(scope_line, {}).get("gloves", 0)
            d = sum(r["n"] for r in bc)
            scope = scope_line or (self.graph.nodes.get(scope_f, {}).get("name") if scope_f else "all lines")
            md = [f"Last {hours} h, **{scope}**: {g:,} gloves inspected, {d:,} defects (**{d*1000/max(g,1):.1f} per 1,000**)."]
            if e["defects"]:
                bc = [r for r in bc if r["cls"] in e["defects"]]
            if bc:
                md.append("\n| Defect | Inspection point | Count | Rejected |\n|---|---|---|---|")
                for r in bc:
                    md.append(f"| {r['name']} | {r['ip']} | {r['n']:,} | {r['r']:,} |")
            if not scope_line:
                worst = sorted(ls.items(), key=lambda x: -x[1]["per1000"])[:5]
                md.append("\nWorst lines: " + ", ".join(f"**{k}** {v['per1000']}/1000 (top: {analytics.DEFECT_NAME.get(v['top_class'], '-')})" for k, v in worst) + ".")
                related = [k for k, _ in worst]
            else:
                related = [scope_line]
            if intent == "overview":
                k = analytics.kpis(self.sim)
                risk = analytics.asset_risk(self.sim)
                md.append(f"\n{k['lines_running']}/{k['lines_total']} lines running · {k['devices_online']}/{k['devices_total']} devices reporting · "
                          f"{sum(k['alarms'].values())} open alarms · {sum(1 for r in risk if r['risk'] in ('critical', 'high'))} assets at high/critical maintenance risk.")
            return "\n".join(md), {"by_class": bc}, related + [f"DC-{r['cls']}" for r in bc[:3]]
        # entity
        ids = e["lines"] + e["devices"]
        md = []
        risk = analytics.asset_risk(self.sim)
        related = list(ids)
        for i in ids[:3]:
            if i in self.sim.lines:
                s = analytics.line_stats(24).get(i, {})
                st = self.sim.state.get(i, {})
                l = self.sim.lines[i]
                md.append(f"### {i} — {l['name']}\n{l['former'].title()} former, {st.get('product')}. Status **{st.get('status')}**, mode "
                          f"{st.get('mode')}. {s.get('gloves', 0):,} gloves in 24 h at **{s.get('per1000', 0)} defects/1000**, "
                          f"reject rate {s.get('reject_rate', 0)}%, top defect {analytics.DEFECT_NAME.get(s.get('top_class'), '-')}.")
                proc = self.sim.latest_process.get(i, {})
                offs = [(pt, proc[pid] - cfg["process"][pid]["setpoint"]) for pid, pt in analytics.PARAM.items()
                        if pid in proc and abs(proc[pid] - cfg["process"][pid]["setpoint"]) > 0.6 * cfg["process"][pid]["tolerance"]]
                md.append("- Process: " + ("; ".join(f"**{pt['name']}** {dev:+.2f} {pt['unit']} from setpoint" for pt, dev in offs)
                                           if offs else "all parameters within 60% of tolerance"))
                lr = [r for r in risk if r["line"] == i and r["risk"] != "low"]
                md.append("- Maintenance: " + ("; ".join(f"**{r['device']}** {r['risk']} ({r['driver']})" for r in lr[:4])
                                               if lr else "no assets above low risk"))
                bad = [d for d in self.sim.devices.values() if d.get("line") == i and
                       self.sim.latest_health.get(d["id"], {}).get("status") in ("warning", "critical", "offline")]
                md.append(f"- Devices: {sum(1 for d in self.sim.devices.values() if d.get('line') == i)} connected, "
                          f"{len(bad)} with warnings" + (": " + ", ".join(d["id"] for d in bad) if bad else ""))
                related += [r["device"] for r in lr[:4]] + [d["id"] for d in bad]
            elif i in self.sim.latest_health:
                h = self.sim.latest_health[i]
                r = next((r for r in risk if r["device"] == i), None)
                md.append(f"**{i}** ({self.sim.devices[i]['model']}) status **{h['status']}**: " + ", ".join(f"{k} {v}" for k, v in h["metrics"].items()) +
                          (f"\n- Predictive risk **{r['risk']}** — {r['driver']}. Action: {r['action']}" if r else ""))
        return "\n".join(md), {}, related

    # ------------------------------------------------------------------ main entry
    def ask(self, question: str, history: list[dict] | None = None) -> dict:
        t0 = time.time()
        cfg = store.load_config()["rag"]
        e = self.link(question)
        intent = self.intent(question, e)
        tool_md, tool_data, related = self.tool(intent, question, e)
        focus = set(e["lines"] + e["devices"] + e["factories"] + [f"DC-{d}" for d in e["defects"]] + [f"PT-{p}" for p in e["params"]])
        focus |= {r for r in related if r in self.graph.nodes}
        # graph expansion (GraphRAG): add 1-hop fact sheets of focused entities
        graph_docs = []
        for nid in list(focus)[:8]:
            if nid in self.graph.nodes:
                graph_docs.append({"id": f"graph:{nid}", "title": f"{self.graph.nodes[nid]['label']} {nid}",
                                   "text": self.graph.describe(nid), "kind": "graph", "entity": nid})
        hits = self.index().search(question, k=int(cfg.get("top_k", 8)), boost=focus)
        seen, ctx = set(), []
        for d in graph_docs + [h[1] for h in hits]:
            if d["id"] not in seen:
                seen.add(d["id"])
                ctx.append(d)
        ctx = ctx[: int(cfg.get("top_k", 8)) + 4]
        sources = [{"id": f"S{i+1}", "ref": d["id"], "title": d["title"], "kind": d["kind"], "snippet": d["text"][:280]}
                   for i, d in enumerate(ctx)]
        provider = cfg.get("provider", "builtin")
        answer, used, err = None, "builtin", None
        if provider != "builtin":
            try:
                answer = self.generate(provider, cfg, question, tool_md, ctx, history or [])
                used = provider
            except Exception as ex:
                err = f"{provider} unavailable ({ex.__class__.__name__}: {str(ex)[:120]}); used built-in answer."
        if not answer:
            answer = self.compose(intent, question, tool_md, ctx)
        return {"answer": answer, "intent": intent, "entities": {k: list(v) for k, v in e.items()},
                "sources": sources, "graph_nodes": [n for n in focus if n in self.graph.nodes][:40],
                "tool": {"name": intent, "data": tool_data}, "provider": used, "warning": err,
                "latency_ms": int((time.time() - t0) * 1000)}

    def compose(self, intent, q, tool_md, ctx) -> str:
        head = {"deviation": "Here are the batches matching that process deviation:",
                "maintenance": "Predictive maintenance view, ranked by risk:",
                "device_health": "Current connected-device health:",
                "alarms": "Open alarms:",
                "root_cause": "Probable root causes, from process deviations linked to defect classes in the knowledge graph:",
                "defects": "Defect summary from the historian:",
                "overview": "Plant overview:", "entity": "Here is what I have on that:"}[intent]
        body = tool_md.strip() or "\n".join(f"- {d['text'][:240]}" for d in ctx[:4])
        refs = ", ".join(f"[S{i+1}]" for i in range(min(4, len(ctx))))
        return f"{head}\n\n{body}\n\n_Sources: {refs} · built-in analyst (connect an LLM in Configuration → Assistant for narrative answers)._"

    # ------------------------------------------------------------------ LLM providers
    SYSTEM = ("You are the ItZorix Industrial AI Platform assistant for Lalan Rubbers glove production lines. "
              "Answer questions about sensor/process data, camera-detected defects, edge devices and connected device health, "
              "and predictive maintenance. Use ONLY the provided TOOL RESULT and CONTEXT. Keep numbers exact. Be concise; use "
              "markdown tables/bullets when helpful. Cite sources inline as [S1], [S2]. If the context is insufficient, say so "
              "and suggest which data to check.")

    def _prompt(self, question, tool_md, ctx):
        c = "\n".join(f"[S{i+1}] ({d['kind']}) {d['title']}: {d['text']}" for i, d in enumerate(ctx))
        return f"TOOL RESULT (computed from the historian):\n{tool_md}\n\nCONTEXT:\n{c}\n\nQUESTION: {question}"

    def generate(self, provider, cfg, question, tool_md, ctx, history) -> str:
        msgs = [{"role": m["role"], "content": m["content"][:2000]} for m in history[-6:] if m.get("role") in ("user", "assistant")]
        msgs.append({"role": "user", "content": self._prompt(question, tool_md, ctx)})
        temp = float(cfg.get("temperature", 0.2))
        if provider == "ollama":
            body = {"model": cfg["ollama_model"], "stream": False, "options": {"temperature": temp},
                    "messages": [{"role": "system", "content": self.SYSTEM}] + msgs}
            r = _post(cfg["ollama_url"].rstrip("/") + "/api/chat", body, {}, timeout=120)
            return r["message"]["content"]
        if provider == "openai":
            body = {"model": cfg["openai_model"], "temperature": temp, "messages": [{"role": "system", "content": self.SYSTEM}] + msgs}
            r = _post(cfg["openai_base_url"].rstrip("/") + "/chat/completions", body,
                      {"Authorization": f"Bearer {cfg['openai_api_key']}"}, timeout=90)
            return r["choices"][0]["message"]["content"]
        if provider == "anthropic":
            body = {"model": cfg["anthropic_model"], "max_tokens": 1200, "temperature": temp, "system": self.SYSTEM, "messages": msgs}
            r = _post("https://api.anthropic.com/v1/messages", body,
                      {"x-api-key": cfg["anthropic_api_key"], "anthropic-version": "2023-06-01"}, timeout=90)
            return "".join(b.get("text", "") for b in r["content"])
        raise ValueError("unknown provider")

    def test_provider(self) -> dict:
        cfg = store.load_config()["rag"]
        p = cfg.get("provider")
        if p == "builtin":
            return {"ok": True, "provider": p, "detail": "Built-in analyst (no LLM) — always available"}
        try:
            t = time.time()
            out = self.generate(p, cfg, "Reply with the single word OK.", "", [], [])
            return {"ok": True, "provider": p, "detail": out.strip()[:80], "latency_ms": int((time.time() - t) * 1000)}
        except Exception as ex:
            return {"ok": False, "provider": p, "detail": f"{ex.__class__.__name__}: {str(ex)[:200]}"}


def _post(url, body, headers, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())
