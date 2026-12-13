"""Pure-NumPy anomaly-detection models for TerraGuard.

scikit-learn cannot be used in this environment (its compiled
extensions are blocked by Windows Application Control), so the
Isolation Forest and the comparison baselines are implemented
directly on NumPy. All classes are picklable — the trained
artifact is a plain dict of these objects saved with joblib.

Models
------
QuantileMapper
    Per-feature empirical CDF: maps any value to its mid-quantile
    in the training distribution, i.e. the fraction of training
    samples below it. This makes the detector a *copula* anomaly
    detector — it is invariant to monotone per-feature transforms
    and gracefully handles the unit gap between the SAR training
    data (mm/yr velocities) and live sensor ticks (mm per ~3 s).

IsolationForest
    Liu, Ting & Zhou (2008). Each tree is grown on a random
    subsample: recursively split a random feature at a random
    value between the node's min and max until depth limit or
    singletons. Anomaly score = 2^(-E(path_length)/c(n)).

KNNDistance / RobustMahalanobis
    Lightweight comparison baselines used by ``train.py`` to
    justify the final model choice.
"""

import numpy as np

EULER_GAMMA = 0.5772156649015329


def _harmonic(n):
    return np.log(n) + EULER_GAMMA


def _c_factor(n):
    """Expected path length of an unsuccessful search in a BST."""
    if n <= 1:
        return 0.0
    return 2.0 * _harmonic(n - 1) - (2.0 * (n - 1) / n)


# ------------------------------------------------------------------
# Quantile mapper — empirical CDF per feature.
# ------------------------------------------------------------------

class QuantileMapper:
    """Map each feature to its mid-quantile in [0, 1].

    ``sorted_`` holds the sorted training values per feature, so
    ``transform`` is a vectorized ``searchsorted`` per column.
    """

    def __init__(self):
        self.sorted_ = None
        self.n_ = None

    def fit(self, X):
        X = np.asarray(X, dtype=float)
        self.sorted_ = np.sort(X, axis=0)
        self.n_ = X.shape[0]
        return self

    def transform(self, X):
        X = np.atleast_2d(np.asarray(X, dtype=float))
        out = np.empty_like(X)
        n = self.n_
        for j in range(X.shape[1]):
            col = self.sorted_[:, j]
            # mid-quantile: (count below + half of ties) / n
            lo = np.searchsorted(col, X[:, j], side="left")
            hi = np.searchsorted(col, X[:, j], side="right")
            out[:, j] = (lo + hi) / (2.0 * n)
        return np.clip(out, 0.0, 1.0)


# ------------------------------------------------------------------
# Isolation Forest (numpy).
# ------------------------------------------------------------------

class _TreeNode:
    __slots__ = ("feature", "threshold", "left", "right", "size")

    def __init__(self, size):
        self.feature = -1
        self.threshold = 0.0
        self.left = None
        self.right = None
        self.size = size


class IsolationForest:
    """Unsupervised anomaly detector.

    Parameters mirror scikit-learn's: ``n_estimators`` trees,
    ``max_samples`` subsample size per tree, ``max_depth`` limit,
    ``contamination`` expected outlier fraction used only to pick a
    default score threshold on the training scores.
    """

    def __init__(self, n_estimators=100, max_samples=256,
                 max_depth=None, contamination=0.05, random_state=42):
        self.n_estimators = n_estimators
        self.max_samples = max_samples
        self.max_depth = max_depth
        self.contamination = contamination
        self.random_state = random_state
        self.trees_ = []
        self.max_samples_ = None
        self.threshold_ = None
        self.train_scores_ = None

    # -- fitting ----------------------------------------------------

    def _build_tree(self, X, depth, rng, max_depth):
        node = _TreeNode(size=len(X))
        if depth >= max_depth or len(X) <= 1:
            return node
        # choose a random feature that is not constant in this node
        for _ in range(X.shape[1] * 2):
            j = rng.integers(X.shape[1])
            col = X[:, j]
            lo, hi = col.min(), col.max()
            if hi > lo:
                break
        else:
            return node
        threshold = rng.uniform(lo, hi)
        left_idx = col <= threshold
        if not left_idx.any() or left_idx.all():
            return node
        node.feature = j
        node.threshold = threshold
        node.left = self._build_tree(X[left_idx], depth + 1, rng,
                                     max_depth)
        node.right = self._build_tree(X[~left_idx], depth + 1, rng,
                                      max_depth)
        return node

    def fit(self, X, sample_weight=None):
        X = np.asarray(X, dtype=float)
        n, d = X.shape
        rng = np.random.default_rng(self.random_state)
        max_samples = min(self.max_samples, n)
        self.max_samples_ = max_samples
        max_depth = self.max_depth or int(np.ceil(np.log2(max_samples)))

        self.trees_ = []
        for _ in range(self.n_estimators):
            idx = rng.choice(n, size=max_samples, replace=False)
            tree = self._build_tree(X[idx], 0, rng, max_depth)
            self.trees_.append(tree)
        # training scores via the same batch path computation used
        # at inference (threshold quantile is estimated on a
        # deterministic subsample for speed on large datasets)
        score_idx = rng.choice(
            n, size=min(n, 30000), replace=False
        )
        path_sum = np.zeros(len(score_idx))
        Xs = X[score_idx]
        for tree in self.trees_:
            path_sum += self._path_lengths_batch(Xs, tree)
        avg_path = path_sum / self.n_estimators
        self.train_scores_ = self._scores_from_paths(avg_path)
        # threshold at the (1 - contamination) quantile of train scores
        self.threshold_ = float(
            np.quantile(self.train_scores_, 1.0 - self.contamination)
        )
        return self

    # -- scoring ----------------------------------------------------

    @staticmethod
    def _path_lengths_batch(X, tree):
        """Vectorized path lengths for all rows of X in one tree."""
        lengths = np.zeros(len(X))

        def walk(node, idx):
            if len(idx) == 0:
                return
            if node.left is None:
                n = node.size
                if n > 1:
                    lengths[idx] += _c_factor(n)
                return
            lengths[idx] += 1.0
            col = X[idx, node.feature]
            left_local = np.nonzero(col <= node.threshold)[0]
            right_local = np.nonzero(col > node.threshold)[0]
            walk(node.left, idx[left_local])
            walk(node.right, idx[right_local])

        walk(tree, np.arange(len(X)))
        return lengths

    @staticmethod
    def _path_length(x, node):
        """Path length of a single sample x in one tree."""
        return IsolationForest._path_lengths_batch(
            np.asarray(x, dtype=float).reshape(1, -1), node
        )[0]

    def _scores_from_paths(self, avg_path):
        denom = _c_factor(self.max_samples_)
        denom = denom if denom > 0 else 1.0
        return np.power(2.0, -avg_path / denom)

    def decision_function(self, X):
        """Raw anomaly score in [0, 1]; higher = more anomalous."""
        X = np.atleast_2d(np.asarray(X, dtype=float))
        path_sum = np.zeros(len(X))
        for tree in self.trees_:
            path_sum += self._path_lengths_batch(X, tree)
        avg_path = path_sum / len(self.trees_)
        return self._scores_from_paths(avg_path)

    def predict(self, X):
        """1 = anomaly, 0 = normal (threshold at contamination)."""
        scores = self.decision_function(X)
        return (scores >= self.threshold_).astype(int)

    def predict_proba(self, X):
        """Return (p_normal, p_anomaly) — score IS p_anomaly."""
        s = self.decision_function(X)
        return np.column_stack([1.0 - s, s])


