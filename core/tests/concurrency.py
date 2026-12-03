"""Shared harness for the parallel-POST tests. Needs Postgres.

The suite (and CI) run on SQLite, which has no advisory locks and no
concurrent writers, so tests using this harness carry ``postgres_only`` and
skip there. Run them against a throwaway Postgres:

    docker run -d --rm --name pp-pg -e POSTGRES_PASSWORD=pp -p 127.0.0.1:55432:5432 postgres:16
    DATABASE_NAME=pp DATABASE_USER=postgres DATABASE_PASSWORD=pp \\
        DATABASE_HOST=127.0.0.1 DATABASE_PORT=55432 pytest -m postgres
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from types import ModuleType
from typing import Any

import pytest
from django.db import connection

postgres_only = [
    pytest.mark.postgres,
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs Postgres"),
]


def slow_down(monkeypatch, module: ModuleType, name: str) -> None:
    """Widen the gap between a check and its insert so that, without the
    lock, every request would pass the check before any of them saves."""
    real = getattr(module, name)

    def slow(*args):
        result = real(*args)
        time.sleep(0.2)
        return result

    monkeypatch.setattr(module, name, slow)


def run_in_parallel(senders: int, send: Callable[[int], Any]) -> list[Any]:
    """Call ``send(i)`` for i in range(senders), all threads released at once.

    Each thread gets its own database connection, closed when it finishes.
    Returns the results in completion order; any exception fails the test.
    """
    barrier = threading.Barrier(senders, timeout=30)
    results, errors = [], []

    def run(i):
        from django.db import connection as thread_connection

        try:
            barrier.wait()
            results.append(send(i))
        except Exception as exc:  # surface it in the assert, not just stderr
            errors.append(exc)
        finally:
            thread_connection.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(senders)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    return results
