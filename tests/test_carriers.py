import re

import pytest

from smsmonster import carriers
from smsmonster.carriers import detect, parse_balance


def test_catalogue_is_consistent():
    ids = [b["id"] for b in carriers.BUILTIN]
    assert len(ids) == len(set(ids))
    for b in carriers.BUILTIN:
        assert b["kind"] in carriers.KINDS and carriers.CODE_RE.fullmatch(b["code"]), b
        if b["kind"] == "balance":
            assert carriers.RUN_RE.fullmatch(b["code"]), b
        if b["kind"] == "topup":
            assert re.search(r"[A-Z]{2,}", b["code"]), b  # a voucher or PIN has to be filled in
    for c in carriers.CARRIERS.values():
        assert c.country in carriers.COUNTRIES and all(p.isdigit() and len(p) in (5, 6) for p in c.plmns), c
    assert len(carriers.CARRIERS) > 100 and "at-hot" in carriers.CARRIERS  # bundled world data is loaded
    assert not any(c.country == "DE" for c in carriers.CARRIERS.values() if not c.match)  # Germany is curated only
    unsure = {b["id"] for b in carriers.BUILTIN if b["unverified"]}
    assert {"de-1und1.balance", "de-blau.balance2", "de-telekom.debit15", "de-aldi-talk.topup", "any.cf-status"} <= unsure
    assert not unsure & {"de-telekom.balance", "de-vodafone.balance", "de-o2.balance", "de-aldi-talk.balance", "at-hot.balance"}


def test_detect_german_carriers():
    assert detect("262011234567890") == "de-telekom"
    assert detect("262011234567890", spn="congstar") == "de-congstar"
    assert detect("262011234567890", spn="Kaufland mobil", operator="Telekom.de") == "de-kaufland-mobil"
    assert detect("262021234567890", operator="Vodafone.de") == "de-vodafone"
    assert detect("262021234567890", spn="LIDL Connect", operator="Vodafone.de") == "de-lidl-connect"
    assert detect("262031234567890", spn="ALDI TALK") == "de-aldi-talk"
    assert detect("262031234567890", operator="ALDI TALK") == "de-aldi-talk"
    assert detect("262071234567890", operator="o2 - de") == "de-o2"
    assert detect("262031234567890", spn="some new brand", operator="o2 - de") == "de-o2"
    # an MVNO with its own PLMN stays itself although the network name is the host's
    assert detect("262431234567890", operator="o2 - de") == "de-lycamobile"
    # the SIM's own name identifies a brand even on a PLMN it is not listed under
    assert detect("262031234567890", spn="Lebara") == "de-lebara"
    assert detect("262231234567890") == "de-1und1"
    assert detect("262021234567890", spn="1&1", operator="Vodafone.de") == "de-1und1"
    assert detect("262021234567890", spn="klarmobil") == "de-klarmobil"
    assert detect("262021234567890", spn="mobi") == "de-mobi"
    assert detect("262021234567890", spn="mobilcom-debitel", operator="Vodafone.de") == "de-vodafone"
    assert detect("262071234567890", spn="winSIM") == "de-winsim"


def test_detect_world_and_unknown():
    assert detect("232071234567890") == "at-hot"
    assert detect("232071234567890", spn="tele.ring") == "at-tele-ring"
    assert detect("311960123456789", spn="Lycamobile") == "us-lycamobile"  # three-digit MNC
    assert detect("999991234567890", spn="Telekom") is None
    assert carriers.CARRIERS["es-suop"].plmns == ()  # no PLMN in the source: can only be pinned by hand
    assert [c[3] for c in carriers.CARRIERS["br-claro"].codes] == ["*544#", "*545#", "*546#"]
    assert detect(None) is None and detect("") is None


