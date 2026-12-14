"""Long-running worker for Telegram full-report jobs.

Run separately from the FastAPI web process:
    python -m backend.telegram_worker
"""
from __future__ import annotations

import os
import time

try:
    from .telegram_bot import process_next_report_job
except ImportError:
    from telegram_bot import process_next_report_job


def main() -> None:
    interval = max(2, int(os.getenv("TELEGRAM_WORKER_POLL_SECONDS", "5")))
    print("AutoCheck Telegram report worker started")
    while True:
        try:
            processed = process_next_report_job()
            if not processed:
                time.sleep(interval)
        except KeyboardInterrupt:
            print("AutoCheck Telegram report worker stopped")
            return
        except Exception as error:
            # Do not log credentials, payment payloads or report URLs.
            print(f"Telegram worker error: {type(error).__name__}")
            time.sleep(interval)


if __name__ == "__main__":
    main()
