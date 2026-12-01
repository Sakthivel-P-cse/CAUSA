from __future__ import annotations

import threading


class Counter:
    def __init__(self, name: str):
        self.name = name
        self._value = 0
        self._lock = threading.Lock()

    def inc(self, amount: int = 1) -> int:
        with self._lock:
            self._value += amount
            return self._value

    @property
    def value(self) -> int:
        return self._value


def exposition(counters: list[Counter], gauges: dict[str, int] | None = None) -> bytes:
    lines = [f"# TYPE {c.name} counter\n{c.name} {c.value}\n" for c in counters]
    lines += [f"# TYPE {name} gauge\n{name} {value}\n" for name, value in (gauges or {}).items()]
    return "".join(lines).encode()
