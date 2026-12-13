"""JSON API + frontend file serving for the TerraGuard prototype."""

import json
import mimetypes
from pathlib import Path

from django.conf import settings
from django.http import (
    Http404, HttpResponse, HttpResponseBadRequest, JsonResponse,
)
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .models import (
    Alert, SensorNode, SensorReading,
)
from .stream_config import METRIC_FIELDS
from .services import ingest_reading


# ------------------------------------------------------------------
# Ingestion — the endpoint real ESP32 hardware will POST to later.
# Body: {"node_id": "N01", "temperature": .., "tilt": ..,
#        "vibration": .., "displacement": .., "crack_width": ..}
# ------------------------------------------------------------------

@csrf_exempt
@require_POST
def ingest(request):
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return HttpResponseBadRequest("Invalid JSON")

    node_id = data.get("node_id")
    if not node_id:
        return HttpResponseBadRequest("Missing node_id")

    node = SensorNode.objects.filter(node_id=node_id).first()
    if node is None:
        return JsonResponse(
            {"error": f"Unknown node_id '{node_id}'"}, status=404
        )

    values = {}
    for field in METRIC_FIELDS:
        try:
            values[field] = float(data[field])
        except (KeyError, TypeError, ValueError):
            return HttpResponseBadRequest(f"Missing/invalid '{field}'")
        if values[field] < 0:
            return HttpResponseBadRequest(f"'{field}' must be >= 0")

    reading = ingest_reading(
        node=node,
        source=data.get("source", SensorReading.SOURCE_ESP32),
        **values,
    )

    pred = getattr(reading, "prediction", None)
    return JsonResponse({
        "node_id": node.node_id,
        "reading_id": reading.id,
        "timestamp": reading.timestamp.isoformat(),
        "values": reading.metric_values(),
        "prediction": (
            {
                "risk_level": pred.risk_level,
                "confidence": pred.confidence,
                "model_version": pred.model_version,
            }
            if pred else None
        ),
    })


# ------------------------------------------------------------------
# Read endpoints for the frontend.
# ------------------------------------------------------------------

@require_GET
def latest(request):
    node_id = request.GET.get("node_id")
    node = SensorNode.objects.filter(node_id=node_id).first() \
        if node_id else None
    if node is None and node_id:
        return JsonResponse({"error": "Unknown node_id"}, status=404)

    qs = SensorReading.objects.select_related("prediction", "node")
    if node:
        qs = qs.filter(node=node)
    reading = qs.first()
    if reading is None:
        return JsonResponse({"reading": None})

    return JsonResponse({"reading": _serialize_reading(reading)})


@require_GET
def history(request):
    node_id = request.GET.get("node_id")
    try:
        limit = min(int(request.GET.get("limit", 30)), 200)
    except ValueError:
        limit = 30

    qs = SensorReading.objects.select_related("prediction")
    if node_id:
        qs = qs.filter(node__node_id=node_id)
    readings = list(qs[:limit])
    readings.reverse()  # chronological for charts

    return JsonResponse({
        "readings": [_serialize_reading(r) for r in readings]
    })


@require_GET
def nodes(request):
    """All nodes with their latest reading + prediction (for the
    sensor table, map markers and summary counts)."""
    out = []
    for node in SensorNode.objects.all():
        reading = (
            SensorReading.objects.filter(node=node)
            .select_related("prediction")
            .first()
        )
        latest_level = (
            reading.prediction.risk_level if reading and
            hasattr(reading, "prediction") else None
        )
        out.append({
            "node_id": node.node_id,
            "zone": node.zone,
            "lat": node.lat,
            "lng": node.lng,
            "latest_level": latest_level,
            "latest_reading": (
                _serialize_reading(reading) if reading else None
            ),
        })
    return JsonResponse({"nodes": out})


@require_GET
def summary(request):
    """Counts of the latest AI prediction per node.
    active_sensors counts nodes that have produced readings."""
    counts = {"NORMAL": 0, "ANOMALY": 0,
              "WARNING": 0, "CRITICAL": 0}
    active = 0
    for node in SensorNode.objects.all():
        reading = (
            SensorReading.objects.filter(node=node)
            .select_related("prediction")
            .first()
        )
        if reading is None:
            continue
        active += 1
        pred = getattr(reading, "prediction", None)
        if pred is not None and pred.risk_level in counts:
            counts[pred.risk_level] += 1
    return JsonResponse({
        "normal": counts["NORMAL"],
        "anomaly": counts["ANOMALY"],
        "warning": counts["WARNING"],
        "critical": counts["CRITICAL"],
        "active_sensors": active,
    })


