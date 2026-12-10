"""
Backend sensor simulator (prototype stand-in for ESP32 hardware).

Generates realistic-looking readings for the four TerraGuard sensor
fields and pushes them through the REAL ingestion pipeline
(``services.ingest_reading``) on a timer — the exact same path real
hardware will use later.

Scenario (normal / warning / critical) is read from the database
(SimulationState) on every tick so it can be changed at runtime via
the API and survives restarts.
"""

import logging
import random
import threading
import time

from django.conf import settings
from django.db import close_old_connections, connection

from .prototype_thresholds import SCENARIOS, METRIC_FIELDS
from .services import ingest_reading
from .models import SensorNode, SimulationState

logger = logging.getLogger(__name__)

# Per-node deterministic phase offsets so the four nodes don't all
# produce identical values.
NODE_PHASES = {
    "N01": 0.0,
    "N02": 1.7,
    "N03": 3.1,
    "N04": 4.6,
}

DEFAULT_NODES = [
    {"node_id": "N01", "zone": "Zone A", "lat": 20.5937, "lng": 78.9629},
    {"node_id": "N02", "zone": "Zone A", "lat": 20.5980, "lng": 78.9680},
    {"node_id": "N03", "zone": "Zone B", "lat": 20.5870, "lng": 78.9700},
    {"node_id": "N04", "zone": "Zone C", "lat": 20.5900, "lng": 78.9500},
]

_started = False
_lock = threading.Lock()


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


def _scenario_value(profile, rng):
    """One jittered sample for a metric profile {mean, jitter}."""
    return max(0.0, profile["mean"] + rng.uniform(-profile["jitter"], profile["jitter"]))


def generate_reading(node, scenario, rng=None):
    """Build one simulated reading dict for a node under a scenario."""
    rng = rng or random.Random()
    profile = SCENARIOS[scenario]
    phase = NODE_PHASES.get(node.node_id, 0.0)

    values = {}
    for field in METRIC_FIELDS:
        p = profile[field]
        # Tiny per-node phase shift keeps nodes distinguishable while
        # staying inside the scenario's intended band.
        shifted_mean = p["mean"] + 0.05 * ((phase % 1.0) - 0.5)
        values[field] = max(
            0.0,
            shifted_mean
            + rng.uniform(-p["jitter"], p["jitter"]),
        )
    return values


def simulator_tick():
    """Generate and ingest one reading per node for the active scenario."""
    close_old_connections()
    try:
        ensure_default_nodes()
        scenario = SimulationState.get_scenario()
        rng = random.Random()
        for node in SensorNode.objects.all():
            values = generate_reading(node, scenario, rng)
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


def start_simulator():
    """Start the daemon simulator thread (idempotent)."""
    global _started
    with _lock:
        if _started:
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
