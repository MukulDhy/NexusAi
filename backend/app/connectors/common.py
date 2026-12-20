"""Helpers shared by connectors."""

from __future__ import annotations

import datetime as dt
import decimal
import uuid


def jsonable(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "<binary>"
    if isinstance(v, dt.timedelta):
        return v.total_seconds()
    return v


def kind_of(v) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float, decimal.Decimal)):
        return "number"
    if isinstance(v, (dt.date, dt.datetime)):
        return "date"
    return "text"


def column_kinds(rows: list[list], ncols: int) -> list[str]:
    kinds = []
    for i in range(ncols):
        k = "text"
        for r in rows[:50]:
            if r[i] is not None:
                k = kind_of(r[i])
                break
        kinds.append(k)
    return kinds
