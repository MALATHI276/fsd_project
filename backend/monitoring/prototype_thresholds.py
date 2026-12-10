"""
PROTOTYPE / DEMO THRESHOLDS — NOT FOR REAL MINE DEPLOYMENT.

=====================================================================
WARNING
=====================================================================
The values below are ARBITRARY DEMO VALUES chosen only so the
prototype software can be exercised end-to-end (normal / warning /
critical). They are NOT calibrated against any real coal-mine data
and are NOT "officially safe" or universally correct limits.

Real mine subsidence thresholds depend on:
  * local geology and overburden properties,
  * mining method and panel geometry,
  * sensor type, mounting and orientation,
  * site-specific operational conditions.

Before any field deployment these MUST be calibrated and validated
using real mine monitoring data together with mining/geotechnical
domain experts.
=====================================================================

This module is the SINGLE configurable location for all threshold
values used by the prototype. Do not scatter threshold numbers
throughout the codebase — import from here.
"""

# ------------------------------------------------------------------
# Per-metric DEMO thresholds.
#
# A reading is classified per metric as:
#   value >= critical  -> CRITICAL
#   value >= warning   -> WARNING   (and < critical)
#   otherwise          -> NORMAL
# Boundary rule: a value EXACTLY equal to a threshold counts as the
# higher band (>=). This is deliberate and tested.
# ------------------------------------------------------------------

THRESHOLDS = {
    # Tilt / inclination measured by MPU6050-class sensor (degrees)
    "tilt": {
        "unit": "deg",
        "warning": 5.0,
        "critical": 10.0,
    },
    # Vibration / acceleration measured by ADXL345-class sensor (g)
    "vibration": {
        "unit": "g",
        "warning": 1.0,
        "critical": 2.0,
    },
    # Ground displacement (mm)
    "displacement": {
        "unit": "mm",
        "warning": 50.0,
        "critical": 100.0,
    },
    # Crack width (mm)
    "crack_width": {
        "unit": "mm",
        "warning": 5.0,
        "critical": 10.0,
    },
}

# Metric field names as stored on SensorReading / accepted by ingest.
METRIC_FIELDS = ["tilt", "vibration", "displacement", "crack_width"]

# ------------------------------------------------------------------
# DEMO simulator scenario profiles.
#
# Each scenario produces values that intentionally land inside the
# intended band relative to THRESHOLDS above:
#   normal   -> comfortably below warning thresholds
#   warning  -> between warning and critical thresholds
#   critical -> at/above critical thresholds
# Small random jitter is added at generation time; the "target" is
# the centre of the intended band.
# ------------------------------------------------------------------

SCENARIOS = {
    "normal": {
        "description": "All metrics comfortably below warning thresholds",
        "tilt": {"mean": 2.0, "jitter": 0.3},
        "vibration": {"mean": 0.30, "jitter": 0.05},
        "displacement": {"mean": 8.0, "jitter": 1.5},
        "crack_width": {"mean": 1.2, "jitter": 0.2},
    },
    "warning": {
        "description": "All metrics between warning and critical thresholds",
        "tilt": {"mean": 7.0, "jitter": 0.6},
        "vibration": {"mean": 1.4, "jitter": 0.15},
        "displacement": {"mean": 65.0, "jitter": 5.0},
        "crack_width": {"mean": 6.5, "jitter": 0.5},
    },
    "critical": {
        "description": "All metrics at/above critical thresholds",
        "tilt": {"mean": 12.0, "jitter": 0.8},
        "vibration": {"mean": 2.4, "jitter": 0.2},
        "displacement": {"mean": 120.0, "jitter": 8.0},
        "crack_width": {"mean": 12.0, "jitter": 0.8},
    },
}

VALID_SCENARIOS = sorted(SCENARIOS.keys())

DEFAULT_SCENARIO = "normal"
