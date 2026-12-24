"""Bounded, process-local recall telemetry. Never retain queries, notes or credentials."""
from collections import Counter, deque
import secrets
from threading import Lock

REASONS = ("irrelevant", "wrong_project", "stale", "conflict", "sensitive", "missed", "useful")
STATES = ("prepared", "empty", "filtered", "error", "timeout", "skipped")


class History:
    def __init__(self):
        self._events = deque(maxlen=32)
        self._lock = Lock()

    def record(self, state, elapsed_ms, returned, prepared, chars):
        if state not in STATES or any(type(v) is not int or v < 0 for v in (prepared, chars)):
            return
        if returned is not None and (type(returned) is not int or returned < 0):
            return
        entry = dict(event=secrets.token_hex(12), state=state, elapsed_ms=max(0, int(elapsed_ms)),
                     returned=returned, prepared=prepared, chars=chars, feedback=None)
        with self._lock:
            self._events.append(entry)

    def report(self):
        with self._lock:
            rows = [r.copy() for r in self._events]
        return dict(scope="session_memory_only", version=1,
                    current=rows[-1] if rows else None, previous=rows[-2] if len(rows) > 1 else None,
                    states=dict(Counter(r["state"] for r in rows)),
                    feedback=dict(Counter(r["feedback"] for r in rows if r["feedback"])))

    def feedback(self, event, reason):
        if not isinstance(event, str) or reason not in REASONS:
            return {"error": "invalid_arguments"}
        with self._lock:
            for row in reversed(self._events):
                if event != row["event"]:
                    continue
                if not row["prepared"] and not (reason == "missed" and row["state"] in ("empty", "filtered")):
                    return {"error": "not_applicable"}
                row["feedback"] = reason
                return {"recorded": True, "scope": "session_memory_only", "reason": reason}
        return {"error": "unknown_event"}
