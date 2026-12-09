"""Causal, dimensionless Alpha158-style factors for adjusted daily bars."""

import numpy as np
import pandas as pd


_KBAR = {
    "KMID": ("(close - open) / open", "实体相对开盘价的涨跌幅"),
    "KLEN": ("(high - low) / open", "日内振幅相对开盘价"),
    "KMID2": ("(close - open) / (high - low)", "实体占日内振幅的比例"),
    "KUP": ("(high - max(open, close)) / open", "上影线相对开盘价"),
    "KLOW": ("(min(open, close) - low) / open", "下影线相对开盘价"),
    "KSFT": ("(2 * close - high - low) / open", "收盘价偏离日内区间中点的幅度"),
}
_ROLLING = {
    "ROC": ((5, 10, 20, 60), "close / shift(close, {w}) - 1", "{w}日区间动量收益率（严格截至信号日）"),
    "MA_RATIO": ((5, 10, 20, 60), "mean(close, {w}) / close", "{w}日均线与收盘价之比"),
    "STD": ((10, 20, 60), "std(close, {w}, ddof=1) / close", "{w}日收盘价样本标准差相对收盘价"),
    "BETA": ((20,), "slope(close, {w}) / close", "{w}日价格线性趋势斜率相对收盘价"),
    "RSQR": ((20,), "r_squared(close, {w})", "{w}日价格线性趋势的拟合优度"),
    "RSV": ((20,), "(close - min(low, {w})) / (max(high, {w}) - min(low, {w}))", "收盘价在{w}日高低区间的位置"),
    "RANK": ((20, 60), "rank_pct(close, {w})", "收盘价在近{w}日的百分位排名"),
    "CORR": ((10, 20), "corr(close, log1p(volume), {w})", "{w}日收盘价与对数成交量的相关系数"),
    "SUMD": ((14,), "sum(diff(close), {w}) / sum(abs(diff(close)), {w})", "{w}日净价格变化占绝对价格变化的比例"),
    "VMA_RATIO": ((5, 20), "mean(volume, {w}) / volume", "{w}日均量与当日成交量之比"),
}
FACTOR_CATALOG = (
    *(
        dict(name=name, family="kbar", default_window=1, min_warmup_days=1, formula=formula, description=description)
        for name, (formula, description) in _KBAR.items()
    ),
    *(
        dict(name=f"{name}_{window}", family="rolling", default_window=window,
             min_warmup_days=window + (name in {"ROC", "SUMD"}),
             formula=formula.format(w=window), description=description.format(w=window))
        for name, (windows, formula, description) in _ROLLING.items()
        for window in windows
    ),
)
_FACTOR_NAMES = tuple(item["name"] for item in FACTOR_CATALOG)
_INFINITIES = [np.inf, -np.inf]


def list_factor_catalog(family: str | None = None) -> list[dict]:
    """List metadata with warmup lengths for the raw factor values.

    Standardization also needs at least two finite factor observations and
    nonzero variance to produce a defined Z-score.
    """
    return [item.copy() for item in FACTOR_CATALOG if family is None or item["family"] == family]


def _divide(numerator, denominator):
    return numerator / denominator.where(denominator.ne(0))


def _kbar(name, bars):
    opened, high, low, close = (bars[column] for column in ("open", "high", "low", "close"))
    if name == "KMID2":
        return _divide(close - opened, high - low)
    if name == "KMID":
        numerator = close - opened
    elif name == "KLEN":
        numerator = high - low
    elif name == "KUP":
        numerator = high - np.maximum(opened, close)
    elif name == "KLOW":
        numerator = np.minimum(opened, close) - low
    else:
        numerator = (close - high) + (close - low)
    return _divide(numerator, opened)


def _rolling(name, window, bars):
    if name == "VMA_RATIO":
        volume = bars["volume"]
        return _divide(volume.rolling(window).mean(), volume)
    close = bars["close"]
    trend = close.rolling(window)
    if name == "ROC":
        return _divide(close, close.shift(window)) - 1
    if name == "MA_RATIO":
        return _divide(trend.mean(), close)
    if name == "STD":
        return _divide(trend.std(), close)
    if name in {"BETA", "RSQR"}:
        time = np.arange(window, dtype=float) - (window - 1) / 2
        time_sum_sq = np.square(time).sum()
        slope = trend.apply(lambda prices: ((prices - prices[0]) * time).sum() / time_sum_sq, raw=True)
        if name == "BETA":
            return _divide(slope, close)
        r_squared = _divide(slope**2 * time_sum_sq / window, trend.var(ddof=0))
        return r_squared.replace(_INFINITIES, np.nan).clip(0, 1)
    if name == "RSV":
        low = bars["low"].rolling(window).min()
        return _divide(close - low, bars["high"].rolling(window).max() - low)
    if name == "RANK":
        return trend.rank(pct=True)
    if name == "CORR":
        volume = bars["volume"]
        logged = np.log1p(volume.where(volume.ge(0)))
        corr = trend.corr(logged)
        volume_window = logged.rolling(window)
        varying = trend.max().gt(trend.min()) & volume_window.max().gt(volume_window.min())
        return corr.where(varying).replace(_INFINITIES, np.nan).clip(-1, 1)
    change = close.diff()
    return _divide(change.rolling(window).sum(), change.abs().rolling(window).sum())


def compute_factors(history_df, factors=None, normalize=True) -> pd.DataFrame:
    """Return factor columns aligned to the input rows.

    Windows and expanding Z-scores are calculated separately for each symbol
    when a symbol column is present. Sort by trade_date when present, otherwise
    use input row order as chronological order. Missing and undefined factor
    values become zero after normalization (or after cleanup in raw mode).
    """
    names = _FACTOR_NAMES if factors is None else (factors,) if isinstance(factors, str) else tuple(factors)
    if unknown := set(names).difference(_FACTOR_NAMES):
        raise ValueError(f"Unknown factors: {sorted(unknown)}")
    if not history_df.columns.is_unique:
        raise ValueError("Factor input columns must be unique")
    if history_df.empty or not names:
        return pd.DataFrame(0.0, index=history_df.index, columns=list(names))

    rows = history_df.reset_index(drop=True)
    if "trade_date" in rows:
        rows = rows.sort_values("trade_date", kind="stable")
    groups = rows.groupby("symbol", sort=False, dropna=False, observed=True) if "symbol" in rows else [(None, rows)]
    parts = []
    for _, group in groups:
        bars = group[[column for column in ("open", "high", "low", "close", "volume") if column in group]]
        bars = bars.astype(float).replace(_INFINITIES, np.nan)
        values = {}
        for name in dict.fromkeys(names):
            if name in _KBAR:
                values[name] = _kbar(name, bars)
            else:
                operator, window = name.rsplit("_", 1)
                values[name] = _rolling(operator, int(window), bars)
        result = pd.DataFrame(values, index=group.index).replace(_INFINITIES, np.nan)
        if normalize:
            expanding = result.expanding(min_periods=2)
            result = _divide(result - expanding.mean(), expanding.std(ddof=0))
        parts.append(result.replace(_INFINITIES, np.nan).fillna(0.0))

    aligned = pd.concat(parts).sort_index().loc[:, list(names)]
    aligned.index = history_df.index
    return aligned
