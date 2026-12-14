"""Persistence: SQLite historian + JSON config/state files under ./data."""
from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from .topology import DEFECT_CLASSES, PROCESS_PARAMS

DATA_DIR = Path(os.environ.get("ITZORIX_DATA", Path(__file__).resolve().parent.parent / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "historian.db"
CONFIG_PATH = DATA_DIR / "config.json"
STATE_PATH = DATA_DIR / "line_state.json"

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS process (ts INTEGER, line TEXT, param TEXT, value REAL);
CREATE INDEX IF NOT EXISTS ix_process ON process(line, param, ts);
CREATE TABLE IF NOT EXISTS production (ts INTEGER, line TEXT, unit TEXT, gloves INTEGER);
CREATE INDEX IF NOT EXISTS ix_prod ON production(line, ts);
CREATE TABLE IF NOT EXISTS defects (ts INTEGER, line TEXT, unit TEXT, ip TEXT, cls TEXT, count INTEGER, rejected INTEGER);
CREATE INDEX IF NOT EXISTS ix_def ON defects(line, ts);
CREATE TABLE IF NOT EXISTS health (ts INTEGER, device TEXT, metric TEXT, value REAL);
CREATE INDEX IF NOT EXISTS ix_health ON health(device, metric, ts);
CREATE TABLE IF NOT EXISTS alarms (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, severity TEXT,
    source TEXT, kind TEXT, message TEXT, ack INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS audit (ts INTEGER, actor TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


_con: sqlite3.Connection | None = None


def db() -> sqlite3.Connection:
    global _con
    if _con is None:
        _con = connect()
        _con.executescript(SCHEMA)
    return _con


def q(sql: str, args: tuple = ()) -> list[dict]:
    with _lock:
        return [dict(r) for r in db().execute(sql, args).fetchall()]


def exec_many(sql: str, rows: list[tuple]) -> None:
    if not rows:
        return
    with _lock:
        db().executemany(sql, rows)
        db().commit()


def execute(sql: str, args: tuple = ()) -> int:
    with _lock:
        cur = db().execute(sql, args)
        db().commit()
        return cur.lastrowid


def meta_get(k: str, default=None):
    r = q("SELECT v FROM meta WHERE k=?", (k,))
    return r[0]["v"] if r else default


def meta_set(k: str, v: str) -> None:
    execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, v))


def audit(action: str, detail: str = "", actor: str = "operator") -> None:
    execute("INSERT INTO audit VALUES(?,?,?,?)", (int(time.time()), actor, action, detail))


# ---------------------------------------------------------------- configuration

DEFAULT_CONFIG = {
    "plan": {
        "hosting": "A",
        "stages": [
            {"id": 1, "name": "Pilot implementation", "scope": "One selected production line at the Seethawaka facility",
             "status": "complete", "goals": ["Validate AI accuracy, rejection mechanisms and integration",
                                             "Validate historian, ontology data collection and dashboards",
                                             "Confirm operational workflows under real production conditions"]},
            {"id": 2, "name": "Factory-wide deployment", "scope": "All 18 critical lines at Katunayake, Biyagama and Seethawaka",
             "status": "in_progress", "goals": ["Centralized AI inspection and automated rejection across all lines",
                                                "Historian, dashboards, enterprise reporting and ontology management",
                                                "Predictive quality analytics for continuous improvement"]},
            {"id": 3, "name": "Digital manufacturing expansion", "scope": "SCADA, PLCs, industrial sensors and MES integration",
             "status": "planned", "goals": ["Comprehensive smart manufacturing environment",
                                            "Predictive process control and equipment health monitoring",
                                            "Advanced analytics and continuous operational optimization"]},
        ],
        "tasks": [
            {"id": 1, "name": "Mechanical installation & line modification", "notes": "Detection zone, rejection zone set up", "progress": 100},
            {"id": 2, "name": "Data collection", "notes": "Capture labeled defect images for model training", "progress": 100},
            {"id": 3, "name": "AI model training & integration", "notes": "Train, validate, and deploy inference model", "progress": 85},
            {"id": 4, "name": "Dashboard software deployment", "notes": "Dashboard, rejection logging, reporting", "progress": 70},
            {"id": 5, "name": "Trial run & accuracy validation", "notes": "Live line testing, reject sync, accuracy check", "progress": 40},
            {"id": 6, "name": "Maintenance & support", "notes": "Post-deployment maintenance, updates, support", "progress": 0},
        ],
        "success_criteria": {"detection_accuracy_min": 95.0, "false_reject_max": 5.0, "dashboard_uptime_min": 95.0},
    },
    "inspection": {
        "defects": {d["id"]: {"enabled": True, "reject": True, "confidence": 0.80 if d["category"] == "Critical" else 0.85}
                    for d in DEFECT_CLASSES},
        "alarm_defects_per_1000": 25.0,
        "image_retention_days": 30,
        "store_images": "defects_only",
    },
    "process": {p["id"]: {"setpoint": p["setpoint"], "tolerance": p["tolerance"]} for p in PROCESS_PARAMS},
    "shifts": {"count": 2, "start_hour": 6},
    "batch_hours": 2,
    "rag": {
        "provider": "builtin",  # builtin | ollama | openai | anthropic
        "ollama_url": "http://localhost:11434",
        "ollama_model": "llama3.1:8b",
        "openai_base_url": "https://api.openai.com/v1",
        "openai_model": "gpt-4o-mini",
        "openai_api_key": "",
        "anthropic_model": "claude-sonnet-4-5",
        "anthropic_api_key": "",
        "top_k": 8,
        "graph_hops": 1,
        "temperature": 0.2,
    },
    "simulator": {"enabled": True, "tick_seconds": 5},
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


_cfg_cache: dict = {"mtime": None, "cfg": None}


def load_config() -> dict:
    """Current config (cached until config.json changes). Treat the result as read-only."""
    with _lock:
        mtime = CONFIG_PATH.stat().st_mtime if CONFIG_PATH.exists() else 0
        if _cfg_cache["cfg"] is not None and _cfg_cache["mtime"] == mtime:
            return _cfg_cache["cfg"]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        if CONFIG_PATH.exists():
            try:
                cfg = _deep_merge(DEFAULT_CONFIG, json.loads(CONFIG_PATH.read_text()))
            except Exception:
                pass
        _cfg_cache.update(mtime=mtime, cfg=cfg)
        return cfg


def save_config(cfg: dict) -> dict:
    with _lock:
        merged = _deep_merge(load_config(), cfg)
        CONFIG_PATH.write_text(json.dumps(merged, indent=2))
        _cfg_cache.update(mtime=None, cfg=None)
        return merged


def public_config(cfg: dict) -> dict:
    """Config safe to send to the browser (API keys masked)."""
    c = copy.deepcopy(cfg)
    for k in ("openai_api_key", "anthropic_api_key"):
        if c["rag"].get(k):
            c["rag"][k] = "••••" + c["rag"][k][-4:]
    return c


# ---------------------------------------------------------------- line state

def load_state() -> dict:
    with _lock:
        if STATE_PATH.exists():
            try:
                return json.loads(STATE_PATH.read_text())
            except Exception:
                pass
        return {}


def save_state(state: dict) -> None:
    with _lock:
        STATE_PATH.write_text(json.dumps(state, indent=2))


def load_json(name: str, default):
    path = DATA_DIR / name
    with _lock:
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
        return default


def save_json(name: str, data) -> None:
    with _lock:
        (DATA_DIR / name).write_text(json.dumps(data, indent=2))
