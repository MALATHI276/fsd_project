"""Runtime AI anomaly analysis for TerraGuard.

Pipeline per reading:

    SensorReading (SQLite)
        -> live deformation features (level / trend / vol / vol)
        -> quantile-map into the Jharia training distribution
        -> trained unsupervised model (see monitoring.ml.train)
        -> ANOMALY / NORMAL + rarity confidence
        -> exactly one Prediction row (+ Alert on anomaly onset)

The model artifact is loaded lazily on first use and cached. If
the artifact is missing or inference fails, ``analyze_reading``
returns ``None`` — sensor ingestion is NEVER blocked by AI
failure. No thresholds are used anywhere in this module; the only
cut-off is the contamination quantile learned at training time.
"""

import logging
from pathlib import Path

import joblib
import numpy as np
from django.conf import settings
from django.db import transaction

from .models import Alert, Prediction, SensorReading

logger = logging.getLogger(__name__)

ARTIFACT_PATH = (
    Path(__file__).resolve().parent / "ml" / "artifacts" / "model.joblib"
)

# How many recent readings per node feed the windowed features.
FEATURE_WINDOW = 20

_artifact = None
_artifact_loaded = False


def _get_artifact():
    """Lazy-load the trained model artifact (once per process)."""
    global _artifact, _artifact_loaded
    if _artifact_loaded:
        return _artifact
    _artifact_loaded = True
    try:
        if not ARTIFACT_PATH.is_file():
            logger.warning("AI artifact missing: %s", ARTIFACT_PATH)
            return None
        _artifact = joblib.load(ARTIFACT_PATH)
        logger.info(
            "AI model loaded: %s (%s)",
            _artifact.get("model_version"),
            _artifact.get("trained_on"),
        )
    except Exception:
        logger.exception("Failed to load AI artifact")
        _artifact = None
    return _artifact


# ------------------------------------------------------------------
# Live feature extraction — mirrors the training feature semantics.
# ------------------------------------------------------------------

def _window_displacements(reading, window=FEATURE_WINDOW):
    """Displacement series for this node, oldest -> newest,
    ending at ``reading``."""
    qs = (
        SensorReading.objects.filter(node=reading.node)
        .order_by("-timestamp")
        .values_list("displacement", flat=True)[:window]
    )
    series = list(reversed(list(qs)))
    if not series or series[-1] != reading.displacement:
        series.append(reading.displacement)
    return np.asarray(series, dtype=float)


def _live_features(reading):
    """Compute the 4 model features from live sensor data.

    Feature semantics match the training columns:
      displacement_level  <- CUMUL.DISP.   (current displacement, mm)
      displacement_trend  <- VEL           (per-tick drift, mm/tick)
      velocity_volatility <- SIGMA VEL     (std of per-tick deltas)
      series_volatility   <- STDEV         (std of window displacements)

    Units differ from the SAR training data (mm/tick vs mm/yr);
    the quantile mapper absorbs monotone unit differences by
    mapping each value to its rank in the training distribution.
    """
    series = _window_displacements(reading)
    level = float(series[-1])
    if len(series) >= 2:
        diffs = np.diff(series)
        trend = float(diffs.mean())
        vel_vol = float(diffs.std()) if len(diffs) > 1 else 0.0
    else:
        trend = vel_vol = 0.0
    series_vol = float(series.std()) if len(series) > 1 else 0.0
    return {
        "displacement_level": level,
        "displacement_trend": trend,
        "velocity_volatility": vel_vol,
        "series_volatility": series_vol,
    }


# ------------------------------------------------------------------
# Inference + persistence
# ------------------------------------------------------------------

def _rarity_confidence(artifact, score):
    """Empirical rarity: fraction of training scores below ``score``.

    Returns a value in [0, 1]; ~1.0 means 'more anomalous than
    almost the entire training set'. Model-agnostic — works for
    IsolationForest scores and raw distance scores alike.
    """
    train_scores = artifact.get("train_scores")
    if train_scores is None or len(train_scores) == 0:
        return None
    idx = int(np.searchsorted(train_scores, score, side="right"))
    return round(idx / len(train_scores), 4)


def analyze_reading(reading):
    """Run the AI model on a stored SensorReading.

    Creates exactly one Prediction row (and an Alert when the
    node transitions INTO ANOMALY). Returns the Prediction, or
    ``None`` when the model is unavailable / inference fails.
    """
    artifact = _get_artifact()
    if artifact is None:
        return None

    try:
        model = artifact["model"]
        qmap = artifact["quantile_mapper"]
        names = artifact["feature_names"]

        feats = _live_features(reading)
        vector = np.array(
            [[feats[n] for n in names]], dtype=float
        )
        quantiles = qmap.transform(vector)[0]

        score = float(model.decision_function(quantiles)[0])
        is_anomaly = int(model.predict(quantiles)[0]) == 1
        label = "ANOMALY" if is_anomaly else "NORMAL"
        confidence = _rarity_confidence(artifact, score)

        factors = {
            "features": {
                n: round(feats[n], 6) for n in names
            },
            "quantiles": {
                n: round(float(q), 4)
                for n, q in zip(names, quantiles)
            },
            "model_score": round(score, 6),
            "threshold": getattr(model, "threshold_", None),
        }

        with transaction.atomic():
            prediction = Prediction.objects.create(
                reading=reading,
                risk_level=label,
                confidence=confidence,
                factors=factors,
                model_version=artifact["model_version"],
            )

            # Alert on anomaly ONSET only: the node's previous
            # prediction (if any) was not ANOMALY.
            if is_anomaly:
                prev = (
                    Prediction.objects.filter(reading__node=reading.node)
                    .exclude(reading=reading)
                    .order_by("-reading__timestamp")
                    .first()
                )
                if prev is None or prev.risk_level != "ANOMALY":
                    Alert.objects.create(
                        node=reading.node,
                        reading=reading,
                        level="ANOMALY",
                        message=(
                            f"{reading.node.node_id} "
                            f"({reading.node.zone}): unusual "
                            f"deformation pattern detected "
                            f"(rarity {confidence})."
                        ),
                    )
        return prediction
    except Exception:
        logger.exception("AI analysis failed for reading %s", reading.id)
        return None
