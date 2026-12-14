"""Data simulator + in-memory live state.

Stands in for the edge devices, cameras, PLCs and manual/SCADA process entry until the real
integrations are wired. Replace `Simulator.tick()` inputs with MQTT/OPC-UA/REST ingest later;
everything downstream (historian, health, RAG, graph) reads the same tables.

Built-in scenarios (so the dashboards and the assistant have something real to find):
  * BIY-L03  gel oven drifting hot (+7..9 °C)      -> finger & stripping damage rise
  * KAT-L02  latex dip tank pH falling (~9.75)     -> scum & dirt rise
  * AWI-L02  former chain speed running high       -> bead damage rise
  * AWI-L06-B-ACT2  servo actuator wear            -> response time trending to failure
  * BIY-L05-A-IP2-C3  camera dropping frames
  * KAT-L04-A-EDGE  Jetson running hot, inference latency up
  * KAT-L01-B-IP1-C2  camera offline (last 30 min)
  * BIY-L07  in planned maintenance
"""
from __future__ import annotations

import collections
import math
import random
import threading
import time

from . import store
from .topology import (ACTUATOR_METRICS, CAMERA_METRICS, DEFECT_CLASSES, EDGE_METRICS, PLC_METRICS,
                       PROCESS_PARAMS, build_topology)

GLOVES_PER_UNIT_MIN = 300  # ~18,000 gloves / hour per glove line
BASE_DEFECT_PER_1000 = {"stripping_damage": 3.0, "bead_damage": 2.0, "oil_marks": 1.5, "dirt": 2.5,
                        "finger_damage": 2.0, "scum": 1.5, "holes": 1.0}
CORRELATION = {  # process parameter -> defect classes it drives, gain
    "gel_oven_temp": {"finger_damage": 1.4, "stripping_damage": 0.9},
    "curing_oven_temp": {"holes": 0.8, "stripping_damage": 0.5},
    "dip_tank_ph": {"scum": 1.3, "dirt": 0.9},
    "latex_tank_temp": {"holes": 0.6},
    "coagulant_conc": {"holes": 0.7, "scum": 0.5},
    "conveyor_speed": {"bead_damage": 1.2},
}
BACKFILL_HOURS = 48


def _h(ts: float, t0: float) -> float:
    return (ts - t0) / 3600.0


