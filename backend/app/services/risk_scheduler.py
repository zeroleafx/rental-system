"""Background scheduler for the persisted risk scan and the payment sweep.

Overdue rentals, overlapping occupancy and service-due units are only
detected by ``scan_risks``. Without a schedule they would stay invisible
until someone pressed the manual scan button, so the app runs the same
scan in a daemon thread. Alert deduplication makes repeated or concurrent
scans (manual + scheduled, or several processes) safe. Abandoned ECPay
checkouts are released the same way, in a thread of their own.
"""
import logging
import os
import threading

from app.services.risk_events import scan_risks

logger = logging.getLogger(__name__)

INTERVAL_ENV = "RISK_SCAN_INTERVAL_SECONDS"
DEFAULT_INTERVAL_SECONDS = 300
PAYMENT_INTERVAL_ENV = "PAYMENT_SWEEP_INTERVAL_SECONDS"
DEFAULT_PAYMENT_INTERVAL_SECONDS = 60


def configured_interval(env: str = INTERVAL_ENV, default: int = DEFAULT_INTERVAL_SECONDS) -> int:
    """Seconds between runs; 0 or a negative value disables the scheduler."""
    raw = os.getenv(env, "").strip()
    if not raw:
        return default
    try:
        return max(int(raw), 0)
    except ValueError:
        logger.warning("Invalid %s=%r; using %s seconds", env, raw, default)
        return default


class RiskScanScheduler:
    def __init__(self, session_factory, interval_seconds: int, scan=scan_risks,
                 name: str = "risk scan"):
        self.session_factory = session_factory
        self.interval_seconds = interval_seconds
        self.scan = scan
        self.name = name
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
                logger.info("Scheduled %s: %s", self.name, result)
            return result
        except Exception:
            # e.g. SQLite busy because another writer holds the lock:
            # the next tick retries.
            logger.exception("Scheduled %s failed", self.name)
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
        self._thread = threading.Thread(target=self._loop, name=f"{self.name.replace(' ', '-')}-scheduler",
                                        daemon=True)
        self._thread.start()
        logger.info("Scheduled %s started; interval %s seconds", self.name, self.interval_seconds)
        return True

    def stop(self, timeout: float = 10.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
