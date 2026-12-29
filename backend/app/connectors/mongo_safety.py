"""Policy for MongoDB queries (the MongoDB counterpart of sql_safety).

A query is JSON: {"collection": "orders", "database": "shop" (optional), "pipeline": [...stages]}.
Only read-only aggregation stages are accepted; operators that execute code, write, read
server state or reach other collections are rejected. Collections must be permitted, a
restricted collection's pipeline starts with a projection of its permitted fields only, and a
row limit is always appended. Execution also sets maxTimeMS (connectors/mongodb.py).
"""

from __future__ import annotations

import json

from app.connectors.sql_safety import SQLPolicyError, ValidatedQuery

ALLOWED_STAGES = {
    "$match", "$project", "$group", "$sort", "$limit", "$skip", "$unwind", "$count", "$addFields", "$set",
    "$unset", "$lookup", "$facet", "$bucket", "$bucketAuto", "$sortByCount", "$replaceRoot", "$replaceWith", "$sample",
}
# Rejected anywhere in the query, at any depth.
FORBIDDEN_OPERATORS = {
    "$where", "$function", "$accumulator", "$out", "$merge", "$unionWith", "$graphLookup", "$currentOp",
    "$collStats", "$indexStats", "$planCacheStats", "$listSessions", "$listLocalSessions", "$documents",
    "$changeStream", "$listSearchIndexes", "$search", "$searchMeta", "$vectorSearch", "$eval", "$queryStats",
    "$shardedDataDistribution", "$listSampledQueries", "$code",
}
MAX_DEPTH = 30


def _scan(node, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise SQLPolicyError("The query is nested too deeply.")
    if isinstance(node, dict):
        for k, v in node.items():
            if not isinstance(k, str):
                raise SQLPolicyError("Invalid query.")
            if k in FORBIDDEN_OPERATORS:
                raise SQLPolicyError(f"Operator {k} is not allowed; queries are read-only.")
            _scan(v, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _scan(v, depth + 1)


def _projection(fields: dict) -> dict:
    # MongoDB rejects a $project that names both a path and one of its sub-paths ("address" and "address.city").
    proj = {f: 1 for f in fields if f != "_id" and not any(f.startswith(p + ".") for p in fields)}
    proj["_id"] = 1 if "_id" in fields else 0
    return proj


def _check_pipeline(pipeline, db: str, schema_map: dict, all_fields: dict, used: set, depth: int = 0) -> list:
    if not isinstance(pipeline, list):
        raise SQLPolicyError("pipeline must be a list of stages.")
    if depth > 3:
        raise SQLPolicyError("Sub-pipelines are nested too deeply.")
    out = []
    for stage in pipeline:
        if not isinstance(stage, dict) or len(stage) != 1:
            raise SQLPolicyError("Each pipeline stage must be an object with exactly one operator.")
        (op, spec), = stage.items()
        if op not in ALLOWED_STAGES:
            raise SQLPolicyError(f"Stage {op} is not allowed.")
        if op == "$lookup":
            if not isinstance(spec, dict) or not isinstance(spec.get("from"), str):
                raise SQLPolicyError("$lookup needs a 'from' collection name.")
            target = _without_db(spec["from"], db, schema_map)
            if target not in schema_map.get(db, {}):
                raise SQLPolicyError(f"Collection '{target}' does not exist or is not permitted for this data source.")
            used.add(f"{db}.{target}")
            spec = {**spec, "from": target}
            sub = _check_pipeline(spec.get("pipeline", []), db, schema_map, all_fields, used, depth + 1)
            if _restricted(db, target, schema_map, all_fields):
                sub = [{"$project": _projection(schema_map[db][target])}] + sub
            if sub or "pipeline" in spec:
                spec["pipeline"] = sub
        elif op == "$facet":
            if not isinstance(spec, dict):
                raise SQLPolicyError("$facet must be an object of sub-pipelines.")
            spec = {k: _check_pipeline(v, db, schema_map, all_fields, used, depth + 1) for k, v in spec.items()}
        out.append({op: spec})
    return out


def _without_db(name: str, db: str, schema_map: dict) -> str:
    """"shop.orders" -> "orders". The schema shows both parts, so models often write both. A collection whose own name has a dot comes first."""
    short = name.removeprefix(f"{db}.")
    return short if name not in schema_map.get(db, {}) and short in schema_map.get(db, {}) else name


def _restricted(db: str, coll: str, schema_map: dict, all_fields: dict) -> bool:
    permitted = set(schema_map.get(db, {}).get(coll, {}))
    every = set(all_fields.get(db, {}).get(coll, {}))
    return bool(every - permitted)


def validate_mongo(text: str, schema_map: dict, *, max_rows: int, default_schema: str,
                   all_fields: dict | None = None) -> ValidatedQuery:
    """schema_map: permitted {db: {collection: {field: type}}}; all_fields: the same for every discovered field."""
    if not text or not text.strip():
        raise SQLPolicyError("The query is empty.")
    if len(text) > 20000:
        raise SQLPolicyError("The query is too long.")
    try:
        q = json.loads(text)
    except json.JSONDecodeError as e:
        raise SQLPolicyError(f"The query is not valid JSON: {e.msg} (line {e.lineno})") from None
    if not isinstance(q, dict) or set(q) - {"collection", "database", "pipeline"}:
        raise SQLPolicyError('Expected {"collection": ..., "database": ... (optional), "pipeline": [...]}.')
    coll, db = q.get("collection"), q.get("database") or default_schema
    if not isinstance(coll, str) or not coll:
        raise SQLPolicyError("collection is required.")
    if not isinstance(db, str):
        raise SQLPolicyError("database must be a string.")
    if not q.get("database"):  # "sales.orders" without a database field names both
        db = next((d for d in schema_map if coll not in schema_map.get(db, {}) and _without_db(coll, d, schema_map) != coll), db)
    coll = _without_db(coll, db, schema_map)
    if coll not in schema_map.get(db, {}):
        raise SQLPolicyError(f"Collection '{db}.{coll}' does not exist or is not permitted for this data source.")
    pipeline = q.get("pipeline", [])
    _scan(pipeline)
    all_fields = all_fields or schema_map
    used = {f"{db}.{coll}"}
    checked = _check_pipeline(pipeline, db, schema_map, all_fields, used)
    original = {"collection": coll, "database": db, "pipeline": checked}
    run = list(checked)
    if _restricted(db, coll, schema_map, all_fields):
        run = [{"$project": _projection(schema_map[db][coll])}] + run
    run.append({"$limit": int(max_rows) + 1})
    executable = json.dumps({"collection": coll, "database": db, "pipeline": run})
    return ValidatedQuery(sql=executable, original=json.dumps(original, indent=2), tables=sorted(used), limit=max_rows)
