"""FastAPI application: REST API + static UI."""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import analytics, store
from .graph import Graph, new_id
from .rag import Assistant
from .simulator import Simulator
from .topology import ACTUATOR_METRICS, CAMERA_METRICS, DEFECT_CLASSES, EDGE_METRICS, PLC_METRICS, PROCESS_PARAMS

STATIC = Path(__file__).resolve().parent.parent / "static"
app = FastAPI(title="ItZorix Industrial AI Platform — Lalan Rubbers", version="1.0")
STARTED = time.time()

sim: Simulator
graph: Graph
assistant: Assistant
_llm_status = {"ts": 0, "result": None}


@app.on_event("startup")
def startup():
    global sim, graph, assistant
    store.db()
    sim = Simulator()
    print("[startup] backfilling historian (first run only)…")
    sim.backfill()
    sim.tick()
    graph = Graph()
    graph.load(sim)
    assistant = Assistant(sim, graph)
    threading.Thread(target=sim.run_forever, daemon=True).start()
    print(f"[startup] ready — graph {graph.stats()['nodes']} nodes / {graph.stats()['edges']} edges")


@app.on_event("shutdown")
def shutdown():
    sim.stop()


# ------------------------------------------------------------------ helpers
def line_summary(lid: str, s1: dict, s24: dict) -> dict:
    l = sim.lines[lid]
    st = sim.state.get(lid, {})
    devs = [d for d in sim.devices.values() if d.get("line") == lid]
    hs = [sim.latest_health.get(d["id"], {}).get("status", "unknown") for d in devs]
    worst = "critical" if ("critical" in hs or "offline" in hs) else "warning" if "warning" in hs else "online"
    return {**l, "status": st.get("status"), "mode": st.get("mode"), "product": st.get("product", l.get("product")),
            "units": [u["id"] for u in sim.units_of(lid)], "per1000_1h": s1.get(lid, {}).get("per1000", 0),
            "per1000_24h": s24.get(lid, {}).get("per1000", 0), "gloves_24h": s24.get(lid, {}).get("gloves", 0),
            "reject_rate_24h": s24.get(lid, {}).get("reject_rate", 0), "top_class": s24.get(lid, {}).get("top_class"),
            "device_health": worst, "devices": len(devs),
            "devices_bad": sum(1 for h in hs if h in ("critical", "offline", "warning"))}


# ------------------------------------------------------------------ overview & meta
@app.get("/api/meta")
def meta():
    return {"defects": DEFECT_CLASSES, "params": PROCESS_PARAMS, "factories": sim.topo["factories"],
            "metrics": {"edge": EDGE_METRICS, "camera": CAMERA_METRICS, "actuator": ACTUATOR_METRICS, "plc": PLC_METRICS}}


@app.get("/api/overview")
def overview():
    s1, s24 = analytics.line_stats(1), analytics.line_stats(24)
    fac = []
    for f in sim.topo["factories"]:
        ls = [lid for lid, l in sim.lines.items() if l["factory"] == f["id"]]
        g = sum(s24.get(l, {}).get("gloves", 0) for l in ls)
        d = sum(s24.get(l, {}).get("defects", 0) for l in ls)
        fac.append({**f, "lines": len(ls), "running": sum(1 for l in ls if sim.state[l]["status"] == "running"),
                    "gloves_24h": g, "per1000_24h": round(d * 1000 / max(g, 1), 2)})
    return {"kpis": analytics.kpis(sim), "trend": analytics.defect_trend(24, 60), "by_class": analytics.defects_by_class(24),
            "factories": fac, "lines": [line_summary(l, s1, s24) for l in sim.lines],
            "events": list(sim.events)[:25],
            "alarms": store.q("SELECT * FROM alarms WHERE ack=0 ORDER BY ts DESC LIMIT 8"),
            "risk": [r for r in analytics.asset_risk(sim) if r["risk"] in ("critical", "high")][:6],
            "quality": analytics.line_quality_risk(sim)[:5]}


# ------------------------------------------------------------------ lines
@app.get("/api/lines")
def lines():
    s1, s24 = analytics.line_stats(1), analytics.line_stats(24)
    return [line_summary(l, s1, s24) for l in sim.lines]


