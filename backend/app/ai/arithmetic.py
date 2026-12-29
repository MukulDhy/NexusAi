"""Sums and time spans of a query result, worked out here so that the model never has to add up in its head."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

from app.ai.query_check import words

# Adding these up gives a number without meaning.
_NOT_ADDITIVE = {
    "id", "ids", "key", "code", "no", "number", "year", "quarter", "month", "week", "day", "date", "hour", "rank", "position", "row", "level",
    "avg", "average", "mean", "median", "min", "max", "lowest", "highest", "rate", "ratio", "percent", "percentage", "pct", "share", "margin",
    "price", "per", "cumulative", "running", "ytd", "growth", "change", "balance", "age", "rating", "score", "latitude", "longitude", "lat", "lng",
    "distinct", "unique", "previous", "prior", "target", "limit", "threshold", "pin", "zip", "phone"}
_COUNT_DISTINCT = re.compile(r"COUNT\(\s*DISTINCT\b[^()]*(?:\([^()]*\)[^()]*)*\)\s+AS\s+[`\"\[]?(\w+)", re.I)
_HAS_TOTALS = re.compile(r"\b(ROLLUP|CUBE|GROUPING\s+SETS|UNION)\b|\$facet|\$addToSet", re.I)


def _number(v) -> Decimal | None:
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal, str)) or (isinstance(v, str) and not re.fullmatch(r"-?\d+(\.\d+)?", v)):
        return None
    try:
        n = Decimal(str(v))
        return n if n.is_finite() else None
    except InvalidOperation:
        return None


def _day(v) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if not isinstance(v, str) or not re.match(r"\d{4}-\d\d-\d\d(?:[T ]|$)", v):
        return None
    try:
        return dt.date.fromisoformat(v[:10])
    except ValueError:
        return None


def sums(columns: list[str], rows: list[list], query: str = "") -> dict[str, str]:
    """{column: sum} for the measures of a result with several rows."""
    if len(rows) < 2 or _HAS_TOTALS.search(query):
        return {}
    distinct = {n.lower() for n in _COUNT_DISTINCT.findall(query)}  # a customer who buys in two months is counted in both
    out = {}
    for i, name in enumerate(columns):
        if name.lower() in distinct or set(words(name)) & _NOT_ADDITIVE:
            continue
        values = [r[i] for r in rows if r[i] is not None]
        numbers = [_number(v) for v in values]
        if numbers and all(n is not None for n in numbers):
            out[name] = format(sum(numbers), "f")
    return out


def span(rows: list[list]) -> str:
    """How long it is between the dates of a one-row result, such as the earliest and the latest order."""
    days = sorted({d for v in rows[0] if (d := _day(v))}) if len(rows) == 1 else []
    if len(days) < 2:
        return ""
    a, b = days[0], days[-1]
    months = (b.year - a.year) * 12 + b.month - a.month - (b.day < a.day)
    parts = [f"{n} {unit}{'s' if n != 1 else ''}" for n, unit in ((months // 12, "year"), (months % 12, "month")) if n]
    years = [str(y) for y in range(a.year, b.year + 1)]
    nearly = f", so nearly {months // 12 + 1} years" if months % 12 >= 10 else ""
    return (f"{a.isoformat()} to {b.isoformat()} is {' and '.join(parts) or f'{(b - a).days} days'}{nearly}"
            f" (calendar years with data: {', '.join(years) if len(years) <= 4 else f'{years[0]} to {years[-1]}'})")


def same_names(columns: list[str], rows: list[list]) -> str:
    """Two products can share a name; next to their ids it is clear that they are not one product listed twice."""
    ids = [i for i, c in enumerate(columns) if words(c)[-1:] == ["id"]]
    names = [i for i, c in enumerate(columns) if words(c)[-1:] in (["name"], ["title"], ["label"])]
    for i in ids:
        for n in names:
            if set(words(columns[n])[:-1]) - set(words(columns[i])):
                continue  # a vendor's name next to a product's id
            seen: dict = {}
            for r in rows:
                if r[n] is not None and r[i] is not None:
                    seen.setdefault(str(r[n]), set()).add(str(r[i]))
            shared = [f"'{name}' ({columns[i]} {', '.join(sorted(v))})" for name, v in seen.items() if len(v) > 1]
            if shared:
                return f"different records share a name, list them separately with their id: {'; '.join(shared[:10])}"
    return ""


def notes(columns: list[str], rows: list[list], query: str = "", truncated: bool = False) -> str:
    """The line added to the evidence, or nothing."""
    found = [] if truncated else [f"sum of {name} over these {len(rows)} rows = {total}" for name, total in sums(columns, rows, query).items()]
    if s := span(rows):
        found.append(s)
    if s := same_names(columns, rows):
        found.append(s)
    return f"Calculated by the system: {'; '.join(found)}" if found else ""
