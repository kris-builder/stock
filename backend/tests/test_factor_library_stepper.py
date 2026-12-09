from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.market.models import MarketError
from backend.quant.factors import compute_factors
from backend.quant.matching import ExecutionTerms, Portfolio
from backend.quant.stepper import RiskOverlayConstraint, apply_risk_overlay, step_session
from backend.tests.test_quant_backtest import (
    DAYS, SIGNATURE, SYMBOL, Source, backtest, error, row, strategy, sync,
)


@pytest.mark.parametrize("normalize", [False, True])
def test_factor_prefix_is_bitwise_identical_for_interleaved_symbols(normalize):
    rng = np.random.default_rng(158)
    close = 10 + np.arange(200) / 20 + rng.uniform(-1, 1, 200)
    bars = pd.DataFrame({
        "symbol": [SYMBOL, "510500.SH"] * 100,
        "trade_date": pd.date_range("2024-01-01", periods=100).repeat(2),
        "open": close - 0.1, "high": close + 0.3, "low": close - 0.4, "close": close,
        "volume": rng.integers(0, 1000, 200),
    }, index=np.arange(200) + 10)
    full = compute_factors(bars, normalize=normalize)
    prefix = compute_factors(bars.iloc[:160], normalize=normalize)
    pd.testing.assert_frame_equal(prefix, full.iloc[:160], check_exact=True)
    np.testing.assert_array_equal(prefix.to_numpy().view("uint64"), full.iloc[:160].to_numpy().view("uint64"))
    single = compute_factors(bars.iloc[::2], normalize=normalize)
    pd.testing.assert_frame_equal(single, full.iloc[::2], check_exact=True)
    pd.testing.assert_frame_equal(compute_factors(bars.iloc[::-1], normalize=normalize), full.iloc[::-1], check_exact=True)
    assert np.isfinite(full.to_numpy()).all()


@pytest.mark.parametrize("normalize", [False, True])
def test_flat_suspended_bars_and_zero_denominators(normalize):
    bars = pd.DataFrame(4.0, index=range(80), columns=["open", "high", "low", "close"])
    bars["volume"] = 0
    bars["is_suspended"] = True
    bars.loc[40, ["open", "high", "low", "close"]] = 0
    result = compute_factors(bars, normalize=normalize)
    assert np.isfinite(result.to_numpy()).all()
    assert (result[["KMID2", "CORR_10", "VMA_RATIO_5"]] == 0).all().all()


def test_raw_factor_formulas_and_causal_zscore():
    close = np.arange(1.0, 24.0)
    bars = pd.DataFrame({"close": close, "high": close + 1, "low": close - 1, "volume": close * 10})
    names = ["ROC_5", "MA_RATIO_5", "STD_20", "BETA_20", "RSQR_20", "RSV_20", "RANK_20", "SUMD_14",
             "CORR_10", "VMA_RATIO_5"]
    raw = compute_factors(bars, names, normalize=False)
    assert list(raw.columns) == names
    assert raw["ROC_5"].iloc[:5].eq(0).all()
    assert raw["SUMD_14"].iloc[:14].eq(0).all()
    assert raw.iloc[-1].to_list() == pytest.approx([
        23 / 18 - 1, 21 / 23, np.std(close[-20:], ddof=1) / 23, 1 / 23, 1, 20 / 21, 1, 1,
        np.corrcoef(close[-10:], np.log1p(bars["volume"].iloc[-10:]))[0, 1], 21 / 23,
    ])
    first_two = raw["ROC_5"].iloc[5:7]
    zscores = compute_factors(bars, ["ROC_5"])
    assert zscores["ROC_5"].iloc[6] == pytest.approx((first_two.iloc[-1] - first_two.mean()) / first_two.std(ddof=0))