@app.get("/api/lines/{lid}")
def line_detail(lid: str):
    if lid not in sim.lines:
        raise HTTPException(404, "line not found")
    s1, s24 = analytics.line_stats(1), analytics.line_stats(24)
    cfg = store.load_config()
    devs = []
    for d in sim.devices.values():
        if d.get("line") == lid:
            devs.append({**d, **sim.latest_health.get(d["id"], {"status": "unknown", "metrics": {}})})
    proc = sim.latest_process.get(lid, {})
    params = [{**p, "value": proc.get(p["id"]), "setpoint": cfg["process"][p["id"]]["setpoint"],
               "tolerance": cfg["process"][p["id"]]["tolerance"]} for p in PROCESS_PARAMS]
    return {"line": line_summary(lid, s1, s24), "state": sim.state.get(lid), "devices": devs, "params": params,
            "trend": analytics.defect_trend(24, 60, line=lid), "by_class": analytics.defects_by_class(24, line=lid),
            "events": [e for e in sim.events if e["line"] == lid][:20], "batches": analytics.batches(line=lid, hours=12)}


@app.patch("/api/lines/{lid}")
def line_update(lid: str, body: dict = Body(...)):
    if lid not in sim.lines:
        raise HTTPException(404, "line not found")
    st = sim.state[lid]
    for k in ("status", "mode", "product"):
        if k in body:
            if k == "status" and body[k] not in ("running", "stopped", "maintenance"):
                raise HTTPException(400, "bad status")
            if k == "mode" and body[k] not in ("inspect_reject", "inspect_only", "bypass"):
                raise HTTPException(400, "bad mode")
            st[k] = body[k]
            store.audit(f"line.{k}", f"{lid} -> {body[k]}")
    if body.get("note"):
        st.setdefault("notes", []).insert(0, {"ts": int(time.time()), "text": str(body["note"])[:500]})
        store.audit("line.note", f"{lid}: {body['note'][:120]}")
    store.save_state(sim.state)
    return st


@app.post("/api/lines")
def line_create(body: dict = Body(...)):
    fid = body.get("factory")
    if fid not in {f["id"] for f in sim.topo["factories"]}:
        raise HTTPException(400, "unknown factory")
    former = body.get("former", "single")
    if former not in ("single", "double"):
        raise HTTPException(400, "former must be single or double")
    n = 1 + max(int(l.split("-L")[1]) for l in sim.lines if l.startswith(fid + "-"))
    lid = f"{fid}-L{n:02d}"
    line = {"id": lid, "factory": fid, "name": body.get("name") or f"{fid} Line {n:02d}", "former": former,
            "product": body.get("product") or "Nitrile examination glove", "hmi": f"{lid}-HMI"}
    sim.add_line(line)
    graph.add_line(line, sim)
    store.audit("line.create", lid)
    return line


# ------------------------------------------------------------------ process & events
@app.get("/api/process/{lid}/{param}")
def process(lid: str, param: str, hours: float = 24):
    return analytics.process_series(lid, param, hours, 15 if hours > 6 else 5)


@app.get("/api/events")
def events(line: str | None = None, limit: int = 50):
    ev = [e for e in sim.events if not line or e["line"] == line]
    return ev[:limit]


@app.get("/api/batches")
def batches(line: str | None = None, hours: float = 24):
    return analytics.batches(line=line, hours=hours)


# ------------------------------------------------------------------ health
@app.get("/api/health")
def health():
    now = time.time()
    db_size = os.path.getsize(store.DB_PATH) if store.DB_PATH.exists() else 0
    last_write = store.q("SELECT MAX(ts) t FROM production")[0]["t"] or 0
    idx = assistant._index
    llm = _llm_status["result"] or {"ok": None, "provider": store.load_config()["rag"]["provider"], "detail": "not tested"}
    services = [
        {"id": "api", "name": "Platform API", "status": "online", "detail": f"uptime {int((now-STARTED)/60)} min"},
        {"id": "ingest", "name": "Edge ingest / simulator", "status": "online" if now - sim.last_tick < 30 else "critical",
         "detail": f"last tick {int(now - sim.last_tick)} s ago · {sim.ticks} ticks"},
        {"id": "historian", "name": "Data historian (SQLite)", "status": "online" if now - last_write < 180 else "warning",
         "detail": f"{db_size/1e6:.1f} MB · last write {int(now-last_write)} s ago"},
        {"id": "graph", "name": "Knowledge graph", "status": "online", "detail": f"{len(graph.nodes)} nodes · {len(graph.edges)} edges"},
        {"id": "rag", "name": "RAG index", "status": "online" if idx else "idle",
         "detail": f"{len(idx.docs)} docs · rebuilt {int(now-assistant._index_ts)} s ago" if idx else "builds on first question"},
        {"id": "llm", "name": f"LLM provider ({llm['provider']})",
         "status": "online" if llm["ok"] else ("idle" if llm["ok"] is None else "critical"), "detail": llm["detail"]},
    ]
    devs = []
    for d in sim.devices.values():
        h = sim.latest_health.get(d["id"], {"status": "unknown", "metrics": {}, "ts": 0})
        devs.append({"id": d["id"], "type": d["type"], "line": d.get("line"), "unit": d.get("unit"), "ip": d.get("ip"),
                     "factory": d.get("factory"), "model": d["model"], "name": d["name"], "status": h["status"],
                     "metrics": h["metrics"], "ts": h.get("ts")})
    counts: dict = {}
    for d in devs:
        counts.setdefault(d["type"], {}).setdefault(d["status"], 0)
        counts[d["type"]][d["status"]] += 1
    return {"services": services, "devices": devs, "counts": counts,
            "uptime_pct": round(100 * sum(1 for d in devs if d["status"] != "offline") / max(1, len(devs)), 2)}


