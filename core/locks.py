"""Serialise a check-then-insert so parallel requests cannot all pass the check."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from django.db import connection, transaction


@contextmanager
def serialised(key: str) -> Iterator[None]:
    """Run the block in a transaction holding a Postgres advisory lock on ``key``.

    Requests using the same key queue up; the lock is released at commit or
    rollback. Use a key that names both the limit and who it applies to, e.g.
    ``f"feedback.report:{visitor}"``. SQLite (local dev, tests) has no such
    lock and no concurrent writers, so there it is only the transaction.
    """
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [key])
        yield
