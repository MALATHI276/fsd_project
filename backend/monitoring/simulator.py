"""
Backend sensor simulator (prototype stand-in for ESP32 hardware).

Generates a CONTINUOUS, autonomous measurement stream for the four
TerraGuard sensor fields and pushes it through the REAL ingestion
pipeline (``services.ingest_reading``) on a timer — the exact same
path real hardware will use later.

The stream is deliberately independent of any risk classification:
it produces plausible evolving sensor values only. Risk analysis
happens downstream, after ingestion.

Model: per-node mean-reverting random walk for temperature, tilt,
vibration and crack width; CUMULATIVE integrated-drift process for
displacement (see ``stream_config.STREAM_*`` for all tunables).
"""

import logging
import random
import threading
import time
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections, connection

from .stream_config import (
    METRIC_FIELDS,
    STREAM_BASELINES,
    STREAM_DEFAULT_BASELINE,
    STREAM_DEVIATION_PROBABILITY,
    STREAM_DEVIATION_SIGMA_MULTIPLIER,
    STREAM_DISP_FLOOR,
    STREAM_DISP_INC_SIGMA,
    STREAM_DISP_LIMIT,
    STREAM_DISP_RATE_REVERSION,
    STREAM_DISP_RATE_SIGMA,
    STREAM_DISP_TAPER_BAND,
    STREAM_EVENT_DURATION,
    STREAM_EVENT_KINDS,
    STREAM_EVENT_PROBABILITY,
    STREAM_EVENT_REVERSAL_RATE,
    STREAM_EVENT_STALL_RATE,
    STREAM_EVENT_VOL_MULT,
    STREAM_LIMITS,
    STREAM_NOISE_SIGMA,
    STREAM_REVERSION,
)
from .services import ingest_reading
from .models import SensorNode

logger = logging.getLogger(__name__)

DEFAULT_NODES = [
    {"node_id": "N01", "zone": "Zone A", "lat": 20.5937, "lng": 78.9629},
    {"node_id": "N02", "zone": "Zone A", "lat": 20.5980, "lng": 78.9680},
    {"node_id": "N03", "zone": "Zone B", "lat": 20.5870, "lng": 78.9700},
    {"node_id": "N04", "zone": "Zone C", "lat": 20.5900, "lng": 78.9500},
]

_started = False
_lock = threading.Lock()
_sim_lock_file = None  # keeps the OS lock alive for process lifetime

# In-memory stream state: node_id -> {metric: current value} plus
# internal "_disp_rate" (the displacement drift rate). Resets to
# baselines on server restart, which is fine — the stream
# re-warms within a few ticks.
_stream_state = {}

# Rare temporary events: node_id -> {"kind","elapsed","duration"}.
_event_state = {}


def ensure_default_nodes():
    for spec in DEFAULT_NODES:
        SensorNode.objects.get_or_create(
            node_id=spec["node_id"],
            defaults={
                "zone": spec["zone"],
                "lat": spec["lat"],
                "lng": spec["lng"],
            },
        )


def _node_profile(node_id):
    """Baseline + noise scale for a node (with fallback)."""
    profile = dict(STREAM_DEFAULT_BASELINE)
    profile.update(STREAM_BASELINES.get(node_id, {}))
    return profile


def _next_value(field, current, profile, rng):
    """Advance one metric's random walk by one tick."""
    baseline = profile[field]
    sigma = STREAM_NOISE_SIGMA[field] * profile.get("noise_scale", 1.0)

    # Mean reversion toward this node's baseline.
    value = current + (baseline - current) * STREAM_REVERSION

    # Small Gaussian noise — realistic sensor jitter.
    value += rng.gauss(0.0, sigma)

    # Rare "unusual event": a larger impulse that then decays
    # naturally via mean reversion.
    if rng.random() < STREAM_DEVIATION_PROBABILITY:
        value += rng.gauss(
            0.0, sigma * STREAM_DEVIATION_SIGMA_MULTIPLIER
        )

    # Clamp to physical sanity bounds (not alert thresholds).
    return min(max(value, 0.0), STREAM_LIMITS[field])


