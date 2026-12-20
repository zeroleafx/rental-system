import os

# Tests that enter the app lifespan must not start the background risk scan
# against the default database. Scheduler tests drive it explicitly.
os.environ["RISK_SCAN_INTERVAL_SECONDS"] = "0"
os.environ["PAYMENT_SWEEP_INTERVAL_SECONDS"] = "0"
