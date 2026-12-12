"""The audit findings of 27 Oct 2026, each as the behaviour it should have.

Every test here states what the code SHOULD do. Where the finding is still
open the test is a strict xfail carrying the finding's ID: the suite stays
green, `pytest -rxX` lists what is broken, and the day a fix lands the test
passes, strict turns that into a failure, and the marker comes off.

IDs are the field manual's (A*, B*, H*, M*).
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import pathlib
import re
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from sourcehub import config
from sourcehub.api.security import AccessClaims
from sourcehub.modules.delivery import service as delivery
from sourcehub.modules.identity import service as identity
from sourcehub.modules.media import service as media
from sourcehub.platform.storage import azure_store
from sourcehub.platform.storage.types import StorageTarget

DB = pathlib.Path(__file__).resolve().parents[2] / "db"


def _claims(**kw: Any) -> AccessClaims:
    base: dict[str, Any] = {
        "user_id": uuid.uuid4(), "full_name": "A", "email": "a@x.example",
        "org_id": uuid.uuid4(), "org_kind": "partner", "org_name": "NorthStar",
        "role": "partner_admin", "scope": "owner", "capabilities": frozenset(),
        "mfa_satisfied": True, "must_change_password": False,
    }
    return AccessClaims(**{**base, **kw})


class Routed:
    """A session that answers by the first matching fragment of the SQL."""

    def __init__(self, routes: list[tuple[str, Any]]) -> None:
        self.routes, self.ran, self.added = routes, [], []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.ran.append((sql, params))
        value = next((v for frag, v in self.routes if frag in sql), None)
        return SimpleNamespace(
            scalar_one_or_none=lambda: value,
            scalar_one=lambda: value,
            mappings=lambda: SimpleNamespace(one_or_none=lambda: value, one=lambda: value,
                                             first=lambda: value),
        )

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()


async def _nothing(*a, **k):
    return None


# ---------------------------------------------------------------------------
# A2: the Azure client cache ignores the key
# ---------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "A2: azure_store._CLIENTS is keyed by (account, url) only, so a second target "
        "naming the same account with another key reuses the first credential"
    ),
)
def test_a2_two_keys_for_one_azure_account_never_share_a_client(monkeypatch):
    made = []

    class Recorder:
        def __init__(self, account_url, credential, **kw):
            self.credential = credential
            made.append(self)

    monkeypatch.setattr(azure_store, "BlobServiceClient", Recorder)
    monkeypatch.setattr(azure_store, "_CLIENTS", {})
    first = StorageTarget(provider="azure_blob", bucket="deliveries",
                          secret={"account_name": "acmestore", "account_key": "a2V5LW9uZQ=="})
    second = StorageTarget(provider="azure_blob", bucket="deliveries",
                           secret={"account_name": "acmestore", "account_key": "d3Jvbmcta2V5"})
    azure_store._service(first)
    client = azure_store._service(second)
    assert client.credential["account_key"] == "d3Jvbmcta2V5"


def test_a2_the_same_target_twice_does_reuse_its_client(monkeypatch):
    # the point of the cache, which a fix must keep
    monkeypatch.setattr(azure_store, "BlobServiceClient", lambda **kw: object())
    monkeypatch.setattr(azure_store, "_CLIENTS", {})
    t = StorageTarget(provider="azure_blob", bucket="deliveries",
                      secret={"account_name": "acmestore", "account_key": "a2V5"})
    assert azure_store._service(t) is azure_store._service(t)


# ---------------------------------------------------------------------------
# A4: a weak JWT secret is accepted
# ---------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "A4: Settings has no rule on jwt_secret, so 'x' signs every access token. "
        "When fixed, test_gcs_destinations_unit.py builds Settings(jwt_secret='x') and needs "
        "a strong one too"
    ),
)
def test_a4_a_short_jwt_secret_refuses_to_boot():
    try:
        config.Settings(database_url="postgresql+asyncpg://x/y", jwt_secret="x")  # type: ignore[arg-type]
    except ValidationError:
        return
    raise AssertionError("Settings accepted a one-character JWT secret")


# ---------------------------------------------------------------------------
# H1: a tenant can suspend its own organisation
# ---------------------------------------------------------------------------
def _org(org_id: uuid.UUID, kind: str = "aggregator") -> SimpleNamespace:
    return SimpleNamespace(id=org_id, kind=kind, status="active", name="Bengaluru Crowd",
                           reference_code="AG-01", updated_by=None, suspended_at=None,
                           suspension_reason=None)


def _lifecycle_fakes(monkeypatch) -> None:
    monkeypatch.setattr(identity.audit, "log", _nothing)

    async def out(session, org, claims):
        return {"id": org.id, "status": org.status}

    monkeypatch.setattr(identity, "_org_out", out)


async def test_h1_a_partner_can_suspend_an_organisation_in_its_network(monkeypatch):
    _lifecycle_fakes(monkeypatch)
    child = uuid.uuid4()
    s = Routed([("FROM organisation", _org(child))])
    got = await identity.set_org_lifecycle(s, _claims(), child, "suspend", "Missed deliveries")
    assert got["status"] == "suspended"


@pytest.mark.xfail(
    strict=True,
    raises=pytest.fail.Exception,
    reason=(
        "H1: nothing in set_org_lifecycle stops org_id == claims.org_id, and "
        "RLS lets a tenant write its own row; only Ops could reinstate it"
    ),
)
async def test_h1_a_tenant_cannot_suspend_itself(monkeypatch):
    _lifecycle_fakes(monkeypatch)
    me = _claims(org_kind="aggregator", role="aggregator_admin")
    s = Routed([("FROM organisation", _org(me.org_id))])
    with pytest.raises((identity.OrgLifecycleError, PermissionError)):
        await identity.set_org_lifecycle(s, me, me.org_id, "suspend", "oops")


# ---------------------------------------------------------------------------
# M2: a dispute is invisible to the API
# ---------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "M2: delivery._contract_row never returns disputed_at, so the console "
        "cannot show that a contract is in dispute"
    ),
)
async def test_m2_a_contract_says_when_it_was_disputed(monkeypatch):
    async def status(session, c):
        return "in_qa"

    async def progress(session, cid):
        return {}

    monkeypatch.setattr(delivery, "_derived_status", status)
    monkeypatch.setattr(delivery, "progress_of", progress)
    when = dt.datetime(2026, 10, 20, tzinfo=dt.UTC)
    c = SimpleNamespace(
        id=uuid.uuid4(), reference_code="CTR-01", request_id=uuid.uuid4(),
        client_org_id=uuid.uuid4(), partner_org_id=uuid.uuid4(), value=1000, currency="USD",
        pricing_basis="total", pricing_unit=None, pricing_block=None, pricing_quantity=None,
        rubric_snapshot={}, started_at=None, delivered_at=None, completed_at=None,
        disputed_at=when,
    )
    row = await delivery._contract_row(Routed([]), c)
    assert row.get("disputed_at") == when


# ---------------------------------------------------------------------------
# M3: the partner's capture_spec replaces the client's
# ---------------------------------------------------------------------------
CLIENT_SPEC = {"media": ["photo"], "max_tilt_deg": 10}


async def _create_task(monkeypatch, **kw) -> Any:
    me = _claims()
    contract = SimpleNamespace(id=uuid.uuid4(), partner_org_id=me.org_id, status="active")
    s = Routed([  # first match wins: the request's spec is read FROM contract c JOIN request
        ("r.capture_spec", {"capture_spec": CLIENT_SPEC, "target_unit": "photos"}),
        ("SELECT EXISTS", True),
        ("next_reference_code", "TSK-09"),
        ("FROM contract", contract),           # select(Contract)
    ])
    monkeypatch.setattr(delivery, "_attach_instructions", _nothing)
    monkeypatch.setattr(delivery.notifier, "notify", _nothing)
    monkeypatch.setattr(delivery.audit, "log", _nothing)

    async def row(session, t):
        return t

    monkeypatch.setattr(delivery, "_task_row", row)
    return await delivery.create_task(s, me, contract.id, uuid.uuid4(), "Shelves", None, None, **kw)


async def test_m3_a_task_with_no_spec_inherits_the_clients(monkeypatch):
    t = await _create_task(monkeypatch, target_unit="photos")
    assert t.capture_spec == CLIENT_SPEC


async def test_m3_a_subject_is_added_without_losing_the_clients_spec(monkeypatch):
    t = await _create_task(monkeypatch, target_unit="photos", subject={"label": "shelf"})
    assert t.capture_spec == {**CLIENT_SPEC, "subject": {"label": "shelf"}}


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "M3: a partner spec replaces the client's whole spec, so adding one key "
        "(min_megapixels) drops the client's media and tilt answers. create_task's comment says a "
        "partner may override but 'cannot lose them by omission'; whether key-level merge is the "
        "intent is the user's call"
    ),
)
async def test_m3_a_partner_spec_adds_to_the_clients_rather_than_replacing_it(monkeypatch):
    t = await _create_task(monkeypatch, target_unit="photos", capture_spec={"min_megapixels": 12})
    assert t.capture_spec == {**CLIENT_SPEC, "min_megapixels": 12}


# ---------------------------------------------------------------------------
# B5: a capture asked for twice
# ---------------------------------------------------------------------------
async def test_b5_a_second_presign_for_the_same_capture_reuses_its_row(monkeypatch):
    from sourcehub.modules.storage import service as storage_svc
    from sourcehub.platform import storage

    me = _claims(role="worker")
    assignment = {"id": uuid.uuid4(), "contract_id": uuid.uuid4(), "worker_user_id": me.user_id,
                  "status": "in_progress", "capture_spec": {"media": ["photo"]},
                  "target_unit": "photos", "quantity": 10}
    existing = {"id": uuid.uuid4(), "status": "pending", "storage_key": "acme/k.jpg",
                "upload_session": None}

    async def for_upload(session, claims, aid):
        return assignment

    async def resolve(session, cid):
        return SimpleNamespace(provider="s3"), None

    async def put(t, key):
        return "https://signed/put", {}

    monkeypatch.setattr(media, "_assignment_for_upload", for_upload)
    monkeypatch.setattr(storage_svc, "resolve_for_contract", resolve)
    monkeypatch.setattr(storage, "presign_put", put)
    s = Routed([("SELECT id, status, storage_key, upload_session FROM asset", existing)])
    got = await media.presign_capture(
        s, me, assignment["id"], filename="shelf.jpg", content_type="image/jpeg",
        size_bytes=1000, captured_at=dt.datetime.now(dt.UTC), lat=None, lon=None,
        client_capture_id=uuid.uuid4(),
    )
    assert got["asset_id"] == existing["id"] and got["url"] == "https://signed/put"
    assert not any(sql.lstrip().upper().startswith("INSERT") for sql, _ in s.ran)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "B5: asset_client_capture_idx (db/530) is not UNIQUE, so two presigns "
        "racing for one capture both miss the SELECT and insert two rows"
    ),
)
def test_b5_one_capture_id_can_hold_only_one_live_row():
    sql = "\n".join(p.read_text(encoding="utf-8") for p in sorted(DB.glob("*.sql")))
    unique = re.search(
        r"CREATE\s+UNIQUE\s+INDEX[^;]*ON\s+asset\s*\(\s*assignment_id\s*,\s*client_capture_id\s*\)",
        sql, re.I,
    )
    assert unique is not None


# ---------------------------------------------------------------------------
# B1: two refreshes with one token both succeed
# ---------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "B1: refresh() reads the session in one transaction and revokes it in "
        "another with no 'revoked_at IS NULL' guard, so two concurrent refreshes with the same "
        "token both mint a new session"
    ),
)
async def test_b1_a_refresh_token_can_be_spent_only_once(monkeypatch):
    uid, oid, sid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    row = {"session_id": sid, "user_id": uid, "org_id": oid, "revoked_at": None,
           "expires_at": dt.datetime.now(dt.UTC) + dt.timedelta(days=1)}
    db = {"revoked": False}
    both_read = asyncio.Event()
    readers = []

    class Lookup:
        async def execute(self, stmt, params=None):
            readers.append(1)
            if len(readers) == 2:
                both_read.set()
            await both_read.wait()  # both requests read the row before either rotates it
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: dict(row)))

    class Rotate:
        # The UPDATE affects the row only while it is still live when it says so;
        # an unguarded UPDATE always "succeeds", as Postgres would let it.
        async def execute(self, stmt, params=None):
            sql = str(stmt)
            if sql.startswith("UPDATE user_session"):
                guarded = "revoked_at IS NULL" in sql
                hit = not (guarded and db["revoked"])
                db["revoked"] = True
                return SimpleNamespace(rowcount=1 if hit else 0)
            return SimpleNamespace(scalar_one=lambda: False)  # must_change_password

    @contextlib.asynccontextmanager
    async def anonymous():
        yield Lookup()

    @contextlib.asynccontextmanager
    async def org(*a, **k):
        yield Rotate()

    async def orgs(session, user_id):
        return [SimpleNamespace(org_id=oid)]

    async def claims(session, user_id, chosen, mcp):
        return _claims(user_id=user_id, org_id=oid)

    minted = []

    async def mint(claims, ip, ua):
        minted.append(1)
        return f"raw-{len(minted)}"

    monkeypatch.setattr(identity, "anonymous_session", anonymous)
    monkeypatch.setattr(identity, "org_session", org)
    monkeypatch.setattr(identity, "list_user_orgs", orgs)
    monkeypatch.setattr(identity, "resolve_claims", claims)
    monkeypatch.setattr(identity, "_open_session_record", mint)

    twice = [identity.refresh("tok", None, None) for _ in range(2)]
    got = await asyncio.gather(*twice, return_exceptions=True)
    assert sum(isinstance(g, identity.AuthError) for g in got) == 1
    assert len(minted) == 1
