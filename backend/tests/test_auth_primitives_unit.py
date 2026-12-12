"""Password hashing and token mechanics: the primitives login and refresh stand on.

platform/identity/database.py hashes and verifies; api/security.py mints the
access JWT and the opaque refresh token. Neither had a test of its own.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid

import argon2
import bcrypt
import pytest
from jose import JWTError, jwt

from sourcehub.api import security
from sourcehub.api.security import AccessClaims
from sourcehub.platform.identity import database as pwd


def _claims(**kw) -> AccessClaims:
    base = {
        "user_id": uuid.uuid4(), "full_name": "Asha Rao", "email": "asha@x.example",
        "org_id": uuid.uuid4(), "org_kind": "client", "org_name": "Acme", "role": "client",
        "scope": "owner", "capabilities": frozenset({"request.create", "catalogue.list"}),
        "mfa_satisfied": True, "must_change_password": False,
    }
    return AccessClaims(**{**base, **kw})


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------
def test_a_new_password_is_argon2id_and_verifies():
    stored, algo = pwd.hash_password("correct horse battery")
    assert algo == "argon2id" and stored.startswith("$argon2id$")
    assert pwd.verify_password("correct horse battery", stored, algo) is True
    assert pwd.verify_password("correct horse batterY", stored, algo) is False


def test_the_same_password_hashes_differently_each_time():
    assert pwd.hash_password("same")[0] != pwd.hash_password("same")[0]


def test_a_seeded_bcrypt_row_verifies_and_asks_to_be_upgraded():
    # db/900_seed.sql hashes with pgcrypto's crypt(), i.e. bcrypt
    stored = bcrypt.hashpw(b"demo-password", bcrypt.gensalt(rounds=4)).decode()
    assert pwd.verify_password("demo-password", stored, "bcrypt") is True
    assert pwd.verify_password("wrong", stored, "bcrypt") is False
    assert pwd.needs_rehash("bcrypt", stored) is True


def test_a_fresh_argon2_hash_needs_no_rehash():
    stored, algo = pwd.hash_password("x")
    assert pwd.needs_rehash(algo, stored) is False


def test_an_unknown_algorithm_never_verifies():
    stored, _ = pwd.hash_password("x")
    assert pwd.verify_password("x", stored, "md5") is False


def test_a_bcrypt_password_past_72_bytes_is_refused_not_an_error():
    stored = bcrypt.hashpw(b"short", bcrypt.gensalt(rounds=4)).decode()
    assert pwd.verify_password("x" * 100, stored, "bcrypt") is False


_T1 = pytest.mark.xfail(
    strict=True,
    raises=argon2.exceptions.InvalidHashError,
    reason="T1: argon2's InvalidHashError is not a VerificationError, so a damaged argon2id row "
    "(or a bcrypt hash written by SQL under the column's default algo) is a 500 at login, "
    "not a 401",
)


@pytest.mark.parametrize("algo, stored", [
    pytest.param("argon2id", "not-a-hash", marks=_T1, id="argon2id-garbage"),
    pytest.param("argon2id", bcrypt.hashpw(b"x", bcrypt.gensalt(rounds=4)).decode(), marks=_T1,
                 id="bcrypt-hash-under-argon2id"),
    ("bcrypt", "not-a-hash"),
    ("bcrypt", ""),
])
def test_a_corrupt_stored_hash_is_a_wrong_password_not_a_crash(algo, stored):
    # login() calls this with whatever the row holds; a damaged row should be a
    # refused sign-in (401), not an unhandled exception (500)
    assert pwd.verify_password("anything", stored, algo) is False


# ---------------------------------------------------------------------------
# Refresh tokens
# ---------------------------------------------------------------------------
def test_hash_token_is_the_sha256_hex_of_the_raw_value():
    assert security.hash_token("abc") == hashlib.sha256(b"abc").hexdigest()


def test_an_opaque_token_comes_with_its_own_hash_and_is_never_repeated():
    raw, digest = security.new_opaque_token()
    assert digest == security.hash_token(raw)
    assert len(raw) >= 64  # 48 random bytes, url-safe base64
    assert len({security.new_opaque_token()[0] for _ in range(200)}) == 200


# ---------------------------------------------------------------------------
# Access tokens
# ---------------------------------------------------------------------------
def test_an_access_token_round_trips_every_claim():
    c = _claims(terms_due="2026-09", must_change_password=True)
    assert security.decode_access_token(security.issue_access_token(c)) == c


def test_an_access_token_expires_after_the_configured_ttl(monkeypatch):
    monkeypatch.setattr(security.settings, "access_token_ttl_minutes", 15)
    token = security.issue_access_token(_claims())
    body = jwt.get_unverified_claims(token)
    assert body["exp"] - body["iat"] == 15 * 60


def test_an_expired_access_token_is_refused():
    secret = security.settings.jwt_secret.get_secret_value()
    good = jwt.get_unverified_claims(security.issue_access_token(_claims()))
    past = int((dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)).timestamp())
    stale = jwt.encode({**good, "exp": past}, secret, algorithm=security.settings.jwt_algorithm)
    with pytest.raises(JWTError):
        security.decode_access_token(stale)


def test_a_token_signed_with_another_secret_is_refused():
    body = jwt.get_unverified_claims(security.issue_access_token(_claims()))
    forged = jwt.encode(body, "not-the-secret", algorithm="HS256")
    with pytest.raises(JWTError):
        security.decode_access_token(forged)


def test_a_token_of_another_type_is_refused():
    secret = security.settings.jwt_secret.get_secret_value()
    body = jwt.get_unverified_claims(security.issue_access_token(_claims()))
    algo = security.settings.jwt_algorithm
    other = jwt.encode({**body, "type": "refresh"}, secret, algorithm=algo)
    with pytest.raises(JWTError):
        security.decode_access_token(other)


def test_an_unsigned_token_is_refused():
    body = jwt.get_unverified_claims(security.issue_access_token(_claims()))
    header = jwt.get_unverified_header(security.issue_access_token(_claims()))
    import base64
    import json

    def b64(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()

    none_alg = f"{b64({**header, 'alg': 'none'})}.{b64(body)}."
    with pytest.raises(JWTError):
        security.decode_access_token(none_alg)


def test_an_older_token_without_the_newer_claims_still_decodes():
    secret = security.settings.jwt_secret.get_secret_value()
    c = _claims()
    old = {
        "sub": str(c.user_id), "org": str(c.org_id), "org_kind": "client", "role": "client",
        "type": "access",
        "exp": int((dt.datetime.now(dt.UTC) + dt.timedelta(minutes=5)).timestamp()),
    }
    got = security.decode_access_token(jwt.encode(old, secret, algorithm="HS256"))
    defaults = (got.full_name, got.scope, got.capabilities, got.terms_due)
    assert defaults == ("", "member", frozenset(), None)
