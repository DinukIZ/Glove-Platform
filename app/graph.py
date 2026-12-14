"""Embedded property graph (manufacturing ontology) persisted to data/graph.json.

Node:  {"id", "label", "name", "props": {...}}
Edge:  {"id", "source", "target", "rel", "props": {...}}

The seed follows the ontology in proposal §4.4: factories → lines → glove-line units →
inspection points → cameras; units → edge devices, PLCs, rejection actuators; lines → process
parameters (instances of parameter types) that INFLUENCE defect classes, which are MITIGATED_BY
corrective actions. Swap this module for a Neo4j driver later — the API surface stays the same.
"""
from __future__ import annotations

import json
import threading
import time
import uuid

from . import store
from .simulator import CORRELATION
from .topology import DEFECT_CLASSES, PROCESS_PARAMS

GRAPH_PATH = store.DATA_DIR / "graph.json"
_lock = threading.RLock()

CORRECTIVE_ACTIONS = [
    ("ca_gel_oven", "Recalibrate gel oven zone controllers; verify burner/thermocouple", ["finger_damage", "stripping_damage"]),
    ("ca_ph", "Adjust latex compound pH (ammonia/KOH dosing); re-test tank", ["scum", "dirt"]),
    ("ca_strip", "Inspect stripping station air nozzles & timing", ["stripping_damage"]),
    ("ca_bead", "Adjust bead-rolling brushes & chain speed", ["bead_damage"]),
    ("ca_former", "Clean/replace damaged formers; check former acid wash", ["finger_damage", "holes"]),
    ("ca_oil", "Check chain lubrication drip points & drip trays", ["oil_marks"]),
    ("ca_coag", "Correct coagulant concentration & filtration", ["holes", "scum"]),
    ("ca_env", "Improve housekeeping & enclosure air filtration", ["dirt"]),
]


