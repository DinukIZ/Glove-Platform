# ItZorix Industrial AI Platform — Lalan Rubbers (localhost)

A local web app for the Manufacturing Intelligence Suite in the Lalan Rubbers proposal:
18 glove lines, 3 factories, 144 cameras, 24 Jetson AGX Orin edge devices, 27 PLCs and 96 servo rejection actuators.

## Run it

```bash
pip install -r requirements.txt      # fastapi + uvicorn, nothing else
python run.py                        # → http://localhost:8080
```

Windows: double-click `start.bat`. macOS/Linux: `./start.sh`.
Optional settings: `ITZORIX_PORT=9000`, `ITZORIX_HOST=0.0.0.0` (to reach it from other PCs on the plant LAN), `ITZORIX_DATA=/path/to/data`.

The first start fills the historian with 48 h of history (about 20 s). After that it starts in about 2 s. Everything runs offline: the chart and graph libraries are in `static/vendor/`.

## What's in the UI

| Page                                                | What it does                                                                                                                                                                                                                                                                                              |
| --------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Overview**                                  | KPIs, the 24 h defect-rate trend, defects by class, factories, a tile per line, the maintenance watchlist, quality risk and the live defect feed                                                                                                                                                          |
| **Configuration & plans**                     | Stage 1–3 roadmap, the 6-task timeline, line configuration and BOQ check against the proposal, hosting option A/B, success criteria, defect classes (detect / auto-reject / confidence), process setpoints, LLM and RAG settings, shifts, ingest settings, audit log                                     |
| **Line management**                           | Filter and search lines; each line's page has status, inspection mode and product controls, process gauges and trends, defect trend and mix, an equipment matrix (IP1/IP2 cameras, edge, PLC, actuators, HMI), detections, batches and shift notes;**Add line** creates every device and graph node |
| **System health**                             | Service status (API, ingest, historian, graph, RAG index, LLM), fleet availability, open alarms with acknowledge, an edge-device table, a camera matrix, a PLC and actuator matrix, and a trends drawer for each device                                                                                   |
| **Predictive maintenance → Assistant**       | A GraphRAG chatbot that answers from sensor/process data, camera defects, edge and connected device health, alarms and the knowledge graph. It cites its sources and shows the entities it used as a graph                                                                                                |
| **Predictive maintenance → Knowledge graph** | A visual graph database you can filter, search, focus and expand, with add/edit/delete for nodes and relationships, JSON import/export, and live status on device nodes                                                                                                                                   |
| **Predictive maintenance → Asset risk**      | Health score, leading signal, trend, time to limit (remaining useful life) and recommended action for each actuator, edge device and camera, plus a projection chart and predictive quality (process drift → defects)                                                                                    |

## How the assistant works (`app/rag.py`)

1. **Entity linking**: finds lines (`BIY-L03`, "Biyagama line 3"), factories, device IDs, defect classes, process parameters and device types in the question.
2. **Intent tools**: compute exact answers from the historian: batch deviation search (for example "gel oven temp deviation > 5 °C and higher defect rates"), asset risk and RUL, device health, defect statistics, root cause through the ontology (`ParameterType -INFLUENCES-> DefectClass -MITIGATED_BY-> CorrectiveAction`), and alarms.
3. **Retrieval**: BM25 over a live corpus (graph fact sheets, line status, device health, alarms, domain knowledge), with graph expansion around the linked entities.
4. **Generation**: set this under Configuration → Assistant:

   - **Built-in analyst** (default, offline): writes the answer from the tool results with no LLM
   - **Ollama**: local LLM, e.g. `ollama pull llama3.1:8b`
   - **OpenAI-compatible**: vLLM, LM Studio, OpenAI and similar
   - **Anthropic Claude**

   If the LLM can't be reached, the assistant falls back to the built-in answer and shows a warning.

## Data and integration points

- `app/simulator.py` stands in for the real feeds. It produces process readings, glove counts, camera detections and device health, and includes these scenarios:

  - BIY-L03 gel oven drifting hot
  - KAT-L02 low dip-tank pH
  - AWI-L02 chain overspeed
  - AWI-L06-B-ACT2 servo wear
  - BIY-L05 camera dropping frames
  - KAT-L04-A Jetson overheating
  - KAT-L01-B camera offline
  - BIY-L07 in maintenance

  To connect the real equipment, replace `Simulator.tick()` inputs with MQTT, OPC-UA or REST ingest from the Jetsons and PLCs. It writes to the same SQLite tables (`process`, `production`, `defects`, `health`, `alarms`).
- `app/graph.py` is an embedded property graph saved to `data/graph.json`. To move to Neo4j, swap this module; the REST API stays the same.
- `data/` holds `historian.db`, `graph.json`, `config.json`, `line_state.json` and `custom_lines.json`. Delete the folder to start fresh.
- REST API docs: http://localhost:8080/docs

## Layout

```
run.py              start server
app/main.py         FastAPI routes
app/topology.py     factories/lines/devices from the proposal
app/simulator.py    live data + scenarios
app/store.py        SQLite historian, config, state
app/analytics.py    KPIs, batches, asset risk / RUL, quality risk
app/graph.py        knowledge graph + ontology seed
app/rag.py          GraphRAG assistant + LLM providers
static/             UI (vanilla JS, Chart.js, Cytoscape.js — no build step)
```
