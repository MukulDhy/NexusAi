# ADR 007: Multi-database connectors and client-chosen schemas

**Status:** Accepted

## Context
Customers keep data in PostgreSQL, MySQL/MariaDB, SQL Server and MongoDB. The analytical path must stay read-only and inside the permitted tables on every engine. Customers also want to decide which schemas the assistant can see.

## Decision
- Each engine is a connector with one interface: `test`, `list_schemas`, `introspect`, `execute`, plus `dialect` and `query_language` (`sql` or `mongo`). `connectors/policy.validate_for` routes each query to the right validator.
- SQL engines share one sqlglot policy, parameterized by dialect. On SQL Server and MySQL the row cap is applied to the outer SELECT (`TOP` or `LIMIT`) instead of wrapping the query, because SQL Server does not allow ORDER BY in a derived table and MySQL rejects derived tables with duplicate column names.
- The policy resolves CTE names with scope analysis (a CTE body that reads a restricted table is still checked) and rejects whole-row references (`to_jsonb(t)`, `t::text`).
- Read-only enforcement per engine:
  - PostgreSQL: READ ONLY transaction.
  - MySQL: `SET SESSION TRANSACTION READ ONLY` plus `START TRANSACTION READ ONLY`, with `MAX_EXECUTION_TIME`.
  - SQL Server: has no read-only mode, so every transaction is rolled back.
  - MongoDB: only aggregation is used. A stage allow-list and a recursive operator deny-list block `$out`, `$merge`, `$where`, `$function` and other unsafe operators.
  - Every engine: connection tests warn when the account can write.
- MongoDB queries are JSON: `{"collection", "database"?, "pipeline"}`. Collections are tables. Restricted collections get a `$project` of their permitted fields, including inside `$lookup`.
- `config.schemas` is the client's selection (databases for MySQL and MongoDB). Introspection, prompts and validation see only those. Changing the selection re-discovers the schema immediately. Unknown or inaccessible names are rejected.

## Consequences
Adding an engine means adding a connector and, for SQL, a dialect entry. SQL Server safety relies on validation, rollback and a least-privilege login, not on the engine. This is documented as a known limitation.
