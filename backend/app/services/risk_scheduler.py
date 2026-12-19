"""Background scheduler that runs the persisted risk scan periodically.

Overdue rentals, overlapping occupancy and service-due units are only
detected by ``scan_risks``. Without a schedule they would stay invisible
until someone pressed the manual scan button, so the app runs the same
scan in a daemon thread. Alert deduplication makes repeated or concurrent
scans (manual + scheduled, or several processes) safe.
"""
import logging
import os
import threading

from app.services.risk_events import scan_risks

logger = logging.getLogger(__name__)

INTERVAL_ENV = "RISK_SCAN_INTERVAL_SECONDS"
DEFAULT_INTERVAL_SECONDS = 300


def configured_interval() -> int:
    """Seconds between scans; 0 or a negative value disables the scheduler."""
    raw = os.getenv(INTERVAL_ENV, "").strip()
    if not raw:
        return DEFAULT_INTERVAL_SECONDS
    try:
        return max(int(raw), 0)
    except ValueError:
        logger.warning("Invalid %s=%r; using %s seconds", INTERVAL_ENV, raw,
                       DEFAULT_INTERVAL_SECONDS)
        return DEFAULT_INTERVAL_SECONDS


class RiskScanScheduler:
    def __init__(self, session_factory, interval_seconds: int, scan=scan_risks):
        self.session_factory = session_factory
        self.interval_seconds = interval_seconds
        self.scan = scan
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run_once(self):
        """Run one scan in its own session; failures are logged, never raised."""
        try:
            with self.session_factory() as db:
                result = self.scan(db)
            if any(result.values()):
                logger.info("Scheduled risk scan created alerts: %s", result)
            return result
        except Exception:
            # e.g. SQLite busy because another writer holds the lock:
            # the next tick retries.
            logger.exception("Scheduled risk scan failed")
            return None

    def _loop(self):
        # Scan right after startup, then every interval until stopped.
        while not self._stop.is_set():
            self.run_once()
            self._stop.wait(self.interval_seconds)

    def start(self):
        if self.interval_seconds <= 0 or self.running:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="risk-scan-scheduler",
                                        daemon=True)
        self._thread.start()
        logger.info("Risk scan scheduler started; interval %s seconds", self.interval_seconds)
        return True

    def stop(self, timeout: float = 10.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