@app.get("/api/health/device/{did}")
def device_series(did: str, hours: float = 48):
    if did not in sim.devices:
        raise HTTPException(404, "device not found")
    live = sim.latest_health.get(did, {})
    return {"device": sim.devices[did], "live": live,
            "series": {m: analytics.health_series(did, m, hours) for m in live.get("metrics", {})}}


@app.get("/api/alarms")
def alarms(open: int = 1, limit: int = 100):
    return store.q(f"SELECT * FROM alarms {'WHERE ack=0' if open else ''} ORDER BY ts DESC LIMIT ?", (limit,))


@app.post("/api/alarms/{aid}/ack")
def ack(aid: int):
    store.execute("UPDATE alarms SET ack=1 WHERE id=?", (aid,))
    for k, v in list(sim._alarm_open.items()):
        if v == aid:
            sim._alarm_open.pop(k)
    store.audit("alarm.ack", str(aid))
    return {"ok": True}


@app.get("/api/audit")
def audit(limit: int = 100):
    return store.q("SELECT * FROM audit ORDER BY ts DESC LIMIT ?", (limit,))


# ------------------------------------------------------------------ config & plans
@app.get("/api/config")
def get_config():
    return store.public_config(store.load_config())


@app.put("/api/config")
def put_config(body: dict = Body(...)):
    rag = body.get("rag", {})
    for k in ("openai_api_key", "anthropic_api_key"):
        if isinstance(rag.get(k), str) and rag[k].startswith("••••"):
            rag.pop(k)  # masked value sent back unchanged
    cfg = store.save_config(body)
    _llm_status.update(ts=0, result=None)
    store.audit("config.update", ", ".join(body.keys()))
    return store.public_config(cfg)


@app.get("/api/plan/boq")
def boq():
    t = {}
    for d in sim.devices.values():
        t[d["type"]] = t.get(d["type"], 0) + 1
    single = sum(1 for l in sim.lines.values() if l["former"] == "single")
    double = sum(1 for l in sim.lines.values() if l["former"] == "double")
    return {"lines": len(sim.lines), "single": single, "double": double, "units": len(sim.units),
            "cameras": t.get("camera", 0), "edge": t.get("edge", 0), "plc": t.get("plc", 0),
            "actuators": t.get("actuator", 0), "hmi": t.get("hmi", 0),
            "proposal": {"lines": 18, "cameras": 144, "edge": 24, "plc": 27, "actuators": 96, "hmi": 18}}


# ------------------------------------------------------------------ predictive maintenance
@app.get("/api/pdm/risk")
def pdm_risk():
    return analytics.asset_risk(sim)


@app.get("/api/pdm/quality")
def pdm_quality():
    return analytics.line_quality_risk(sim)


# ------------------------------------------------------------------ graph
def _enrich(nodes):
    out = []
    for n in nodes:
        h = sim.latest_health.get(n["id"])
        st = sim.state.get(n["id"]) if n["label"] == "Line" else None
        out.append({**n, "status": h["status"] if h else (st or {}).get("status")})
    return out


@app.get("/api/graph")
def get_graph(focus: str | None = None, depth: int = 1, labels: str | None = None, factory: str | None = None):
    sg = graph.subgraph(focus=[f for f in focus.split(",") if f] if focus else None, depth=depth,
                        labels=set(labels.split(",")) if labels else None, factory=factory or None)
    return {"nodes": _enrich(sg["nodes"]), "edges": sg["edges"]}


@app.get("/api/graph/stats")
def graph_stats():
    return graph.stats()


@app.get("/api/graph/search")
def graph_search(q: str):
    return graph.search(q)