def _next_displacement(state, profile, rng, event):
    """Advance the CUMULATIVE displacement stream by one tick.

    ``state["displacement"]`` holds cumulative mm since stream
    start; ``state["_disp_rate"]`` holds the current subsidence
    rate (mm/tick), an OU process around the node's ``disp_drift``.
    A rare ``event`` temporarily perturbs the RAW stream (stall /
    reversal / volatility) for a bounded number of ticks, then the
    process recovers on its own — no labels are assigned anywhere.
    """
    drift = profile.get("disp_drift", 1.0)
    rate = state.get("_disp_rate", drift)
    cum = state.get("displacement", 0.0)

    # Event modifies only this tick's rate target / increment noise.
    # During an event the rate is driven DIRECTLY to the event
    # target (plus small noise) so the whole analysis window sees
    # the departure; on event end the normal OU pulls it back to
    # drift, producing a natural readjustment transient.
    rate_target = drift
    inc_sigma = STREAM_DISP_INC_SIGMA
    in_event = event is not None
    if in_event:
        kind = event["kind"]
        if kind == "stall":
            rate_target = STREAM_EVENT_STALL_RATE
        elif kind == "reversal":
            rate_target = STREAM_EVENT_REVERSAL_RATE
        elif kind == "volatility":
            inc_sigma *= STREAM_EVENT_VOL_MULT

    # Ceiling taper: within the last TAPER_BAND mm the drift target
    # eases smoothly toward zero so cumulative displacement
    # decelerates instead of slamming into the cap (physically:
    # subsidence slowing near a limit). Practically unreachable in
    # a demo session, but keeps the stream well-formed forever.
    taper = min(
        1.0,
        max(
            0.02,
            (STREAM_DISP_LIMIT - cum) / STREAM_DISP_TAPER_BAND,
        ),
    )
    if not in_event:
        rate_target *= taper

    if in_event:
        rate = rate_target + rng.gauss(0.0, STREAM_DISP_RATE_SIGMA)
    else:
        # Rate wanders slowly around its drift target, so drift
        # regimes persist for many windows.
        rate += (rate_target - rate) * STREAM_DISP_RATE_REVERSION \
            + rng.gauss(0.0, STREAM_DISP_RATE_SIGMA)

    cum += rate + rng.gauss(0.0, inc_sigma)
    cum = min(max(cum, STREAM_DISP_FLOOR), STREAM_DISP_LIMIT)

    state["displacement"] = cum
    state["_disp_rate"] = rate
    return cum


def _next_event(node_id, rng):
    """Return the node's active event for this tick (or None),
    starting a new rare event when the stream is quiet."""
    ev = _event_state.get(node_id)
    if ev is None:
        if rng.random() < STREAM_EVENT_PROBABILITY:
            ev = {
                "kind": rng.choice(STREAM_EVENT_KINDS),
                "elapsed": 0,
                "duration": rng.randint(*STREAM_EVENT_DURATION),
            }
            _event_state[node_id] = ev
        return None
    ev["elapsed"] += 1
    if ev["elapsed"] >= ev["duration"]:
        _event_state[node_id] = None
        return None
    return ev


def generate_reading(node, rng=None):
    """Advance every metric's stream by one tick and return values.

    Each call produces the NEXT point in a continuous, smoothly
    evolving series — values never jump between artificial states.
    """
    rng = rng or random.Random()
    state = _stream_state.setdefault(node.node_id, {})
    profile = _node_profile(node.node_id)
    event = _next_event(node.node_id, rng)

    values = {}
    for field in METRIC_FIELDS:
        if field == "displacement":
            values[field] = _next_displacement(
                state, profile, rng, event
            )
            continue

        current = state.get(field)
        if current is None:
            # First tick: start near baseline with small noise.
            sigma = STREAM_NOISE_SIGMA[field] * profile.get(
                "noise_scale", 1.0
            )
            current = min(
                max(
                    profile[field] + rng.gauss(0.0, sigma),
                    0.0,
                ),
                STREAM_LIMITS[field],
            )
        values[field] = _next_value(field, current, profile, rng)
        state[field] = values[field]

    return values


def simulator_tick():
    """Generate and ingest one reading per node."""
    close_old_connections()
    try:
        ensure_default_nodes()
        rng = random.Random()
        for node in SensorNode.objects.all():
            values = generate_reading(node, rng)
            ingest_reading(
                node=node,
                source="simulator",
                **values,
            )
    except Exception:
        logger.exception("Simulator tick failed")
    finally:
        connection.close()


def _run_forever(interval):
    while True:
        simulator_tick()
        time.sleep(interval)


def _acquire_simulator_lock():
    """Ensure only ONE process runs the simulator.

    ``runserver``'s autoreloader parent also executes
    ``AppConfig.ready()``, so without this guard BOTH the parent
    and the serving child would start a simulator thread and write
    two interleaved streams into the same database. An OS-level
    file lock is held for the process lifetime and released
    automatically on exit.
    """
    global _sim_lock_file
    try:
        import msvcrt
    except ImportError:
        msvcrt = None
    try:
        import fcntl
    except ImportError:
        fcntl = None
    if msvcrt is None and fcntl is None:
        return True  # no locking available — single-process anyway

    path = Path(settings.BASE_DIR) / ".simulator.lock"
    f = open(path, "a+b")
    try:
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        if msvcrt is not None:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _sim_lock_file = f
    return True


def start_simulator():
    """Start the daemon simulator thread (idempotent)."""
    global _started
    with _lock:
        if _started:
            return
        if not _acquire_simulator_lock():
            logger.info(
                "Simulator already running in another process "
                "(autoreload parent) — skipping duplicate start"
            )
            return
        interval = settings.SIMULATOR_INTERVAL_SECONDS
        thread = threading.Thread(
            target=_run_forever,
            args=(interval,),
            name="terraguard-simulator",
            daemon=True,
        )
        thread.start()
        _started = True
        logger.info(
            "TerraGuard simulator started (interval=%ss)", interval
        )
