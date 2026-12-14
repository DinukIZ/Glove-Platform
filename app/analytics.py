"""Historian queries, KPIs, batch analytics and predictive-maintenance risk scoring."""
from __future__ import annotations

import time

from . import store
from .topology import ACTUATOR_METRICS, CAMERA_METRICS, DEFECT_CLASSES, EDGE_METRICS, PROCESS_PARAMS

DEFECT_NAME = {d["id"]: d["name"] for d in DEFECT_CLASSES}
PARAM = {p["id"]: p for p in PROCESS_PARAMS}


def _since(hours: float) -> int:
    return int(time.time() - hours * 3600)


def line_stats(hours: float = 1.0) -> dict[str, dict]:
    t = _since(hours)
    prod = {r["line"]: r["g"] for r in store.q("SELECT line, SUM(gloves) g FROM production WHERE ts>=? GROUP BY line", (t,))}
    defs = store.q("SELECT line, cls, SUM(count) n, SUM(rejected) r FROM defects WHERE ts>=? GROUP BY line, cls", (t,))
    out: dict[str, dict] = {}
    for lid, g in prod.items():
        out[lid] = {"gloves": g or 0, "defects": 0, "rejected": 0, "by_class": {}}
    for r in defs:
        o = out.setdefault(r["line"], {"gloves": 0, "defects": 0, "rejected": 0, "by_class": {}})
        o["defects"] += r["n"]
        o["rejected"] += r["r"]
        o["by_class"][r["cls"]] = r["n"]
    for o in out.values():
        g = max(o["gloves"], 1)
        o["per1000"] = round(o["defects"] * 1000 / g, 2)
        o["reject_rate"] = round(o["rejected"] * 100 / g, 2)
        o["top_class"] = max(o["by_class"], key=o["by_class"].get) if o["by_class"] else None
    return out


def kpis(sim) -> dict:
    s24 = line_stats(24)
    s1 = line_stats(1)
    g24 = sum(v["gloves"] for v in s24.values())
    d24 = sum(v["defects"] for v in s24.values())
    r24 = sum(v["rejected"] for v in s24.values())
    statuses = [h["status"] for h in sim.latest_health.values()]
    online = sum(1 for s in statuses if s in ("online", "warning", "idle"))
    running = sum(1 for l in sim.state.values() if isinstance(l, dict) and l.get("status") == "running")
    open_alarms = store.q("SELECT severity, COUNT(*) n FROM alarms WHERE ack=0 GROUP BY severity")
    return {
        "lines_total": len(sim.lines), "lines_running": running,
        "gloves_24h": g24, "defects_24h": d24, "rejected_24h": r24,
        "per1000_24h": round(d24 * 1000 / max(g24, 1), 2),
        "per1000_1h": round(sum(v["defects"] for v in s1.values()) * 1000 / max(sum(v["gloves"] for v in s1.values()), 1), 2),
        "reject_rate_24h": round(r24 * 100 / max(g24, 1), 2),
        "devices_total": len(statuses), "devices_online": online,
        "devices_by_status": {s: statuses.count(s) for s in set(statuses)},
        "alarms": {r["severity"]: r["n"] for r in open_alarms},
        "cameras": sum(1 for d in sim.devices.values() if d["type"] == "camera"),
        "edge_devices": sum(1 for d in sim.devices.values() if d["type"] == "edge"),
    }


def defect_trend(hours=24, bucket_min=60, line=None, factory=None) -> list[dict]:
    t = _since(hours)
    b = bucket_min * 60
    where, args = "ts>=?", [t]
    if line:
        where += " AND line=?"; args.append(line)
    if factory:
        where += " AND line LIKE ?"; args.append(factory + "-%")
    g = {r["b"]: r["g"] for r in store.q(f"SELECT (ts/{b})*{b} b, SUM(gloves) g FROM production WHERE {where} GROUP BY b", tuple(args))}
    d = {r["b"]: (r["n"], r["r"]) for r in store.q(f"SELECT (ts/{b})*{b} b, SUM(count) n, SUM(rejected) r FROM defects WHERE {where} GROUP BY b", tuple(args))}
    out = []
    for k in sorted(g):
        n, r = d.get(k, (0, 0))
        out.append({"ts": k, "gloves": g[k], "defects": n, "rejected": r, "per1000": round(n * 1000 / max(g[k], 1), 2)})
    return out