@app.get("/api/graph/node/{nid:path}")
def graph_node(nid: str):
    n = graph.nodes.get(nid)
    if not n:
        raise HTTPException(404, "node not found")
    return {"node": _enrich([n])[0], "live": sim.latest_health.get(nid) or sim.latest_process.get(nid),
            "neighbors": [{"edge": e, "node": m} for e, m in graph.neighbors(nid)][:200], "fact": graph.describe(nid)}


@app.post("/api/graph/node")
def graph_add_node(body: dict = Body(...)):
    label = (body.get("label") or "").strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,40}", label):
        raise HTTPException(400, "label must be a word, e.g. Sensor, Batch, Operator")
    nid = (body.get("id") or "").strip() or new_id(label[:3].upper())
    props = body.get("props") or {}
    n = graph.add_node(nid, label, body.get("name") or nid, **props)
    for rel in body.get("relations", []):
        try:
            if rel.get("direction", "out") == "out":
                graph.add_edge(nid, rel["target"], rel["rel"].upper())
            else:
                graph.add_edge(rel["target"], nid, rel["rel"].upper())
        except KeyError:
            raise HTTPException(400, f"related node {rel.get('target')} does not exist")
    graph.save()
    store.audit("graph.node", nid)
    return n


@app.patch("/api/graph/node/{nid:path}")
def graph_patch_node(nid: str, body: dict = Body(...)):
    n = graph.nodes.get(nid)
    if not n:
        raise HTTPException(404, "node not found")
    if "name" in body:
        n["name"] = body["name"]
    if "props" in body:
        n["props"] = body["props"]
    graph.save()
    return n


@app.delete("/api/graph/node/{nid:path}")
def graph_del_node(nid: str):
    graph.delete_node(nid)
    store.audit("graph.delete_node", nid)
    return {"ok": True}


@app.post("/api/graph/edge")
def graph_add_edge(body: dict = Body(...)):
    rel = (body.get("rel") or "").strip().upper().replace(" ", "_")
    if not rel:
        raise HTTPException(400, "relationship type required")
    try:
        e = graph.add_edge(body["source"], body["target"], rel, save=True, **(body.get("props") or {}))
    except KeyError as ex:
        raise HTTPException(400, str(ex))
    store.audit("graph.edge", e["id"])
    return e


@app.delete("/api/graph/edge")
def graph_del_edge(id: str):
    graph.delete_edge(id)
    return {"ok": True}


@app.post("/api/graph/import")
def graph_import(body: dict = Body(...)):
    n_nodes = n_edges = 0
    for n in body.get("nodes", []):
        graph.add_node(n["id"], n.get("label", "Entity"), n.get("name"), **(n.get("props") or {}))
        n_nodes += 1
    errors = []
    for e in body.get("edges", []):
        try:
            graph.add_edge(e["source"], e["target"], e.get("rel", "RELATED_TO").upper(), **(e.get("props") or {}))
            n_edges += 1
        except KeyError:
            errors.append(f"{e.get('source')} -> {e.get('target')}")
    graph.save()
    store.audit("graph.import", f"{n_nodes} nodes, {n_edges} edges")
    return {"nodes": n_nodes, "edges": n_edges, "errors": errors[:20]}


@app.get("/api/graph/export")
def graph_export():
    return JSONResponse({"nodes": list(graph.nodes.values()), "edges": list(graph.edges.values())},
                        headers={"content-disposition": "attachment; filename=itzorix-graph.json"})


@app.post("/api/graph/reseed")
def graph_reseed():
    graph.seed(sim)
    graph.save()
    store.audit("graph.reseed", "")
    return graph.stats()


# ------------------------------------------------------------------ assistant
@app.post("/api/chat")
def chat(body: dict = Body(...)):
    q = (body.get("question") or "").strip()
    if not q:
        raise HTTPException(400, "question required")
    res = assistant.ask(q, body.get("history") or [])
    store.audit("chat.ask", q[:200], actor="assistant-user")
    return res


@app.get("/api/chat/suggestions")
def suggestions():
    return [
        "Which batches had gel oven temp deviation > 5°C and higher defect rates?",
        "Which assets are likely to fail in the next 7 days?",
        "Why are defects rising on BIY-L03?",
        "Are any cameras offline or dropping frames?",
        "Show edge device health at Katunayake",
        "What are the top defects in the last 24 hours?",
        "Root cause for scum on KAT-L02",
        "List open critical alarms",
    ]


@app.post("/api/rag/test")
def rag_test():
    r = assistant.test_provider()
    _llm_status.update(ts=time.time(), result=r)
    return r


# ------------------------------------------------------------------ static UI
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
