"""Delete cached YouTube data, playlist proposals and, on request, the stored sign-in (H3).

SRS NFR-CMP-1 and SEC-7: the privacy notice in docs/user/guide.md tells users to run this.

    python scripts/purge_cache.py                 asks, then deletes all cached data and proposals
    python scripts/purge_cache.py --yes           the same without asking
    python scripts/purge_cache.py --expired-only  only cache entries past their time to live
    python scripts/purge_cache.py --tokens        also delete the stored sign-in (keyring and file)

The quota ledger and the audit log are kept: they hold opaque IDs and unit counts only. Stop the
server first, or the purge waits for it (busy timeout) and the server's in-memory data survives.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping
from typing import Any

from ytmcp.config import Settings, load_settings
from ytmcp.infra.cache import Cache
from ytmcp.infra.clock import SystemClock
from ytmcp.infra.db import connect, migrate, transaction
from ytmcp.infra.token_store import TokenStore

DB_NAME = "ytmcp.db"


def purge(
    settings: Settings,
    *,
    expired_only: bool = False,
    tokens: bool = False,
    keyring_module: Any | None = None,
) -> dict[str, int]:
    """Purge the database under settings.data_dir and return the number of rows deleted per kind.

    The caller checks that the database exists. Deleted rows are overwritten (secure_delete) and
    the file is vacuumed and checkpointed, so their text cannot be read from disk afterwards.
    """
    clock = SystemClock(reset_tz=settings.quota.reset_tz)
    conn = connect(settings.data_dir / DB_NAME)
    try:
        migrate(conn)
        conn.execute("PRAGMA secure_delete=ON")
        report = {"cache": 0, "proposals": 0, "tokens": 0}
        with transaction(conn):
            cache = Cache(conn, clock, settings.cache)
            if expired_only:
                report["cache"] = cache.purge_expired()
            else:
                report["cache"] = cache.purge()
                report["cache"] += conn.execute("DELETE FROM kv_cache").rowcount
                conn.execute("DELETE FROM proposal_item")
                report["proposals"] = conn.execute("DELETE FROM playlist_proposal").rowcount
        if tokens:
            report["tokens"] = conn.execute("SELECT COUNT(*) FROM oauth_token").fetchone()[0]
            TokenStore(conn, settings.data_dir, clock, keyring_module=keyring_module).delete()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return report
    finally:
        conn.close()


def main(
    argv: list[str] | None = None,
    env: Mapping[str, str] | None = None,
    input_fn: Callable[[str], str] = input,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    parser.add_argument(
        "--expired-only", action="store_true", help="delete only expired cache entries"
    )
    parser.add_argument(
        "--tokens", action="store_true", help="also delete the stored sign-in (keyring and file)"
    )
    args = parser.parse_args(argv)

    settings = load_settings(env=env)
    db = settings.data_dir / DB_NAME
    if not db.exists():
        print(f"Nothing to purge: no database at {db}")
        return 0

    what = "expired cache entries" if args.expired_only else "all cached YouTube data and proposals"
    if args.tokens:
        what += " and the stored sign-in"
    if not args.yes:
        answer = input_fn(f"Delete {what} in {db}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing deleted.")
            return 1

    report = purge(settings, expired_only=args.expired_only, tokens=args.tokens)
    print(f"Deleted {report['cache']} cache entries and {report['proposals']} proposals.")
    if args.tokens:
        print(f"Deleted {report['tokens']} stored sign-in. Sign in again on the next user call.")
    print("Kept: quota ledger and audit log (no personal data).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
