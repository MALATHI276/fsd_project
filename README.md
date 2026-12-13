# TerraGuard

Coal-mine ground-stability monitoring prototype: sensor nodes
(temperature, tilt, vibration, displacement, crack width) ->
data source -> Django backend -> SQLite -> trained AI anomaly
detector -> alerts -> web dashboard.

> **STATUS: SOFTWARE PROTOTYPE.** No real data source is connected
> yet. Readings are produced by a **backend simulator** that flows
> through the real ingestion pipeline. Risk analysis is performed by
> a **trained unsupervised anomaly-detection model** (`ANOMALY` /
> `NORMAL`) — the threshold-based classifier and scenario system
> were removed and are **not** part of this codebase.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│ DATA SOURCE (prototype)         REAL pipeline               │
│                                                             │
│  Simulator thread ──┐                                        │
│  (backend/monitoring/       POST /api/ingest/               │
│   simulator.py)     ├──► Django views ──► services.ingest_  │
│                     │      reading()                        │
│  Website feed ──────┤            │                          │
│  (next step)        │            ▼                          │
│  ESP32 nodes ───────┘   SQLite (db.sqlite3)                 │
│  (future, same endpoint) SensorReading                      │
│                          │                                  │
│                          ▼                                  │
│                   analyzer.analyze_reading()                │
│                   (loads ml/artifacts/model.joblib)         │
│                          │                                  │
│                          ▼                                  │
│                   Prediction (ANOMALY/NORMAL + confidence)  │
│                   Alert (on anomaly onset only)             │
│                               │                             │
│              GET /api/{latest,history,nodes,summary,alerts} │
│                               ▼                             │
│                     frontend/ (vanilla JS + Chart.js        │
│                     + Leaflet) — polls every 3 s            │
└─────────────────────────────────────────────────────────────┘
```

- `backend/` — Django project (`terraguard`) + `monitoring` app.
- `backend/monitoring/ml/` — training pipeline + model artifacts.
- `frontend/` — static SPA served by Django at `/`.
  - `js/status.js` — single source of truth mapping any status
    (`NORMAL`, `ANOMALY`, historical `WARNING`/`CRITICAL`, or
    missing/unknown → gray `UNKNOWN`) to CSS classes and colours.
    Every badge, alert card, sensor card, table row, map marker,
    chart line and summary element uses it — unknown is never
    silently shown as NORMAL.
- `backend/db.sqlite3` — the single SQLite database (auto-created).

## Quick start

```bash
cd backend
py -m pip install django numpy   # Django 6.x + NumPy (for ML)
py manage.py migrate
py manage.py runserver 8000
```

Open http://127.0.0.1:8000 — login `operator` / `terraguard`.

**Login persistence (prototype):** the demo login is client-side
only — there is NO backend authentication. On success a single
flag (`terraguard_authenticated=1`) is stored in `sessionStorage`
so refreshing the page keeps the dashboard open; the password is
never stored. `sessionStorage` dies with the tab, so closing the
tab logs out. Logout clears the flag and stops polling. This is a
demo convenience, **not real auth** — replace before deployment.

Environment variables (all optional):

| Variable | Default | Meaning |
|---|---|---|
| `TERRAGUARD_SIMULATOR` | `1` | `0` disables the simulator thread |
| `TERRAGUARD_SIM_INTERVAL` | `3` | seconds between simulated ticks |
| `TERRAGUARD_SECRET_KEY` | insecure dev key | Django secret key |
| `TERRAGUARD_DEBUG` | `1` | Django debug mode |

## AI anomaly detection

**Model:** `jcf-knn-v2` — a k-nearest-neighbour distance anomaly
detector (k=5) implemented in pure NumPy (scikit-learn's native
DLLs are blocked on this machine by Windows Application Control).
Trained on the real Jharia Coalfield dataset
(`2018_jcf_displacement.csv`, 50,593 usable SBAS-InSAR displacement
records, figshare supplement of doi:10.1080/10106049.2023.2167004).

**Why unsupervised:** the supplied dataset contains no labels — no
`Relation` target and no `Temperature` column. Supervised
RELATION_0/RELATION_1 classification was therefore impossible
without fabricating data. Instead the model learns the normal
manifold of deformation behaviour and flags statistically rare
patterns as `ANOMALY`. It is **not** a threshold classifier and
contains no NORMAL/WARNING/CRITICAL rules.

**Live features** (per reading, computed from the sensor's recent
history — see `monitoring/analyzer.py`):

| Feature | Meaning |
|---|---|
| `displacement_level` | exponentially-weighted displacement magnitude |
| `displacement_trend` | recent displacement drift rate |
| `series_volatility` | recent displacement variability |

The model was trained on rank-quantile-transformed versions of the
analogous real dataset features (`CUMUL.DISP.`, `VEL`, `STDEV`), so
live values are mapped into the same [0,1] space the model learned.
Tilt, vibration, crack width and temperature are stored, displayed
and transmitted — but are **not** model inputs (the JCF dataset has
no analogs for them, and adding untrained channels degraded live
precision during development).

**Output:** `Prediction.risk_level` = `NORMAL` or `ANOMALY`,
`confidence` = anomaly rarity score in [0,1], `model_version`, and
feature contributions in metadata. An `Alert` (level `WARNING`) is
created **once per anomaly onset** (transition into ANOMALY), not
on every anomalous tick. AI failure is caught and logged — it never
blocks ingestion, and the dashboard falls back to "No analysis".

### Training (explicit, not at startup)

```bash
cd backend
py monitoring/ml/train.py
```

Reads `monitoring/ml/data/raw/2018_jcf_displacement.csv` (the
original dataset — never modified; gitignored because it is a 22 MB
external download — re-fetch the figshare supplement
`tgei_a_2167004_sm4053.rar` from doi:10.1080/10106049.2023.2167004
if missing), writes
`monitoring/ml/data/processed_training.csv` (seeded, reproducible),
trains three candidate detectors, prints the comparison, and saves
the winner to `monitoring/ml/artifacts/model.joblib` +
`metadata.json`. The Django app loads the artifact lazily on first
inference — retraining never happens automatically.

## API

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/ingest/` | POST | **Sensor ingestion.** Body: `{node_id, temperature, tilt, vibration, displacement, crack_width, source?}`. This is the endpoint future data sources (website feed, then ESP32/LoRa hardware) will POST to — the simulator uses the exact same path. |
| `/api/latest/?node_id=N01` | GET | Latest reading + AI prediction (`risk_level`, `confidence`, `model_version`, metrics) |
| `/api/history/?node_id=N01&limit=30` | GET | Chronological readings for charts |
| `/api/nodes/` | GET | All nodes with latest prediction level |
| `/api/summary/` | GET | Counts of `normal`/`anomaly`/`warning`/`critical` nodes + `active_sensors` |
| `/api/worker-safety/` | GET | Current Worker Safety: `SAFE` / `RISK DETECTED` / `STATUS UNKNOWN`, computed ONLY from each active node's latest `SensorReading` → `Prediction` (never the Alerts table — historical anomalies cannot keep it red) |
| `/api/alerts/?limit=20` | GET | Recent alerts (newest first) |

