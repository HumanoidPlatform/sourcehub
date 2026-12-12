"""Statuses and phrases derived from the clock.

delivery/service.py::_effective_status turns an open task offer past its
respond_by into 'expired' without a write; engage/service.py's _due_phrase,
offer_lead and _too_soon are the words reminders are built from.
"""

from __future__ import annotations

import datetime as dt

import pytest

from sourcehub.modules.delivery import service as delivery
from sourcehub.modules.engage import service as engage

NOW = dt.datetime.now(dt.UTC)


# ---------------------------------------------------------------------------
# A task offer's status
# ---------------------------------------------------------------------------
def test_an_open_offer_past_its_deadline_reads_as_expired():
    assert delivery._effective_status("open", NOW - dt.timedelta(seconds=30)) == "expired"


def test_an_open_offer_before_its_deadline_stays_open():
    assert delivery._effective_status("open", NOW + dt.timedelta(minutes=5)) == "open"


@pytest.mark.parametrize("status", ["filled", "closed"])  # db/130 task_offer_status
def test_a_settled_offer_keeps_its_status_after_the_deadline(status):
    assert delivery._effective_status(status, NOW - dt.timedelta(days=3)) == status


# ---------------------------------------------------------------------------
# Reminder wording
# ---------------------------------------------------------------------------
TODAY = dt.date(2026, 11, 10)


@pytest.mark.parametrize("days, want", [
    (-2, "today"),       # overdue is still "today" in a reminder
    (0, "today"),
    (1, "tomorrow"),
    (2, "in 2 days"),
    (30, "in 30 days"),
])
def test_due_phrase(days, want):
    assert engage._due_phrase(TODAY + dt.timedelta(days=days), TODAY) == want


def test_a_closing_offer_counts_whole_hours_up():
    lead = engage.offer_lead("offer_closing", NOW, NOW + dt.timedelta(minutes=61), 2, 5)
    assert lead == "Last call — this offer closes in 2 hours, and 2 of 5 places still open."


def test_a_closing_offer_never_says_zero_hours():
    lead = engage.offer_lead("offer_closing", NOW, NOW + dt.timedelta(minutes=10), 1, 1)
    assert lead == "Last call — this offer closes in 1 hour, and 1 of 1 place still open."


def test_an_unanswered_offer_reminder():
    lead = engage.offer_lead("offer_nudge", NOW, NOW + dt.timedelta(days=1), 3, 4)
    assert lead == (
        "A reminder — you have not answered this offer yet, and 3 of 4 places still open."
    )


# ---------------------------------------------------------------------------
# The manual-reminder cooldown (one hour)
# ---------------------------------------------------------------------------
def test_never_reminded_is_never_too_soon():
    assert engage._too_soon(NOW, None) is None


def test_an_hour_later_is_not_too_soon():
    assert engage._too_soon(NOW, NOW - engage.MANUAL_COOLDOWN) is None


@pytest.mark.parametrize("ago, want", [
    (dt.timedelta(seconds=5), "reminded 1 minute ago"),
    (dt.timedelta(minutes=1), "reminded 1 minute ago"),
    (dt.timedelta(minutes=12, seconds=59), "reminded 12 minutes ago"),
    (dt.timedelta(minutes=59, seconds=59), "reminded 59 minutes ago"),
])
def test_within_the_hour_says_how_long_ago(ago, want):
    assert engage._too_soon(NOW, NOW - ago) == want
