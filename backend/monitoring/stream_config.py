"""
CONTINUOUS SENSOR STREAM configuration (prototype simulator).

This module holds ONLY the tunables for the autonomous simulated
sensor stream plus the canonical metric field names. It contains
NO risk thresholds and NO classification logic — risk analysis is
produced separately (a dedicated AI analyser will write Prediction
rows; see models.py).

All STREAM_* values are arbitrary DEMO values for software testing.
"""

# Metric field names as stored on SensorReading / accepted by ingest.
METRIC_FIELDS = [
    "temperature", "tilt", "vibration", "displacement", "crack_width",
]

# ------------------------------------------------------------------
# CONTINUOUS SENSOR STREAM configuration (prototype simulator).
#
# The simulator generates an autonomous, continuously evolving
# measurement stream per node. It is deliberately INDEPENDENT of
# any risk classification: it does not know or target
# NORMAL/WARNING/CRITICAL bands. Risk analysis happens later,
# downstream, after ingestion — the simulator only produces
# plausible sensor values.
#
# Model: per-node mean-reverting random walk.
#   value[t+1] = value[t]
#                 + (baseline - value[t]) * REVERSION   (pull back)
#                 + gauss(0, sigma * node_noise_scale)  (small noise)
#                 + occasional deviation impulse         (rare events)
# Values are clamped to [0, STREAM_LIMITS[field]] — generous
# physical sanity bounds for the prototype, NOT alert thresholds.
# ------------------------------------------------------------------

# Per-node baseline sensor personality. These are just plausible
# resting values so the streams differ — they are NOT chosen
# to produce any particular risk level.
#
# ``disp_drift`` is the node's sustained subsidence rate for the
# CUMULATIVE displacement stream (mm per tick, always positive —
# these nodes are all subsiding at different rates). It replaces
# the old instantaneous-displacement baseline.
# Drift rates chosen so every node sits DEEP inside the JCF
# training manifold: offline sweeps show sustained drift >= ~1.3
# mm/tick yields ~0% baseline anomaly, while <= ~1.0 drifts off it.
# Nodes still differ in subsidence rate (personality), just all
# within the compatible band.
STREAM_BASELINES = {
    "N01": {"temperature": 31.0, "tilt": 2.4, "vibration": 0.30,
            "disp_drift": 1.4, "crack_width": 1.2, "noise_scale": 1.0},
    "N02": {"temperature": 33.5, "tilt": 3.2, "vibration": 0.42,
            "disp_drift": 1.7, "crack_width": 2.0, "noise_scale": 1.2},
    "N03": {"temperature": 29.0, "tilt": 1.8, "vibration": 0.55,
            "disp_drift": 2.1, "crack_width": 1.0, "noise_scale": 0.9},
    "N04": {"temperature": 35.0, "tilt": 4.0, "vibration": 0.35,
            "disp_drift": 1.5, "crack_width": 2.8, "noise_scale": 1.4},
}

# Fallback baseline for any node not listed above.
STREAM_DEFAULT_BASELINE = {
    "temperature": 31.0, "tilt": 2.5, "vibration": 0.35,
    "disp_drift": 1.5, "crack_width": 1.5,
    "noise_scale": 1.0,
}

# Per-tick Gaussian sigma (standard deviation) for each metric,
# before the node's noise_scale multiplier.
STREAM_NOISE_SIGMA = {
    "temperature": 0.5,     # degC per tick
    "tilt": 0.35,           # deg per tick
    "vibration": 0.08,      # g per tick
    "displacement": 3.0,    # mm per tick
    "crack_width": 0.30,    # mm per tick
}

# Mean reversion: fraction of the gap to baseline closed each tick.
# Small value -> values wander gradually; large -> snaps back fast.
STREAM_REVERSION = 0.02