@pytest.mark.parametrize("text,expected", [
    ("Ihr Guthaben beträgt 12,34 EUR.", (12.34, "EUR")),
    ("Your balance is 5.00 EUR", (5.0, "EUR")),
    ("Guthaben: 0,00 €. Aufladen ab 15 EUR: *101*Code#", (0.0, "EUR")),
    ("Aufladung 15 EUR erfolgreich. Neues Guthaben: 27,50 EUR", (27.5, "EUR")),
    ("Stand 10.12.2026: Dein Guthaben EUR 7.50", (7.5, "EUR")),
    ("Aktuelles Guthaben 9,87 Euro, gültig bis 31.12.2027", (9.87, "EUR")),
    ("Saldo -1,20 €", (-1.2, "EUR")),
    ("Your balance is $5.00", (5.0, "USD")),
    ("Bal: Ksh 20.50", (20.5, "KES")),
    ("Guthaben 3,5", (3.5, None)),
    ("Guthaben gültig bis 31.12.2026", (None, None)),
    ("Ihre Anfrage wird bearbeitet.", (None, None)),
    ("", (None, None)),
])
def test_parse_balance(text, expected):
    assert parse_balance(text) == expected


def test_parse_balance_from_sms_needs_a_keyword():
    assert parse_balance("Paket 15 EUR gebucht", need_keyword=True) == (None, None)
    assert parse_balance("Ihr Guthaben: 7,50 EUR", need_keyword=True) == (7.5, "EUR")


def test_merge_codes_and_balance_code():
    builtin = carriers.merge_codes([])
    assert len(builtin) == len(carriers.BUILTIN) and all(c["builtin"] and not c["modified"] for c in builtin)
    assert carriers.balance_code(builtin, "de-vodafone") == "*106#"
    assert carriers.balance_code(builtin, "de-kaufland-mobil") == "*144#"
    assert carriers.balance_code(builtin, None) is None
    assert carriers.balance_code(builtin, "ng-glo-mobile") is None  # its balance code opens a menu
    assert carriers.balance_code(builtin, "de-blau") == "*101#"  # not the older-SIM alternative
    assert carriers.balance_code(builtin, "de-1und1") is None  # unverified codes are never picked on their own
    assert carriers.balance_code(builtin, "de-ortel-mobile") is None
    std = [c for c in builtin if c["carrier"] == "*"]
    assert {"id": "any.cf-status", "carrier": "*", "kind": "info", "label": "Call forwarding: status", "code": "*#21#",
            "unverified": True, "builtin": True, "modified": False} in std and not any(c["kind"] == "balance" for c in std)
    rows = [
        {"id": "de-telekom.balance", "carrier": "de-telekom", "kind": "balance", "label": "Balance", "code": "*100*1#", "deleted": 0},
        {"id": "de-telekom.topup", "carrier": "de-telekom", "kind": "topup", "label": "x", "code": "*101*CODE#", "deleted": 1},
        {"id": "custom.1", "carrier": "*", "kind": "balance", "label": "Mine", "code": "*777#", "deleted": 0},
        {"id": "de-1und1.balance", "carrier": "de-1und1", "kind": "balance", "label": "Balance", "code": "*100#", "deleted": 0, "unverified": 0},
        {"id": "de-blau.balance", "carrier": "de-blau", "kind": "balance", "label": "Balance", "code": "*101#", "deleted": 0, "unverified": 1},
        {"id": "de-blau.balance2", "carrier": "de-blau", "kind": "balance", "label": "Balance (older SIMs)", "code": "*100#", "deleted": 0,
         "unverified": 0},
    ]
    merged = {c["id"]: c for c in carriers.merge_codes(rows)}
    assert merged["de-telekom.balance"]["code"] == "*100*1#" and merged["de-telekom.balance"]["modified"]
    assert "de-telekom.topup" not in merged
    assert merged["custom.1"]["builtin"] is False and merged["custom.1"]["unverified"] is False
    assert merged["de-1und1.balance"]["unverified"] is False and merged["de-blau.balance"]["unverified"] is True
    codes = list(merged.values())
    assert carriers.balance_code(codes, "de-telekom") == "*100*1#"
    assert carriers.balance_code(codes, "de-ay-yildiz") == "*100#"
    assert carriers.balance_code(codes, "de-1und1") == "*100#"  # accepted by the user
    assert carriers.balance_code(codes, "de-blau") == "*100#"  # the user swapped the default for the alternative
    assert carriers.balance_code(codes, None) == "*777#"  # the any-carrier bucket is the fallback
