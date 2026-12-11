"""A circuit breaker in front of the Guardian, so a Guardian that hangs costs one deadline, not one per reading.

Each reading waits up to `guardian.verdict_deadline_ms` (2 s) for its verdict. A Guardian that hangs, rather than refusing at once, then
costs 2 s per reading: at 18 readings a second the Brain falls 36 times behind. After `breaker_failures` answers in a row that never came
(`GuardianDown`: refused, unreachable, timed out) the breaker opens: every verdict and quarantine question fails at once, which the
Brain already treats as no verdict, so nothing medium or high impact is sent (fail-closed, as the gate requires; a cached verdict is never
given instead). After `breaker_cool_down_s` one question goes through; if the Guardian answers, the breaker closes.

"It has no verdict for this reading" (`unknown`) is an answer: it never trips the breaker. The real Guardian has none for an emergency
call, and counting those would blank out the readings it does judge. Time is the readings' own (`brain.clock`), so a replay opens and
closes the breaker where the live run did.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from brain import clock
from brain.contracts import TrustVerdict
from brain.ports import GuardianDown, GuardianUnavailable


class GuardianBreaker:
    """A GuardianPort around another, with the breaker described above. `emit(type, subject, data)` reports opening and closing."""

    def __init__(self, inner: Any, failures: int, cool_down_s: float, emit: Callable[..., Any], now: Callable[[], datetime] | None = None) -> None:
        self._inner, self._failures, self._cool_down = inner, failures, timedelta(seconds=cool_down_s)
        self._emit, self._now = emit, now or (lambda: clock.current().now())
        self._failed = 0
        self._open_until: datetime | None = None

    def __getattr__(self, name: str) -> Any:  # call_actuator for a gateway, aclose, and anything else the adapter offers
        return getattr(self._inner, name)

    @property
    def is_open(self) -> bool:
        return self._open_until is not None

    def _check(self) -> None:
        if self._open_until is not None and self._now() < self._open_until:
            raise GuardianDown(f"the Guardian did not answer {self._failed} times in a row; asked again from {self._open_until.isoformat()}")

    def _answered(self) -> None:
        self._failed = 0
        if self._open_until is not None:
            self._open_until = None
            self._emit("brain.recovered", None, {"component": "guardian"})

    def _down(self, error: GuardianDown) -> None:
        self._failed += 1
        if self._open_until is not None or self._failed >= self._failures:  # a probe that fails reopens; enough failures open
            first = self._open_until is None
            self._open_until = self._now() + self._cool_down
            if first:
                self._emit("brain.degraded", None, {
                    "component": "guardian", "reason": f"{self._failed} verdict requests in a row got no answer ({str(error)[:120]})",
                    "answering_from": f"nothing: every reading has no verdict, so nothing medium or high impact is sent; asked again every {self._cool_down.total_seconds():.0f} s"})

    async def get_verdict(self, reading: dict[str, Any], deadline_s: float) -> TrustVerdict:
        self._check()
        try:
            verdict = await self._inner.get_verdict(reading, deadline_s)
        except GuardianDown as error:
            self._down(error)
            raise
        except GuardianUnavailable:
            self._answered()  # "no verdict for this reading" is an answer
            raise
        self._answered()
        return verdict

    async def is_quarantined(self, device_id: str) -> bool:
        self._check()
        try:
            answer = await self._inner.is_quarantined(device_id)
        except GuardianDown as error:
            self._down(error)
            raise
        except GuardianUnavailable:
            self._answered()
            raise
        self._answered()
        return answer