Example (this is also what a sensor node would send):

```bash
curl -X POST http://127.0.0.1:8000/api/ingest/ \
  -H "Content-Type: application/json" \
  -d '{"node_id":"N01","temperature":31.5,"tilt":2.1,"vibration":0.4,"displacement":9.5,"crack_width":1.1,"source":"esp32"}'
```

## Continuous sensor stream (simulator)

`backend/monitoring/simulator.py` generates an **autonomous,
continuously evolving** measurement stream — one per node, every
`TERRAGUARD_SIM_INTERVAL` seconds (default 3 s), covering all five
metrics (temperature, tilt, vibration, displacement, crack width).

The generator is a **per-node mean-reverting random walk** for
temperature, tilt, vibration and crack width, plus a dedicated
**cumulative integrated-drift process** for displacement:

```
# temperature / tilt / vibration / crack_width
value[t+1] = value[t]
             + (baseline - value[t]) * STREAM_REVERSION   (pull back)
             + gauss(0, sigma * node noise_scale)         (small jitter)
             + rare deviation impulse                      (unusual events)
clamped to [0, STREAM_LIMITS[field]]

# displacement — CUMULATIVE ground movement (mm), matching the
# JCF training column CUMUL.DISP.
rate[t+1]  = rate[t] + (disp_drift - rate[t]) * RATE_REVERSION
             + gauss(0, RATE_SIGMA)
disp[t+1]  = clamp(disp[t] + rate[t+1] + gauss(0, INC_SIGMA),
                   FLOOR, LIMIT)        # drift eases near the cap
```

`disp_drift` is each node's sustained subsidence rate (mm/tick).
The drift band (>= ~1.3 mm/tick) was chosen from offline sweeps so
the generated (level, trend, volatility) windows sit inside the
JCF training manifold — ordinary stream => predominantly NORMAL,
with rare events supplying the unusual behaviour. Displacement is
therefore a growing cumulative curve, not jitter around a baseline.