# Levels that mean "current AI state is not normal" for worker
# safety. WARNING/CRITICAL only occur on legacy predictions; they
# are still treated as not-safe (conservative) if they somehow end
# up as a node's latest prediction.
_RISK_LEVELS = {"ANOMALY", "WARNING", "CRITICAL"}


@require_GET
def worker_safety(request):
    """Current workforce-safety state derived ONLY from each active
    node's LATEST SensorReading -> Prediction.

    The Alerts table is deliberately NOT consulted: historical
    anomaly alerts must not keep the status red after recovery.

    Confirmed-risk rule:
      - 0 or 1 anomalous node  -> SAFE
      - 2 or more anomalous nodes simultaneously -> RISK DETECTED
      - any active node lacks a current prediction (and fewer than
        2 are at risk) -> STATUS UNKNOWN (missing analysis is never
        silently treated as SAFE)

    ``anomaly_count`` / ``node_count`` let the UI render
    "X of Y nodes currently showing ANOMALY".
    """
    nodes_out = []
    at_risk = []
    unknown = []

    for node in SensorNode.objects.all():
        reading = (
            SensorReading.objects.filter(node=node)
            .select_related("prediction")
            .first()
        )
        if reading is None:
            continue  # node has never reported -> not active

        pred = getattr(reading, "prediction", None)
        level = pred.risk_level if pred is not None else None

        entry = {
            "node_id": node.node_id,
            "zone": node.zone,
            "risk_level": level or "UNKNOWN",
            "reading_timestamp": reading.timestamp.isoformat(),
        }
        nodes_out.append(entry)

        if level in _RISK_LEVELS:
            at_risk.append(entry)
        elif level != "NORMAL":
            unknown.append(entry)

    # Confirmed risk requires >= 2 simultaneously anomalous nodes.
    if len(at_risk) >= 2:
        status = "RISK DETECTED"
    elif unknown or not nodes_out:
        status = "STATUS UNKNOWN"
    else:
        status = "SAFE"

    return JsonResponse({
        "status": status,
        "anomaly_count": len(at_risk),
        "node_count": len(nodes_out),
        "at_risk": at_risk,
        "unknown": unknown,
        "nodes": nodes_out,
    })


@require_GET
def alerts(request):
    try:
        limit = min(int(request.GET.get("limit", 20)), 100)
    except ValueError:
        limit = 20
    items = Alert.objects.select_related("node", "reading")[:limit]
    return JsonResponse({
        "alerts": [
            {
                "id": a.id,
                "node_id": a.node.node_id,
                "zone": a.node.zone,
                "level": a.level,
                "message": a.message,
                "acknowledged": a.acknowledged,
                "created_at": a.created_at.isoformat(),
                "values": (
                    {k: round(v, 2) for k, v in
                     a.reading.metric_values().items()
                     if v is not None}
                    if a.reading else None
                ),
            }
            for a in items
        ]
    })


# ------------------------------------------------------------------
# Helpers / frontend file serving.
# ------------------------------------------------------------------

def _serialize_reading(reading):
    pred = getattr(reading, "prediction", None)
    return {
        "id": reading.id,
        "node_id": reading.node.node_id,
        "zone": reading.node.zone,
        "lat": reading.node.lat,
        "lng": reading.node.lng,
        "temperature": reading.temperature,
        "tilt": reading.tilt,
        "vibration": reading.vibration,
        "displacement": reading.displacement,
        "crack_width": reading.crack_width,
        "source": reading.source,
        "timestamp": reading.timestamp.isoformat(),
        "prediction": (
            {
                "risk_level": pred.risk_level,
                "confidence": pred.confidence,
                "model_version": pred.model_version,
                "metrics": pred.factors or {},
            }
            if pred else None
        ),
    }


def index(request):
    return frontend_file(request, "index.html")


def frontend_file(request, path):
    """Serve files from the repo's frontend/ directory (prototype)."""
    if path in ("", "index.html"):
        path = "index.html"
    base = settings.FRONTEND_DIR.resolve()
    target = (base / path).resolve()
    if base not in target.parents and target != base:
        raise Http404
    if not target.is_file():
        raise Http404
    content_type = mimetypes.guess_type(str(target))[0] or "text/plain"
    return HttpResponse(target.read_bytes(), content_type=content_type)
