import builtins
import dataclasses
import re
import sqlite3

from ytmcp.infra.clock import Clock

EVENTS: frozenset[str] = frozenset({"confirm", "create", "reject", "resume", "fail"})
ACTORS: frozenset[str] = frozenset({"user_confirm", "system"})
PROPOSAL_ID_RE: re.Pattern[str] = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


@dataclasses.dataclass(frozen=True)
class AuditEntry:
    audit_id: int
    event: str
    proposal_id: str
    actor: str
    created_at: str


class AuditLog:
    def __init__(self, conn: sqlite3.Connection, clock: Clock) -> None:
        self._conn = conn
        self._clock = clock

    def write(self, event: str, proposal_id: str, actor: str) -> None:
        if not isinstance(event, str) or event not in EVENTS:
            raise ValueError(f"Invalid event: {event!r}")
        if not isinstance(actor, str) or actor not in ACTORS:
            raise ValueError(f"Invalid actor: {actor!r}")
        if not isinstance(proposal_id, str) or not PROPOSAL_ID_RE.match(proposal_id):
            raise ValueError(f"Invalid proposal_id: {proposal_id!r}")

        created_at = self._clock.now().isoformat()
        with self._conn:
            self._conn.execute(
                "INSERT INTO audit_log (event, proposal_id, actor, created_at) VALUES (?, ?, ?, ?)",
                (event, proposal_id, actor, created_at),
            )

    def list(self, proposal_id: str | None = None) -> builtins.list[AuditEntry]:
        if proposal_id is not None:
            if not isinstance(proposal_id, str) or not PROPOSAL_ID_RE.match(proposal_id):
                raise ValueError(f"Invalid proposal_id: {proposal_id!r}")
            query = (
                "SELECT audit_id, event, proposal_id, actor, created_at "
                "FROM audit_log WHERE proposal_id = ? ORDER BY audit_id ASC"
            )
            cursor = self._conn.execute(query, (proposal_id,))
        else:
            query = (
                "SELECT audit_id, event, proposal_id, actor, created_at "
                "FROM audit_log ORDER BY audit_id ASC"
            )
            cursor = self._conn.execute(query)

        rows = cursor.fetchall()
        return [
            AuditEntry(
                audit_id=row[0],
                event=row[1],
                proposal_id=row[2],
                actor=row[3],
                created_at=row[4],
            )
            for row in rows
        ]
