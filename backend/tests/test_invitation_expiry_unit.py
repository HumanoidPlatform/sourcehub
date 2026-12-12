"""What an invitation's state reads as on the people and roster pages.

identity/service.py::_member_invitation_status (organisation members) and
network/service.py::_invitation_status (crowd workers) derive it from the
user's status, accepted_at and expires_at. The expiry is compared with now(),
so the cases sit a minute either side of it rather than freezing the clock.
"""

from __future__ import annotations

import datetime as dt

import pytest

from sourcehub.modules.identity import service as identity
from sourcehub.modules.network import service as network

NOW = dt.datetime.now(dt.UTC)
SOON = NOW + dt.timedelta(minutes=1)
GONE = NOW - dt.timedelta(minutes=1)


def _row(user_status="invited", accepted_at=None, expires_at=SOON, user_id="u"):
    return {"user_status": user_status, "accepted_at": accepted_at, "expires_at": expires_at,
            "user_id": user_id}


CASES = [
    ("waiting, a minute to go", _row(), "pending"),
    ("waiting, no expiry recorded", _row(expires_at=None), "pending"),
    ("lapsed a minute ago", _row(expires_at=GONE), "expired"),
    ("accepted", _row(accepted_at=GONE, expires_at=GONE), "accepted"),
    # an active account is in, whatever the invitation row says
    ("active user, lapsed invitation", _row(user_status="active", expires_at=GONE), "accepted"),
]


@pytest.mark.parametrize("_, row, want", CASES, ids=[c[0] for c in CASES])
def test_a_members_invitation_status(_, row, want):
    assert identity._member_invitation_status(row) == want


@pytest.mark.parametrize("_, row, want", CASES, ids=[c[0] for c in CASES])
def test_a_workers_invitation_status(_, row, want):
    assert network._invitation_status(row) == want


def test_a_worker_with_no_login_was_never_invited():
    assert network._invitation_status(_row(user_id=None, user_status=None)) == "none"


def test_the_two_pages_agree_on_every_case():
    for _, row, _want in CASES:
        assert identity._member_invitation_status(row) == network._invitation_status(row)
