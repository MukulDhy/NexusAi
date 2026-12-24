"""Zero-setup database for local development.

If the configured database can't be reached when the app starts, run a private
PostgreSQL + pgvector (binaries from the pixeltable-pgserver package) with its data in
backend/storage/localdb. It listens on 127.0.0.1 only and needs no password. The schema and
demo data are created automatically. Data saved here is not copied to the configured database.

Only used when NEXUS_ENV=development and NEXUS_AUTO_LOCAL_DB is not false.

    python -m app.localdb          prepare whichever database will be used
    python -m app.localdb stop     stop the private server
"""

import logging
import subprocess
import sys
import time

import psycopg
from sqlalchemy.engine import make_url

from app.config import BACKEND_DIR, get_settings

log = logging.getLogger("nexus.localdb")

ROOT = BACKEND_DIR / "storage" / "localdb"
DATA = ROOT / "data"
USER = "nexus"
PG_VERSION = 16


def _reachable(url: str) -> bool:
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    try:
        psycopg.connect(dsn, connect_timeout=3).close()
        return True
    except psycopg.OperationalError:
        return False


def _bin_dir():
    """Folder with the PostgreSQL programs, or None when the package isn't installed."""
    try:
        from pixeltable_pgserver.utils import POSTGRES_VERSIONS
    except ImportError:
        return None
    return POSTGRES_VERSIONS[PG_VERSION]


def _pg_ctl(bin_dir, *args, **kwargs) -> int:
    return subprocess.run([str(bin_dir / "pg_ctl"), "-D", str(DATA), *args], **kwargs).returncode


def _start(bin_dir, port: int) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    if not (DATA / "PG_VERSION").exists():
        if DATA.exists() and any(DATA.iterdir()):
            # Left by an interrupted setup or delete. initdb refuses it, so keep it aside.
            aside = DATA.with_name(f"data.broken-{time.strftime('%Y%m%d-%H%M%S')}")
            DATA.rename(aside)
            log.warning("the local database folder was incomplete; moved it to %s", aside)
        log.info("creating the local database in %s", DATA)
        subprocess.run([str(bin_dir / "initdb"), "-D", str(DATA), "-U", USER, "--auth=trust",
                        "--encoding=UTF8", "--locale=C"], check=True, stdout=subprocess.DEVNULL)
    if _pg_ctl(bin_dir, "status", stdout=subprocess.DEVNULL) == 0:
        return
    # The server outlives this process, so it must not inherit our pipes or console.
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    options = f"-h 127.0.0.1 -p {port} -c timezone=UTC" + ("" if sys.platform == "win32" else " -k ''")
    logfile = ROOT / "postgres.log"
    with logfile.open("ab") as out:
        code = _pg_ctl(bin_dir, "-s", "-w", "-o", options, "start", stdin=subprocess.DEVNULL, stdout=out,
                       stderr=out, creationflags=flags, close_fds=True, timeout=90)
    if code != 0:
        raise RuntimeError(f"The local database did not start. See {logfile}")


def _create_databases(port: int, names: list[str]) -> None:
    base = {"host": "127.0.0.1", "port": port, "user": USER, "autocommit": True}
    for name in names:
        with psycopg.connect(dbname="postgres", **base) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
                conn.execute(psycopg.sql.SQL("CREATE DATABASE {}").format(psycopg.sql.Identifier(name)))
        with psycopg.connect(dbname=name, **base) as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")


def migrate_and_seed() -> None:
    from alembic import command
    from alembic.config import Config

    from app.demo.seed_demo_db import is_seeded, seed

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["url"] = get_settings().database_url
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, "head")
    if not is_seeded():
        seed(verbose=False)


def prepare_database() -> bool:
    """Switch to the private database if the configured one is unreachable. True if switched."""
    s = get_settings()
    if s.env != "development" or not s.auto_local_db or _reachable(s.database_url):
        return False
    bin_dir = _bin_dir()
    if bin_dir is None:
        log.warning("database unreachable, and the local fallback is not installed (run: uv sync)")
        return False

    from fasteners import InterProcessLock

    port = s.local_db_port
    ROOT.mkdir(parents=True, exist_ok=True)
    log.warning("the configured database is unreachable; using the local one in %s", ROOT)
    # The API and a separate worker may start together.
    with InterProcessLock(ROOT / "setup.lock"):
        _start(bin_dir, port)
        _create_databases(port, ["nexus", s.demo_database_name])
        s.database_url = f"postgresql+psycopg://{USER}@127.0.0.1:{port}/nexus"
        s.demo_database_host, s.demo_database_port, s.demo_admin_user = "127.0.0.1", port, USER
        migrate_and_seed()
    return True


def stop() -> None:
    bin_dir = _bin_dir()
    if bin_dir and (DATA / "PG_VERSION").exists() and _pg_ctl(bin_dir, "status", stdout=subprocess.DEVNULL) == 0:
        _pg_ctl(bin_dir, "-w", "stop")
    else:
        print("The local database is not running.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if sys.argv[1:] == ["stop"]:
        stop()
    elif not prepare_database():
        migrate_and_seed()
        print("The configured database is ready.")
    else:
        print("The local database is ready.")
