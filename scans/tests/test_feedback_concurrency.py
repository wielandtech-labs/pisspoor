"""The report and rating limits hold under parallel POSTs. Needs Postgres.

Same setup as ``marketing/tests/test_lead_concurrency.py``: the suite (and CI)
run on SQLite, which has no advisory locks and no concurrent writers, so these
tests skip there. Run them against a throwaway Postgres:

    docker run -d --rm --name pp-pg -e POSTGRES_PASSWORD=pp -p 127.0.0.1:55432:5432 postgres:16
    DATABASE_NAME=pp DATABASE_USER=postgres DATABASE_PASSWORD=pp \\
        DATABASE_HOST=127.0.0.1 DATABASE_PORT=55432 pytest -m postgres
"""

import threading
import time

import pytest
from django.db import connection

import scans.views
from conftest import PHONE
from feedback.models import MAX_REPORTS_PER_HOUR, MaintenanceRequest, Rating
from scans.visitors import COOKIE_NAME

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs Postgres"),
]

SENDERS = 4 * MAX_REPORTS_PER_HOUR
VISITOR_COOKIE = "a" * 22  # one browser: every request is the same visitor


def _slow(monkeypatch, name):
    """Widen the gap between a check and its insert so that, without the
    lock, every request would pass the check before any of them saves."""
    real = getattr(scans.views, name)

    def slow(*args):
        result = real(*args)
        time.sleep(0.2)
        return result

    monkeypatch.setattr(scans.views, name, slow)


def _post_in_parallel(path, data):
    barrier = threading.Barrier(SENDERS, timeout=30)
    locations, errors = [], []

    def send():
        from django.db import connection as thread_connection
        from django.test import Client

        try:
            client = Client()
            client.cookies[COOKIE_NAME] = VISITOR_COOKIE
            barrier.wait()
            response = client.post(path, data, HTTP_USER_AGENT=PHONE, REMOTE_ADDR="203.0.113.9")
            locations.append(response["Location"].rsplit("=", 1)[-1])
        except Exception as exc:  # surface it in the assert, not just stderr
            errors.append(exc)
        finally:
            thread_connection.close()

    threads = [threading.Thread(target=send) for _ in range(SENDERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    return sorted(locations)


def test_parallel_reports_from_one_visitor_stop_at_the_limit(placement, monkeypatch):
    _slow(monkeypatch, "report_limit_reached")
    monkeypatch.setattr(scans.views, "alert_venue", lambda maintenance: None)

    outcomes = _post_in_parallel(f"/{placement.code}/report", {"issue": "no_tp"})

    assert outcomes == ["reported"] * MAX_REPORTS_PER_HOUR + ["slowdown"] * (
        SENDERS - MAX_REPORTS_PER_HOUR
    )
    assert MaintenanceRequest.objects.count() == MAX_REPORTS_PER_HOUR


def test_parallel_ratings_from_one_visitor_save_one(placement, monkeypatch):
    _slow(monkeypatch, "already_rated_today")

    outcomes = _post_in_parallel(f"/{placement.code}/rate", {"stars": "5"})

    assert outcomes == ["dupe"] * (SENDERS - 1) + ["rated"]
    assert Rating.objects.count() == 1
