"""The lead limit holds under parallel POSTs. Needs Postgres; see
``core/tests/concurrency.py`` for how to run it."""

from django.test import Client

import marketing.views
from core.tests.concurrency import postgres_only, run_in_parallel, slow_down
from marketing.models import Lead
from marketing.views import LEADS_PER_IP_PER_HOUR

pytestmark = postgres_only

SENDERS = 4 * LEADS_PER_IP_PER_HOUR


def test_parallel_leads_from_one_ip_stop_at_the_limit(monkeypatch):
    slow_down(monkeypatch, marketing.views, "too_many_leads")

    def send(_):
        response = Client().post(
            "/",
            {"kind": "venue", "name": "Sam", "email": "sam@example.com"},
            HTTP_X_FORWARDED_FOR="203.0.113.9",
        )
        return response.status_code

    statuses = run_in_parallel(SENDERS, send)

    assert sorted(statuses) == [302] * LEADS_PER_IP_PER_HOUR + [429] * (
        SENDERS - LEADS_PER_IP_PER_HOUR
    )
    assert Lead.objects.count() == LEADS_PER_IP_PER_HOUR
