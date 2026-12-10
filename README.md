# TerraGuard

Coal-mine ground-stability monitoring prototype: ESP32 sensor nodes
(tilt, vibration, displacement, crack width) -> LoRa gateway ->
Django backend -> SQLite -> risk prediction -> alerts -> web dashboard.

> **STATUS: SOFTWARE PROTOTYPE.** No real hardware is connected yet.
> Sensor readings are produced by a **backend simulator** that flows
> through the real pipeline. Thresholds and the "prediction" are
> **demo values for software testing only** — see
> [Thresholds](#thresholds--important) below.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│ SIMULATED (prototype)          REAL pipeline                 │
│                                                             │
│  Simulator thread ──┐                                        │
│  (backend/monitoring/       POST /api/ingest/               │
│   simulator.py)     ├──► Django views ──► services.ingest_  │
│                     │      reading()                        │
│  ESP32 nodes ───────┘            │                          │
│  (future, same endpoint)         ▼                          │
│                          SQLite (db.sqlite3)                │
│                          SensorReading                      │
│                          Prediction (risk_level + factors)  │
│                          Alert (on escalation)              │
│                               │                             │
│              GET /api/{latest,history,nodes,summary,alerts} │
│                               ▼                             │
│                     frontend/ (vanilla JS + Chart.js        │
│                     + Leaflet) — polls every 3 s            │
└─────────────────────────────────────────────────────────────┘
```

- `backend/` — Django project (`terraguard`) + `monitoring` app.
- `frontend/` — static SPA served by Django at `/`.
- `backend/db.sqlite3` — the single SQLite database (auto-created).

## Quick start

```bash
cd backend
py -m pip install django          # Django 6.x
py manage.py migrate
py manage.py runserver 8000
```

Open http://127.0.0.1:8000 — login `operator` / `terraguard`.

Environment variables (all optional):

| Variable | Default | Meaning |
|---|---|---|
| `TERRAGUARD_SIMULATOR` | `1` | `0` disables the simulator thread |
| `TERRAGUARD_SIM_INTERVAL` | `3` | seconds between simulated ticks |
| `TERRAGUARD_SECRET_KEY` | insecure dev key | Django secret key |
| `TERRAGUARD_DEBUG` | `1` | Django debug mode |

## API

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/ingest/` | POST | **Sensor ingestion.** Body: `{node_id, tilt, vibration, displacement, crack_width, source?}`. This is the endpoint future ESP32/LoRa-gateway hardware will POST to — the simulator uses the exact same path. |
| `/api/latest/?node_id=N01` | GET | Latest reading + prediction for a node |
| `/api/history/?node_id=N01&limit=30` | GET | Chronological readings for charts |
| `/api/nodes/` | GET | All nodes with latest level (table/map/summary) |
| `/api/summary/` | GET | Counts of NORMAL/WARNING/CRITICAL nodes |
| `/api/alerts/?limit=20` | GET | Recent alerts (newest first) |
| `/api/thresholds/` | GET | The configured prototype thresholds + scenario descriptions |
| `/api/simulator/state/` | GET | Current scenario, interval, enabled flag |
| `/api/simulator/scenario/` | POST | `{scenario: normal\|warning\|critical}` |

Example (this is also what an ESP32 would send):

```bash
curl -X POST http://127.0.0.1:8000/api/ingest/ \
  -H "Content-Type: application/json" \
  -d '{"node_id":"N01","tilt":2.1,"vibration":0.4,"displacement":9.5,"crack_width":1.1,"source":"esp32"}'
```

## Thresholds — IMPORTANT

**All threshold values live in ONE place:**
`backend/monitoring/prototype_thresholds.py`

| Metric | Unit | WARNING ≥ | CRITICAL ≥ |
|---|---|---|---|
| Tilt | deg | 5.0 | 10.0 |
| Vibration | g | 1.0 | 2.0 |
| Displacement | mm | 50.0 | 100.0 |
| Crack width | mm | 5.0 | 10.0 |

**These are arbitrary DEMO/PROTOTYPE values** chosen only so the
software can be exercised end-to-end. They are **not** calibrated
against real coal-mine data, are **not** "officially safe" limits,
and are **not** universally applicable. Real thresholds depend on
local geology, mining method, sensor type/mounting, and operational
conditions — they must be calibrated and validated with real mine
data and domain experts before any field deployment.

Classification rule (applied per metric, overall = worst metric):

```
value >= critical_threshold  -> CRITICAL
value >= warning_threshold   -> WARNING   (and < critical)
otherwise                    -> NORMAL
```

The boundary rule is `>=`: a value exactly equal to a threshold
counts as the higher band. Boundary tests in
`backend/monitoring/tests.py` verify just-below / at / just-above
behaviour for every metric.

## Prediction / risk analysis

`backend/monitoring/risk.py` is the **prediction interface**.

- **Current:** `ThresholdBaselinePredictor` — a transparent,
  deterministic threshold classifier. Every `Prediction` row stores
  `model_version = "threshold-baseline-v1 (prototype, not ML)"` plus
  a full per-metric `factors` JSON breakdown, so results are
  explainable. It is **not** a trained ML model and claims no
  accuracy.
- **Future:** no labelled mine-subsidence dataset exists in this
  project, so none was fabricated. When real labelled data becomes
  available, implement `MLModelPredictor.predict(reading_values)`
  (stub included in `risk.py`) and point `default_predictor` at it —
  views, models and frontend do not change.

## Simulation scenarios

`SCENARIOS` in `prototype_thresholds.py` generates values that
intentionally land in each band (with jitter):

- **normal** — all metrics below warning thresholds
- **warning** — all metrics between warning and critical
- **critical** — all metrics at/above critical

Switch via the dashboard "Scenario" dropdown or
`POST /api/simulator/scenario/`. The scenario is stored in SQLite
(`SimulationState`) so it **survives server restarts**; all
`SensorReading`/`Prediction`/`Alert` rows also persist in SQLite.

Alerts are created only on **escalation** (a node's risk level rises
to WARNING or CRITICAL versus its previous prediction), so the alert
feed is not spammed every tick.

## Tests

```bash
cd backend
py manage.py test monitoring
```

Covers: threshold boundary values for all four metrics, worst-metric
overall classification, reading→prediction→alert persistence,
alert-on-escalation-only behaviour, all API endpoints, scenario
validation, simulator band adherence, and frontend serving.

## REAL vs SIMULATED — deployment checklist

| Component | Status |
|---|---|
| Django backend, SQLite schema, REST API | **REAL implementation** |
| Ingestion endpoint contract (`/api/ingest/`) | **REAL** — designed for ESP32; simulator uses it unchanged |
| Sensor readings (tilt/vibration/displacement/crack) | **SIMULATED** — generated by `simulator.py` until ESP32 hardware is connected |
| Risk classification | **PROTOTYPE baseline** — transparent thresholds, not ML; replace via `risk.py` interface when labelled data exists |
| Threshold values | **DEMO ONLY** — must be calibrated with real mine data + domain experts |
| Alerts | **REAL mechanism**, driven by prototype classification |
| Dashboard/charts/map | **REAL implementation**, fed by backend API |
| Node battery/LoRa/link status in UI | **PLACEHOLDER** — shown as "—"; needs real telemetry fields |
| Login | **DEMO** client-side check; needs real auth before deployment |
| Worker-safety panel | **STATIC PLACEHOLDER** — not connected to any backend data |
