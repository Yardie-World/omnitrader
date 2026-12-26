import numpy as np
import pandas as pd

from app.services import ml_model
from app.services.market_data import MarketDataService


def frame(symbol="BTC/USDT", start="2015-01-01", end="2026-01-01"):
    return MarketDataService.to_frame(MarketDataService.synthetic_bars(symbol, start, end, "1d"))


def test_build_dataset_alignment():
    X, y = ml_model.build_dataset(frame(), horizon=5)
    assert len(X) == len(y)
    assert list(X.columns) == ml_model.FEATURE_COLUMNS
    assert set(np.unique(y.values)).issubset({0.0, 1.0})
    # No NaNs survive
    assert not X.isna().any().any()


def test_auc_perfect_and_random():
    y = np.array([0, 0, 1, 1])
    assert ml_model.auc(y, np.array([0.1, 0.2, 0.8, 0.9])) == 1.0
    assert ml_model.auc(y, np.array([0.9, 0.8, 0.2, 0.1])) == 0.0
    assert abs(ml_model.auc(y, np.array([0.5, 0.5, 0.5, 0.5])) - 0.5) < 1e-9


def test_logistic_regression_separates():
    rng = np.random.default_rng(0)
    X = np.vstack([rng.normal(-1, 0.5, (100, 3)), rng.normal(1, 0.5, (100, 3))])
    y = np.array([0] * 100 + [1] * 100)
    scaler = ml_model.StandardScaler()
    Xs = scaler.fit_transform(X)
    m = ml_model.LogisticRegression().fit(Xs, y)
    probs = m.predict_proba(Xs)
    assert probs[:100].mean() < 0.5 < probs[100:].mean()
    accuracy = ((probs > 0.5).astype(int) == y).mean()
    assert accuracy > 0.95


def test_walk_forward_is_out_of_sample_and_bounded():
    df = frame()
    probs = ml_model.purged_walk_forward_probabilities(df, horizon=5, n_splits=6)
    valid = probs.dropna()
    assert len(valid) > 200
    assert valid.between(0, 1).all()
    # First fold has no predictions (warm-up)
    assert probs.isna().any()


def test_evaluate_reports_edge():
    ev = ml_model.evaluate(frame("BTC/USDT"), horizon=5, n_splits=6)
    assert ev["available"]
    assert 0.0 <= ev["auc"] <= 1.0
    assert ev["n_oos"] > 100


def test_precision_by_confidence_structure():
    buckets = ml_model.precision_by_confidence(frame("BTC/USDT"), horizon=5, n_splits=6)
    assert buckets
    for b in buckets:
        assert "threshold" in b and "signals" in b


def test_predict_latest_bounds():
    res = ml_model.predict_latest(frame())
    assert res["available"]
    assert 0.0 <= res["probability"] <= 1.0
