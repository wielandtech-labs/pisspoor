"""The report and rating limits, and the one-alert-per-problem dedupe, hold
under parallel POSTs. Needs Postgres; see ``core/tests/concurrency.py`` for
how to run them."""

from django.test import Client

import scans.views
from conftest import PHONE
from core.tests.concurrency import postgres_only, run_in_parallel, slow_down
from feedback.models import MAX_REPORTS_PER_HOUR, MaintenanceRequest, Rating
from scans.visitors import COOKIE_NAME

pytestmark = postgres_only

SENDERS = 4 * MAX_REPORTS_PER_HOUR
VISITOR_COOKIE = "a" * 22  # one browser: every request is the same visitor


def _post_in_parallel(path, data, cookie=lambda i: VISITOR_COOKIE):
    def send(i):
        client = Client()
        client.cookies[COOKIE_NAME] = cookie(i)
        response = client.post(path, data, HTTP_USER_AGENT=PHONE, REMOTE_ADDR="203.0.113.9")
        return response["Location"].rsplit("=", 1)[-1]

    return sorted(run_in_parallel(SENDERS, send))


def test_parallel_reports_from_one_visitor_stop_at_the_limit(placement, monkeypatch):
    slow_down(monkeypatch, scans.views, "report_limit_reached")
    monkeypatch.setattr(scans.views, "alert_venue", lambda maintenance: None)

    outcomes = _post_in_parallel(f"/{placement.code}/report", {"issue": "no_tp"})

    assert outcomes == ["reported"] * MAX_REPORTS_PER_HOUR + ["slowdown"] * (
        SENDERS - MAX_REPORTS_PER_HOUR
    )
    assert MaintenanceRequest.objects.count() == MAX_REPORTS_PER_HOUR


def test_parallel_reports_of_one_issue_from_different_visitors_alert_once(placement, monkeypatch):
    slow_down(monkeypatch, scans.views, "has_open_request")
    alerts = []
    monkeypatch.setattr(scans.views, "alert_venue", alerts.append)

    outcomes = _post_in_parallel(
        f"/{placement.code}/report",
        {"issue": "no_tp"},
        cookie=lambda i: f"{i:022d}",  # a different browser per request
    )

    assert outcomes == ["reported"] * SENDERS
    assert MaintenanceRequest.objects.count() == SENDERS
    assert len(alerts) == 1


def test_parallel_ratings_from_one_visitor_save_one(placement, monkeypatch):
    slow_down(monkeypatch, scans.views, "already_rated_today")

    outcomes = _post_in_parallel(f"/{placement.code}/rate", {"stars": "5"})

    assert outcomes == ["dupe"] * (SENDERS - 1) + ["rated"]
    assert Rating.objects.count() == 1
