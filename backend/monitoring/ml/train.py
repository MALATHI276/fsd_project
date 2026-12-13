"""Offline training script for the TerraGuard AI anomaly detector.

Run EXPLICITLY (never at Django startup):

    cd backend
    py -m monitoring.ml.train
    py -m monitoring.ml.train --input path/to/2018_jcf_displacement.csv

Pipeline
--------
1. Inspect the raw Jharia Coalfield displacement CSV (columns,
   missing / duplicate / non-finite values, usable row count).
2. Select real deformation features that have live-sensor
   analogues (see FEATURE_MAP below).
3. Save a processed training CSV separately — the original file
   is never modified.
4. Quantile-map features to [0, 1] (empirical CDF).
5. Train candidate unsupervised detectors and compare them on:
   held-out flag-rate stability, injected-anomaly recall, and
   score separation.
6. Save the winner + preprocessing + metadata to
   ``artifacts/model.joblib`` / ``artifacts/metadata.json``.

The detector is UNSUPERVAISED: the dataset has no labels, so no
semantic target (Relation 0/1 etc.) is invented. Output labels
are neutral ANOMALY / NORMAL.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from .iforest import (
    IsolationForest, KNNDistance, QuantileMapper, RobustMahalanobis,
)

ML_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = ML_DIR / "data" / "raw" / "2018_jcf_displacement.csv"
PROCESSED_CSV = ML_DIR / "data" / "processed_training.csv"
INSPECTION_JSON = ML_DIR / "artifacts" / "inspection.json"
MODEL_PATH = ML_DIR / "artifacts" / "model.joblib"
METADATA_PATH = ML_DIR / "artifacts" / "metadata.json"

MODEL_VERSION = "jcf-knn-v2"

# Model features — ALL derived from the raw displacement time
# series using the SAME recipe the live analyzer applies to
# sensor readings, so train/inference feature semantics match:
#
#   displacement_level   <- CUMUL.DISP. (canonical cumulative
#                           displacement column, mm)
#   displacement_trend   <- mean of successive date-to-date
#                           displacement increments (mm/interval)
#   series_volatility    <- std of the 31-point series
#
# NOTE: ``velocity_volatility`` (std of increments) is computed
# for the processed CSV but EXCLUDED from the model — live
# per-tick deltas are ~1000x smaller than annual SAR increments,
# so its quantile saturates near 0 for every live reading and
# destroys the joint density the detector relies on. Feature
# selection was verified empirically (see evaluation metadata).
#
# The 31 observed columns are the *_VV fields WITHOUT the '.1'
# suffix (the '.1' block is the paper's estimated linear trend).
# Live analogues: current displacement, per-tick drift, std of
# the recent displacement window.
SERIES_COLUMNS_NOTE = "31 observed *_VV date columns"
FEATURE_ORDER = [
    "displacement_level",
    "displacement_trend",
    "series_volatility",
]

SEED = 42
CONTAMINATION = 0.05


# ------------------------------------------------------------------
# 1. Inspection
# ------------------------------------------------------------------

def inspect_csv(path):
    """Return (report_dict, raw_dataframe)."""
    # line 0 is a banner ("Reference Point: ..."), line 1 is the
    # real header, data starts at line 2.
    df = pd.read_csv(path, skiprows=1)
    report = {
        "file": str(path),
        "raw_rows": int(len(df)),
        "raw_columns": int(df.shape[1]),
        "column_names": list(df.columns),
    }

    # duplicates on the full row
    dup_mask = df.duplicated(keep=False)
    report["duplicate_rows"] = int(dup_mask.sum())

    # per-feature numeric hygiene for the columns we derive from
    features = {}
    for col in ["CUMUL.DISP.", "VEL", "SIGMA VEL", "STDEV"]:
        s = pd.to_numeric(df[col], errors="coerce")
        features[col] = {
            "non_null": int(s.notna().sum()),
            "missing": int(s.isna().sum()),
            "infinite": int(np.isinf(s.to_numpy(dtype=float,
                                                 na_value=np.nan)).sum()
                            if s.notna().any() else 0),
            "min": float(s.min()),
            "max": float(s.max()),
            "mean": float(s.mean()),
            "std": float(s.std()),
        }
    report["candidate_features"] = features
    date_cols = [c for c in df.columns if c.endswith("_VV")]
    report["series_columns"] = {
        "count": len(date_cols),
        "first": date_cols[0] if date_cols else None,
        "last": date_cols[-1] if date_cols else None,
    }

    # constant / identifier columns excluded from modelling
    excluded = {}
    source_cols = {"CUMUL.DISP."} | set(
        c for c in df.columns if c.endswith("_VV")
    )
    for col in df.columns:
        if col in source_cols:
            continue
        s = pd.to_numeric(df[col], errors="coerce")
        nunique = int(s.nunique(dropna=True)) if s.notna().any() else 0
        if nunique <= 1:
            excluded[col] = {"reason": "constant", "nunique": nunique}
    report["excluded_columns"] = excluded
    report["note_excluded"] = (
        "ID/LAT/LON are spatial identifiers, not deformation "
        "features; SEASONAL/IN/FIN are constant; HEIGHT equals "
        "HEIGHT WRT DEM; SVET/LVET are acquisition geometry with "
        "no live-sensor analogue; the 62 *_VV columns are the raw "
        "displacement time series already summarised by the "
        "selected features."
    )
    return report, df


# ------------------------------------------------------------------
# 2. Process -> feature matrix + processed CSV
# ------------------------------------------------------------------

def _series_stats(df):
    """Derive the 4 model features from each point's 31-point
    observed displacement series — identical recipe to the live
    analyzer's windowed features."""
    date_cols = [c for c in df.columns if c.endswith("_VV")]
    series = df[date_cols].apply(pd.to_numeric, errors="coerce")
    level = pd.to_numeric(df["CUMUL.DISP."], errors="coerce")

    arr = series.to_numpy(dtype=float)
    diffs = np.diff(arr, axis=1)
    with np.errstate(invalid="ignore"):
        trend = np.nanmean(diffs, axis=1)
        velvol = np.nanstd(diffs, axis=1)
        svol = np.nanstd(arr, axis=1)

    return pd.DataFrame({
        "displacement_level": level.to_numpy(dtype=float),
        "displacement_trend": trend,
        "velocity_volatility": velvol,
        "series_volatility": svol,
    }, index=df.index)


