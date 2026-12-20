"""Deterministic statistics over query results: descriptive stats, trend, period-over-period
change, anomaly detection and a simple linear forecast with a prediction interval.

Results are labelled [A#] evidence. Forecasts state their method, assumptions and
uncertainty; they are projections, not guarantees.
"""

from __future__ import annotations

import math
import statistics

from app.ai.charts import column_kinds


def _series(columns, rows):
    kinds = column_kinds(columns, rows)
    if "date" not in kinds or "number" not in kinds:
        return None
    di, ni = kinds.index("date"), kinds.index("number")
    # Only analyse single-series results (no extra category column)
    if kinds.count("text") > 0:
        return None
    pts = [(r[di], float(r[ni])) for r in rows if r[ni] is not None and r[di] is not None]
    pts.sort(key=lambda p: p[0])
    return columns[di], columns[ni], pts


def describe(columns: list[str], rows: list[list]) -> dict | None:
    kinds = column_kinds(columns, rows)
    out = {}
    for c, k in zip(columns, kinds):
        if k != "number":
            continue
        vals = [r[columns.index(c)] for r in rows if r[columns.index(c)] is not None]
        if len(vals) < 3:
            continue
        out[c] = {
            "count": len(vals), "mean": round(statistics.fmean(vals), 2), "median": round(statistics.median(vals), 2),
            "min": round(min(vals), 2), "max": round(max(vals), 2),
            "stdev": round(statistics.pstdev(vals), 2),
        }
    return out or None


def trend_and_anomalies(columns: list[str], rows: list[list]) -> dict | None:
    s = _series(columns, rows)
    if not s or len(s[2]) < 4:
        return None
    xcol, ycol, pts = s
    ys = [p[1] for p in pts]
    n = len(ys)
    xs = list(range(n))
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    resid = [y - (intercept + slope * x) for x, y in zip(xs, ys)]
    sd = statistics.pstdev(resid) or 1e-9
    anomalies = [
        {"period": pts[i][0], "value": round(ys[i], 2), "z": round(resid[i] / sd, 2),
         "direction": "above" if resid[i] > 0 else "below"}
        for i in range(n) if abs(resid[i] / sd) >= 2.0
    ]
    last, prev = ys[-1], ys[-2]
    result = {
        "metric": ycol, "periods": n, "first_period": pts[0][0], "last_period": pts[-1][0],
        "first_value": round(ys[0], 2), "last_value": round(last, 2),
        "change_first_to_last_pct": round((last - ys[0]) / ys[0] * 100, 1) if ys[0] else None,
        "last_period_change_pct": round((last - prev) / prev * 100, 1) if prev else None,
        "trend_slope_per_period": round(slope, 2),
        "trend_direction": "increasing" if slope > 0.01 * abs(my) else "decreasing" if slope < -0.01 * abs(my) else "flat",
        "anomalies": anomalies,
        "method": "OLS linear trend; anomalies are residuals beyond 2 standard deviations",
    }
    return result


def forecast(columns: list[str], rows: list[list], horizon: int = 3) -> dict | None:
    s = _series(columns, rows)
    if not s or len(s[2]) < 6:
        return None
    xcol, ycol, pts = s
    ys = [p[1] for p in pts]
    n = len(ys)
    xs = list(range(n))
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    resid = [y - (intercept + slope * x) for x, y in zip(xs, ys)]
    se = math.sqrt(sum(r * r for r in resid) / max(1, n - 2))
    preds = []
    for h in range(1, horizon + 1):
        x = n - 1 + h
        yhat = intercept + slope * x
        pi = 1.28 * se * math.sqrt(1 + 1 / n + (x - mx) ** 2 / sxx)  # ~80% interval
        preds.append({"step": h, "forecast": round(yhat, 2), "low_80": round(yhat - pi, 2), "high_80": round(yhat + pi, 2)})
    return {
        "metric": ycol, "based_on_periods": n, "horizon": horizon, "predictions": preds,
        "method": "Linear trend (OLS) with 80% prediction interval",
        "assumptions": ["The recent linear trend continues", "No seasonality adjustment",
                        "Partial final periods distort the trend and should be excluded"],
    }
