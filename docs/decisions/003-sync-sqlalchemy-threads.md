# Decision 003: Synchronous SQLAlchemy with threads for parallel tool calls

Use synchronous SQLAlchemy 2 (psycopg 3) and sync FastAPI routes. Parallel agent work (several SQL and document tasks) runs on a bounded thread pool. Chat streaming uses a worker thread feeding a queue that the SSE generator drains.

**Why:** simpler code and tracebacks, and mature sync drivers for customer databases. The workload is dominated by waiting on model and database I/O, which threads handle well at our concurrency. It avoids mixing async and sync sessions.

**Cost:** each in-flight chat holds a thread. If concurrent streams reach the thousands, move the orchestrator to asyncio. The gateway and connector interfaces are already narrow enough to port.
