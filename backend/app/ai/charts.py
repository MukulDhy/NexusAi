"""Deterministic chart selection. The model may *suggest* a chart type, but the spec and
every value come from the executed query result — chart values are never generated text."""

from __future__ import annotations

import math
import re

_DATE_RE = re.compile(r"^\d{4}-\d{2}(-\d{2})?")
CHART_TYPES = {"kpi", "line", "area", "bar", "pie", "scatter", "table", "histogram", "funnel", "heatmap"}


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and not (isinstance(v, float) and math.isnan(v))


def column_kinds(columns: list[str], rows: list[list]) -> list[str]:
    kinds = []
    for i, _ in enumerate(columns):
        vals = [r[i] for r in rows[:200] if r[i] is not None]
        if not vals:
            kinds.append("text")
        elif all(_is_num(v) for v in vals):
            kinds.append("number")
        elif all(isinstance(v, str) and _DATE_RE.match(v) for v in vals):
            kinds.append("date")
        else:
            kinds.append("text")
    return kinds


def build_chart(columns: list[str], rows: list[list], hint: str | None = None, title: str = "") -> dict:
    kinds = column_kinds(columns, rows)
    nums = [c for c, k in zip(columns, kinds) if k == "number"]
    dates = [c for c, k in zip(columns, kinds) if k == "date"]
    texts = [c for c, k in zip(columns, kinds) if k == "text"]
    data = [dict(zip(columns, r)) for r in rows[:1000]]
    hint = hint if hint in CHART_TYPES else None
    spec = {"title": title, "data": data, "columns": columns, "kinds": kinds}

    def make(t, **kw):
        return {**spec, "type": t, **kw}

    if not rows:
        return make("table")
    if len(rows) == 1 and nums and len(columns) <= 6:
        return make("kpi", y=nums)
    if hint == "histogram" and len(nums) >= 1:
        vals = [r[columns.index(nums[0])] for r in rows if _is_num(r[columns.index(nums[0])])]
        if vals:
            lo, hi = min(vals), max(vals)
            n = min(20, max(5, int(math.sqrt(len(vals)))))
            width = (hi - lo) / n or 1
            bins = [0] * n
            for v in vals:
                bins[min(n - 1, int((v - lo) / width))] += 1
            hdata = [{"bin": f"{lo + i * width:,.0f}–{lo + (i + 1) * width:,.0f}", "count": c} for i, c in enumerate(bins)]
            return {**spec, "type": "histogram", "x": "bin", "y": ["count"], "data": hdata}
    x_date = dates[0] if dates else None
    if x_date and nums:
        if len(texts) == 1 and hint != "heatmap" and len(set(d[texts[0]] for d in data)) <= 8:
            return make("area" if hint == "area" else "line", x=x_date, y=[nums[0]], series=texts[0])
        if hint == "heatmap" and texts:
            return make("heatmap", x=x_date, y=[nums[0]], series=texts[0])
        return make("area" if hint == "area" else "line", x=x_date, y=nums[:4])
    if len(texts) >= 2 and nums and hint == "heatmap":
        return make("heatmap", x=texts[0], y=[nums[0]], series=texts[1])
    if texts and nums:
        cat = texts[0]
        if hint == "funnel":
            return make("funnel", x=cat, y=[nums[0]])
        if hint in ("pie",) and len(rows) <= 8 and all((d[nums[0]] or 0) >= 0 for d in data):
            return make("pie", x=cat, y=[nums[0]])
        if len(rows) <= 60:
            return make("bar", x=cat, y=nums[:3])
        return make("table")
    if len(nums) >= 2 and not texts:
        return make("scatter", x=nums[0], y=[nums[1]])
    return make("table")


def retype_chart(chart: dict, new_type: str) -> dict:
    """User-requested chart type change, re-validated against the data."""
    if new_type not in CHART_TYPES:
        raise ValueError("Unsupported chart type")
    rows = [[d.get(c) for c in chart["columns"]] for d in chart.get("data", [])]
    return build_chart(chart["columns"], rows, new_type, chart.get("title", ""))


MAX_SLICES = 8  # the palette has eight distinct colours


def bind_chart(want: str, columns: list[str], rows: list[list], x: str, y: list[str], series: str | None = None,
               title: str = "", stacked: bool = False) -> tuple[dict, str]:
    """Draw the chart type that was asked for when the data allows it. Returns (spec, note); the note tells
    the user why a different chart is shown."""
    by_name = {c.lower(): c for c in columns}
    kinds = dict(zip(columns, column_kinds(columns, rows)))
    xc = by_name.get(x.lower())
    ys = [c for c in dict.fromkeys(by_name.get(n.lower()) for n in y) if c and kinds[c] == "number" and c != xc]
    sc = by_name.get(series.lower()) if series else None
    if sc in (xc, *ys):
        sc = None

    if want == "histogram":
        hist = [ys[0]] if ys else []
        spec = build_chart(hist or columns, [[r[columns.index(hist[0])]] for r in rows] if hist else rows, "histogram", title)
        if spec["type"] == "histogram":
            spec |= {"columns": ["bin", "count"], "kinds": ["text", "number"]}
        return spec, ""
    if not xc or not ys or (len(rows) == 1 and want != "bar"):
        return build_chart(columns, rows, want, title), ""

    data = [dict(zip(columns, r)) for r in rows[:1000]]
    note, kind = "", want
    one_per_x = len({d[xc] for d in data}) == len(data)
    if want in ("pie", "funnel"):
        if any((d[ys[0]] or 0) < 0 for d in data):
            kind, note = "bar", f"Shown as bars because a {want} chart can't show negative values."
        elif len(data) > MAX_SLICES or not one_per_x:
            kind, note = "bar", f"Shown as bars because a {want} chart is hard to read with more than {MAX_SLICES} parts."
    elif want == "radar" and not (3 <= len({d[xc] for d in data}) <= 12):
        kind, note = "bar", "Shown as bars because a radar chart needs 3 to 12 categories."
    elif want == "scatter" and kinds[xc] != "number":
        kind, note = "bar", "Shown as bars because a scatter chart needs numbers on both axes."
    elif want == "heatmap" and not sc:
        kind, note = "bar", "Shown as bars because a heatmap needs two categories."
    if kind == "bar" and len({d[xc] for d in data}) > 60:
        return build_chart(columns, rows, "table", title) | {"type": "table"}, "Shown as a table because there are too many bars to read."

    single = sc or kind in ("pie", "funnel", "scatter", "heatmap")
    spec = {"title": title, "data": data, "columns": columns, "kinds": list(kinds.values()), "type": kind, "x": xc,
            "y": ys[:1] if single else ys[:6], "stacked": bool(stacked and kind in ("bar", "area"))}
    if sc and kind not in ("pie", "funnel", "scatter"):
        spec["series"] = sc
    return spec, note