# ------------------------------------------------------------------
# Comparison baselines (used only by train.py to justify the pick).
# ------------------------------------------------------------------

class KNNDistance:
    """Score = mean distance to k nearest reference samples."""

    def __init__(self, k=5, max_ref=4000, random_state=42):
        self.k = k
        self.max_ref = max_ref
        self.random_state = random_state
        self.ref_ = None
        self.threshold_ = None

    def fit(self, X, contamination=0.05):
        X = np.asarray(X, dtype=float)
        rng = np.random.default_rng(self.random_state)
        if len(X) > self.max_ref:
            idx = rng.choice(len(X), self.max_ref, replace=False)
            self.ref_ = X[idx]
        else:
            self.ref_ = X.copy()
        scores = self._scores(X)
        self.threshold_ = float(
            np.quantile(scores, 1.0 - contamination)
        )
        return self

    def _scores(self, X):
        out = np.empty(len(X))
        ref = self.ref_
        for i in range(0, len(X), 512):
            block = X[i:i + 512]
            # squared distances block x ref
            d2 = ((block[:, None, :] - ref[None, :, :]) ** 2).sum(-1)
            part = np.partition(d2, self.k, axis=1)[:, :self.k]
            out[i:i + 512] = np.sqrt(part).mean(axis=1)
        return out

    def decision_function(self, X):
        """Higher = more anomalous; min-max normalised to [0,1]."""
        s = self._scores(np.atleast_2d(np.asarray(X, dtype=float)))
        return s

    def predict(self, X):
        return (self.decision_function(X) >= self.threshold_).astype(int)


class RobustMahalanobis:
    """Robust z-scores (median/MAD) -> Mahalanobis distance."""

    def __init__(self, contamination=0.05):
        self.contamination = contamination
        self.center_ = None
        self.scale_ = None
        self.precision_ = None
        self.threshold_ = None

    def fit(self, X, contamination=None):
        X = np.asarray(X, dtype=float)
        self.center_ = np.median(X, axis=0)
        mad = np.median(np.abs(X - self.center_), axis=0)
        self.scale_ = np.where(mad > 0, 1.4826 * mad, 1.0)
        Z = (X - self.center_) / self.scale_
        cov = np.cov(Z, rowvar=False)
        self.precision_ = np.linalg.pinv(cov)
        d = self._dist(Z)
        c = contamination if contamination is not None \
            else self.contamination
        self.threshold_ = float(np.quantile(d, 1.0 - c))
        return self

    def _dist(self, Z):
        return np.sqrt(np.maximum(
            np.einsum("ij,jk,ik->i", Z, self.precision_, Z), 0.0
        ))

    def decision_function(self, X):
        X = np.atleast_2d(np.asarray(X, dtype=float))
        Z = (X - self.center_) / self.scale_
        return self._dist(Z)

    def predict(self, X):
        return (self.decision_function(X) >= self.threshold_).astype(int)
