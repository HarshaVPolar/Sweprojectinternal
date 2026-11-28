from collections.abc import Sequence

from ytmcp.config import QuotaConfig
from ytmcp.errors import QuotaBudgetExceeded, QuotaExhausted
from ytmcp.infra.clock import Clock
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.models import Estimate, PlanItem, QuotaStatus


class QuotaGuard:
    def __init__(self, settings: QuotaConfig, ledger: QuotaLedger, clock: Clock) -> None:
        self._settings = settings
        self._ledger = ledger
        self._clock = clock

    def _budget(self) -> tuple[int, int, int, int]:
        reserve = self._settings.daily_budget * self._settings.safety_reserve_pct // 100
        usable = self._settings.daily_budget - reserve
        used = self._ledger.used_today()
        global_remaining = usable - used
        machine_remaining = self._settings.machine_daily_budget - used
        limit = min(global_remaining, machine_remaining)
        return reserve, global_remaining, machine_remaining, limit

    def estimate(self, plan: Sequence[PlanItem]) -> int:
        total = 0
        for item in plan:
            if not isinstance(item, PlanItem):
                raise TypeError(f"Expected PlanItem, got {type(item).__name__}")
            cost: int = getattr(self._settings.costs, item.endpoint)
            total += item.count * cost
        return total

    def check(self, plan: Sequence[PlanItem], request_id: str) -> Estimate:
        if not isinstance(request_id, str) or not request_id:
            raise ValueError(f"Invalid request_id: {request_id!r}")

        units = self.estimate(plan)
        _, _, _, limit = self._budget()

        if units == 0:
            return Estimate(units=0, remaining_after=limit)

        if self._ledger.is_exhausted():
            reset_at = self._clock.next_reset()
            raise QuotaExhausted(
                f"The YouTube API quota is used up for today; it resets at {reset_at.isoformat()}."
            )

        effective_limit = max(limit, 0)
        if units > effective_limit:
            raise QuotaBudgetExceeded(
                f"Estimated cost {units} units exceeds the remaining budget of "
                f"{effective_limit} units."
            )

        return Estimate(units=units, remaining_after=limit - units)

    def record(self, endpoint: str, units: int, request_id: str) -> None:
        self._ledger.record(request_id, endpoint, units)

    def mark_exhausted(self) -> None:
        self._ledger.mark_exhausted()

    def status(self) -> QuotaStatus:
        reserve, global_remaining, machine_remaining, _ = self._budget()
        return QuotaStatus(
            used_today=self._ledger.used_today(),
            remaining=global_remaining,
            reserve=reserve,
            machine_remaining=machine_remaining,
            reset_at=self._clock.next_reset(),
            exhausted=self._ledger.is_exhausted(),
        )

    def log_request(
        self,
        request_id: str,
        tool_name: str,
        estimate_units: int | None,
        outcome: str,
    ) -> None:
        actual_units = self._ledger.spent_for(request_id)
        self._ledger.log_request(
            request_id,
            tool_name,
            estimate_units,
            actual_units,
            outcome,
        )
