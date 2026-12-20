"""Short per-source and per-account request windows for the single-process development server."""
import os
import socket
from collections import OrderedDict
from functools import lru_cache
from ipaddress import ip_address
from threading import Lock
from time import monotonic

from fastapi import Request

from app.auth.dependencies import auth_error


class AttemptLimits:
    def __init__(self):
        self.windows = OrderedDict()
        self.lock = Lock()

    def check(self, operation, subject, limit):
        key = (operation, subject.strip().casefold())
        with self.lock:
            now = monotonic()
            while self.windows and next(iter(self.windows.values()))[0] <= now:
                self.windows.popitem(last=False)
            expires, count = self.windows.get(key, (now + 60, 0))
            if count >= limit or (not count and len(self.windows) >= 10000):
                raise auth_error(429, "too_many_attempts", "操作過於頻繁，請稍候一分鐘再試")
            self.windows[key] = (expires, count + 1)


# Standalone apps can mount this router without the main lifespan.
_standalone_limits = AttemptLimits()


def attempt_limits(request: Request):
    return getattr(request.app.state, "attempts", _standalone_limits)



@lru_cache(maxsize=2)
def _proxy_addresses(host, time_bucket):
    try:
        return {item[4][0] for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except OSError:
        return set()


def source_ip(request: Request) -> str:
    peer = request.client.host if request.client else "local"
    proxy = os.getenv("RENTAL_PROXY_HOST")
    forwarded = request.headers.get("x-rental-client-ip")
    if proxy and forwarded and peer in _proxy_addresses(proxy, int(monotonic() // 30)):
        try:
            return str(ip_address(forwarded))
        except ValueError:
            pass
    return peer