def defects_by_class(hours=24, line=None, factory=None) -> list[dict]:
    where, args = "ts>=?", [_since(hours)]
    if line:
        where += " AND line=?"; args.append(line)
    if factory:
        where += " AND line LIKE ?"; args.append(factory + "-%")
    rows = store.q(f"SELECT cls, ip, SUM(count) n, SUM(rejected) r FROM defects WHERE {where} GROUP BY cls ORDER BY n DESC", tuple(args))
    for r in rows:
        r["name"] = DEFECT_NAME.get(r["cls"], r["cls"])
    return rows


def process_series(line, param, hours=24, bucket_min=15) -> list[dict]:
    b = bucket_min * 60
    return store.q(f"SELECT (ts/{b})*{b} ts, ROUND(AVG(value),3) v FROM process WHERE line=? AND param=? AND ts>=? GROUP BY 1 ORDER BY 1",
                   (line, param, _since(hours)))


def health_series(device, metric, hours=48) -> list[dict]:
    return store.q("SELECT ts, value v FROM health WHERE device=? AND metric=? AND ts>=? ORDER BY ts",
                   (device, metric, _since(hours)))


def batches(line=None, hours=24, param=None) -> list[dict]:
    """Batch = production window of `batch_hours` per line. Includes process deviation stats."""
    cfg = store.load_config()
    bh = int(cfg.get("batch_hours", 2)) * 3600
    t = _since(hours)
    where, args = "ts>=?", [t]
    if line:
        where += " AND line=?"; args.append(line)
    prod = store.q(f"SELECT line, (ts/{bh})*{bh} b, SUM(gloves) g FROM production WHERE {where} GROUP BY line, b", tuple(args))
    defs = {(r["line"], r["b"]): r for r in store.q(
        f"SELECT line, (ts/{bh})*{bh} b, SUM(count) n, SUM(rejected) r FROM defects WHERE {where} GROUP BY line, b", tuple(args))}
    params = [param] if param else list(PARAM)
    procs = {}
    for p in params:
        sp = cfg["process"][p]["setpoint"]
        for r in store.q(f"SELECT line, (ts/{bh})*{bh} b, AVG(value) a, MAX(ABS(value-?)) m FROM process WHERE {where} AND param=? GROUP BY line, b",
                         (sp, *args, p)):
            procs.setdefault((r["line"], r["b"]), {})[p] = {"avg": round(r["a"], 3), "max_dev": round(r["m"], 3)}
    out = []
    for r in prod:
        k = (r["line"], r["b"])
        d = defs.get(k, {"n": 0, "r": 0})
        out.append({"batch": f"{r['line']}-{time.strftime('%m%d-%H', time.localtime(r['b']))}", "line": r["line"],
                    "start": r["b"], "gloves": r["g"], "defects": d["n"], "rejected": d["r"],
                    "per1000": round(d["n"] * 1000 / max(r["g"], 1), 2), "process": procs.get(k, {})})
    out.sort(key=lambda x: (x["start"], x["line"]), reverse=True)
    return out


# ------------------------------------------------------------------ predictive maintenance
RISK_METRICS = {
    "actuator": [("response_ms", 28.0, ACTUATOR_METRICS["response_ms"]), ("current_a", 2.3, ACTUATOR_METRICS["current_a"])],
    "edge": [("gpu_temp", 62.0, EDGE_METRICS["gpu_temp"]), ("inference_ms", 20.0, EDGE_METRICS["inference_ms"]),
             ("disk_used", 45.0, EDGE_METRICS["disk_used"])],
    "camera": [("dropped_pct", 0.25, CAMERA_METRICS["dropped_pct"])],
}
_risk_cache = {"ts": 0, "data": None}


def _slope_per_hour(pts):
    n = len(pts)
    if n < 4:
        return 0.0
    xs = [(p["ts"] - pts[0]["ts"]) / 3600 for p in pts]
    ys = [p["v"] for p in pts]
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0


