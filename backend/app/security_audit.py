"""Structured audit events. Never log request bodies, cookies or query strings."""
import json
import logging
import os
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

logger = logging.getLogger("rental.security")
logger.setLevel(logging.INFO)


def open_audit_log():
    path = os.getenv("SECURITY_AUDIT_FILE")
    if not path:
        return None
    handler = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=4, encoding="utf-8")
    logger.addHandler(handler)
    return handler


def record(request, status):
    route = getattr(request.scope.get("route"), "path", "")
    if not route.startswith("/api/") or route == "/api/v1/auth/activity" and status == 204:
        return
    if request.method in ("GET", "HEAD", "OPTIONS") and status not in (403, 429):
        return
    logger.info(json.dumps({
        "time": datetime.now(timezone.utc).isoformat(),
        "actor_id": getattr(request.state, "actor_id", None),
        "method": request.method,
        "route": route,
        "status": status,
        "targets": {key: int(value) for key, value in request.path_params.items()
                    if key.endswith("_id") and str(value).isascii() and str(value).isdigit()
                    and len(str(value)) <= 19},
    }))
