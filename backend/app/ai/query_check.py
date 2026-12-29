"""Checks a query the model wrote: before it runs, and before the model's description of it is shown.

A model can ignore a table's notes, count cancelled orders as sales and still state that it left them out. So the
parts that can be checked are checked here, from the schema and the query itself, for every kind of database:

  - status values:  read from the database, so the model sees 'placed' and 'cancelled' instead of guessing
  - last day:       "up to 27 Dec" on a column with a time of day covers all of 27 Dec
  - wrong_joins():  joins that contradict the database's own foreign keys; such a query is never run
  - inflated_totals(): joins (or MongoDB $unwind) that repeat the rows being added up, and filters that have no effect on them
  - problems():     what to send back to the model once: ignored statuses, wrong grouping, claims about missing filters
  - stored_elsewhere(): when nothing matched, the column that does hold the value ("Audio" is a category, not a title)
  - describe():     the query's real conditions, and only those assumptions that it does not contradict

Nothing here depends on table or column names of one particular database, except for common words such as "status".
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import traverse_scope

from app.connectors.base import ConnectorError
from app.connectors.sql_safety import SQLPolicyError

log = logging.getLogger("nexus.query_check")

MAX_VALUES = 30  # a column with more distinct values than this is not a status
CACHE_SECONDS = 3600
LOAD_BUDGET_S = 6.0  # for all status columns of one question together; what is not back by then is left out
PROBE_TIMEOUT_MS = 3000
SAMPLE_ROWS = 200_000  # larger tables are sampled when reading status values
MAX_LOOKUPS = 24  # columns searched for one value

Table = tuple[str, str]  # (schema, table)
Column = tuple[str, str, str]  # (schema, table, column)

# Records in these states usually do not count towards the thing being measured.
_NOT_COUNTED = re.compile(r"cancel|void|fail|reject|refus|declin|abandon|undeliver|not.?deliver|refund|return|revers|lost|expired|"
                          r"draft|delet|archiv|inactive|block|suspend|spam|test|duplicate|disabled|closed", re.I)
# The same for a parent or joined record, where e.g. an archived product still has real sales.
_DID_NOT_HAPPEN = re.compile(r"cancel|void|fail|refus|declin|abandon|undeliver|not.?deliver|refund|return|revers", re.I)
_LIFECYCLE = re.compile(_NOT_COUNTED.pattern + r"|paid|pending|open|done|complete|active|placed|confirm|ship|deliver|process|new|sale|sent", re.I)
# "Sales" is an amount of money. Not meant: "unit sales", "sales volume", "sales in units", "sales orders", "sales team" ...
_ASKS_MONEY = re.compile(r"(?<!unit )(?<!units )(?<!volume )\b(sales|revenue|turnover|earnings|income)\b"
                         r"(?! (units?|volumes?|quantit\w+|counts?|orders?|(in|by) (units?|quantity|volume)|team|reps?|persons?|people|staff|agents?|channels?)\b)", re.I)
_QUANTITY = {"quantity", "qty", "unit", "piece", "item"}
_MONEY = {"amount", "total", "price", "revenue", "sale", "value", "subtotal", "cost", "fee", "net", "gross", "paid"}
_MARKERS = {"deleted", "cancelled", "canceled", "voided"}
_LABELS = {"name", "title", "label"}
_HOLDS_VALUES = {"name", "title", "label", "category", "type", "kind", "brand", "city", "state", "region", "country", "segment", "department", "group",
                 "tag", "channel", "code"}
_GENERIC = {"id", "code", "key", "no", "number", "full", "display", "slug", "description", *_LABELS}


def words(name: str) -> list[str]:
    """order_status, orderStatus and "Order Status" all become ["order", "status"]."""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)]


def _stem(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if re.search(r"(ss|sh|ch|x)es$", word):
        return word[:-2]
    return word[:-1] if word.endswith("s") and not word.endswith("ss") and len(word) > 3 else word


def stems(text: str) -> set[str]:
    return {_stem(w) for w in words(text)}


def _has_time(col_type: str) -> bool:
    return bool(re.match(r"timestamp|datetime|smalldatetime", (col_type or "").lower()))


# ---------------------------------------------------------------- status columns


def _marker(col: str) -> str:
    """'deleted' for deleted_at, is_deleted, isDeleted, deletedOn ..."""
    left = [w for w in words(col.split(".")[-1]) if w not in ("is", "at", "on", "date", "time", "flag")]
    return left[0] if len(left) == 1 and left[0] in _MARKERS else ""


def _maybe_status(col: str) -> bool:
    w = words(col.split(".")[-1])
    while len(w) > 1 and w[-1] in ("id", "code", "name", "key"):
        w = w[:-1]
    return bool(w) and w[-1] in ("status", "state", "stage")


def status_columns(tables: list[dict], schema_map: dict) -> list[Column]:
    """Permitted columns that may say whether a record counts. Their values decide, see StatusValues."""
    return [(t["schema"], t["name"], c["name"]) for t in tables for c in t["columns"]
            if c["name"] in schema_map.get(t["schema"], {}).get(t["name"], {}) and (_marker(c["name"]) or _maybe_status(c["name"]))]


_cache: dict[tuple, tuple[float, list[str] | None]] = {}
_cache_lock = threading.Lock()


def load_status_values(source: str, columns: list[Column], read: Callable[[Column], list]) -> dict[Column, list[str] | None]:
    """{column: its values} for real status columns. None: a status by name, but the values could not be read.

    `source` identifies the connection. `read` returns the distinct values of one column and may fail or be slow;
    a slow one is finished in the background, so the next question has it."""
    now = time.monotonic()
    out: dict[Column, list[str] | None] = {}
    todo = []
    with _cache_lock:
        for c in columns:
            hit = _cache.get((source, *c))
            if hit and hit[0] > now:
                out[c] = hit[1]
            else:
                todo.append(c)

    def one(c: Column) -> None:
        try:
            values, keep = [str(v).replace("\n", " ")[:40] for v in read(c) if v is not None], CACHE_SECONDS
        except (ConnectorError, SQLPolicyError) as e:
            log.info("status values of %s not read: %s", ".".join(c), e)
            values, keep = None, CACHE_SECONDS // 12
        with _cache_lock:
            if len(_cache) > 5000:
                _cache.clear()
            _cache[(source, *c)] = (time.monotonic() + keep, values)

    if todo:
        pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="status-values")
        wait([pool.submit(one, c) for c in todo], timeout=LOAD_BUDGET_S)
        pool.shutdown(wait=False)
        with _cache_lock:
            out.update({c: _cache[(source, *c)][1] if (source, *c) in _cache else None for c in todo})
    return {c: v for c, v in out.items() if _is_status(c[2], v)}


def _is_status(col: str, values: list[str] | None) -> bool:
    if _marker(col):
        return values is None or any(v.lower() not in ("false", "0", "") for v in values)
    is_state = "state" in words(col.split(".")[-1])  # an order's state, or a place such as shipping_state
    if values is None:
        return not is_state
    if not values or len(values) > MAX_VALUES:
        return False
    return not is_state or any(_LIFECYCLE.search(v) for v in values)


def values_query(col: Column, query_language: str, dialect: str | None, rows: int | None) -> str:
    schema, table, name = col
    if query_language == "mongo":
        sample = [{"$limit": SAMPLE_ROWS}] if (rows or 0) > SAMPLE_ROWS * 10 else []
        return json.dumps({"collection": table, "database": schema, "pipeline": [
            *sample, {"$group": {"_id": f"${name}"}}, {"$limit": MAX_VALUES + 1}, {"$project": {"_id": 0, "value": "$_id"}}]})
    source: exp.Expression = exp.table_(table, db=schema, quoted=True)
    column = exp.column(name, quoted=True)
    if (rows or 0) > SAMPLE_ROWS * 10:
        source = exp.select(column.copy()).from_(source).limit(SAMPLE_ROWS).subquery("s")
    return exp.select(column).distinct().from_(source).limit(MAX_VALUES + 1).sql(dialect=dialect)


def values_note(col: str, values: list[str] | None) -> str:
    """Shown next to the column in the schema the model reads."""
    if _marker(col):
        return f"marks {_marker(col)} records"
    return f"values: {', '.join(repr(v) for v in sorted(values))}" if values else ""


# ---------------------------------------------------------------- what a query does


@dataclass
class Facts:
    tables: set[Table] = field(default_factory=set)
    columns: set[Column] = field(default_factory=set)  # used anywhere in the query
    measured: set[Table] = field(default_factory=set)  # where the summed or counted values come from
    conditions: list[str] = field(default_factory=list)
    condition_names: set[str] = field(default_factory=set)  # last part of each column in a condition, lower case
    condition_columns: set[Column] = field(default_factory=set)  # SQL only
    literals: set[str] = field(default_factory=set)
    texts: set[str] = field(default_factory=set)  # words the conditions look for, as written
    summed: set[str] = field(default_factory=set)  # names of the added-up or averaged fields
    aggregated: bool = False


def _resolved(tree: exp.Expression) -> dict[int, Column]:
    """id(column node) -> the real column it reads. Columns of subqueries and CTEs are resolved where they are read."""
    out = {}
    for scope in traverse_scope(tree):
        for c in scope.columns:
            src = scope.sources.get(c.table)
            if isinstance(src, exp.Table):
                out[id(c)] = (src.db, src.name, c.name)
    return out


def _plain(node: exp.Expression, dialect: str) -> str:
    """A condition as a person would write it: no quotes or aliases."""
    node = node.copy()
    for c in node.find_all(exp.Column):
        c.set("table", None)
        c.set("db", None)
    for i in node.find_all(exp.Identifier):
        i.set("quoted", False)
    return node.sql(dialect=dialect)


def _parts(cond: exp.Expression) -> list[exp.Expression]:
    """a AND (b AND c) -> [a, b, c]"""
    cond = cond.unnest()
    return [p for side in (cond.this, cond.expression) for p in _parts(side)] if isinstance(cond, exp.And) else [cond]


def sql_facts(sql: str, dialect: str) -> Facts:
    """`sql` is the statement as qualified by the policy check, so every column names its table."""
    tree = sqlglot.parse_one(sql, dialect=dialect)
    real = _resolved(tree)
    f = Facts(columns=set(real.values()), tables={c[:2] for c in real.values()})
    f.tables |= {(t.db, t.name) for t in tree.find_all(exp.Table) if t.db}
    groups = [g for g in tree.find_all(exp.Group)]
    aggs = list(tree.find_all(exp.AggFunc))
    f.aggregated = bool(groups or any(not isinstance(a, (exp.Min, exp.Max)) for a in aggs))  # the first or last date counts nothing
    f.measured = {real[id(c)][:2] for a in aggs for c in a.find_all(exp.Column) if id(c) in real}
    f.summed = {c.name for a in aggs if isinstance(a, (exp.Sum, exp.Avg)) for c in a.find_all(exp.Column)}

    found: list[exp.Expression] = []
    for w in tree.find_all(exp.Where, exp.Having):
        found += _parts(w.this)
    found += [i.this for i in tree.find_all(exp.If) if i.this.find(exp.Literal)]  # SUM(CASE WHEN status = 'paid' ...)
    found += [part for j in tree.find_all(exp.Join) if (on := j.args.get("on")) is not None for part in _parts(on) if part.find(exp.Literal)]
    for cond in found:
        f.conditions.append(_plain(cond, dialect))
        f.condition_names |= {c.name.lower() for c in cond.find_all(exp.Column)}
        f.condition_columns |= {real[id(c)] for c in cond.find_all(exp.Column) if id(c) in real}
        f.texts |= {str(lit.this).strip("% ") for lit in cond.find_all(exp.Literal) if lit.is_string}
    f.conditions = list(dict.fromkeys(f.conditions))
    f.literals = {str(lit.this).lower() for lit in tree.find_all(exp.Literal)}
    return f


def mongo_facts(text: str) -> Facts:
    q = json.loads(text)
    db, main = q["database"], q["collection"]
    f = Facts(tables={(db, main)}, measured={(db, main)})
    paths: set[str] = set()

    def note(node) -> None:
        if isinstance(node, str):
            if node.startswith("$") and not node.startswith("$$"):
                paths.add(node[1:])
            else:
                f.literals.add(node.lower())
        elif isinstance(node, dict):
            for k, v in node.items():
                if k in ("$sum", "$avg"):
                    f.summed.update(re.findall(r'"\$([\w.]+)"', json.dumps(v)))
                note(v)
        elif isinstance(node, list):
            for v in node:
                note(v)

    def strings(node) -> list[str]:
        if isinstance(node, str):
            return [] if node.startswith("$") else [node]
        inner = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
        return [t for k, v in inner if k not in ("$date", "$options") for t in strings(v)]

    def match_keys(node) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if not k.startswith("$"):
                    paths.add(k)
                    f.condition_names.add(k.split(".")[-1].lower())
                match_keys(v)
        elif isinstance(node, list):
            for v in node:
                match_keys(v)

    def walk(pipeline: list) -> None:
        for stage in pipeline:
            (op, spec), = stage.items()
            if op == "$match":
                f.conditions.append(json.dumps(spec))
                f.texts |= {re.sub(r"^[\^.*]+|[$.*]+$", "", t) for t in strings(spec)}
                match_keys(spec)
                f.condition_names |= {p.split(".")[-1].lower() for p in re.findall(r'"\$([\w.]+)"', json.dumps(spec)) if p}
            if op in ("$group", "$count", "$bucket", "$bucketAuto", "$sortByCount"):
                f.aggregated = True
            if op == "$lookup":
                f.tables.add((db, spec["from"]))
                walk(spec.get("pipeline") or [])
            elif op == "$facet":
                for sub in spec.values():
                    walk(sub)
            else:
                note(spec)

    walk(q.get("pipeline") or [])
    f.columns = {(*t, p) for t in f.tables for p in paths}
    return f


def _count_rows_of(source: exp.Expression, ctes: list[exp.Expression], dialect: str) -> str:
    outer = exp.select(exp.alias_(exp.Count(this=exp.Star()), "n")).from_(source.subquery("d"))
    for c in ctes:
        outer = outer.with_(c.alias, as_=c.this.copy())
    return outer.sql(dialect=dialect)


def _sources(select: exp.Select) -> dict[str, exp.Expression]:
    """{alias: table, subquery or CTE reference} read directly by this SELECT."""
    start = select.args.get("from_") or select.args.get("from")
    nodes = ([start.this] if start is not None else []) + [j.this for j in select.args.get("joins") or []]
    return {n.alias_or_name: n for n in nodes}


def mongo_double_counting(text: str) -> list[str]:
    """$unwind repeats the document for every element, so adding up a field of the document afterwards counts it several times."""
    out: list[str] = []

    def paths(node) -> set[str]:
        return set(re.findall(r'"\$([A-Za-z_][\w.]*)"', json.dumps(node)))

    def inside(path: str, several: set[str]) -> bool:
        return any(path == s or path.startswith(s + ".") for s in several)

    def walk(pipeline: list) -> None:
        one: set[str] = set()  # joined by _id: a single element, so $unwind repeats nothing
        several: set[str] = set()  # unwound arrays and what was calculated from their elements
        for stage in pipeline:
            (op, spec), = stage.items()
            if op == "$lookup":
                if spec.get("foreignField") == "_id" or "foreignField" not in spec:
                    one.add(spec.get("as", ""))
            elif op == "$unwind":
                path = (spec if isinstance(spec, str) else spec.get("path", "")).lstrip("$")
                if path and path not in one:
                    several.add(path)
            elif op in ("$addFields", "$set", "$project") and several:
                several |= {k for k, v in spec.items() if any(inside(p, several) for p in paths(v))}
            elif op == "$group":
                if several and not any(inside(p, several) for p in paths(spec.get("_id"))):
                    for acc in spec.values():
                        added = paths(acc["$sum"]) if isinstance(acc, dict) and "$sum" in acc else set()
                        if added and not any(inside(p, several) for p in added):
                            out.append(f"After $unwind of {', '.join(sorted(several))}, the document's {', '.join(sorted(added))} is added once per "
                                       "element, so the total is too high. Add it up without the $unwind, or add up a field of the elements.")
                one, several = set(), set()
            elif op == "$facet":
                for sub in spec.values():
                    walk(sub)

    walk(json.loads(text).get("pipeline") or [])
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- last day

_MIDNIGHT = re.compile(r"(\d{4}-\d\d-\d\d)(?:[T ]00:00(?::00(?:\.0+)?)?(?:Z|\+00:?00)?)?")


def _next_day(text: str) -> str | None:
    m = _MIDNIGHT.fullmatch(text.strip())
    if not m:
        return None
    try:
        return (dt.date.fromisoformat(m[1]) + dt.timedelta(days=1)).isoformat() + text.strip()[10:]
    except (ValueError, OverflowError):
        return None


def include_last_day_sql(sql: str, dialect: str, schema_map: dict) -> str | None:
    """Turn "<= 'D'" into "< 'D + 1'" for columns with a time of day, where it would stop at midnight and lose day D.

    Returns None when nothing needs changing."""
    tree = sqlglot.parse_one(sql, dialect=dialect)
    real = _resolved(tree)

    def timed(node) -> bool:
        while isinstance(node, (exp.AtTimeZone, exp.Paren)):
            node = node.this
        c = real.get(id(node))
        return bool(c) and _has_time(schema_map.get(c[0], {}).get(c[1], {}).get(c[2], ""))

    def after(node):
        """The start of the day after a written date, or None."""
        lit = node.this if isinstance(node, exp.Cast) else node
        if not (isinstance(lit, exp.Literal) and lit.is_string and (day := _next_day(lit.this))):
            return None
        new = exp.Literal.string(day)
        return exp.Cast(this=new, to=node.args["to"].copy()) if isinstance(node, exp.Cast) else new

    changes = []
    for node in tree.find_all(exp.LTE, exp.GTE, exp.Between):
        if isinstance(node, exp.Between):
            col, low, high = node.this, node.args["low"], node.args["high"]
        else:
            col, high = (node.this, node.expression) if isinstance(node, exp.LTE) else (node.expression, node.this)
            low = None
        if not timed(col):
            continue
        if isinstance(high, exp.CurrentDate):  # kept relative, so a saved query still means "today" tomorrow
            new = exp.LTE(this=exp.cast(col.copy(), "date"), expression=high.copy())
        elif (end := after(high)) is not None:
            new = exp.LT(this=col.copy(), expression=end)
        else:
            continue
        changes.append((node, new if low is None else exp.paren(exp.and_(exp.GTE(this=col.copy(), expression=low.copy()), new))))
    for node, new in changes:
        if node is tree:
            tree = new
        else:
            node.replace(new)
    return tree.sql(dialect=dialect) if changes else None


def include_last_day_mongo(text: str) -> str | None:
    changed = False

    def day_after(v):
        if isinstance(v, dict) and set(v) == {"$date"} and isinstance(v["$date"], str) and (d := _next_day(v["$date"])):
            return {"$date": d}
        return None

    def walk(node):
        nonlocal changed
        if isinstance(node, list):
            return [walk(v) for v in node]
        if not isinstance(node, dict):
            return node
        out = {}
        for k, v in node.items():
            if k == "$lte" and "$lt" not in node:
                pair = isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0].startswith("$")
                if end := day_after(v[1] if pair else v):
                    out["$lt"] = [v[0], end] if pair else end
                    changed = True
                    continue
            out[k] = walk(v)
        return out

    q = json.loads(text)
    q["pipeline"] = walk(q.get("pipeline") or [])
    return json.dumps(q, indent=2) if changed else None


# ---------------------------------------------------------------- the checks


class QueryChecker:
    """The checks for one question on one connection."""

    def __init__(self, tables: list[dict], schema_map: dict, statuses: dict[Column, list[str] | None], *,
                 mongo: bool, dialect: str | None, count: Callable[[str], int] | None = None):
        self.tables = {(t["schema"], t["name"]): t for t in tables}
        self.schema_map = schema_map
        self.statuses = statuses
        self.mongo = mongo
        self.dialect = dialect or ""
        self._totals_checked: dict[str, list[str]] = {}
        self.count = count  # runs a counting query through the policy check and returns the number

    def facts(self, query: str) -> Facts | None:
        try:
            return mongo_facts(query) if self.mongo else sql_facts(query, self.dialect)
        except (SqlglotError, ValueError, KeyError, TypeError, AttributeError):
            log.warning("query could not be analysed", exc_info=True)
            return None

    def include_last_day(self, query: str) -> str | None:
        try:
            return include_last_day_mongo(query) if self.mongo else include_last_day_sql(query, self.dialect, self.schema_map)
        except (SqlglotError, ValueError, KeyError, TypeError, AttributeError):
            log.warning("last day could not be checked", exc_info=True)
            return None

    # -------- joins
    def _identities(self, col: Column) -> set[Column]:
        """The primary keys whose values this column holds: its own, and those its foreign keys lead to."""
        seen, todo = set(), [col]
        while todo:
            c = todo.pop()
            if c in seen:
                continue
            seen.add(c)
            for k in self.tables.get(c[:2], {}).get("foreign_keys", []):
                todo += [(k["ref_schema"], k["ref_table"], r) for own, r in zip(k["columns"], k["ref_columns"]) if own == c[2]]
        return {c for c in seen if (self.tables.get(c[:2], {}).get("primary_key") or []) == [c[2]]}

    def wrong_joins(self, query: str) -> list[str]:
        """Joins on two ids of different things, e.g. a shipment's id with an order's id. The numbers match by chance only.

        Needs declared keys: a column without them, such as a view's, is not judged."""
        if self.mongo:
            return []
        try:
            tree = sqlglot.parse_one(query, dialect=self.dialect)
            real = _resolved(tree)
        except SqlglotError:
            return []
        out = []
        for eq in tree.find_all(exp.EQ):
            a, b = real.get(id(eq.this)), real.get(id(eq.expression))
            if not a or not b:
                continue
            ia, ib = self._identities(a), self._identities(b)
            if not ia or not ib or ia & ib:
                continue
            col, other, target = (a, b, ia - {a}) if ia - {a} else (b, a, ib - {b})
            if target:
                t = sorted(target)[0]
                out.append(f"Wrong join: {col[1]}.{col[2]} refers to {t[1]}.{t[2]}, not to {other[1]}.{other[2]}, so it combines unrelated "
                           f"records. Join {col[1]} to {t[1]} first and go on from there.")
        return list(dict.fromkeys(out))

    # -------- totals that come out too high
    def inflated_totals(self, query: str) -> list[str]:
        """Sums and counts over rows that a join repeats (looked up in the data), or that a filter was meant to leave out but does not."""
        if query not in self._totals_checked:
            self._totals_checked[query] = self._inflated_totals(query)
        return self._totals_checked[query]

    def _inflated_totals(self, query: str) -> list[str]:
        try:
            if self.mongo:
                return mongo_double_counting(query)
            tree = sqlglot.parse_one(query, dialect=self.dialect)
            real = _resolved(tree)
            out: list[str] = [p for select in tree.find_all(exp.Select) if select.args.get("joins") for p in self._idle_filters(select, real)]
            for i, part in enumerate([*(c.this for c in tree.ctes), tree]):
                own = {id(s) for c in tree.ctes for s in c.find_all(exp.Select)} if part is tree else set()
                for select in part.find_all(exp.Select):
                    if id(select) not in own and select.args.get("joins"):
                        out += self._repeated_rows(select, tree.ctes[:i])
            return list(dict.fromkeys(out))
        except (ConnectorError, SQLPolicyError, SqlglotError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.info("repeated rows not checked: %s", e)
            return []

    def _idle_filters(self, select: exp.Select, real: dict[int, Column]) -> list[str]:
        """... order_items i LEFT JOIN orders o ON o.id = i.order_id AND o.status = 'placed': the lines of other orders stay and are added up too."""
        out = []
        kept = {c.table for key in ("where", "having") if (w := select.args.get(key)) for c in w.find_all(exp.Column)}
        for j in select.args["joins"]:
            name, on = j.this.alias_or_name, j.args.get("on")
            if (j.side or "").upper() != "LEFT" or on is None or name in kept:
                continue
            parts = _parts(on)
            idle = [p for p in parts if p.find(exp.Literal) and {c.table for c in p.find_all(exp.Column)} == {name}]
            owners = set()  # tables whose rows belong to a row of the joined one
            for p in parts:
                if isinstance(p, exp.EQ) and isinstance(p.this, exp.Column) and isinstance(p.expression, exp.Column):
                    own, other = (p.this, p.expression) if p.this.table == name else (p.expression, p.this)
                    a, b = real.get(id(own)), real.get(id(other))
                    if own.table == name and a and b and b not in self._identities(b) and a in self._identities(b):
                        owners.add(other.table)
            if not idle or not owners:
                continue
            for agg in select.find_all(exp.Sum, exp.Avg, exp.Count):
                tables = {c.table for c in agg.find_all(exp.Column)}
                if agg.find_ancestor(exp.Select) is select and tables and tables <= owners:
                    out.append(f"Filter without effect: {' and '.join(_plain(p, self.dialect) for p in idle)} is in the ON of a LEFT JOIN, so records that "
                               f"do not match stay and {_plain(agg, self.dialect)} counts them too. Put the condition in WHERE, or use an inner JOIN.")
        return out

    def _repeated_rows(self, select: exp.Select, ctes: list[exp.Expression]) -> list[str]:
        sources = _sources(select)
        conds = [p for j in select.args["joins"] if (on := j.args.get("on")) is not None for p in _parts(on)]
        if where := select.args.get("where"):
            conds += _parts(where.this)
        links = [(c.this, c.expression) for c in conds if isinstance(c, exp.EQ) and isinstance(c.this, exp.Column) and isinstance(c.expression, exp.Column)
                 and c.this.table != c.expression.table and {c.this.table, c.expression.table} <= set(sources)]
        fixed = {(c.this.table, c.this.name) for c in conds if isinstance(c, exp.EQ) and isinstance(c.this, exp.Column) and isinstance(c.expression, exp.Literal)}
        grouped = {c.table for g in [select.args.get("group")] if g for c in g.find_all(exp.Column)}
        known: dict[tuple[str, frozenset], bool] = {}

        def repeats(alias: str, keys: set[str]) -> bool:
            """Does this source have several rows with the same join keys?"""
            node = sources[alias]
            if isinstance(node, exp.Table) and node.db:
                pk = self.tables.get((node.db, node.name), {}).get("primary_key") or []
                if pk and set(pk) <= keys | {c for t, c in fixed if t == alias}:
                    return False
            if self.count is None:
                return False
            if (alias, frozenset(keys)) not in known:
                cols = [exp.column(k, table=alias, quoted=True) for k in sorted(keys)]
                same = exp.select(*(exp.alias_(c.copy(), f"g{i}", quoted=True) for i, c in enumerate(cols))).from_(node.copy())
                for c in conds:  # conditions on this source alone, such as "is_current = true"
                    if (used := {x.table for x in c.find_all(exp.Column)}) and used == {alias}:
                        same = same.where(c.copy())
                for c in cols:
                    same = same.where(exp.Not(this=exp.Is(this=c.copy(), expression=exp.Null())))
                same = same.group_by(*(c.copy() for c in cols)).having("COUNT(*) > 1")
                known[(alias, frozenset(keys))] = self.count(_count_rows_of(same, ctes, self.dialect)) > 0
            return known[(alias, frozenset(keys))]

        def culprit(start: str) -> str:
            """Follow the joins from the table being added up; the first one that repeats its rows."""
            seen, through = {start}, {}
            while True:
                near: dict[str, set[str]] = {}
                via: dict[str, str] = {}
                for a, b in links:
                    for x, y in ((a, b), (b, a)):
                        if x.table in seen and y.table not in seen:
                            near.setdefault(y.table, set()).add(y.name)
                            via.setdefault(y.table, x.table)
                if not near:
                    break
                alias = min(near, key=lambda n: (repeats(n, near[n]), n))
                seen.add(alias)
                through[alias] = (via[alias], repeats(alias, near[alias]))

            def leads_to_group(alias: str) -> bool:  # sales per tag: a sale with two tags belongs to both
                return alias in grouped or any(v == alias and leads_to_group(a) for a, (v, _) in through.items())

            return next((a for a, (_, many) in through.items() if many and not leads_to_group(a)), "")

        out = []
        for agg in select.find_all(exp.Sum, exp.Avg, exp.Count):
            if agg.find_ancestor(exp.Select) is not select or isinstance(agg.this, exp.Distinct):
                continue
            starts = {c.table for c in agg.find_all(exp.Column)} & set(sources)
            found = [culprit(s) for s in sorted(starts)]
            if found and all(found):
                many, start = sources[found[0]], sources[sorted(starts)[0]]
                name = many.name or found[0]
                out.append(f"Double counting: {name} has several rows for one row of {start.name or sorted(starts)[0]}, so the join repeats that row and "
                           f"{_plain(agg, self.dialect)} comes out too high. Leave {name} out if it is not needed, use WHERE ... IN (SELECT ...) instead "
                           "of the join, or add up before joining.")
        return out

    # -------- statuses
    def _uses(self, f: Facts, col: Column) -> bool:
        if not self.mongo:
            return col in f.columns
        return any(c[2] == col[2] or c[2].endswith("." + col[2]) for c in f.columns)  # joined fields get a prefix

    def _parents(self, tables: set[Table]) -> set[Table]:
        found: set[Table] = set()
        level = tables
        for _ in range(2):  # an order line's order can be two steps away
            level = {(k["ref_schema"], k["ref_table"]) for t in level for k in self.tables.get(t, {}).get("foreign_keys", [])}
            found |= level
        return found - tables

    def ignored_statuses(self, f: Facts) -> list[Column]:
        """Status columns with records that may not count, which the query does not look at."""
        used = {c for c in self.statuses if self._uses(f, c)}
        measured = f.measured
        if not measured:  # COUNT(*): what is counted is the most detailed table, the one no other table here points to
            measured = f.tables - self._parents(f.tables) or f.tables
            pointed_at = {(k["ref_schema"], k["ref_table"]) for t in f.tables for k in self.tables.get(t, {}).get("foreign_keys", [])}
            measured = {t for t in measured if t not in pointed_at} or measured
        related = f.tables if used else f.tables | self._parents(f.tables)
        out = []
        for col, values in self.statuses.items():
            table = col[:2]
            if col in used or table not in related | measured:
                continue
            if _marker(col[2]):
                kind = {"canceled": "cancelled"}.get(_marker(col[2]), _marker(col[2]))
                if table in measured and (kind == "deleted" or not any(u[:2] == table for u in used)):
                    out.append(col)
            elif table in measured:
                if values is None or any(_NOT_COUNTED.search(v) or v.lstrip("-").isdigit() for v in values):
                    out.append(col)
            elif values and any(_DID_NOT_HAPPEN.search(v) for v in values):
                out.append(col)
        return out

    def wrong_measure(self, f: Facts, question: str) -> bool:
        """The question asks for sales or revenue and the query only adds up quantities, though an amount is there."""
        if not f.summed or not _ASKS_MONEY.search(question) or not all(stems(n.split(".")[-1]) & _QUANTITY for n in f.summed):
            return False
        return any(stems(c.split(".")[-1]) & _MONEY for t in f.tables for c in self.schema_map.get(t[0], {}).get(t[1], {}))

    def needless_statuses(self, f: Facts, question: str) -> list[Column]:
        """Filters on the present state of a product, customer and the like, which hide what happened before it changed."""
        asked = stems(question)
        return [c for c, values in self.statuses.items()
                if c in f.condition_columns and f.measured and c[:2] not in f.measured and values and not _marker(c[2])
                and not any(_DID_NOT_HAPPEN.search(v) for v in values)
                and not asked & {*stems(" ".join(values)), "status", "state", "stage"}]

    def _show(self, col: Column) -> str:
        values = self.statuses.get(col)
        note = values_note(col[2], values)
        return f"{col[1]}.{col[2]}" + (f" ({note})" if note else "")

    # -------- grouping
    def grouping_problems(self, query: str, question: str) -> list[str]:
        if self.mongo or self.count is None:
            return []
        tree = sqlglot.parse_one(query, dialect=self.dialect)
        if not isinstance(tree, exp.Select):
            return []
        real, asked = _resolved(tree), stems(question)
        out = []
        for i, part in enumerate([*(c.this for c in tree.ctes), tree]):
            if isinstance(part, exp.Select) and part.args.get("group"):
                out += self._grouping_problems(part, tree.ctes[:i], real, asked)
        return list(dict.fromkeys(out))

    def _too_fine(self, cols: list[Column], asked: set[str]) -> str:
        """Asked per product, grouped by product variant: a table of its own whose rows belong to a product."""
        ids = {i for c in cols for i in self._identities(c)}
        for v in sorted(ids):
            for k in self.tables[v[:2]].get("foreign_keys", []):
                parent = (k["ref_schema"], k["ref_table"])
                name = stems(parent[1])
                if parent != v[:2] and name and name <= asked and not (stems(v[1]) - name) & asked and not any(i[:2] == parent for i in ids):
                    return (f"The question asks per {' '.join(sorted(name))}, but the query groups by {v[1]}.{v[2]}, and one of {parent[1]} can have "
                            f"several. Group by the id and the name in {parent[1]} instead.")
        return ""

    def _grouping_problems(self, select: exp.Select, ctes: list[exp.Expression], real: dict[int, Column], asked: set[str]) -> list[str]:
        group = select.args["group"]
        cols = [(c, real[id(c)]) for c in group.expressions if id(c) in real]
        named, extra = [], []
        for node, col in cols:
            own = stems(col[2]) - _GENERIC
            (named if (own or stems(col[1]) - _GENERIC) & asked else extra).append((node, col))
        if finer := self._too_fine([c for _, c in cols], asked):
            return [finer]
        if not named:
            return []

        def distinct(nodes: list[exp.Expression]) -> int:
            inner = select.copy()
            for part in ("group", "having", "order", "limit", "offset", "distinct"):
                inner.set(part, None)
            inner.set("expressions", [exp.alias_(n.copy(), f"g{i}", quoted=True) for i, n in enumerate(nodes)])
            if own := inner.find(exp.With):
                if own.parent is inner:
                    own.pop()
            return self.count(_count_rows_of(inner.distinct(), ctes, self.dialect))

        problems = []
        grouped = {c for _, c in cols}
        ids = []
        for node, col in named:
            key = self._id_of(col)
            if key and key not in grouped:
                id_node = exp.column(key[2], table=node.table, quoted=True)
                ids.append(id_node)
                if distinct([node]) < distinct([node, id_node]):
                    problems.append(f"Different records share the same {col[2]}, and the query adds them together. Group by {key[2]} as well, "
                                    "and return a column that tells them apart.")
        base = [n for n, _ in named] + ids
        if extra and distinct(base) < distinct(base + [n for n, _ in extra]):
            problems.append(f"The question asks per {', '.join(c[2] for _, c in named)}, but grouping by {', '.join(c[2] for _, c in extra)} "
                            "splits it into several rows, so a total or ranking covers only a part. Remove that from GROUP BY and SELECT, "
                            "unless the question asks for it.")
        return problems

    def _id_of(self, col: Column) -> Column | None:
        """product_title -> product_id, and customers.name -> the primary key of customers."""
        parts = words(col[2])
        if not parts or parts[-1] not in _LABELS:
            return None
        permitted = self.schema_map.get(col[0], {}).get(col[1], {})
        prefix = [p for p in parts[:-1] if p not in _GENERIC]
        if prefix:
            return next(((*col[:2], c) for c in permitted if words(c) == [*prefix, "id"]), None)
        pk = self.tables.get(col[:2], {}).get("primary_key") or []
        return (*col[:2], pk[0]) if len(pk) == 1 and pk[0] in permitted else None

    # -------- nothing found
    def stored_elsewhere(self, query: str, read: Callable[[str], object]) -> list[str]:
        """The query matched nothing: where the names it looks for are really stored. `read` returns the first value of a query."""
        f = self.facts(query)
        if f is None:
            return []
        states = {v.lower() for values in self.statuses.values() for v in values or []}
        texts = sorted(t for t in f.texts if 2 <= len(t) <= 80 and re.search(r"[^\W\d_]", t) and not re.match(r"\d{4}-\d\d", t) and t.lower() not in states)
        columns = [(t["schema"], t["name"], c["name"]) for t in self.tables.values() if (t.get("row_estimate") or 0) <= SAMPLE_ROWS for c in t["columns"]
                   if c["name"] in self.schema_map.get(t["schema"], {}).get(t["name"], {}) and _HOLDS_VALUES & set(words(c["name"])[-1:])
                   and re.search(r"char|text|string|enum|citext", c["type"].lower())]
        columns.sort(key=lambda c: (c[:2] not in f.tables, c))
        found: dict[tuple[str, Column], str] = {}

        def look(text: str, col: Column) -> None:
            try:
                if (value := read(self._value_query(col, text))) is not None:
                    found[(text, col)] = str(value)
            except (ConnectorError, SQLPolicyError) as e:
                log.info("%s not searched: %s", ".".join(col), e)

        pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="value-lookup")
        wait([pool.submit(look, t, c) for t in texts[:3] for c in columns[:MAX_LOOKUPS]], timeout=LOAD_BUDGET_S)
        pool.shutdown(wait=False, cancel_futures=True)
        out = []
        for text in texts[:3]:
            hits = {c: v for (t, c), v in list(found.items()) if t == text}
            if any(v == text and (c in f.condition_columns if not self.mongo else c[2].split(".")[-1].lower() in f.condition_names) for c, v in hits.items()):
                continue  # the right column was used, so something else excludes the records
            if hits:
                out.append(f"'{text}' is stored as " + ", ".join(f"{c[1]}.{c[2]} = '{v}'" for c, v in sorted(hits.items())[:4]))
        return out

    def _value_query(self, col: Column, text: str) -> str:
        schema, table, name = col
        if self.mongo:
            return json.dumps({"collection": table, "database": schema, "pipeline": [
                {"$match": {name: {"$regex": f"^{re.escape(text)}$", "$options": "i"}}}, {"$limit": 1}, {"$project": {"_id": 0, "value": f"${name}"}}]})
        column = exp.column(name, quoted=True)
        return (exp.select(exp.alias_(exp.Min(this=column), "v")).from_(exp.table_(table, db=schema, quoted=True))
                .where(exp.EQ(this=exp.Lower(this=column.copy()), expression=exp.Literal.string(text.lower()))).sql(dialect=self.dialect))

    # -------- claims
    def false_claims(self, assumptions: list[str], f: Facts) -> list[str]:
        """Statements about filters that are not in the query."""
        known = {c.lower(): c for t in f.tables | self._parents(f.tables)
                 for c in (n.split(".")[-1] for n in self.schema_map.get(t[0], {}).get(t[1], {}))}
        unused = {c for c in self.statuses if c[:2] in f.tables | self._parents(f.tables) and not self._uses(f, c)}
        # Plain "status" may mean the status column that the query does use, so only a full name such as "fulfilment status" points at another one.
        named = {c for c in unused if len(words(c[2].split(".")[-1])) > 1 or not any(self._uses(f, u) for u in self.statuses)}
        filters_status = any(c[2].split(".")[-1].lower() in f.condition_names for c in self.statuses)
        states = {v.lower() for c in unused for v in self.statuses[c] or []}

        def filtered(name: str) -> bool:  # "fulfilment status not in (...)" is read as "status", which may be fulfilment_status
            return name in f.condition_names or (len(words(name)) == 1 and any(words(n)[-1:] == [name] for n in f.condition_names))

        out = []
        for a in assumptions:
            text = a.lower()
            stated = re.findall(r"([a-z_][\w.]*)\s*(?:=|!=|<>|\bin\b|\bnot in\b|\bis\b)\s*\(?\s*(['\"])(.+?)\2", text)
            wrong = any(name.split(".")[-1] in known and (not filtered(name.split(".")[-1]) or value not in f.literals)
                        for name, _, value in stated)
            # Mentions a status column the query never touches: "with a valid fulfilment status".
            about = any(re.search(r"\b" + r"[\s_]*".join(map(re.escape, words(c[2].split(".")[-1]))) + r"\b", text) for c in named)
            limits = re.search(r"\b(only|exclud\w*|filter\w*|limited|ignor\w*|omit\w*|valid|without|not (?:includ|count)\w*)\b", text)
            about_state = any(re.search(rf"\b{re.escape(s)}\b", text) for s in states) or re.search(
                r"\b(cancell?ed|completed|refunded|undelivered|deleted|voided|failed)\b", text)
            if wrong or (about and not filters_status) or (about and limits) or (limits and about_state and not filters_status):
                out.append(a)
        return out

    # -------- results
    def problems(self, query: str, question: str, assumptions: list[str]) -> list[str]:
        """What the model should look at again before the query runs. Empty: nothing suspicious."""
        f = self.facts(query)
        if f is None:
            return []
        out = []
        if f.aggregated and (ignored := self.ignored_statuses(f)):
            out.append("The query does not look at these columns, so it also counts records that may not belong in the answer: "
                       + "; ".join(self._show(c) for c in ignored)
                       + ". Leave out records that did not go ahead, joining to them if needed, unless the question wants every record.")
        if self.wrong_measure(f, question):
            out.append("The question asks for sales, which is an amount of money, but the query only adds up a quantity. Return the amount too, and "
                       "use it for any ranking by sales, unless the question means units.")
        if f.aggregated and (needless := self.needless_statuses(f, question)):
            out.append(f"The query filters on {'; '.join(self._show(c) for c in needless)}. That is the state today, so earlier activity of records "
                       "that changed since is lost. Remove this condition, unless the question asks for it.")
        try:
            out += self.grouping_problems(query, question)
        except (ConnectorError, SQLPolicyError, SqlglotError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.info("grouping not checked: %s", e)
        out += [f'You state "{a}", but the query has no such condition. Add the condition, or drop the statement.'
                for a in self.false_claims(assumptions, f)]
        return out

    def disproved(self, query: str, claims: list[str]) -> list[str]:
        f = self.facts(query)
        return self.false_claims(claims, f) if f else []

    def describe(self, query: str, assumptions: list[str]) -> tuple[list[str], list[str]]:
        """(assumptions that hold, the query's conditions). Ignored statuses are stated, not hidden."""
        f = self.facts(query)
        if f is None:
            return assumptions, []
        wrong = self.false_claims(assumptions, f)
        kept = [a for a in assumptions if a not in wrong]
        kept += [f"The total may be too high. {p.split('. ')[0]}" for p in self.inflated_totals(query)]
        kept += [f"No filter on {self._show(c)}, so records in every state are included" for c in self.ignored_statuses(f)]
        return kept, f.conditions