class Graph:
    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.edges: dict[str, dict] = {}
        self.updated = time.time()

    # ------------------------------------------------------------ persistence
    def load(self, sim) -> None:
        with _lock:
            if GRAPH_PATH.exists():
                try:
                    data = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
                    self.nodes = {n["id"]: n for n in data["nodes"]}
                    self.edges = {e["id"]: e for e in data["edges"]}
                    return
                except Exception as e:
                    print("[graph] could not read graph.json, reseeding:", e)
            self.seed(sim)
            self.save()

    def save(self) -> None:
        with _lock:
            self.updated = time.time()
            GRAPH_PATH.write_text(json.dumps({"nodes": list(self.nodes.values()), "edges": list(self.edges.values())},
                                             indent=2, ensure_ascii=False), encoding="utf-8")

    # ------------------------------------------------------------ mutation
    def add_node(self, id: str, label: str, name: str | None = None, save=False, **props) -> dict:
        with _lock:
            n = self.nodes.get(id) or {"id": id, "label": label, "name": name or id, "props": {}}
            n["label"], n["name"] = label, name or n.get("name") or id
            n["props"].update({k: v for k, v in props.items() if v is not None})
            self.nodes[id] = n
            if save:
                self.save()
            return n

    def add_edge(self, source: str, target: str, rel: str, save=False, **props) -> dict:
        with _lock:
            if source not in self.nodes or target not in self.nodes:
                raise KeyError("source or target node does not exist")
            eid = f"{source}|{rel}|{target}"
            e = {"id": eid, "source": source, "target": target, "rel": rel, "props": props}
            self.edges[eid] = e
            if save:
                self.save()
            return e

    def delete_node(self, id: str) -> None:
        with _lock:
            self.nodes.pop(id, None)
            for eid in [k for k, e in self.edges.items() if e["source"] == id or e["target"] == id]:
                self.edges.pop(eid)
            self.save()

    def delete_edge(self, eid: str) -> None:
        with _lock:
            self.edges.pop(eid, None)
            self.save()

    # ------------------------------------------------------------ query
    def neighbors(self, id: str) -> list[tuple[dict, dict]]:
        out = []
        for e in self.edges.values():
            if e["source"] == id and e["target"] in self.nodes:
                out.append((e, self.nodes[e["target"]]))
            elif e["target"] == id and e["source"] in self.nodes:
                out.append((e, self.nodes[e["source"]]))
        return out

    def subgraph(self, focus: list[str] | None = None, depth: int = 1, labels: set[str] | None = None,
                 factory: str | None = None, limit: int = 900) -> dict:
        with _lock:
            if focus:
                keep = set(f for f in focus if f in self.nodes)
                frontier = set(keep)
                for _ in range(max(0, depth)):
                    nxt = set()
                    for e in self.edges.values():
                        if e["source"] in frontier:
                            nxt.add(e["target"])
                        if e["target"] in frontier:
                            nxt.add(e["source"])
                    nxt -= keep
                    if labels:
                        nxt = {n for n in nxt if self.nodes.get(n, {}).get("label") in labels}
                    keep |= nxt
                    frontier = nxt
            else:
                keep = {nid for nid, n in self.nodes.items() if (not labels or n["label"] in labels)
                        and (not factory or n["props"].get("factory") in (factory, None) or nid == factory)}
                if factory:
                    keep = {k for k in keep if self.nodes[k]["props"].get("factory") == factory or self.nodes[k]["label"] in ("DefectClass", "ParameterType", "CorrectiveAction", "Product") or k == factory}
            keep = set(list(keep)[:limit])
            nodes = [self.nodes[k] for k in keep if k in self.nodes]
            edges = [e for e in self.edges.values() if e["source"] in keep and e["target"] in keep]
            return {"nodes": nodes, "edges": edges}

    def stats(self) -> dict:
        labels: dict[str, int] = {}
        for n in self.nodes.values():
            labels[n["label"]] = labels.get(n["label"], 0) + 1
        rels: dict[str, int] = {}
        for e in self.edges.values():
            rels[e["rel"]] = rels.get(e["rel"], 0) + 1
        return {"nodes": len(self.nodes), "edges": len(self.edges), "labels": labels, "rels": rels, "updated": self.updated}

    def search(self, text: str, limit=20) -> list[dict]:
        t = text.lower()
        return [n for n in self.nodes.values() if t in n["id"].lower() or t in n["name"].lower()][:limit]

    def describe(self, id: str) -> str:
        """Natural-language fact sheet for a node (used as a RAG document)."""
        n = self.nodes.get(id)
        if not n:
            return ""
        props = ", ".join(f"{k}: {v}" for k, v in n["props"].items() if not str(k).startswith("_"))
        parts = [f"{n['label']} {n['name']} (id {n['id']}). {props}".strip()]
        rel_lines = []
        for e, m in self.neighbors(id)[:40]:
            if e["source"] == id:
                rel_lines.append(f"{n['id']} {e['rel']} {m['label']} {m['id']}")
            else:
                rel_lines.append(f"{m['label']} {m['id']} {e['rel']} {n['id']}")
        if rel_lines:
            parts.append("Relationships: " + "; ".join(rel_lines) + ".")
        return " ".join(parts)

    # ------------------------------------------------------------ seed
    def seed(self, sim) -> None:
        self.nodes, self.edges = {}, {}
        self.add_node("PLATFORM", "Platform", "itZorix Industrial AI Platform", customer="Demo Glove Co.")
        for pr in ("Nitrile examination glove", "Latex examination glove"):
            self.add_node("PROD-" + pr.split()[0].upper(), "Product", pr)
        for pt in PROCESS_PARAMS:
            self.add_node("PT-" + pt["id"], "ParameterType", pt["name"], unit=pt["unit"], setpoint=pt["setpoint"], tolerance=pt["tolerance"])
        for d in DEFECT_CLASSES:
            self.add_node("DC-" + d["id"], "DefectClass", d["name"], category=d["category"], area=d["area"],
                          visibility=d["visibility"], description=d["desc"])
        for pid, drives in CORRELATION.items():
            for cls, gain in drives.items():
                self.add_edge("PT-" + pid, "DC-" + cls, "INFLUENCES", gain=gain)
        for cid, text, classes in CORRECTIVE_ACTIONS:
            self.add_node("CA-" + cid, "CorrectiveAction", text)
            for c in classes:
                self.add_edge("DC-" + c, "CA-" + cid, "MITIGATED_BY")
        for f in sim.topo["factories"]:
            self.add_node(f["id"], "Factory", f["name"], single_former_lines=f["single"], double_former_lines=f["double"], factory=f["id"])
            self.add_edge("PLATFORM", f["id"], "DEPLOYED_AT")
        for l in sim.lines.values():
            self._seed_line(l, sim)

    def _seed_line(self, l: dict, sim) -> None:
        lid = l["id"]
        self.add_node(lid, "Line", l["name"], factory=l["factory"], former=l["former"] + " former", product=l.get("product"))
        self.add_edge(l["factory"], lid, "HAS_LINE")
        prod = "PROD-" + (l.get("product") or "Nitrile").split()[0].upper()
        if prod in self.nodes:
            self.add_edge(lid, prod, "PRODUCES")
        for pt in PROCESS_PARAMS:
            pid = f"{lid}:{pt['id']}"
            self.add_node(pid, "ProcessParameter", f"{lid} {pt['name']}", factory=l["factory"], line=lid, unit=pt["unit"])
            self.add_edge(lid, pid, "HAS_PARAMETER")
            self.add_edge(pid, "PT-" + pt["id"], "INSTANCE_OF")
        for d in sim.devices.values():
            if d.get("line") != lid:
                continue
            label = {"edge": "EdgeDevice", "camera": "Camera", "plc": "PLC", "actuator": "RejectActuator", "hmi": "HMI"}[d["type"]]
            self.add_node(d["id"], label, d["name"], factory=l["factory"], line=lid, unit=d.get("unit"), model=d["model"])
        for u in sim.units_of(lid):
            uid = u["id"]
            self.add_node(uid, "GloveLine", f"{lid} glove line {u['side']}", factory=l["factory"], line=lid)
            self.add_edge(lid, uid, "HAS_GLOVE_LINE")
            self.add_edge(uid, f"{uid}-EDGE", "PROCESSED_BY")
            self.add_edge(uid, f"{uid}-PLC", "CONTROLLED_BY")
            for ip, floor, stage in (("IP1", "Upper floor", "Pre-stripping"), ("IP2", "Ground floor", "Post-stripping")):
                ipid = f"{uid}-{ip}"
                self.add_node(ipid, "InspectionPoint", f"{uid} {ip} {stage}", factory=l["factory"], line=lid, floor=floor, stage=stage)
                self.add_edge(uid, ipid, "HAS_INSPECTION_POINT")
                for dc in DEFECT_CLASSES:
                    if dc["ip"] == ip:
                        self.add_edge(ipid, "DC-" + dc["id"], "DETECTS")
            for d in sim.devices.values():
                if d.get("unit") != uid:
                    continue
                if d["type"] == "camera":
                    self.add_edge(f"{uid}-{d['ip']}", d["id"], "HAS_CAMERA")
                    self.add_edge(d["id"], f"{uid}-EDGE", "STREAMS_TO")
                elif d["type"] == "actuator":
                    self.add_edge(uid, d["id"], "HAS_ACTUATOR")
                    self.add_edge(f"{uid}-PLC", d["id"], "DRIVES")
        self.add_edge(lid, f"{lid}-HMI", "HAS_HMI")
        mplc = f"{l['factory']}-MPLC"
        if mplc in sim.devices:
            self.add_node(mplc, "PLC", sim.devices[mplc]["name"], factory=l["factory"], model="Omron PLC (master)")
            self.add_edge(l["factory"], mplc, "HAS_MASTER_PLC")

    def add_line(self, line: dict, sim) -> None:
        with _lock:
            self._seed_line(line, sim)
            self.save()


def new_id(prefix="N") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"