def test_catalog_filters_and_validation(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        url = "/api/v1/factors/catalog"
        all_items = client.get(url)
        assert all_items.status_code == 200
        items = all_items.json()["items"]
        assert len({item["name"] for item in items}) == len(items) == 27
        for family, count in (("kbar", 6), ("rolling", 21)):
            filtered = client.get(url, params={"family": family})
            assert filtered.status_code == 200
            expected = [item for item in items if item["family"] == family]
            assert len(expected) == count
            assert filtered.json() == {"items": expected}
        assert next(item for item in items if item["name"] == "ROC_20") == {
            "name": "ROC_20", "family": "rolling", "default_window": 20, "min_warmup_days": 21,
            "formula": "close / shift(close, 20) - 1", "description": "20日区间动量收益率（严格截至信号日）",
        }
        error(client.get(url, params={"family": "unknown"}), 422, "VALIDATION_ERROR")


def test_factor_imports_drive_next_day_backtest(tmp_path):
    source = Source()
    source.rows = [row(day, str(Decimal("4") + Decimal("0.1") * i)) for i, day in enumerate(DAYS)]
    code = "import quant_factors\nfrom quant_factors import compute_factors\n" + SIGNATURE + '''
    a = quant_factors.compute_factors(history_df, ["ROC_5"], normalize=False)
    b = compute_factors(history_df, ["ROC_5"], normalize=False)
    if a["ROC_5"].iloc[-1] > 0 and b.at[b.index[-1], "ROC_5"] > 0:
        return {"510300.SH": 0.5}
    return {}
'''
    with TestClient(create_app(tmp_path, source, source)) as client:
        sync(client)
        response = backtest(client, strategy(client, code))
        assert response.status_code == 200, response.text
        fill, = response.json()["trades"]
        assert (fill["trade_date"], fill["side"], fill["status"]) == (str(DAYS[-1]), "BUY", "FILLED")


@pytest.mark.parametrize("code", [
    "from quant_factors import FACTOR_CATALOG\n" + SIGNATURE + "    return {}\n",
    "import quant_factors\n" + SIGNATURE + "    catalog = quant_factors.FACTOR_CATALOG\n    return {}\n",
])
def test_sandbox_rejects_unexported_factor_catalog(tmp_path, code):
    source = Source()
    with TestClient(create_app(tmp_path, source, source)) as client:
        sync(client)
        error(backtest(client, strategy(client, code)), 400, "SANDBOX_VIOLATION")


def test_step_session_accepts_weights_or_prior_history_signal():
    second = "510500.SH"
    account = Portfolio(Decimal("10000"), [SYMBOL, second], ExecutionTerms(slippage_bps=0))
    weights = {SYMBOL: 0.6, second: 0.4}
    overlay = RiskOverlayConstraint(Decimal("0.5"), {SYMBOL: Decimal("0.2")})
    expected = {SYMBOL: Decimal("0.2"), second: Decimal("0.20")}
    assert apply_risk_overlay(weights, overlay) == expected
    bar = {"open": Decimal("4"), "close": Decimal("5"), "is_suspended": False, "volume": 1000,
           "upper_limit": None, "lower_limit": None}
    bars = {SYMBOL: bar, second: bar}
    result = step_session(account, DAYS[0], bars, weights=weights, overlay=overlay)
    assert result.target_weights == expected
    assert [order["requested_qty"] for order in result.orders] == [500, 500]
    assert [fill["filled_qty"] for fill in result.fills] == [500, 500]
    assert result.snapshot == {"trade_date": str(DAYS[0]), "cash": Decimal("5990"), "equity": Decimal("10990")}

    history = [{"trade_date": str(DAYS[0])}]

    class ExitSignal:
        def weights(self, rows, positions, params):
            assert rows == history
            assert positions == {SYMBOL: 500, second: 500}
            assert params == {"exit": True}
            return {}

    exited = step_session(account, DAYS[1], bars, signal=ExitSignal(), history=history, params={"exit": True})
    assert [(fill["side"], fill["filled_qty"]) for fill in exited.fills] == [("SELL", 500), ("SELL", 500)]
    assert exited.snapshot["cash"] == Decimal("9980")
    assert result.snapshot["cash"] == Decimal("5990")


@pytest.mark.parametrize("value", ["1.2", "-0.1", "NaN", "Infinity"])
@pytest.mark.parametrize("field", ["scale", "cap"])
def test_invalid_overlay_bounds(value, field):
    scale = Decimal(value) if field == "scale" else Decimal(1)
    caps = {SYMBOL: Decimal(value)} if field == "cap" else {}
    with pytest.raises(MarketError) as caught:
        RiskOverlayConstraint(scale, caps)
    assert (caught.value.status, caught.value.code) == (422, "INVALID_RISK_OVERLAY")


@pytest.mark.parametrize("weights", [{SYMBOL: -0.1}, {SYMBOL: 0.6, "510500.SH": 0.4000000000000001}])
def test_invalid_weights_cannot_be_repaired_by_overlay(weights):
    with pytest.raises(MarketError) as caught:
        apply_risk_overlay(weights, RiskOverlayConstraint(Decimal(0), {}))
    assert (caught.value.status, caught.value.code) == (422, "INVALID_RISK_OVERLAY")