def asset_risk(sim, force=False) -> list[dict]:
    if not force and _risk_cache["data"] is not None and time.time() - _risk_cache["ts"] < 60:
        return _risk_cache["data"]
    t = _since(24)
    out = []
    rows = store.q("SELECT device, metric, ts, value v FROM health WHERE ts>=? AND metric IN "
                   "('response_ms','current_a','gpu_temp','inference_ms','disk_used','dropped_pct') ORDER BY ts", (t,))
    series: dict = {}
    for r in rows:
        series.setdefault((r["device"], r["metric"]), []).append(r)
    for did, dev in sim.devices.items():
        specs = RISK_METRICS.get(dev["type"])
        if not specs:
            continue
        live = sim.latest_health.get(did, {})
        if live.get("status") == "offline":
            out.append({"device": did, "name": dev["name"], "type": dev["type"], "line": dev.get("line"),
                        "metric": "connectivity", "value": None, "slope_h": 0, "rul_h": 0, "score": 0,
                        "risk": "critical", "driver": "Device offline — no heartbeat",
                        "action": "Check cable/PoE switch port and camera power; restart acquisition service"})
            continue
        best = None
        for metric, base, spec in specs:
            pts = series.get((did, metric), [])
            cur = live.get("metrics", {}).get(metric, pts[-1]["v"] if pts else None)
            if cur is None:
                continue
            slope = _slope_per_hour(pts)
            crit = spec["crit"]
            frac = max(0.0, min(1.0, (cur - base) / (crit - base)))
            rul = (crit - cur) / slope if slope > 1e-4 and cur < crit else (0 if cur >= crit else None)
            score = 100 * (1 - frac)
            if rul is not None:
                score = min(score, 100 * min(1.0, rul / (24 * 30)))
            cand = {"metric": metric, "value": cur, "slope_h": round(slope, 4), "rul_h": None if rul is None else round(rul, 1),
                    "score": round(score, 1), "warn": spec["warn"], "crit": crit}
            if best is None or cand["score"] < best["score"]:
                best = cand
        if best is None:
            continue
        rul = best["rul_h"]
        if best["value"] >= best["crit"] or (rul is not None and rul < 48):
            risk = "critical"
        elif rul is not None and rul < 24 * 7:
            risk = "high"
        elif best["value"] >= best["warn"] or (rul is not None and rul < 24 * 30):
            risk = "medium"
        else:
            risk = "low"
        out.append({"device": did, "name": dev["name"], "type": dev["type"], "line": dev.get("line"), **best,
                    "risk": risk, "driver": _driver(dev["type"], best), "action": _action(dev["type"], best["metric"])})
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    out.sort(key=lambda r: (order[r["risk"]], r["score"]))
    _risk_cache.update(ts=time.time(), data=out)
    return out


def _driver(t, b):
    trend = f"rising {b['slope_h']:+.3f}/h" if b["slope_h"] > 1e-3 else "stable"
    rul = "" if not b.get("rul_h") else (", under 1 h to limit" if b["rul_h"] < 1 else f", est. {b['rul_h']:.0f} h to limit")
    return f"{b['metric']} = {b['value']} (warn {b['warn']}, limit {b['crit']}), {trend}{rul}"


def _action(t, metric):
    return {
        ("actuator", "response_ms"): "Inspect servo drive & actuator linkage; lubricate/replace; verify reject timing sync",
        ("actuator", "current_a"): "Check for mechanical binding; inspect servo motor bearings",
        ("edge", "gpu_temp"): "Clean enclosure fan/heat sink filters; check enclosure ambient; verify Jetson power mode",
        ("edge", "inference_ms"): "Check thermal throttling; reduce concurrent streams; redeploy TensorRT engine",
        ("edge", "disk_used"): "Rotate image logs; confirm historian upload; raise retention cleanup",
        ("camera", "dropped_pct"): "Check GigE cable/switch port, packet size & heat sink; re-seat connectors",
    }.get((t, metric), "Schedule inspection")


def line_quality_risk(sim) -> list[dict]:
    """Predictive quality: lines where process deviation is driving defects up."""
    cfg = store.load_config()["process"]
    s1, s24 = line_stats(1), line_stats(24)
    out = []
    for lid, proc in sim.latest_process.items():
        devs = []
        for pid, p in PARAM.items():
            d = proc[pid] - cfg[pid]["setpoint"]
            ratio = abs(d) / cfg[pid]["tolerance"]
            if ratio > 0.6:
                devs.append({"param": pid, "name": p["name"], "value": proc[pid], "dev": round(d, 3), "ratio": round(ratio, 2), "unit": p["unit"]})
        a, b = s1.get(lid, {}).get("per1000", 0), s24.get(lid, {}).get("per1000", 0)
        if devs or a > 20:
            out.append({"line": lid, "per1000_1h": a, "per1000_24h": b, "deviations": sorted(devs, key=lambda x: -x["ratio"]),
                        "top_class": s1.get(lid, {}).get("top_class")})
    out.sort(key=lambda r: -r["per1000_1h"])
    return out
