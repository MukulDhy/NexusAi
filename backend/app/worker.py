"""Standalone background worker: python -m app.worker"""

import signal

from app.observability import configure_logging
from app.services.jobs import Worker

if __name__ == "__main__":
    configure_logging()
    w = Worker()
    signal.signal(signal.SIGTERM, lambda *_: w.stop())
    signal.signal(signal.SIGINT, lambda *_: w.stop())
    w.run_forever()
