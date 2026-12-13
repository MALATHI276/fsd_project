"""Machine-learning components for TerraGuard.

``iforest``   — pure-NumPy Isolation Forest + quantile mapper
                (scikit-learn is unavailable in this environment).
``train``     — offline training script (run explicitly, NOT at
                Django startup).
Artifacts live in ``artifacts/`` and are loaded lazily by
``monitoring.analyzer`` at inference time.
"""