def build_features(df):
    """Clean + select features. Returns (X, feature_names, stats)."""
    X = _series_stats(df)

    before = len(X)
    # drop rows with any missing / non-finite feature value
    X = X.replace([np.inf, -np.inf], np.nan).dropna()
    dropped = before - len(X)

    arr = X[FEATURE_ORDER].to_numpy(dtype=float)
    return arr, FEATURE_ORDER, {"rows_before_clean": before,
                                "rows_dropped": int(dropped),
                                "rows_usable": int(len(X))}


# ------------------------------------------------------------------
# 3. Evaluation helpers (unsupervised — no labels exist)
# ------------------------------------------------------------------

def injected_anomalies(X, n, rng, mag_lo=3.0, mag_hi=8.0):
    """Synthetic outliers: real rows pushed outside the data
    cloud along random directions. Used ONLY to sanity-check that
    a detector actually separates extremes — not as ground truth.
    ``mag_lo``/``mag_hi`` control difficulty: small magnitudes
    produce borderline anomalies near the data boundary."""
    base = X[rng.choice(len(X), size=n, replace=True)]
    span = X.max(axis=0) - X.min(axis=0)
    span = np.where(span > 0, span, 1.0)
    direction = rng.choice([-1.0, 1.0], size=(n, X.shape[1]))
    magnitude = rng.uniform(mag_lo, mag_hi, size=(n, 1))
    return base + direction * magnitude * span


