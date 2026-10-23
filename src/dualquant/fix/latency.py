"""In-process FIX pipe with a one-way latency on a simulated clock (replays and tests).

``DelayedTransport.pair(clock, latency_ns)`` gives two ends; a message sent at t is readable by
the other end from t + latency, in sending order. The latency function receives the send time
and returns nanoseconds, so a model can add jitter (seeded) or bursts. The ends are
``simulated``: the gateway accepts them, and nothing here can reach a network.

Default figures for a client and an ECN matching engine in the same Equinix LD4 hall are an
assumption, not a measurement: about 100 µs one way (cross-connect, kernel-bypass NIC, FIX
engine on each side). They are parameters; a measured histogram replaces them when a host exists.
"""

from __future__ import annotations

import random
from collections import deque
from collections.abc import Callable

LD4_ONE_WAY_NS = 100_000


def ld4_latency(seed: int, mean_ns: int = LD4_ONE_WAY_NS, jitter_ns: int = 20_000) -> Callable[[int], int]:
    rng = random.Random(seed)  # noqa: S311 (simulated latency, not security)

    def latency(_: int) -> int:
        return max(1, int(rng.gauss(mean_ns, jitter_ns)))

    return latency


class DelayedTransport:
    simulated = True

    def __init__(
        self,
        inbox: deque[tuple[int, bytes]],
        outbox: deque[tuple[int, bytes]],
        clock_ns: Callable[[], int],
        latency_ns: Callable[[int], int],
    ) -> None:
        self._in, self._out = inbox, outbox
        self.clock_ns, self.latency_ns = clock_ns, latency_ns
        self.closed = False

    @classmethod
    def pair(
        cls, clock_ns: Callable[[], int], latency_ns: Callable[[int], int]
    ) -> tuple[DelayedTransport, DelayedTransport]:
        a, b = deque[tuple[int, bytes]](), deque[tuple[int, bytes]]()
        return cls(a, b, clock_ns, latency_ns), cls(b, a, clock_ns, latency_ns)

    def send(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionError("transport closed")
        now = self.clock_ns()
        due = now + self.latency_ns(now)
        if self._out and self._out[-1][0] > due:  # a wire keeps order: never overtake
            due = self._out[-1][0]
        self._out.append((due, data))

    def recv(self) -> bytes:
        if self.closed:
            raise ConnectionError("transport closed")
        now, chunks = self.clock_ns(), []
        while self._in and self._in[0][0] <= now:
            chunks.append(self._in.popleft()[1])
        return b"".join(chunks)

    def next_due(self) -> int | None:
        """When the next message for this end becomes readable (None: nothing in flight)."""
        return self._in[0][0] if self._in else None

    def close(self) -> None:
        self.closed = True