class Simulator:
    def __init__(self):
        self.topo = build_topology()
        self.lines = {l["id"]: l for l in self.topo["lines"]}
        self.units = {u["id"]: u for u in self.topo["units"]}
        self.devices = {d["id"]: d for d in self.topo["devices"]}
        self.rng = random.Random(42)
        self.latest_process: dict[str, dict] = {}
        self.latest_health: dict[str, dict] = {}
        self.events = collections.deque(maxlen=400)
        self.started = time.time()
        self.last_tick = 0.0
        self.ticks = 0
        self._stop = threading.Event()
        self._minute_acc: dict = {}
        self._last_flush_min = None
        self._last_health_flush = 0.0
        self._alarm_open: dict[str, int] = {}
        self._offset: dict[str, float] = {}
        for d in self.devices:
            self._offset[d] = self.rng.random()
        self.t0 = float(store.meta_get("t0") or 0)
        if not self.t0:
            self.t0 = time.time()
            store.meta_set("t0", str(self.t0))
        for line in store.load_json("custom_lines.json", []):
            self._register_line(line)
        self.state = store.load_state()
        self._ensure_state()

    # ------------------------------------------------------------------ state
    def _ensure_state(self):
        changed = False
        for lid in self.lines:
            if lid not in self.state:
                self.state[lid] = {"status": "running", "mode": "inspect_reject", "notes": [], "product": self.lines[lid]["product"]}
                changed = True
        if self.state.get("BIY-L07", {}).get("_seeded") is None:
            self.state["BIY-L07"].update({"status": "maintenance", "_seeded": True})
            self.state["BIY-L07"]["notes"].append({"ts": int(time.time()), "text": "Planned former cleaning & chain inspection"})
            changed = True
        if changed:
            store.save_state(self.state)

    def _register_line(self, line: dict) -> list[dict]:
        lid, fid = line["id"], line["factory"]
        self.lines[lid] = line
        new_devices = [{"id": f"{lid}-HMI", "type": "hmi", "line": lid, "unit": None, "model": "HMI panel",
                        "name": f"{lid} HMI", "factory": fid}]
        for u in (["A"] if line["former"] == "single" else ["A", "B"]):
            uid = f"{lid}-{u}"
            self.units[uid] = {"id": uid, "line": lid, "factory": fid, "side": u}
            base = {"line": lid, "unit": uid, "factory": fid}
            new_devices.append({"id": f"{uid}-EDGE", "type": "edge", "model": "NVIDIA Jetson AGX Orin 64GB", "name": f"Edge {uid}", **base})
            new_devices.append({"id": f"{uid}-PLC", "type": "plc", "model": "Omron PLC", "name": f"PLC {uid}", **base})
            for c in range(1, 3):
                new_devices.append({"id": f"{uid}-IP1-C{c}", "type": "camera", "ip": "IP1", "model": "Basler ace 2", "name": f"Cam {uid} IP1-{c}", **base})
            for c in range(1, 5):
                new_devices.append({"id": f"{uid}-IP2-C{c}", "type": "camera", "ip": "IP2", "model": "Basler ace 2", "name": f"Cam {uid} IP2-{c}", **base})
            for a in range(1, 5):
                new_devices.append({"id": f"{uid}-ACT{a}", "type": "actuator", "model": "Mitsubishi servo + rejection actuator", "name": f"Reject actuator {uid}-{a}", **base})
        for d in new_devices:
            self.devices[d["id"]] = d
            self._offset.setdefault(d["id"], self.rng.random())
        return new_devices

    def add_line(self, line: dict):
        """Register a new line (from Line Management) with its units and devices, and persist it."""
        devs = self._register_line(line)
        self.state[line["id"]] = {"status": "stopped", "mode": "inspect_only", "notes": [], "product": line.get("product", "")}
        custom = store.load_json("custom_lines.json", [])
        custom.append(line)
        store.save_json("custom_lines.json", custom)
        store.save_state(self.state)
        return devs

    def units_of(self, lid):
        return [u for u in self.units.values() if u["line"] == lid]

    # ------------------------------------------------------------------ models
    def process_value(self, lid: str, pid: str, ts: float, noise=True) -> float:
        p = next(p for p in PROCESS_PARAMS if p["id"] == pid)
        sp = store.load_config()["process"].get(pid, {}).get("setpoint", p["setpoint"])
        h = _h(ts, self.t0)
        seed = (hash(lid + pid) % 1000) / 1000.0
        v = sp + p["noise"] * 0.8 * math.sin(ts / 1800.0 + seed * 6.28)
        # scenarios
        if lid == "BIY-L03" and pid == "gel_oven_temp":
            ramp = min(1.0, max(0.0, (h + 6) / 3.0))  # starts 6h before t0, ramps over 3h
            v += ramp * (7.5 + 1.5 * math.sin(ts / 900))
        if lid == "KAT-L02" and pid == "dip_tank_ph":
            ramp = min(1.0, max(0.0, (h + 4) / 2.0))
            v -= ramp * 0.45
        if lid == "AWI-L02" and pid == "conveyor_speed":
            v += 2.6 * max(0.0, math.sin(ts / 5400.0))  # intermittent overspeed
        if lid == "AWI-L05" and pid == "curing_oven_temp" and -30 < h < -18:
            v += 8.0  # historical excursion yesterday
        if noise:
            v += self.rng.gauss(0, p["noise"] * 0.5)
        return round(v, 3)

    def defect_rates(self, lid: str, proc: dict) -> dict:
        cfg = store.load_config()["process"]
        mult = {c: 1.0 for c in BASE_DEFECT_PER_1000}
        for pid, drives in CORRELATION.items():
            dev = abs(proc[pid] - cfg[pid]["setpoint"]) / max(cfg[pid]["tolerance"], 1e-6)
            excess = max(0.0, dev - 0.6)
            for cls, gain in drives.items():
                mult[cls] += gain * excess * 1.6
        return {c: BASE_DEFECT_PER_1000[c] * mult[c] for c in mult}

    def health_values(self, dev: dict, ts: float) -> dict:
        h = _h(ts, self.t0)
        o = self._offset.get(dev["id"], 0.5)
        r = self.rng
        did = dev["id"]
        t = dev["type"]
        line_state = self.state.get(dev.get("line") or "", {}).get("status", "running")
        idle = line_state != "running"
        if t == "edge":
            temp = 58 + 8 * o + r.gauss(0, 1.2) - (10 if idle else 0)
            util = (8 if idle else 62 + 15 * o) + r.gauss(0, 3)
            inf = 18 + 6 * o + r.gauss(0, 1)
            if did == "KAT-L04-A-EDGE":
                temp += min(22, max(0, (h + 10) * 1.6))
                inf += max(0, temp - 80) * 1.8
            return {"gpu_temp": round(temp, 1), "gpu_util": round(min(100, max(0, util)), 1),
                    "mem_used": round(48 + 20 * o + r.gauss(0, 2), 1), "inference_ms": round(inf, 1),
                    "disk_used": round(min(99, 35 + 30 * o + max(0, h + BACKFILL_HOURS) * 0.05), 1)}
        if t == "camera":
            fps = (0 if idle else 60 - 2 * o) + r.gauss(0, 0.6)
            drop = max(0, 0.15 + 0.2 * o + r.gauss(0, 0.05))
            if did == "BIY-L05-A-IP2-C3":
                drop += min(4.5, max(0, (h + 8) * 0.35))
                fps -= drop * 4
            vals = {"fps": round(max(0, fps), 1), "dropped_pct": round(drop, 2),
                    "sensor_temp": round(44 + 8 * o + r.gauss(0, 0.8), 1)}
            if did == "KAT-L01-B-IP1-C2" and h > -0.5:
                vals = {"fps": 0.0, "dropped_pct": 100.0, "sensor_temp": 0.0, "_offline": True}
            return vals
        if t == "actuator":
            wear = 0.004 + 0.02 * o
            resp = 26 + 6 * o + wear * (h + BACKFILL_HOURS) + r.gauss(0, 0.8)
            cur = 2.2 + 0.4 * o + r.gauss(0, 0.05)
            if did == "AWI-L06-B-ACT2":
                resp += max(0, (h + 72)) * 0.22
                cur += max(0, (h + 72)) * 0.009
            return {"response_ms": round(min(80, resp), 2), "current_a": round(min(5, cur), 3)}
        if t == "plc":
            return {"scan_ms": round(6 + 2 * o + r.gauss(0, 0.4), 2)}
        return {}

    @staticmethod
    def status_from(dev_type: str, vals: dict) -> str:
        if vals.get("_offline"):
            return "offline"
        spec = {"edge": EDGE_METRICS, "camera": CAMERA_METRICS, "actuator": ACTUATOR_METRICS, "plc": PLC_METRICS}.get(dev_type, {})
        worst = "online"
        for m, s in spec.items():
            v = vals.get(m)
            if v is None:
                continue
            if ("crit" in s and v >= s["crit"]) or ("crit_low" in s and v <= s["crit_low"] and v > 0):
                return "critical"
            if ("warn" in s and v >= s["warn"]) or ("warn_low" in s and v <= s["warn_low"] and v > 0):
                worst = "warning"
        return worst

    # ------------------------------------------------------------------ backfill
    def backfill(self):
        if store.meta_get("backfilled"):
            return
        now = time.time()
        start = now - BACKFILL_HOURS * 3600
        cfg = store.load_config()
        proc_rows, prod_rows, def_rows, health_rows = [], [], [], []
        step = 300
        ts = start
        while ts < now:
            its = int(ts)
            for lid, line in self.lines.items():
                proc = {p["id"]: self.process_value(lid, p["id"], ts) for p in PROCESS_PARAMS}
                for pid, v in proc.items():
                    proc_rows.append((its, lid, pid, v))
                if lid == "BIY-L07" and ts > now - 5 * 3600:
                    continue  # maintenance window
                rates = self.defect_rates(lid, proc)
                for u in self.units_of(lid):
                    gloves = int(GLOVES_PER_UNIT_MIN * 5 * (0.95 + 0.1 * self.rng.random()))
                    prod_rows.append((its, lid, u["id"], gloves))
                    for cls, per1000 in rates.items():
                        n = self._poisson(gloves * per1000 / 1000.0)
                        if n:
                            ip = next(d["ip"] for d in DEFECT_CLASSES if d["id"] == cls)
                            rej = max(0, n - self._poisson(n * 0.012)) if cfg["inspection"]["defects"][cls]["reject"] else 0
                            def_rows.append((its, lid, u["id"], ip, cls, n, rej))
            if its % 900 < step:
                for d in self.devices.values():
                    for m, v in self.health_values(d, ts).items():
                        if not m.startswith("_"):
                            health_rows.append((its, d["id"], m, v))
            ts += step
        store.exec_many("INSERT INTO process VALUES(?,?,?,?)", proc_rows)
        store.exec_many("INSERT INTO production VALUES(?,?,?,?)", prod_rows)
        store.exec_many("INSERT INTO defects VALUES(?,?,?,?,?,?,?)", def_rows)
        store.exec_many("INSERT INTO health VALUES(?,?,?,?)", health_rows)
        store.execute("INSERT INTO alarms(ts,severity,source,kind,message) VALUES(?,?,?,?,?)",
                      (int(now - 26 * 3600), "warning", "AWI-L05", "process",
                       "Curing oven temperature excursion +8 °C (resolved)"))
        store.meta_set("backfilled", "1")

    def _poisson(self, lam: float) -> int:
        if lam <= 0:
            return 0
        if lam > 30:
            return max(0, int(round(self.rng.gauss(lam, math.sqrt(lam)))))
        L, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= self.rng.random()
            if p <= L:
                return k
            k += 1

    # ------------------------------------------------------------------ live loop
    def tick(self):
        now = time.time()
        dt = now - self.last_tick if self.last_tick else 5.0
        dt = min(dt, 30)
        self.last_tick = now
        self.ticks += 1
        cfg = store.load_config()
        minute = int(now // 60) * 60
        acc = self._minute_acc
        for lid in self.lines:
            proc = {p["id"]: self.process_value(lid, p["id"], now) for p in PROCESS_PARAMS}
            self.latest_process[lid] = {"ts": int(now), **proc}
            for pid, v in proc.items():
                acc.setdefault(("p", lid, pid), []).append(v)
            st = self.state.get(lid, {})
            if st.get("status") != "running":
                continue
            rates = self.defect_rates(lid, proc)
            for u in self.units_of(lid):
                gloves = int(GLOVES_PER_UNIT_MIN * dt / 60 * (0.95 + 0.1 * self.rng.random()))
                acc[("g", lid, u["id"])] = acc.get(("g", lid, u["id"]), 0) + gloves
                for cls, per1000 in rates.items():
                    dcfg = cfg["inspection"]["defects"][cls]
                    if not dcfg["enabled"]:
                        continue
                    n = self._poisson(gloves * per1000 / 1000.0)
                    if not n:
                        continue
                    ip = next(d["ip"] for d in DEFECT_CLASSES if d["id"] == cls)
                    rej = max(0, n - self._poisson(n * 0.012)) if (dcfg["reject"] and st.get("mode") == "inspect_reject") else 0
                    k = ("d", lid, u["id"], ip, cls)
                    a = acc.get(k, [0, 0])
                    acc[k] = [a[0] + n, a[1] + rej]
                    if self.rng.random() < 0.25:
                        cams = [d for d in self.devices.values() if d.get("unit") == u["id"] and d["type"] == "camera" and d.get("ip") == ip]
                        cam = self.rng.choice(cams)["id"] if cams else None
                        conf = round(max(dcfg["confidence"], min(0.999, self.rng.gauss(0.93, 0.04))), 3)
                        self.events.appendleft({"ts": int(now), "line": lid, "unit": u["id"], "ip": ip, "camera": cam,
                                                "cls": cls, "confidence": conf, "rejected": bool(rej),
                                                "glove": f"G{int(now*10)%10**8:08d}"})
        # device health (live, in memory)
        for d in self.devices.values():
            vals = self.health_values(d, now)
            line_running = self.state.get(d.get("line") or "", {}).get("status", "running") == "running"
            if not line_running and d["type"] == "camera" and not vals.get("_offline"):
                status = self.status_from(d["type"], {k: v for k, v in vals.items() if k != "fps"})
                status = "idle" if status == "online" else status
            else:
                status = self.status_from(d["type"], vals)
                if not line_running and d["type"] == "edge" and status == "online":
                    status = "idle"
            self.latest_health[d["id"]] = {"ts": int(now), "status": status,
                                           "metrics": {k: v for k, v in vals.items() if not k.startswith("_")}}
        self._check_alarms(cfg)
        # flush minute aggregates
        if self._last_flush_min is None:
            self._last_flush_min = minute
        if minute > self._last_flush_min:
            self._flush(self._last_flush_min)
            self._last_flush_min = minute
        if now - self._last_health_flush > 300:
            rows = [(int(now), did, m, v) for did, h in self.latest_health.items() for m, v in h["metrics"].items()]
            store.exec_many("INSERT INTO health VALUES(?,?,?,?)", rows)
            self._last_health_flush = now
            self._prune(now)

    def _flush(self, ts):
        acc, self._minute_acc = self._minute_acc, {}
        pr, gr, dr = [], [], []
        for k, v in acc.items():
            if k[0] == "p":
                pr.append((ts, k[1], k[2], round(sum(v) / len(v), 3)))
            elif k[0] == "g":
                gr.append((ts, k[1], k[2], v))
            elif k[0] == "d":
                dr.append((ts, k[1], k[2], k[3], k[4], v[0], v[1]))
        store.exec_many("INSERT INTO process VALUES(?,?,?,?)", pr)
        store.exec_many("INSERT INTO production VALUES(?,?,?,?)", gr)
        store.exec_many("INSERT INTO defects VALUES(?,?,?,?,?,?,?)", dr)

    def _prune(self, now):
        cutoff = int(now - 7 * 86400)
        for t in ("process", "production", "defects", "health"):
            store.execute(f"DELETE FROM {t} WHERE ts < ?", (cutoff,))

    def _alarm(self, key, severity, source, kind, message):
        if key in self._alarm_open:
            return
        open_ = store.q("SELECT id FROM alarms WHERE source=? AND kind=? AND ack=0", (source, kind))
        if open_:
            self._alarm_open[key] = open_[0]["id"]
            return
        self._alarm_open[key] = store.execute(
            "INSERT INTO alarms(ts,severity,source,kind,message) VALUES(?,?,?,?,?)",
            (int(time.time()), severity, source, kind, message))

    def _check_alarms(self, cfg):
        for did, h in self.latest_health.items():
            if h["status"] in ("critical", "offline", "warning"):
                d = self.devices[did]
                sev = "critical" if h["status"] in ("critical", "offline") else "warning"
                m = ", ".join(f"{k}={v}" for k, v in h["metrics"].items())
                self._alarm(f"dev:{did}", sev, did, "device", f"{d['name']} {h['status']} ({m})")
        pcfg = cfg["process"]
        for lid, proc in self.latest_process.items():
            for p in PROCESS_PARAMS:
                dev = proc[p["id"]] - pcfg[p["id"]]["setpoint"]
                if abs(dev) > pcfg[p["id"]]["tolerance"]:
                    self._alarm(f"proc:{lid}:{p['id']}", "warning", lid, "process",
                                f"{p['name']} {proc[p['id']]:.2f} {p['unit']} deviates {dev:+.2f} from setpoint")

    def run_forever(self):
        while not self._stop.is_set():
            try:
                if store.load_config()["simulator"]["enabled"]:
                    self.tick()
            except Exception as e:  # keep the loop alive
                print("[simulator] tick error:", e)
            self._stop.wait(store.load_config()["simulator"].get("tick_seconds", 5))

    def stop(self):
        self._stop.set()
