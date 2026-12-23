"""Opt-in local Studio timings. No identifiers, URLs, payloads or error text."""
import json
import os
import stat
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count

_ROUTES = {"/v1/studio/" + name: name for name in (
    "state", "version", "automation", "discovery", "caretaker", "inspect",
    "migration-consent", "agent", "learning", "devices")}
_ROUTES["/v1/login"] = "login"
_current = ContextVar("studio_timing", default=None)
_seconds = os.getenv("ETERNITYX_STUDIO_TRACE_SECONDS", "")
_deadline = time.monotonic() + (min(3600, int(_seconds)) if _seconds.isdecimal() and len(_seconds) <= 5 else 0)
_count = count()


def _write(row):
    # The launcher may supply an existing, private local file. Never create
    # files under a request path or use a client-controlled log destination.
    try:
        line = json.dumps(row, separators=(",", ":")) + "\n"
        path = os.environ.get("ETERNITYX_STUDIO_TRACE_LOG")
        if not path:
            sys.stderr.write("studio_timing " + line)
            return
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                    and info.st_nlink == 1 and not info.st_mode & 0o077 and info.st_size < 2_000_000):
                os.write(fd, line.encode("ascii"))
        finally:
            os.close(fd)
    except (OSError, AttributeError, ValueError):
        pass


@contextmanager
def phase(name):
    row = _current.get()
    if row is None:
        yield
        return
    start = time.monotonic()
    try:
        yield
    finally:
        row[name + "_ms"] = round((time.monotonic() - start) * 1000)


async def dispatch(request, handler):
    start = time.monotonic()
    if start >= _deadline:
        return await handler(request)
    route = _ROUTES.get(request.scope["path"])
    if not route or next(_count) >= 5000:
        return await handler(request)
    row = dict(at=int(time.time()), route=route, status=0)
    token = _current.set(row)
    try:
        response = await handler(request)
        row["status"] = response.status_code
        return response
    finally:
        _current.reset(token)
        row["total_ms"] = round((time.monotonic() - start) * 1000)
        _write(row)
