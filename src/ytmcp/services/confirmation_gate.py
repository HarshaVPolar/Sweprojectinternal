"""Confirmation gate service for human-only playlist approval."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from ytmcp.domain.constraint_solver import format_hm
from ytmcp.domain.sanitiser import sanitise_text
from ytmcp.errors import ProposalInvalid, UpstreamError
from ytmcp.infra.audit_log import AuditLog
from ytmcp.infra.clock import Clock
from ytmcp.infra.db import transaction
from ytmcp.models import (
    PlaylistRequest,
    Proposal,
    ProposalItem,
    ProposalState,
)


class ApprovalContext(Protocol):
    """Protocol for MCP client interaction contexts supporting elicitation."""

    def supports_elicitation(self) -> bool:
        """Return True if the connected client supports direct user elicitation."""
        ...

    async def elicit(self, message: str) -> str:
        """Prompt user with message and return 'accept', 'decline' or 'cancel'."""
        ...


class ApprovalPage(Protocol):
    """Protocol for out-of-band loopback approval page lifecycle."""

    def start(
        self,
        proposal_id: str,
        summary: str,
        value: str,
        decide: Callable[[str, str, str], bool],
    ) -> str:
        """Start a loopback page and return the page URL."""
        ...

    def stop(self, proposal_id: str) -> None:
        """Stop and clean up the loopback approval page for proposal_id."""
        ...

    def is_active(self, proposal_id: str) -> bool:
        """Return True if an approval page is currently active for proposal_id."""
        ...


def items_hash(request: PlaylistRequest, video_ids: Sequence[str]) -> str:
    """Return deterministic SHA-256 hexdigest of playlist request and ordered video IDs."""
    payload = {
        "request": request.model_dump(mode="json"),
        "video_ids": list(video_ids),
    }
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def playlist_title(request: PlaylistRequest) -> str:
    """Return sanitized playlist title truncated to at most 150 characters."""
    if request.title:
        return request.title[:150]
    return f"{request.topic} (curated)"[:150]


def _build_shortfall_message(
    feasible: bool,
    items: list[ProposalItem],
    max_duration_s: int,
    total_s: int,
) -> str | None:
    """Build standardized shortfall message when a proposal is infeasible."""
    if feasible:
        return None
    n_min = max_duration_s // 60
    if not items:
        return f"no video found under {n_min} min"
    return f"only {format_hm(total_s)} found under {n_min} min"


def load_proposal(conn: sqlite3.Connection, proposal_id: str) -> Proposal | None:
    """Read proposal row and items ordered by pos, returning a canonical Proposal model."""
    cur = conn.execute(
        "SELECT proposal_id, request_json, items_hash, total_s, feasible, state,"
        " playlist_id, expires_at FROM playlist_proposal WHERE proposal_id = ?",
        (proposal_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None

    item_cur = conn.execute(
        "SELECT pos, video_id, score, duration_s FROM proposal_item WHERE"
        " proposal_id = ? ORDER BY pos ASC",
        (proposal_id,),
    )
    item_rows = item_cur.fetchall()

    request = PlaylistRequest.model_validate_json(row["request_json"])
    items = [
        ProposalItem.model_construct(
            position=r["pos"],
            video_id=r["video_id"],
            title="",
            channel_id="",
            channel_title="",
            duration_s=r["duration_s"],
            score=r["score"],
        )
        for r in item_rows
    ]
    total_s = int(row["total_s"])
    feasible = bool(row["feasible"])
    shortfall = _build_shortfall_message(
        feasible,
        items,
        request.max_video_duration_s,
        total_s,
    )
    return Proposal.model_construct(
        proposal_id=proposal_id,
        request=request,
        items=items,
        total_s=total_s,
        feasible=feasible,
        shortfall_message=shortfall,
        state=ProposalState(row["state"]),
        items_hash=str(row["items_hash"]),
        expires_at=datetime.fromisoformat(row["expires_at"]),
        estimated_cost=1 + 50 + 50 * len(items),
        playlist_id=row["playlist_id"],
    )


def build_summary(proposal: Proposal) -> str:
    """Build multi-line human-readable summary for approval prompt."""
    title_str = sanitise_text(playlist_title(proposal.request), 150)
    lines = [
        "Create this YouTube playlist?",
        f"Title: {title_str}",
        f"Videos: {len(proposal.items)}",
        f"Total duration: {format_hm(proposal.total_s)}",
        f"Visibility: {proposal.request.visibility}",
        f"Estimated quota: {proposal.estimated_cost} units",
    ]
    if proposal.shortfall_message is not None:
        shortfall_str = sanitise_text(proposal.shortfall_message, 200)
        lines.append(f"Shortfall: {shortfall_str}")
    return "\n".join(lines)


def load_or_create_secret(path: Path) -> bytes:
    """Read or create a 32-byte secret file with mode 0o600 on POSIX."""
    if path.is_file():
        data = path.read_bytes()
        if len(data) != 32:
            raise ValueError("Secret file must contain exactly 32 bytes.")
        return data

    path.parent.mkdir(parents=True, exist_ok=True)
    secret_bytes = secrets.token_bytes(32)
    # O_BINARY (Windows only): without it, 0x0A bytes are written as 0x0D 0x0A.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    mode = 0o600 if os.name == "posix" else 0o666
    try:
        fd = os.open(path, flags, mode)
        try:
            os.write(fd, secret_bytes)
        finally:
            os.close(fd)
    except FileExistsError:
        data = path.read_bytes()
        if len(data) != 32:
            raise ValueError("Secret file must contain exactly 32 bytes.") from None
        return data

    data = path.read_bytes()
    if len(data) != 32:
        raise ValueError("Secret file must contain exactly 32 bytes.")
    return data


class ConfirmationGate:
    """Human-only approval gate service coordinating playlist confirmation."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        clock: Clock,
        secret: bytes,
        mode: str = "auto",
        page: ApprovalPage | None = None,
        audit: AuditLog | None = None,
        ttl_minutes: int = 15,
    ) -> None:
        if mode not in ("auto", "elicitation", "oob"):
            raise ValueError(f"Invalid mode: {mode!r}")
        if not isinstance(secret, (bytes, bytearray)) or len(secret) < 16:
            raise ValueError("Secret must contain at least 16 bytes.")
        if not isinstance(ttl_minutes, int) or ttl_minutes < 1:
            raise ValueError("ttl_minutes must be at least 1.")

        self._conn = conn
        self._clock = clock
        self._secret = bytes(secret)
        self._mode = mode
        self._page = page
        self._audit = audit
        self._ttl_minutes = ttl_minutes
        self._decide_lock = threading.Lock()
        self._async_locks: dict[str, asyncio.Lock] = {}

    def _get_async_lock(self, proposal_id: str) -> asyncio.Lock:
        """Get or create an asyncio.Lock for per-proposal elicitation serialization."""
        lock = self._async_locks.get(proposal_id)
        if lock is None:
            lock = asyncio.Lock()
            self._async_locks[proposal_id] = lock
        return lock

    def _digest(self, proposal_id: str, items_hash_val: str, value: str) -> str:
        """Compute HMAC-SHA256 digest of proposal ID, items hash and nonce value."""
        return hmac.new(
            self._secret,
            f"{proposal_id}|{items_hash_val}|{value}".encode(),
            "sha256",
        ).hexdigest()

    def _get_proposal_row(self, proposal_id: str) -> sqlite3.Row:
        """Fetch proposal row by proposal ID or raise ProposalInvalid."""
        cur = self._conn.execute(
            "SELECT proposal_id, request_json, items_hash, state, approval_state,"
            " approval_hash, expires_at FROM playlist_proposal WHERE proposal_id = ?",
            (proposal_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise ProposalInvalid("The proposal is unknown.")
        return row

    def _validate_state_and_canonical(
        self,
        proposal_id: str,
        row: sqlite3.Row,
    ) -> tuple[bool, Proposal]:
        """Validate proposal lifecycle state and canonical items hash integrity."""
        state = row["state"]
        if state == "PROPOSED":
            resume = False
        elif state == "PARTIALLY_CREATED":
            resume = True
        else:
            raise ProposalInvalid("The proposal is not awaiting approval.")

        canonical = load_proposal(self._conn, proposal_id)
        if canonical is None:
            raise ProposalInvalid("The proposal is unknown.")

        computed = items_hash(
            canonical.request,
            [it.video_id for it in canonical.items],
        )
        if computed != row["items_hash"]:
            raise ProposalInvalid("The proposal was changed after it was shown.")

        return resume, canonical

    def _prepare_proposal_for_approval(
        self,
        proposal_id: str,
        row: sqlite3.Row,
        resume: bool,
    ) -> sqlite3.Row:
        """Refresh expiry on resume if eligible and check expiry deadlines."""
        now = self._clock.now()
        if resume and row["approval_state"] in ("none", "denied"):
            new_expires = (now + timedelta(minutes=self._ttl_minutes)).isoformat()
            cur = self._conn.execute(
                "UPDATE playlist_proposal SET approval_state = 'none',"
                " approval_hash = NULL, expires_at = ? WHERE proposal_id = ? AND"
                " state = 'PARTIALLY_CREATED' AND approval_state = ?",
                (new_expires, proposal_id, row["approval_state"]),
            )
            if cur.rowcount != 1:
                raise ProposalInvalid("The proposal is not awaiting approval.")
            row = self._get_proposal_row(proposal_id)

        expires_at = datetime.fromisoformat(row["expires_at"])
        if now >= expires_at:
            raise ProposalInvalid("The proposal has expired.")

        return row

    def _finalize_elicitation(
        self,
        proposal_id: str,
        expected_state: str,
        answer: str,
        row_after: sqlite3.Row,
    ) -> str:
        """Apply accept or decline decision following elicitation await."""
        if answer == "accept":
            value = secrets.token_hex(16)
            dgst = self._digest(proposal_id, row_after["items_hash"], value)
            cur = self._conn.execute(
                "UPDATE playlist_proposal SET approval_state = 'granted',"
                " approval_hash = ? WHERE proposal_id = ? AND approval_state = 'none'"
                " AND state = ?",
                (dgst, proposal_id, expected_state),
            )
            if cur.rowcount != 1:
                raise ProposalInvalid("The proposal was changed after it was shown.")
            return "granted"

        cur = self._conn.execute(
            "UPDATE playlist_proposal SET approval_state = 'denied',"
            " approval_hash = NULL WHERE proposal_id = ? AND approval_state = 'none'"
            " AND state = ?",
            (proposal_id, expected_state),
        )
        if cur.rowcount != 1:
            raise ProposalInvalid("The proposal was changed after it was shown.")
        if self._audit is not None:
            self._audit.write("reject", proposal_id, "user_confirm")
        return "denied"

    async def _handle_elicitation(
        self,
        proposal_id: str,
        canonical: Proposal,
        expected_state: str,
        ctx: ApprovalContext,
    ) -> str:
        """Execute MCP elicitation with per-proposal locking and revalidation."""
        lock = self._get_async_lock(proposal_id)
        async with lock:
            row = self._get_proposal_row(proposal_id)
            if row["state"] != expected_state:
                raise ProposalInvalid("The proposal is not awaiting approval.")
            if self._clock.now() >= datetime.fromisoformat(row["expires_at"]):
                raise ProposalInvalid("The proposal has expired.")
            if row["approval_state"] == "granted":
                return "granted"
            if row["approval_state"] == "denied":
                return "denied"
            if row["approval_state"] == "pending":
                self._conn.execute(
                    "UPDATE playlist_proposal SET approval_state = 'none',"
                    " approval_hash = NULL WHERE proposal_id = ? AND state = ? AND"
                    " approval_state = 'pending'",
                    (proposal_id, expected_state),
                )

            answer = await ctx.elicit(build_summary(canonical))

            row_after = self._get_proposal_row(proposal_id)
            if row_after["state"] != expected_state:
                raise ProposalInvalid("The proposal is not awaiting approval.")
            if self._clock.now() >= datetime.fromisoformat(row_after["expires_at"]):
                raise ProposalInvalid("The proposal has expired.")

            canonical_after = load_proposal(self._conn, proposal_id)
            if canonical_after is None:
                raise ProposalInvalid("The proposal is unknown.")
            computed = items_hash(
                canonical_after.request,
                [it.video_id for it in canonical_after.items],
            )
            if computed != row_after["items_hash"]:
                raise ProposalInvalid("The proposal was changed after it was shown.")

            return self._finalize_elicitation(proposal_id, expected_state, answer, row_after)

    def _handle_oob(
        self,
        proposal_id: str,
        canonical: Proposal,
        expected_state: str,
        row: sqlite3.Row,
    ) -> str:
        """Start or inspect out-of-band loopback approval page."""
        if self._page is None:
            raise UpstreamError("No approval page is available.")

        approval_state = row["approval_state"]
        if approval_state == "pending":
            if self._page.is_active(proposal_id):
                return "pending"
            cur = self._conn.execute(
                "UPDATE playlist_proposal SET approval_state = 'none',"
                " approval_hash = NULL WHERE proposal_id = ? AND state = ? AND"
                " approval_state = 'pending'",
                (proposal_id, expected_state),
            )
            if cur.rowcount != 1:
                raise ProposalInvalid("The proposal is not awaiting approval.")
            row = self._get_proposal_row(proposal_id)
            approval_state = row["approval_state"]

        if approval_state == "none":
            value = secrets.token_hex(16)
            dgst = self._digest(proposal_id, row["items_hash"], value)
            cur = self._conn.execute(
                "UPDATE playlist_proposal SET approval_state = 'pending',"
                " approval_hash = ? WHERE proposal_id = ? AND approval_state = 'none'"
                " AND state = ?",
                (dgst, proposal_id, expected_state),
            )
            if cur.rowcount != 1:
                raise ProposalInvalid("The proposal is not awaiting approval.")

            try:
                url = self._page.start(
                    proposal_id,
                    build_summary(canonical),
                    value,
                    self.decide,
                )
            except Exception:
                self._conn.execute(
                    "UPDATE playlist_proposal SET approval_state = 'none',"
                    " approval_hash = NULL WHERE proposal_id = ? AND approval_state = 'pending'"
                    " AND approval_hash = ? AND state = ?",
                    (proposal_id, dgst, expected_state),
                )
                raise UpstreamError("The approval page could not be started.") from None

            print(f"ytmcp approval page: {url}", file=sys.stderr)
            return "pending"

        return approval_state

    async def request_approval(
        self,
        proposal: Proposal,
        ctx: ApprovalContext,
    ) -> str:
        """Coordinate proposal approval via elicitation or out-of-band loopback page."""
        proposal_id = proposal.proposal_id
        row = self._get_proposal_row(proposal_id)
        resume, canonical = self._validate_state_and_canonical(proposal_id, row)
        row = self._prepare_proposal_for_approval(proposal_id, row, resume)

        approval_state = row["approval_state"]
        if approval_state == "granted":
            return "granted"
        if approval_state == "denied":
            return "denied"

        use_elicitation = self._mode == "elicitation" or (
            self._mode == "auto" and ctx.supports_elicitation()
        )
        if use_elicitation:
            if not ctx.supports_elicitation():
                raise UpstreamError(
                    "The client does not support elicitation; set approval.mode to oob or auto."
                )
            return await self._handle_elicitation(
                proposal_id,
                canonical,
                row["state"],
                ctx,
            )

        return self._handle_oob(proposal_id, canonical, row["state"], row)

    def _validate_decide_row(
        self,
        row: sqlite3.Row | None,
        proposal_id: str,
        value: str,
    ) -> bool:
        """Validate proposal eligibility for decision recording."""
        if row is None or row["approval_state"] != "pending":
            return False
        if row["state"] not in ("PROPOSED", "PARTIALLY_CREATED"):
            return False
        now = self._clock.now()
        expires_at = datetime.fromisoformat(row["expires_at"])
        if now >= expires_at or not row["approval_hash"]:
            return False
        expected_hash = self._digest(proposal_id, row["items_hash"], value)
        return hmac.compare_digest(expected_hash, row["approval_hash"])

    def decide(self, proposal_id: str, decision: str, value: str) -> bool:
        """Record external approval decision under thread lock."""
        if decision not in ("approve", "decline"):
            return False

        with self._decide_lock:
            cur = self._conn.execute(
                "SELECT proposal_id, items_hash, state, approval_state,"
                " approval_hash, expires_at FROM playlist_proposal WHERE proposal_id = ?",
                (proposal_id,),
            )
            row = cur.fetchone()
            if not self._validate_decide_row(row, proposal_id, value):
                return False

            assert row is not None
            expected_state = row["state"]
            if decision == "approve":
                up_cur = self._conn.execute(
                    "UPDATE playlist_proposal SET approval_state = 'granted'"
                    " WHERE proposal_id = ? AND approval_state = 'pending' AND state = ?",
                    (proposal_id, expected_state),
                )
                return up_cur.rowcount == 1

            up_cur = self._conn.execute(
                "UPDATE playlist_proposal SET approval_state = 'denied',"
                " approval_hash = NULL WHERE proposal_id = ? AND approval_state = 'pending'"
                " AND state = ?",
                (proposal_id, expected_state),
            )
            if up_cur.rowcount != 1:
                return False

            if self._audit is not None:
                self._audit.write("reject", proposal_id, "user_confirm")
            return True

    def verify_and_consume(self, proposal_id: str, *, resume: bool = False) -> None:
        """Atomically verify granted approval and consume it within a database transaction."""
        with self._decide_lock:
            with transaction(self._conn):
                cur = self._conn.execute(
                    "SELECT proposal_id, request_json, items_hash, state,"
                    " approval_state, approval_hash, expires_at FROM playlist_proposal"
                    " WHERE proposal_id = ?",
                    (proposal_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise ProposalInvalid("The proposal is unknown.")

                expected_state = "PARTIALLY_CREATED" if resume else "PROPOSED"
                if row["state"] != expected_state:
                    raise ProposalInvalid("The proposal is not awaiting approval.")

                now = self._clock.now()
                expires_at = datetime.fromisoformat(row["expires_at"])
                if now >= expires_at:
                    raise ProposalInvalid("The proposal has expired.")

                if row["approval_state"] != "granted" or row["approval_hash"] is None:
                    raise ProposalInvalid("The proposal has not been approved.")

                req = PlaylistRequest.model_validate_json(row["request_json"])
                items_cur = self._conn.execute(
                    "SELECT video_id FROM proposal_item WHERE proposal_id = ? ORDER BY pos ASC",
                    (proposal_id,),
                )
                v_ids = [r["video_id"] for r in items_cur.fetchall()]
                computed = items_hash(req, v_ids)
                if computed != row["items_hash"]:
                    raise ProposalInvalid("The proposal was changed after it was shown.")

                up_cur = self._conn.execute(
                    "UPDATE playlist_proposal SET approval_state = 'none',"
                    " approval_hash = NULL WHERE proposal_id = ? AND approval_state = 'granted'"
                    " AND state = ?",
                    (proposal_id, expected_state),
                )
                if up_cur.rowcount != 1:
                    raise ProposalInvalid("The proposal has not been approved.")

                if self._audit is not None:
                    evt = "resume" if resume else "confirm"
                    self._audit.write(evt, proposal_id, "user_confirm")

        if self._page is not None:
            try:
                self._page.stop(proposal_id)
            except Exception:
                pass


__all__ = [
    "ApprovalContext",
    "ApprovalPage",
    "ConfirmationGate",
    "build_summary",
    "items_hash",
    "load_or_create_secret",
    "load_proposal",
    "playlist_title",
]
