"""Where bytes land: prefixes, path segments, staging keys and signed URLs.

storage/service.py cleans a client's key prefix and checks a GCS key file;
attachments/folders.py makes path segments safe and scopes staging per
organisation; attachments/service.py::check_staged_logo refuses another
organisation's upload; azure_store._blob_url quotes the key into the SAS URL.
"""

from __future__ import annotations

import json
import re
import uuid
from urllib.parse import unquote, urlsplit

import pytest

from sourcehub.api.security import AccessClaims
from sourcehub.modules.attachments import folders
from sourcehub.modules.attachments import service as attachments
from sourcehub.modules.storage import service as storage_svc
from sourcehub.modules.storage.service import StorageTargetError
from sourcehub.platform.storage import azure_store

# db/035_storage.sql: storage_target_key_prefix_shape
PREFIX_SHAPE = re.compile(r"^[A-Za-z0-9._/-]+/$")


# ---------------------------------------------------------------------------
# A client's key prefix
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw, want", [
    (None, ""),
    ("", ""),
    ("  ", ""),
    ("/", ""),
    ("datamind", "datamind/"),
    ("datamind/", "datamind/"),
    ("/datamind/2026/", "datamind/2026/"),
    ("  datamind  ", "datamind/"),
    ("datamind///", "datamind/"),
])
def test_a_prefix_is_empty_or_ends_in_exactly_one_slash(raw, want):
    assert storage_svc._clean_prefix(raw) == want


@pytest.mark.parametrize("raw", ["datamind", "a/b", "/x/", "2026.q4/raw"])
def test_a_cleaned_prefix_satisfies_the_check_constraint(raw):
    assert PREFIX_SHAPE.match(storage_svc._clean_prefix(raw))


# ---------------------------------------------------------------------------
# A GCS service-account key
# ---------------------------------------------------------------------------
KEY = {"type": "service_account", "client_email": "sa@p.iam.gserviceaccount.com",
       "private_key": "-----BEGIN PRIVATE KEY-----\nMII\n-----END PRIVATE KEY-----\n"}


def test_a_well_formed_key_passes_as_text_or_as_a_dict():
    storage_svc._check_service_account(json.dumps(KEY))
    storage_svc._check_service_account(KEY)


@pytest.mark.parametrize("raw, says", [
    ("{not json", "not valid JSON"),
    (json.dumps({**KEY, "type": "authorized_user"}), "not a service account key"),
    (json.dumps([KEY]), "not a service account key"),
    (json.dumps({**KEY, "private_key": ""}), "missing its client_email or private_key"),
    (json.dumps({k: v for k, v in KEY.items() if k != "client_email"}), "missing its client_email"),
])
def test_a_wrong_key_file_says_what_is_wrong(raw, says):
    with pytest.raises(StorageTargetError, match=says) as e:
        storage_svc._check_service_account(raw)
    assert "MII" not in str(e.value)  # the key itself is never echoed back


# ---------------------------------------------------------------------------
# Path segments and staging
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw, want", [
    ("Acme Retail", "Acme Retail"),
    ("a/b\\c", "a-b-c"),
    ('x:y*z?"<>|', "x-y-z-"),
    ("..", "fallback"),
    (".", "fallback"),
    ("  name. . ", "name"),
    ("tab\there\nand  spaces", "tab-here-and spaces"),  # control characters are unsafe too
    ("", "fallback"),
    (None, "fallback"),
])
def test_a_segment_is_safe_in_a_blob_name(raw, want):
    assert folders._segment(raw, "fallback") == want


def test_a_long_segment_is_cut_to_120_and_never_ends_in_a_dot():
    s = folders._segment("a" * 119 + ".bcd", "x")
    assert len(s) <= 120 and not s.endswith(".")


def test_a_segment_never_contains_a_separator():
    for raw in ["../../etc/passwd", "a/../b", "..\\..\\x"]:
        assert "/" not in folders._segment(raw, "x") and "\\" not in folders._segment(raw, "x")


def test_staging_is_scoped_per_organisation():
    org = uuid.uuid4()
    key = folders.staging_key(org, "logo.png")
    assert key.startswith(folders.staging_prefix(org)) and key.endswith("/logo.png")
    assert not key.startswith(folders.staging_prefix(uuid.uuid4()))


def _claims(org: uuid.UUID) -> AccessClaims:
    return AccessClaims(
        user_id=uuid.uuid4(), full_name="A", email="a@x.example", org_id=org, org_kind="client",
        org_name="Acme", role="client", scope="owner", capabilities=frozenset(),
        mfa_satisfied=True, must_change_password=False,
    )


def test_a_logo_staged_by_this_organisation_is_accepted():
    org = uuid.uuid4()
    key = f"{folders.staging_prefix(org)}{uuid.uuid4()}/Logo.PNG"
    attachments.check_staged_logo(_claims(org), key)


def test_a_logo_staged_by_another_organisation_is_refused():
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(attachments.AttachmentError, match="does not belong"):
        attachments.check_staged_logo(_claims(mine), f"{folders.staging_prefix(theirs)}x/logo.png")


@pytest.mark.parametrize("name", ["logo.gif", "logo.svg", "logo", "logo.png.exe"])
def test_a_logo_must_be_png_jpeg_or_webp(name):
    org = uuid.uuid4()
    with pytest.raises(attachments.AttachmentError, match="PNG, JPEG or WebP"):
        attachments.check_staged_logo(_claims(org), f"{folders.staging_prefix(org)}x/{name}")


@pytest.mark.xfail(
    strict=True,
    raises=pytest.fail.Exception,
    reason="T2: check_staged_logo is a startswith() on the prefix, so "
    "'_staging/<mine>/../<theirs>/x.png' passes. S3 and GCS keys are literal, but an Azure "
    "blob URL with a '..' segment can be normalised by HTTP clients into the other "
    "organisation's folder. Low: the other key's random uuid4 segment must be known; needs a "
    "runtime check on Azure",
)
def test_a_staging_key_that_climbs_out_of_its_prefix_is_refused():
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    key = f"{folders.staging_prefix(mine)}../{theirs}/{uuid.uuid4()}/logo.png"
    with pytest.raises(attachments.AttachmentError):
        attachments.check_staged_logo(_claims(mine), key)


# ---------------------------------------------------------------------------
# Azure SAS URLs
# ---------------------------------------------------------------------------
def test_a_blob_url_keeps_folders_and_quotes_everything_else():
    url = azure_store._blob_url(
        "https://acct.blob.core.windows.net", "deliveries",
        "acme/RFP-1001/TSK-02/shelf #3 ?.jpg", "sv=2024&sig=abc%2B",
    )
    parts = urlsplit(url)
    assert parts.path == "/deliveries/acme/RFP-1001/TSK-02/shelf%20%233%20%3F.jpg"
    assert unquote(parts.path) == "/deliveries/acme/RFP-1001/TSK-02/shelf #3 ?.jpg"
    assert parts.query == "sv=2024&sig=abc%2B"  # the token is passed through untouched


@pytest.mark.parametrize("name, ok", [
    ("deliveries", True), ("abc", True), ("a-b-c", True),
    ("ab", False), ("Deliveries", False), ("a--b", False), ("-abc", False), ("a" * 64, False),
])
def test_azure_container_names(name, ok):
    from sourcehub.platform.storage.types import StorageError, StorageTarget

    t = StorageTarget(provider="azure_blob", bucket=name, secret={})
    if ok:
        azure_store._check_container(t)
    else:
        with pytest.raises(StorageError, match="not a valid Azure container name"):
            azure_store._check_container(t)
