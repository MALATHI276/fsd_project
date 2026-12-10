"""
Sensor ingestion pipeline — the SINGLE entry point for readings.

Both the backend simulator (prototype) and future ESP32 hardware
go through ``ingest_reading()`` so the whole pipeline is identical:

    reading -> save to SQLite -> risk.predict() -> save Prediction
             -> maybe create Alert -> return result
"""

from django.db import transaction

from . import risk
from .models import Alert, Prediction, SensorNode, SensorReading


def ingest_reading(node, tilt, vibration, displacement, crack_width,
                   source=SensorReading.SOURCE_SIMULATOR):
    """Store a reading, classify it, persist the prediction and
    create an Alert on risk escalation. Returns (reading, prediction).
    """
    reading_values = {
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

        result = risk.default_predictor.predict(reading_values)

        prediction = Prediction.objects.create(
            reading=reading,
            risk_level=result["risk_level"],
            factors=result,
            model_version=result["model_version"],
        )

        _maybe_create_alert(node, reading, prediction)

    return reading, prediction


def _maybe_create_alert(node, reading, prediction):
    """Create an Alert when a node's risk level escalates to
    WARNING or CRITICAL compared with its previous prediction.
    """
    if prediction.risk_level == "NORMAL":
        return

    previous = (
        Prediction.objects.filter(reading__node=node)
        .exclude(reading=reading)
        .order_by("-created_at")
        .first()
    )
    previous_level = previous.risk_level if previous else "NORMAL"

    if risk.LEVEL_RANK[prediction.risk_level] <= risk.LEVEL_RANK[previous_level]:
        return

    exceeded = [
        f"{name}={metric['value']}{metric['unit']}"
        for name, metric in prediction.factors["metrics"].items()
        if metric["level"] == prediction.risk_level
        or risk.LEVEL_RANK[metric["level"]]
        >= risk.LEVEL_RANK[prediction.risk_level]
    ]

    Alert.objects.create(
        node=node,
        reading=reading,
        level=prediction.risk_level,
        message=(
            f"{node.node_id} ({node.zone}) escalated to "
            f"{prediction.risk_level}: " + ", ".join(exceeded)
        ),
    )
