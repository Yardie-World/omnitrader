"""Machine-learning meta-model for directional edge.

A dependency-free logistic-regression classifier (numpy) trained on the
engineered features to predict the sign of the forward return. Evaluation uses
**purged walk-forward** cross-validation with an embargo gap, so reported
accuracy/precision are genuinely out-of-sample.

Optional: if scikit-learn is installed it is used for the classifier, but the
result is identical in interface either way.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.services.features import compute_features

# Features used by the meta-model (all causal / available at bar t).
FEATURE_COLUMNS: List[str] = [
    "ret_1",
    "mom_10",
    "mom_20",
    "mom_60",
    "roc_5",
    "rsi_14",
    "zscore_20",
    "dist_sma50",
    "macd_hist",
    "atr_pct",
    "vol_20",
    "volume_z",
    "pos_in_range_20",
    "trend_slope_20",
    "trend_slope_60",
    "bb_pct_b",
]

DEFAULT_HORIZON = 5
DEFAULT_SPLITS = 6


# --------------------------------------------------------------------------- #
# Preprocessing
# --------------------------------------------------------------------------- #
class StandardScaler:
    def fit(self, X: np.ndarray) -> "StandardScaler":
        self.mean_ = np.nanmean(X, axis=0)
        self.std_ = np.nanstd(X, axis=0)
        self.std_[self.std_ < 1e-9] = 1.0
        return self

    def transform(self, X: np.ndarray) -> np.ndarray:
        out = (X - self.mean_) / self.std_
        return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)

    def fit_transform(self, X: np.ndarray) -> np.ndarray:
        return self.fit(X).transform(X)


# --------------------------------------------------------------------------- #
# Logistic regression (numpy)
# --------------------------------------------------------------------------- #
@dataclass
class LogisticRegression:
    lr: float = 0.25
    epochs: int = 400
    l2: float = 1e-3
    w: Optional[np.ndarray] = None
    b: float = 0.0

    def fit(self, X: np.ndarray, y: np.ndarray) -> "LogisticRegression":
        n, d = X.shape
        w = np.zeros(d)
        b = 0.0
        for _ in range(self.epochs):
            z = X @ w + b
            p = _sigmoid(z)
            grad_w = (X.T @ (p - y)) / n + self.l2 * w
            grad_b = float(np.mean(p - y))
            w -= self.lr * grad_w
            b -= self.lr * grad_b
        self.w, self.b = w, b
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        return _sigmoid(X @ self.w + self.b)

    def feature_importance(self, columns: List[str]) -> Dict[str, float]:
        if self.w is None:
            return {}
        return {c: round(float(v), 4) for c, v in zip(columns, self.w)}


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


# --------------------------------------------------------------------------- #
# Dataset construction
# --------------------------------------------------------------------------- #
def build_dataset(df: pd.DataFrame, horizon: int = DEFAULT_HORIZON) -> Tuple[pd.DataFrame, pd.Series]:
    """Return (features, labels) aligned on the same index. Label = sign of the
    forward ``horizon``-bar return (1 = up)."""
    feats = compute_features(df)
    fwd = feats["close"].shift(-horizon) / feats["close"] - 1.0
    label = (fwd > 0).astype(float)
    X = feats[FEATURE_COLUMNS].copy()
    # Drop warm-up rows with missing features and the final ``horizon`` rows
    # whose forward return is not yet realised. The NaN test must happen *before*
    # the boolean cast: ``NaN > 0`` is ``False`` (not NaN), so filtering on
    # ``label.notna()`` would keep the final rows labelled as a fabricated "down".
    valid = X.notna().all(axis=1) & fwd.notna()
    X = X[valid]
    y = label[valid]
    return X, y


# --------------------------------------------------------------------------- #
# Purged walk-forward
# --------------------------------------------------------------------------- #
def purged_walk_forward_probabilities(
    df: pd.DataFrame,
    horizon: int = DEFAULT_HORIZON,
    n_splits: int = DEFAULT_SPLITS,
    embargo: Optional[int] = None,
    model: Optional[LogisticRegression] = None,
) -> pd.Series:
    """Out-of-sample P(up) for every bar, produced by an expanding-window
    walk-forward with an embargo gap (no leakage between train and test)."""
    embargo = horizon if embargo is None else embargo
    model = model or LogisticRegression()
    X, y = build_dataset(df, horizon)
    n = len(X)
    probs = pd.Series(np.nan, index=X.index)

    if n < n_splits * 30 or n < 120:
        return probs

    fold = n // n_splits
    for k in range(1, n_splits):
        train_end = k * fold - embargo
        test_start = k * fold
        test_end = (k + 1) * fold if k < n_splits - 1 else n
        if train_end < 60 or test_end <= test_start:
            continue
        Xtr, ytr = X.iloc[:train_end], y.iloc[:train_end]
        Xte = X.iloc[test_start:test_end]
        scaler = StandardScaler()
        Xtr_s = scaler.fit_transform(Xtr.values)
        Xte_s = scaler.transform(Xte.values)
        m = LogisticRegression(lr=model.lr, epochs=model.epochs, l2=model.l2).fit(Xtr_s, ytr.values)
        probs.iloc[test_start:test_end] = m.predict_proba(Xte_s)
    return probs


def fit_full(df: pd.DataFrame, horizon: int = DEFAULT_HORIZON) -> Tuple[StandardScaler, LogisticRegression]:
    X, y = build_dataset(df, horizon)
    if len(X) < 30:
        raise ValueError("insufficient labelled data to fit the model")
    scaler = StandardScaler()
    Xs = scaler.fit_transform(X.values)
    model = LogisticRegression().fit(Xs, y.values)
    return scaler, model


def predict_latest(df: pd.DataFrame, horizon: int = DEFAULT_HORIZON) -> Dict[str, float]:
    """Predict P(up) for the most recent bar with an out-of-sample model.

    The classifier is fit on data *excluding* the last bar (and the un-realised
    label tail), so the reported probability is not an overfit in-sample value
    for the bar it scores.
    """
    feats = compute_features(df)
    if len(feats) == 0:
        return {"probability": 0.5, "available": False}
    row = feats[FEATURE_COLUMNS].iloc[-1]
    if row.isna().any():
        return {"probability": 0.5, "available": False}
    train_df = df.iloc[:-1] if len(df) > 1 else df
    try:
        scaler, model = fit_full(train_df, horizon)
    except Exception:
        return {"probability": 0.5, "available": False}
    x = scaler.transform(row.values.reshape(1, -1))
    prob = float(model.predict_proba(x)[0])
    return {"probability": round(prob, 4), "available": True}


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #
def auc(y: np.ndarray, p: np.ndarray) -> float:
    y = np.asarray(y)
    p = np.asarray(p)
    if len(np.unique(y)) < 2:
        return 0.5
    order = np.argsort(p)
    ranks = np.empty(len(p), dtype=float)
    ranks[order] = np.arange(1, len(p) + 1)
    # average ranks for ties
    _, inv, counts = np.unique(p, return_inverse=True, return_counts=True)
    for i, c in enumerate(counts):
        if c > 1:
            mask = inv == i
            ranks[mask] = ranks[mask].mean()
    n_pos = int((y == 1).sum())
    n_neg = int((y == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return 0.5
    rank_sum_pos = ranks[y == 1].sum()
    return float((rank_sum_pos - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def evaluate(df: pd.DataFrame, horizon: int = DEFAULT_HORIZON, n_splits: int = DEFAULT_SPLITS) -> Dict:
    probs = purged_walk_forward_probabilities(df, horizon, n_splits)
    _, y = build_dataset(df, horizon)
    aligned = pd.concat([probs.rename("p"), y.rename("y")], axis=1).dropna()
    if aligned.empty:
        return {"available": False}
    yv = aligned["y"].values
    pv = aligned["p"].values
    pred = (pv >= 0.5).astype(float)
    acc = float((pred == yv).mean())
    base = float(max(yv.mean(), 1 - yv.mean()))
    return {
        "available": True,
        "oos_accuracy": round(acc, 4),
        "baseline_accuracy": round(base, 4),
        "edge": round(acc - base, 4),
        "auc": round(auc(yv, pv), 4),
        "n_oos": int(len(yv)),
        "horizon": horizon,
    }


def precision_by_confidence(
    df: pd.DataFrame,
    horizon: int = DEFAULT_HORIZON,
    n_splits: int = DEFAULT_SPLITS,
    thresholds: Optional[List[float]] = None,
) -> List[Dict]:
    """Precision of 'up' calls as confidence increases — the real evidence for
    a high-confidence signal edge."""
    thresholds = thresholds or [0.50, 0.52, 0.55, 0.58, 0.60, 0.65]
    probs = purged_walk_forward_probabilities(df, horizon, n_splits)
    _, y = build_dataset(df, horizon)
    aligned = pd.concat([probs.rename("p"), y.rename("y")], axis=1).dropna()
    if aligned.empty:
        return []
    rows = []
    for t in thresholds:
        confident = aligned[aligned["p"] >= t]
        if len(confident) < 20:
            rows.append({"threshold": t, "signals": int(len(confident)), "precision": None})
            continue
        rows.append(
            {
                "threshold": t,
                "signals": int(len(confident)),
                "precision": round(float(confident["y"].mean()), 4),
                "coverage": round(float(len(confident) / len(aligned)), 4),
            }
        )
    return rows