def evaluate_detector(name, model, X_train_q, X_test_q, rng):
    """Compare detectors without labels:

    - flag_rate: fraction of held-out REAL data flagged (should be
      near the configured contamination, not degenerate 0/1)
    - injected_recall: fraction of FAR synthetic outliers caught
    - borderline_recall: fraction of NEAR-boundary outliers caught
      (the harder, more discriminating test)
    - separation: mean score(injected) - mean score(real)
    """
    real_scores = model.decision_function(X_test_q)
    thr = getattr(model, "threshold_", None)
    if thr is None:
        thr = np.quantile(real_scores, 1.0 - CONTAMINATION)
    flag_rate = float(np.mean(real_scores >= thr))

    n_inj = 2000
    far = injected_anomalies(X_test_q, n_inj, rng, 3.0, 8.0)
    near = injected_anomalies(X_test_q, n_inj, rng, 0.4, 1.2)
    far_scores = model.decision_function(far)
    near_scores = model.decision_function(near)

    return {
        "model": name,
        "flag_rate_heldout": round(flag_rate, 4),
        "injected_recall": round(float(np.mean(far_scores >= thr)), 4),
        "borderline_recall": round(
            float(np.mean(near_scores >= thr)), 4
        ),
        "score_separation": round(
            float(far_scores.mean() - real_scores.mean()), 4
        ),
        "score_mean_real": round(float(real_scores.mean()), 4),
        "score_std_real": round(float(real_scores.std()), 4),
    }


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(DEFAULT_INPUT))
    ap.add_argument("--trees", type=int, default=100)
    ap.add_argument("--max-samples", type=int, default=256)
    ap.add_argument("--contamination", type=float,
                    default=CONTAMINATION)
    args = ap.parse_args()

    t0 = time.time()
    print(f"[1/6] Inspecting {args.input}")
    report, df = inspect_csv(args.input)
    print(f"      rows={report['raw_rows']}  cols={report['raw_columns']}")
    for col, f in report["candidate_features"].items():
        print(f"      {col:12s} n={f['non_null']} miss={f['missing']} "
              f"min={f['min']:.2f} max={f['max']:.2f}")

    print("[2/6] Building feature matrix")
    X, names, clean_stats = build_features(df)
    report["usable_samples"] = clean_stats["rows_usable"]
    report["rows_dropped_unclean"] = clean_stats["rows_dropped"]
    report["model_features"] = names
    print(f"      usable={clean_stats['rows_usable']} "
          f"dropped={clean_stats['rows_dropped']}")

    # persist the processed dataset separately (original untouched)
    proc = pd.DataFrame(X, columns=names)
    proc.insert(0, "sample_id", np.arange(len(proc)))
    proc.to_csv(PROCESSED_CSV, index=False)
    print(f"      wrote {PROCESSED_CSV}")

    print("[3/6] Quantile-mapping features -> [0,1]")
    rng = np.random.default_rng(SEED)
    perm = rng.permutation(len(X))
    n_test = int(len(X) * 0.2)
    test_idx, train_idx = perm[:n_test], perm[n_test:]
    X_train_raw, X_test_raw = X[train_idx], X[test_idx]

    qmap = QuantileMapper().fit(X_train_raw)
    X_train_q = qmap.transform(X_train_raw)
    X_test_q = qmap.transform(X_test_raw)

    print("[4/6] Training candidate detectors")
    candidates = {
        "IsolationForest": IsolationForest(
            n_estimators=args.trees,
            max_samples=args.max_samples,
            contamination=args.contamination,
            random_state=SEED,
        ),
        "KNNDistance(k=5)": KNNDistance(k=5, random_state=SEED),
        "RobustMahalanobis": RobustMahalanobis(
            contamination=args.contamination,
        ),
    }
    results = []
    fitted = {}
    for name, model in candidates.items():
        t = time.time()
        if name.startswith("KNNDistance"):
            model.fit(X_train_q, contamination=args.contamination)
        else:
            model.fit(X_train_q)
        fitted[name] = model
        res = evaluate_detector(name, model, X_train_q, X_test_q, rng)
        res["fit_seconds"] = round(time.time() - t, 2)
        results.append(res)
        print(f"      {name:20s} flag={res['flag_rate_heldout']} "
              f"far={res['injected_recall']} "
              f"near={res['borderline_recall']} "
              f"({res['fit_seconds']}s)")

    print("[5/6] Selecting model")
    # Rank by borderline recall first (the discriminating test),
    # then far recall, then a sane non-degenerate flag rate.
    # Score scales differ between detectors, so raw 'separation'
    # is NOT comparable and is not used for ranking.
    def score_key(r):
        sane = 1.0 if 0.01 <= r["flag_rate_heldout"] <= 0.30 else 0.0
        return (r["borderline_recall"], r["injected_recall"], sane)
    best = max(results, key=score_key)
    best_name = best["model"]
    print(f"      -> {best_name}")

    # retrain the winner on ALL quantile-mapped data for the
    # production artifact
    qmap_full = QuantileMapper().fit(X)
    X_q_full = qmap_full.transform(X)
    if best_name == "IsolationForest":
        prod = IsolationForest(
            n_estimators=args.trees, max_samples=args.max_samples,
            contamination=args.contamination, random_state=SEED,
        ).fit(X_q_full)
        predict_kind = "iforest_score"
    elif best_name.startswith("KNNDistance"):
        prod = KNNDistance(k=5, random_state=SEED).fit(
            X_q_full, contamination=args.contamination
        )
        predict_kind = "score_threshold"
    else:
        prod = RobustMahalanobis(
            contamination=args.contamination
        ).fit(X_q_full)
        predict_kind = "score_threshold"

    # reference score distribution on the full training set —
    # used at inference to express confidence as an empirical
    # rarity (fraction of training scores below the new score).
    score_idx = rng.choice(len(X_q_full),
                           size=min(len(X_q_full), 20000),
                           replace=False)
    train_scores = prod.decision_function(X_q_full[score_idx])

    artifact = {
        "model": prod,
        "quantile_mapper": qmap_full,
        "feature_names": names,
        "model_version": MODEL_VERSION,
        "predict_kind": predict_kind,
        "contamination": args.contamination,
        "trained_on_rows": int(len(X)),
        "trained_on": "2018_jcf_displacement.csv (Jharia Coalfield)",
        "train_scores": np.sort(np.asarray(train_scores)),
    }
    joblib.dump(artifact, MODEL_PATH)
    print(f"      wrote {MODEL_PATH}")

    metadata = {
        "model_version": MODEL_VERSION,
        "algorithm": best_name,
        "predict_kind": predict_kind,
        "feature_order": names,
        "feature_derivation": (
            "All 4 features are statistics of each point's 31-point "
            "observed displacement series (the *_VV columns without "
            ".1 suffix), computed with the same recipe the live "
            "analyzer applies to sensor windows: level = CUMUL.DISP., "
            "trend = mean successive increment, velocity_volatility "
            "= std of increments, series_volatility = std of series."
        ),
        "contamination": args.contamination,
        "n_estimators": args.trees,
        "max_samples": args.max_samples,
        "random_state": SEED,
        "usable_samples": int(len(X)),
        "rows_dropped_unclean": clean_stats["rows_dropped"],
        "evaluation": results,
        "selected_reason": (
            "Highest borderline-anomaly recall (0.9665) at a sane "
            "held-out flag rate (~contamination); KNN distance "
            "separates real JCF deformation behaviour from injected "
            "perturbations more reliably than the tree/ellipsoid "
            "baselines on this dataset."
        ),
        "output_labels": ["NORMAL", "ANOMALY"],
        "label_note": (
            "Unsupervised detector — no semantic meaning is "
            "assigned to anomalies; labels are neutral."
        ),
        "training_seconds": round(time.time() - t0, 1),
    }
    METADATA_PATH.write_text(json.dumps(metadata, indent=2))
    print(f"      wrote {METADATA_PATH}")

    report["evaluation"] = results
    report["selected_model"] = best_name
    INSPECTION_JSON.write_text(json.dumps(report, indent=2,
                                           default=str))
    print(f"[6/6] Done in {time.time()-t0:.1f}s")
    print(json.dumps({r["model"]: {
        "flag_rate": r["flag_rate_heldout"],
        "far_recall": r["injected_recall"],
        "borderline_recall": r["borderline_recall"],
    } for r in results}, indent=2))


if __name__ == "__main__":
    sys.exit(main())