**Rare temporary events** (`STREAM_EVENT_*`): independently per
node, the raw displacement stream is occasionally perturbed for
15–35 ticks — `stall` (subsidence rate collapses), `reversal`
(temporary uplift) or `volatility` (erratic increments) — then
recovers naturally via the OU pull back to `disp_drift`. These are
simulator test-event generation only: they modify raw values, carry
no labels, and the AI independently decides whether each window is
anomalous.

All tunables live in `backend/monitoring/stream_config.py` under
`STREAM_*`: per-node `STREAM_BASELINES`, `STREAM_NOISE_SIGMA`,
`STREAM_REVERSION`, `STREAM_DISP_*`, `STREAM_EVENT_*`,
`STREAM_DEVIATION_*` and `STREAM_LIMITS` (generous physical sanity
bounds).

**Key design properties:** the simulator does NOT know about risk
labels and contains no thresholds or classification logic — it only
produces plausible sensor measurements. AI results never feed back
into the simulator. `stream_config.py` contains **no risk
thresholds**. An OS-level lock file (`.simulator.lock`) ensures only
one simulator thread runs even under Django's autoreloader parent.

The simulator remains as the temporary data source until the
website-stage feed replaces it; it will later be superseded by
physical ESP32 hardware.

## Website alarm (browser sound)

`frontend/js/alarm.js` (`TG_ALARM`) provides audible alerts using
the **Web Audio API** — synthesized tones, no audio files, no
physical buzzer/ESP32 hardware. It is **edge-triggered**: app.js
feeds it the latest per-node AI status on every poll, but a sound
only starts on the *transition into* an alarm state, so the 3 s
poll refresh can never restart or stutter it.

- `WARNING` → soft two-tone chime (repeats softly while active)
- `CRITICAL` / `ANOMALY` → urgent alternating alarm until cleared
- `NORMAL` / `UNKNOWN` → silent; recovery stops the alarm at once

A header **Alarm: On/Off** button mutes/unmutes; the preference
persists in `localStorage` and survives refresh. Browsers require
a user gesture before audio — the first click/login unlocks it.

## Removed systems (do not restore)

The threshold-based predictor (`risk.py`),
`ThresholdBaselinePredictor` / `MLModelPredictor`, the
`/api/thresholds/` endpoint, the scenario system
(`SimulationState`, `/api/simulator/*`, scenario profiles) and all
scenario UI were **removed during cleanup**. They are not part of
the prediction path — the trained model in `monitoring/ml/` is the
only prediction system.

## Tests

```bash
cd backend
py manage.py test monitoring
```

Covers: reading ingestion + AI prediction (one `Prediction` per
reading, alert on anomaly onset/recovery/re-onset), AI-failure
resilience, score-vs-threshold direction, factor metadata,
temperature persistence, all API endpoints, removed-endpoint 404s,
and simulator stream bounds/smoothness.

Frontend tests (plain Node, no dependencies):

```bash
node frontend/tests/run_tests.js
```

Covers status→CSS-class/colour mapping for every supported level
(including null→UNKNOWN), login session persistence across a
simulated refresh, logout clearing the session and polling,
failed-login not creating a session, duplicate-interval
prevention, worker-safety SAFE/RISK/UNKNOWN rendering, and the
edge-triggered website alarm (no retrigger on repeated polls,
mute persistence, recovery/re-onset behaviour).

## REAL vs SIMULATED — deployment checklist

| Component | Status |
|---|---|
| Django backend, SQLite schema, REST API | **REAL implementation** |
| Ingestion endpoint contract (`/api/ingest/`) | **REAL** — designed for the next data source and ESP32; simulator uses it unchanged |
| Sensor readings (temperature/tilt/vibration/displacement/crack) | **SIMULATED** — generated by `simulator.py` until the website feed / ESP32 hardware is connected |
| AI anomaly detection | **REAL implementation** — trained on the JCF dataset; unsupervised NORMAL/ANOMALY |
| Alerts | **REAL** — created on AI anomaly onset |
| Dashboard/charts/map | **REAL implementation**, fed by backend API incl. AI prediction + confidence |
| Node battery/LoRa/link status in UI | **PLACEHOLDER** — shown as "—"; needs real telemetry fields |
| Login | **DEMO** client-side check + `sessionStorage` flag (survives refresh, dies with tab); needs real auth before deployment |
| Worker-safety panel | **STATIC PLACEHOLDER** — not connected to any backend data |
