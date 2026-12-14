"""Plant topology for the ItZorix Industrial AI Platform deployment at Lalan Rubbers.

Derived from the proposal (section 4.1 Factory Line Configuration):
    Awissawella (Seethawaka)  5 single-former + 2 double-former = 7 lines
    Katunayake                0 single-former + 4 double-former = 4 lines
    Biyagama                  7 single-former + 0 double-former = 7 lines

Per glove-line "unit" (1 for single former, 2 for double former):
    1 NVIDIA Jetson AGX Orin 64GB edge device          -> 24 total
    IP1 pre-stripping (upper floor): 2 cameras          -> 48 total
    IP2 post-stripping (ground floor): 4 cameras        -> 96 total  (144 cameras)
    1 Omron PLC per unit + 1 master PLC per factory     -> 27 total
    4 servo-driven rejection actuators                  -> 96 total
    1 HMI per line                                      -> 18 total
"""
from __future__ import annotations

FACTORIES = [
    {"id": "AWI", "name": "Awissawella (Seethawaka)", "single": 5, "double": 2},
    {"id": "KAT", "name": "Katunayake", "single": 0, "double": 4},
    {"id": "BIY", "name": "Biyagama", "single": 7, "double": 0},
]

DEFECT_CLASSES = [
    # name, description, visual area, visibility, category, inspection point where mostly seen
    {"id": "stripping_damage", "name": "Stripping Damage", "desc": "Cuts or tears from stripping process",
     "area": "surface", "visibility": "High", "category": "Critical", "ip": "IP2"},
    {"id": "bead_damage", "name": "Bead Damage", "desc": "Incomplete rolling or irregularities in the bead/cuff area",
     "area": "bead", "visibility": "High", "category": "Critical", "ip": "IP2"},
    {"id": "oil_marks", "name": "Oil Marks", "desc": "Surface oil contamination stains",
     "area": "surface", "visibility": "Medium", "category": "Major", "ip": "IP2"},
    {"id": "dirt", "name": "Dirt", "desc": "Visible dirt marks, stains, dust particles on the glove surface",
     "area": "surface", "visibility": "Medium", "category": "Major", "ip": "IP2"},
    {"id": "finger_damage", "name": "Finger Damage", "desc": "Damage from oven process / former contact",
     "area": "fingers", "visibility": "High", "category": "Critical", "ip": "IP1"},
    {"id": "scum", "name": "Scum", "desc": "Foreign particles or surface coating defects",
     "area": "surface", "visibility": "Medium", "category": "Major", "ip": "IP2"},
    {"id": "holes", "name": "Holes (>= 3 mm or >= 7 small)", "desc": "Hole diameter >= 3 mm (1 per glove) or <= 3 mm (>= 7 per glove)",
     "area": "surface / web", "visibility": "Low", "category": "Critical", "ip": "IP2"},
]

# Process parameters (manual entry today, SCADA in Stage 3). Setpoints are editable in Configuration.
PROCESS_PARAMS = [
    {"id": "gel_oven_temp", "name": "Gel oven temperature", "unit": "°C", "setpoint": 120.0, "tolerance": 5.0, "noise": 1.2},
    {"id": "curing_oven_temp", "name": "Curing oven temperature", "unit": "°C", "setpoint": 110.0, "tolerance": 6.0, "noise": 1.5},
    {"id": "dip_tank_ph", "name": "Latex dip tank pH", "unit": "pH", "setpoint": 10.2, "tolerance": 0.3, "noise": 0.05},
    {"id": "latex_tank_temp", "name": "Latex tank temperature", "unit": "°C", "setpoint": 30.0, "tolerance": 3.0, "noise": 0.4},
    {"id": "coagulant_conc", "name": "Coagulant concentration", "unit": "%", "setpoint": 14.0, "tolerance": 1.5, "noise": 0.2},
    {"id": "conveyor_speed", "name": "Former chain speed", "unit": "m/min", "setpoint": 32.0, "tolerance": 2.0, "noise": 0.3},
]