# Rare "unusual event": per tick, per metric, this probability an
# impulse of DEVIATION_SIGMA_MULTIPLIER * sigma is added. The walk
# then mean-reverts, so deviations decay naturally.
STREAM_DEVIATION_PROBABILITY = 0.04
STREAM_DEVIATION_SIGMA_MULTIPLIER = 8.0

# Generous physical sanity bounds for the prototype stream only.
# NOT related to alert thresholds — just keeps simulated values in
# a plausible range and non-negative.
STREAM_LIMITS = {
    "temperature": 80.0,   # degC
    "tilt": 45.0,          # deg
    "vibration": 5.0,      # g
    "displacement": 5000.0, # mm cumulative (simulator ceiling)
    "crack_width": 50.0,   # mm
}

# ------------------------------------------------------------------
# CUMULATIVE DISPLACEMENT stream.
#
# ``displacement`` is CUMULATIVE ground movement in mm since the
# stream started — the same semantics as the JCF training column
# ``CUMUL.DISP.``. It is generated as an integrated drift process:
#
#   rate[t+1] = rate[t] + (disp_drift - rate[t]) * RATE_REVERSION
#               + gauss(0, RATE_SIGMA)
#   disp[t+1] = clamp(disp[t] + rate[t+1] + gauss(0, INC_SIGMA),
#                     FLOOR, LIMIT)
#
# ``rate`` is the sustained subsidence rate (mm/tick); it wanders
# slowly around the node's ``disp_drift`` so the drift persists
# for many windows instead of flipping every tick. This produces
# displacement windows whose (level, trend, volatility) statistics
# resemble real cumulative-deformation records — steadily subsiding
# ground — rather than the old tight mean-reverting jitter that sat
# far off the JCF training manifold.
# ------------------------------------------------------------------
STREAM_DISP_RATE_REVERSION = 0.03   # per tick pull of rate->drift
STREAM_DISP_RATE_SIGMA = 0.05       # mm/tick noise on the rate
STREAM_DISP_INC_SIGMA = 0.5         # mm/tick noise on increments
STREAM_DISP_FLOOR = 0.0             # cumulative can't go below 0
# Ceiling is far above the Jharia training max (147.84 mm) on
# purpose: displacement_level saturates its quantile at ~148 mm,
# so a larger ceiling costs nothing in model space while giving
# the demo stream hours of headroom before deceleration taper.
STREAM_DISP_LIMIT = 5000.0          # cumulative ceiling (mm)
STREAM_DISP_TAPER_BAND = 500.0      # drift tapers to ~0 over last N mm

# ------------------------------------------------------------------
# RARE TEMPORARY EVENTS (simulator test-event generation ONLY).
#
# Occasionally — independently per node — the raw displacement
# stream is perturbed for a bounded number of ticks, then allowed
# to recover naturally. These are plausible physical departures,
# NOT assigned labels: the AI independently decides whether each
# window is anomalous.
#
#   stall        — subsidence rate collapses toward ~0 (movement
#                  stalls; cumulative displacement flattens)
#   reversal     — rate is driven negative for the event (temporary
#                  uplift / heave against the subsidence trend)
#   volatility   — increment noise is multiplied (erratic movement)
#
# Events never touch temperature/tilt/vibration/crack_width and
# never read or react to AI output.
# ------------------------------------------------------------------
# Probability tuned so events are rare but visible in a demo:
# ~1 event per node per ~5-6 min of stream time; each event's
# 20-reading analysis window means a single event marks roughly
# (duration + window) consecutive readings — enough for the AI to
# flag a sustained unusual period and then recover.
STREAM_EVENT_PROBABILITY = 0.003    # per node per tick
STREAM_EVENT_DURATION = (15, 35)    # ticks the event persists
STREAM_EVENT_KINDS = ("stall", "reversal", "volatility")
STREAM_EVENT_STALL_RATE = 0.05      # mm/tick rate during stall
STREAM_EVENT_REVERSAL_RATE = -1.2   # mm/tick rate during reversal
STREAM_EVENT_VOL_MULT = 20.0        # increment-sigma multiplier
