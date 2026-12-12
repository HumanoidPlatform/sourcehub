"""platform/mail/smtp.py: the guards on what goes into a header.

classify/_is_temporary and the one-line subject are covered by
test_mail_retry_unit.py and test_mail_outbox_unit.py; this covers the rest.
"""

from __future__ import annotations

import pytest

from sourcehub.platform.mail import smtp


@pytest.mark.parametrize("raw, want", [
    ("Shelf audit", "Shelf audit"),
    ("Shelf\r\nBcc: victim@x.co", "Shelf Bcc: victim@x.co"),
    ("  a \t b\n\nc  ", "a b c"),
    ("", ""),
])
def test_one_line_drops_every_line_break(raw, want):
    assert smtp._one_line(raw) == want


@pytest.mark.parametrize("raw", ["ravi@n.co", "  ravi@n.co ", "r.m+tag@sub.example.org"])
def test_one_plain_address_is_accepted(raw):
    assert smtp._plain_address(raw) == raw.strip()


@pytest.mark.parametrize("raw", [
    "a@x.co, b@y.co",               # a list mails two people
    "a@x.co;b@y.co",
    "Ravi <ravi@n.co>",             # a display name
    "ravi@n.co\r\nBcc: v@x.co",     # header injection
    "ravi",
    "ravi@",
    "@n.co",
    "a@b@c.co",
    "",
])
def test_anything_but_one_plain_address_is_refused(raw):
    with pytest.raises(ValueError, match="not one plain e-mail address"):
        smtp._plain_address(raw)


@pytest.mark.parametrize("code, answer, temporary", [
    (421, b"4.7.0 Try again later", True),
    (450, "mailbox busy", True),
    (550, b"5.1.1 no such user", False),
    (550, b"5.4.5 Daily user sending limit exceeded", True),
    (554, b"blocked [185.4.5.12]", False),
    (499, b"", True),
    (500, b"", False),
])
def test_is_temporary(code, answer, temporary):
    assert smtp._is_temporary(code, answer) is temporary
