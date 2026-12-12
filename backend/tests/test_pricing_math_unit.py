"""Pricing arithmetic and wording: marketplace/pricing.py and the helpers that wrap it.

The expected figures are worked by hand from db/320_partner_invoices.sql's
invoice_before_insert: amount := round(quantity * value / pricing_block, 2).
Postgres round() on numeric rounds half away from zero, so .xx5 goes up.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from sourcehub.modules.invoices import service as invoices
from sourcehub.modules.marketplace import pricing
from sourcehub.modules.marketplace import service as market


# ---------------------------------------------------------------------------
# line_amount: what an invoice row will store
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("quantity, rate, block, want", [
    (1000, 500, 1000, "500.00"),         # one whole block
    (1, 500, 1000, "0.50"),              # a single photo at USD 500 per 1,000
    (39, 500, 1000, "19.50"),
    (5, "0.01", 2, "0.03"),              # 0.025: half UP, not to even (that would be 0.02)
    (1, "0.05", 2, "0.03"),              # 0.025 again, from the other side
    (2, 1, 3, "0.67"),                   # multiply before divide: 2/3, not 2 * 0.33
    ("2.5", 400, 1, "1000.00"),          # 2.5 hours of footage at 400 an hour
    ("0.0500", 1200, 1, "60.00"),        # three minutes of footage
    ("0.0008", 1200, 1, "0.96"),
])
def test_line_amount_matches_the_invoice_trigger(quantity, rate, block, want):
    assert pricing.line_amount(quantity, rate, block) == Decimal(want)


def test_line_amount_takes_strings_floats_and_decimals_alike():
    assert pricing.line_amount("3", "1.10", 1) == pricing.line_amount(3, Decimal("1.10"), 1)
    # 1.1 as a float is 1.1000000000000000888…; going through str() keeps it 1.1
    assert pricing.line_amount(3, 1.1, 1) == Decimal("3.30")


# ---------------------------------------------------------------------------
# estimated_total
# ---------------------------------------------------------------------------
def test_a_total_budget_is_its_own_estimate():
    assert pricing.estimated_total("total", "72500", None, None) == Decimal("72500.00")


def test_a_per_unit_budget_is_priced_over_the_whole_quantity():
    assert pricing.estimated_total("per_unit", 500, 1000, 20000) == Decimal("10000.00")


@pytest.mark.parametrize("block, quantity", [(None, 100), (1000, None), (0, 100), (1000, 0)])
def test_a_per_unit_estimate_without_block_or_quantity_is_unknown(block, quantity):
    assert pricing.estimated_total("per_unit", 500, block, quantity) is None


def test_no_amount_no_estimate():
    assert pricing.estimated_total("total", None, None, None) is None


# ---------------------------------------------------------------------------
# Units and words
# ---------------------------------------------------------------------------
def test_only_hours_are_measured_by_duration():
    assert pricing.measured_by_duration("hours") and pricing.measured_by_duration("audio_hours")
    for unit in ("photos", "videos", "records", "sites", "", None):
        assert not pricing.measured_by_duration(unit)


def test_a_task_with_no_unit_is_crowd_capturable_and_audio_is_not():
    assert pricing.crowd_capturable(None) and pricing.crowd_capturable("hours")
    assert not pricing.crowd_capturable("audio_clips") and not pricing.crowd_capturable("sites")


@pytest.mark.parametrize("unit, block, want", [
    ("photos", 1000, "1,000 photos"),
    ("photos", 1, "photo"),
    ("photos", None, "photo"),
    ("hours", 10, "10 hours of footage"),
    ("hours", 1, "hour of footage"),
    ("audio_hours", 1, "hour of audio"),
    ("widgets", 5, "5 widgets"),       # not in the vocabulary: the code itself
    (None, 1, "unit"),
])
def test_unit_words(unit, block, want):
    assert pricing.unit_words(unit, block) == want


@pytest.mark.parametrize("quantity, unit, want", [
    (39, "photos", "39 photos"),
    (1, "photos", "1 photo"),
    (12500, "photos", "12,500 photos"),
    ("2.5", "hours", "2.5 hours of footage"),
    ("1.0", "hours", "1 hour of footage"),
    ("0.05", "hours", "0.05 hours of footage"),
])
def test_quantity_text(quantity, unit, want):
    assert pricing.quantity_text(quantity, unit) == want


def test_price_text():
    assert pricing.price_text("total", "72500", "USD", None, None) == "USD 72,500.00"
    per_photo = pricing.price_text("per_unit", 500, "USD", "photos", 1000)
    assert per_photo == "USD 500.00 per 1,000 photos"
    per_hour = pricing.price_text("per_unit", "12.5", "EUR", "hours", 1)
    assert per_hour == "EUR 12.50 per hour of footage"
    assert pricing.price_text("total", None, "USD", None, None) is None


def test_view_carries_money_as_strings():
    v = pricing.view("per_unit", "photos", 1000, 20000, Decimal("500"), "USD")
    assert v == {
        "basis": "per_unit", "unit": "photos", "block": 1000, "quantity": 20000,
        "amount": "500.00", "estimated_total": "10000.00", "currency": "USD",
        "text": "USD 500.00 per 1,000 photos",
    }
    assert pricing.view("total", None, None, None, None, "USD")["amount"] is None


# ---------------------------------------------------------------------------
# The wrappers: invoices._money, marketplace._priced / _basis_of / _basis_row
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value, want", [
    (None, None), (0, "0.00"), (Decimal("19.5"), "19.50"), ("1234.5", "1234.50"), (0.1, "0.10"),
])
def test_invoice_money_is_a_two_place_string(value, want):
    assert invoices._money(value) == want


def test_a_bid_is_priced_on_the_requests_basis():
    basis = {"basis": "per_unit", "unit": "photos", "block": 1000, "quantity": 20000}
    assert market._priced(Decimal("450"), "USD", basis) == {
        "pricing_basis": "per_unit", "pricing_unit": "photos", "pricing_block": 1000,
        "estimated_total": "9000.00", "price_text": "USD 450.00 per 1,000 photos",
    }


def test_a_bid_whose_request_is_out_of_reach_has_no_pricing():
    got = market._priced(Decimal("450"), "USD", None)
    assert set(got.values()) == {None}


def test_basis_of_a_request_and_of_a_joined_row_agree():
    r = SimpleNamespace(pricing_basis="per_unit", pricing_unit="hours", pricing_block=1,
                        pricing_quantity=40)
    row = {"pricing_basis": "per_unit", "pricing_unit": "hours", "pricing_block": 1,
           "pricing_quantity": 40}
    assert market._basis_of(r) == market._basis_row(row) == {
        "basis": "per_unit", "unit": "hours", "block": 1, "quantity": 40,
    }
    assert market._basis_of(None) is None
    assert market._basis_row({"pricing_basis": None}) is None
