"""
Sensor ingestion pipeline — the SINGLE entry point for readings.

Both the backend simulator (prototype) and future data sources
(website-stage feed, then ESP32 hardware) go through
``ingest_reading()`` so the whole pipeline is identical:

    reading -> save to SQLite -> AI anomaly analysis
        -> Prediction (+ Alert on anomaly onset)

AI analysis is best-effort: if the model is unavailable or
inference fails, the reading is still stored and no Prediction
is created — ingestion never breaks because of the AI.
"""

import logging

from django.db import transaction

from .models import SensorNode, SensorReading

logger = logging.getLogger(__name__)


def ingest_reading(node, temperature, tilt, vibration, displacement,
                   crack_width,
                   source=SensorReading.SOURCE_SIMULATOR):
    """Store one sensor reading, then run AI analysis on it.

    Returns the SensorReading. A Prediction row is created by the
    analyser when the model is available (``reading.prediction``
    may be absent otherwise).
    """
    reading_values = {
        "temperature": float(temperature),
        "tilt": float(tilt),
        "vibration": float(vibration),
        "displacement": float(displacement),
        "crack_width": float(crack_width),
    }

    with transaction.atomic():
        reading = SensorReading.objects.create(
            node=node,
            source=source,
            **reading_values,
        )

    # AI analysis happens AFTER the reading is safely stored.
    # Imported lazily to keep this module import-light and to
    # isolate any model-loading problems from ingestion.
    try:
        from .analyzer import analyze_reading
        analyze_reading(reading)
    except Exception:
        logger.exception(
            "AI analysis step failed for reading %s", reading.id
        )

    return reading
