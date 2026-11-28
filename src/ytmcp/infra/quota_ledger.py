import re
import sqlite3

from ytmcp.infra.clock import Clock
from ytmcp.models import ENDPOINTS

EXHAUSTED_ENDPOINT: str = "__exhausted__"
OUTCOME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _is_exact_non_negative_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


class QuotaLedger:
    def __init__(self, conn: sqlite3.Connection, clock: Clock) -> None:
        self._conn = conn
        self._clock = clock

    def record(self, request_id: str, endpoint: str, units: int) -> None:
        if not isinstance(request_id, str) or not request_id or request_id == EXHAUSTED_ENDPOINT:
            raise ValueError(f"Invalid request_id: {request_id!r}")
        if (
            not isinstance(endpoint, str)
            or endpoint not in ENDPOINTS
            or endpoint == EXHAUSTED_ENDPOINT
        ):
            raise ValueError(f"Invalid endpoint: {endpoint!r}")
        if not _is_exact_non_negative_int(units):
            raise ValueError(f"Invalid units: {units!r}")

        pt_day = self._clock.reset_day()
        created_at = self._clock.now().isoformat()
        with self._conn:
            self._conn.execute(
                "INSERT INTO quota_ledger (request_id, endpoint, units, pt_day, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (request_id, endpoint, units, pt_day, created_at),
            )

    def used_today(self) -> int:
        pt_day = self._clock.reset_day()
        cursor = self._conn.execute(
            "SELECT COALESCE(SUM(units), 0) FROM quota_ledger WHERE pt_day = ? AND endpoint != ?",
            (pt_day, EXHAUSTED_ENDPOINT),
        )
        row = cursor.fetchone()
        return int(row[0]) if row else 0

    def spent_for(self, request_id: str) -> int:
        if not isinstance(request_id, str):
            return 0
        cursor = self._conn.execute(
            "SELECT COALESCE(SUM(units), 0) FROM quota_ledger "
            "WHERE request_id = ? AND request_id != ?",
            (request_id, EXHAUSTED_ENDPOINT),
        )
        row = cursor.fetchone()
        return int(row[0]) if row else 0

    def mark_exhausted(self) -> None:
        if self.is_exhausted():
            return

        pt_day = self._clock.reset_day()
        created_at = self._clock.now().isoformat()
        with self._conn:
            self._conn.execute(
                "INSERT INTO quota_ledger (request_id, endpoint, units, pt_day, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (EXHAUSTED_ENDPOINT, EXHAUSTED_ENDPOINT, 0, pt_day, created_at),
            )

    def is_exhausted(self) -> bool:
        pt_day = self._clock.reset_day()
        cursor = self._conn.execute(
            "SELECT 1 FROM quota_ledger WHERE endpoint = ? AND pt_day = ? LIMIT 1",
            (EXHAUSTED_ENDPOINT, pt_day),
        )
        return cursor.fetchone() is not None

    def log_request(
        self,
        request_id: str,
        tool_name: str,
        est_units: int | None,
        actual_units: int,
        outcome: str,
    ) -> None:
        if not isinstance(request_id, str) or not request_id:
            raise ValueError(f"Invalid request_id: {request_id!r}")
        if not isinstance(tool_name, str) or not tool_name:
            raise ValueError(f"Invalid tool_name: {tool_name!r}")
        if est_units is not None and not _is_exact_non_negative_int(est_units):
            raise ValueError(f"Invalid est_units: {est_units!r}")
        if not _is_exact_non_negative_int(actual_units):
            raise ValueError(f"Invalid actual_units: {actual_units!r}")
        if not isinstance(outcome, str) or not OUTCOME_RE.match(outcome):
            raise ValueError(f"Invalid outcome: {outcome!r}")

        created_at = self._clock.now().isoformat()
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO request_log "
                "(request_id, tool_name, est_units, actual_units, outcome, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (request_id, tool_name, est_units, actual_units, outcome, created_at),
            )
