"""
Prototype risk-analysis baseline.

This module is the PREDICTION INTERFACE of TerraGuard.

Current implementation: a fully transparent, deterministic
threshold-based classifier using the DEMO thresholds defined in
``monitoring.prototype_thresholds``. It is NOT a trained ML model
and makes no claim of predictive accuracy — it only reports whether
the latest reading crosses the configured prototype bands.

Future: when a genuinely labelled mine-subsidence dataset becomes
available, a trained Python model can implement the SAME
``predict()`` signature (or be wrapped by it) without changing the
Django views, models or frontend. See ``MLModelPredictor`` stub
below.
"""

from .prototype_thresholds import METRIC_FIELDS, THRESHOLDS

LEVELS = ("NORMAL", "WARNING", "CRITICAL")
LEVEL_RANK = {"NORMAL": 0, "WARNING": 1, "CRITICAL": 2}

# Identifier stored on every Prediction so the provenance of the
# result is always clear in the database.
BASELINE_MODEL_VERSION = "threshold-baseline-v1 (prototype, not ML)"


def classify_value(value, warning, critical):
    """Classify a single metric value against its thresholds.

    Boundary rule (>=): value == warning -> WARNING,
    value == critical -> CRITICAL. Values just below stay lower.
    """
    if value >= critical:
        return "CRITICAL"
    if value >= warning:
        return "WARNING"
    return "NORMAL"


def predict(reading_values):
    """Classify a dict of metric values -> prediction result dict.

    ``reading_values`` must contain the four METRIC_FIELDS keys
    (floats). Returns a dict with per-metric detail and the overall
    worst-case ``risk_level``.
    """
    metrics = {}
    overall = "NORMAL"

    for field in METRIC_FIELDS:
        value = float(reading_values[field])
        cfg = THRESHOLDS[field]
        level = classify_value(value, cfg["warning"], cfg["critical"])
        metrics[field] = {
            "value": value,
            "unit": cfg["unit"],
            "warning_threshold": cfg["warning"],
            "critical_threshold": cfg["critical"],
            "level": level,
        }
        if LEVEL_RANK[level] > LEVEL_RANK[overall]:
            overall = level

    return {
        "risk_level": overall,
        "model_version": BASELINE_MODEL_VERSION,
        "metrics": metrics,
    }


class ThresholdBaselinePredictor:
    """Predictor wrapper — the swappable prediction interface.

    A future ``TrainedModelPredictor`` can implement the same
    ``predict(reading_values) -> dict`` contract and be selected in
    the ingestion service without touching views/models/frontend.
    """

    def predict(self, reading_values):
        return predict(reading_values)


# Default predictor used by the ingestion pipeline.
default_predictor = ThresholdBaselinePredictor()


class MLModelPredictor:
    """STUB for a future genuinely trained ML model.

    Not implemented: no labelled mine-subsidence dataset exists in
    this project, and fabricating one would produce meaningless
    accuracy claims. When data is available, implement
    ``predict(reading_values)`` here (load a pickled/sklearn model
    from disk), then point ``default_predictor`` at an instance of
    this class — nothing else needs to change.
    """

    def predict(self, reading_values):  # pragma: no cover
        raise NotImplementedError(
            "No trained model available yet. Train on real labelled "
            "mine data first, then implement this method."
        )