EDGE_METRICS = {
    "gpu_temp": {"unit": "°C", "warn": 80, "crit": 90},
    "gpu_util": {"unit": "%", "warn": 90, "crit": 97},
    "mem_used": {"unit": "%", "warn": 85, "crit": 95},
    "inference_ms": {"unit": "ms", "warn": 35, "crit": 50},
    "disk_used": {"unit": "%", "warn": 80, "crit": 92},
}
CAMERA_METRICS = {
    "fps": {"unit": "fps", "warn_low": 40, "crit_low": 25},
    "dropped_pct": {"unit": "%", "warn": 1.0, "crit": 3.0},
    "sensor_temp": {"unit": "°C", "warn": 60, "crit": 70},
}
ACTUATOR_METRICS = {
    "response_ms": {"unit": "ms", "warn": 45, "crit": 60},
    "current_a": {"unit": "A", "warn": 3.2, "crit": 3.8},
}
PLC_METRICS = {
    "scan_ms": {"unit": "ms", "warn": 12, "crit": 20},
}


def build_topology() -> dict:
    """Return factories, lines, units and devices as plain dicts."""
    factories, lines, units, devices = [], [], [], []
    for f in FACTORIES:
        factories.append({"id": f["id"], "name": f["name"], "single": f["single"], "double": f["double"]})
        n = 0
        kinds = ["single"] * f["single"] + ["double"] * f["double"]
        for kind in kinds:
            n += 1
            line_id = f"{f['id']}-L{n:02d}"
            lines.append({
                "id": line_id, "factory": f["id"], "name": f"{f['name'].split(' ')[0]} Line {n:02d}",
                "former": kind, "product": "Nitrile examination glove" if n % 3 else "Latex examination glove",
                "hmi": f"{line_id}-HMI",
            })
            devices.append({"id": f"{line_id}-HMI", "type": "hmi", "line": line_id, "unit": None,
                            "model": "HMI panel", "name": f"{line_id} HMI"})
            for u in (["A"] if kind == "single" else ["A", "B"]):
                unit_id = f"{line_id}-{u}"
                units.append({"id": unit_id, "line": line_id, "factory": f["id"], "side": u})
                devices.append({"id": f"{unit_id}-EDGE", "type": "edge", "line": line_id, "unit": unit_id,
                                "model": "NVIDIA Jetson AGX Orin 64GB", "name": f"Edge {unit_id}"})
                devices.append({"id": f"{unit_id}-PLC", "type": "plc", "line": line_id, "unit": unit_id,
                                "model": "Omron PLC", "name": f"PLC {unit_id}"})
                for c in range(1, 3):
                    devices.append({"id": f"{unit_id}-IP1-C{c}", "type": "camera", "line": line_id, "unit": unit_id,
                                    "ip": "IP1", "model": "Basler ace 2", "name": f"Cam {unit_id} IP1-{c}"})
                for c in range(1, 5):
                    devices.append({"id": f"{unit_id}-IP2-C{c}", "type": "camera", "line": line_id, "unit": unit_id,
                                    "ip": "IP2", "model": "Basler ace 2", "name": f"Cam {unit_id} IP2-{c}"})
                for a in range(1, 5):
                    devices.append({"id": f"{unit_id}-ACT{a}", "type": "actuator", "line": line_id, "unit": unit_id,
                                    "model": "Mitsubishi servo + rejection actuator", "name": f"Reject actuator {unit_id}-{a}"})
        devices.append({"id": f"{f['id']}-MPLC", "type": "plc", "line": None, "unit": None,
                        "factory": f["id"], "model": "Omron PLC (master)", "name": f"{f['id']} master PLC"})
    for d in devices:
        if d.get("line") and "factory" not in d:
            d["factory"] = d["line"].split("-")[0]
    return {"factories": factories, "lines": lines, "units": units, "devices": devices}
