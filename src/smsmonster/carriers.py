"""Carrier catalogue: built-in USSD codes per carrier, SIM-to-carrier detection and balance parsing.

Germany is curated by hand; other countries come from ussd_world.json (scripts/update-ussd-world.py).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

KINDS = ("balance", "topup", "number", "data", "info", "other")
ANY = "*"  # pseudo carrier: codes offered for every SIM
RUN_RE = re.compile(r"[0-9*#+]{1,32}")
# Upper-case words are placeholders the user fills in before sending (*101*CODE#).
CODE_RE = re.compile(r"(?=.*[0-9*#])[0-9*#+A-Z]{1,40}")


@dataclass(frozen=True)
class Carrier:
    id: str
    name: str
    country: str
    plmns: tuple[str, ...] = ()
    match: tuple[str, ...] = ()  # regexes for the SIM's provider name / network name; empty = compare with name
    codes: tuple[tuple, ...] = ()  # (key, kind, label, code[, unverified])


def _topup(code: str):
    return ("topup", "topup", "Top up with voucher", code)


def _codes(balance: str | None, topup: str | None = None, *extra: tuple):
    out = []
    if balance:
        out.append(("balance", "balance", "Balance", balance))
    if topup:
        out.append(_topup(topup))
    return tuple(out) + extra


def _unsure(*codes: tuple):
    """Weakly sourced codes: listed, but no default (no quick button, no balance checks) until the user accepts them."""
    return tuple(c[:4] + (True,) for c in codes)


_VALIDITY = ("validity", "info", "Credit validity", "*102#")
_MINUTES = ("minutes", "info", "Remaining minutes", "*100*3#")
_SMS = ("sms", "info", "Remaining SMS", "*100*4#")
_NUMBER = ("number", "number", "Own number", "*135#")
_T = ("26201", "26206")
_V = ("26202", "26204", "26209")
_O = ("26203", "26207", "26208", "26211", "26205", "26277")
_D = _O + ("26223",)  # Drillisch brands: older SIMs on o2, newer ones on 1&1


def _old(balance: str, topup: str, note: str = "older SIMs"):
    """A second, conflicting pair of codes."""
    return _unsure(("balance2", "balance", f"Balance ({note})", balance), ("topup2", "topup", f"Top up with voucher ({note})", topup))


# Network operators first: the first carrier of a PLMN is the fallback when no brand name matches.
# Codes come from the providers' help pages and from comparison sites; _unsure marks single-source, inferred and conflicting ones.
GERMANY = (
    Carrier("de-telekom", "Telekom", "DE", _T, (r"telekom", r"t-mobile"), _codes(
        "*100#", "*101*CODE#", _MINUTES, _NUMBER, *_unsure(
            ("debit15", "topup", "Top up 15 EUR by direct debit (PIN2)", "*102*PIN*1#"),
            ("debit30", "topup", "Top up 30 EUR by direct debit (PIN2)", "*102*PIN*2#"),
            ("debit50", "topup", "Top up 50 EUR by direct debit (PIN2)", "*102*PIN*3#")))),
    Carrier("de-congstar", "congstar", "DE", _T, (r"congstar",), _codes("*100#", "*101*CODE#", _MINUTES, _SMS)),
    Carrier("de-ja-mobil", "ja! mobil", "DE", _T, (r"ja!?\s*mobil",), _codes("*100#", None, *_unsure(_topup("*101*CODE#")))),
    Carrier("de-penny-mobil", "Penny Mobil", "DE", _T, (r"penny",), _codes("*100#", None, *_unsure(_topup("*101*CODE#")))),
    Carrier("de-edeka-smart", "EDEKA smart", "DE", _T, (r"edeka",), _codes("*100#", "*101*CODE#", _MINUTES, _SMS, _NUMBER)),
    Carrier("de-norma-connect", "NORMA Connect", "DE", _T, (r"norma",), _codes("*100#", None, *_unsure(_topup("*101*CODE#")))),
    Carrier("de-kaufland-mobil", "Kaufland mobil", "DE", _T, (r"kaufland",), _codes("*144#")),
    Carrier("de-vodafone", "Vodafone", "DE", _V, (r"vodafone", r"callya"), _codes(
        "*106#", "*100*CODE#", ("menu", "other", "Balance (may open a menu)", "*100#"), ("lastcall", "info", "Cost of last call", "*102#"),
        ("advance", "other", "Credit advance (CallNow)", "*123#"), _NUMBER)),
    Carrier("de-otelo", "otelo", "DE", _V, (r"otelo",), _codes("*100#", "*100*CODE#")),
    Carrier("de-lidl-connect", "LIDL Connect", "DE", _V, (r"lidl",), _codes("*100#", "*100*CODE#")),
    Carrier("de-fyve", "FYVE", "DE", _V, (r"fyve",), _codes("*100#", "*100*CODE#")),
    Carrier("de-rossmann-mobil", "ROSSMANN mobil", "DE", _V, (r"rossmann",), _codes("*100#", "*100*CODE#")),
    Carrier("de-mobi", "mobi", "DE", _V, (r"^mobi$",), _unsure(*_codes("*100#"))),
    Carrier("de-klarmobil", "klarmobil", "DE", _V + _T, (r"klarmobil",), _codes("*100#")),
    Carrier("de-o2", "o2", "DE", _O, (r"\bo2\b",), _codes(
        "*101#", "*103*CODE#", _VALIDITY, ("options", "data", "Data volume and options", "*104#"),
        ("bonus", "info", "Bonus balance (o2 Freikarte)", "*105#"), ("tariff", "info", "Tariff info", "*107#"),
        ("usage", "info", "Usage overview", "*140#"), ("datause", "data", "Data used this month", "*143#"), *_unsure(_NUMBER))),
    Carrier("de-aldi-talk", "ALDI TALK", "DE", _O, (r"aldi", r"medion"), _codes(
        "*100#", None, _VALIDITY, ("number", "number", "Own number", "*103#"), *_unsure(_topup("*104*CODE#")))),
    Carrier("de-blau", "Blau", "DE", _O, (r"\bblau",), _codes("*101#", "*103*CODE#", _VALIDITY, *_old("*100#", "*104*CODE#"))),
    Carrier("de-fonic", "FONIC", "DE", _O, (r"fonic", r"netzclub"), _codes("*101#", "*103*CODE#")),
    Carrier("de-tchibo-mobil", "Tchibo MOBIL", "DE", _O, (r"tchibo",), _codes("*101#", "*103*CODE#")),
    Carrier("de-ortel-mobile", "Ortel Mobile", "DE", _O, (r"ortel",),
            _unsure(*_codes("*101#", "*103*CODE#")) + _old("*100#", "*104*CODE#", "alternative")),
    Carrier("de-nettokom", "NettoKOM", "DE", _O, (r"netto",), _codes("*100#", "*104*CODE#", _VALIDITY)),
    Carrier("de-ay-yildiz", "AY YILDIZ", "DE", _O, (r"ay\s*yildiz",), _codes("*100#", None, *_unsure(_topup("*104*CODE#")))),
    Carrier("de-whatsapp-sim", "WhatsApp SIM", "DE", _O, (r"whatsapp",), _unsure(*_codes("*100#", "*103*CODE#"))),
    Carrier("de-lebara", "Lebara", "DE", ("26214",), (r"lebara",), _codes("*141#", "*131*CODE#")),
    Carrier("de-lycamobile", "Lycamobile", "DE", ("26243",), (r"lyca",), _codes("*131#", "*131*CODE#")),
    Carrier("de-sipgate", "sipgate", "DE", ("26212", "26222"), (r"sipgate", r"simquadrat"), _unsure(*_codes("*100#"))),
    Carrier("de-1und1", "1&1", "DE", ("26223",) + _V, (r"1\s*(&|und)\s*1", r"willkommen"), _unsure(*_codes("*100#"))),
    Carrier("de-smartmobil", "smartmobil.de", "DE", _D, (r"smartmobil",), _codes("*100#")),
    Carrier("de-discotel", "discoTEL", "DE", _D, (r"discotel",), _codes("*101#")),
    Carrier("de-yourfone", "yourfone", "DE", _D, (r"yourfone",), _codes("*101#")),
    Carrier("de-winsim", "winSIM", "DE", _D, (r"winsim",), _unsure(*_codes("*100#", "*103*CODE#"))),
    Carrier("de-free-prepaid", "free-prepaid", "DE", _D, (r"free.?prepaid",), _codes("*100#")),
)

# Standard GSM service codes (3GPP TS 22.030) for every SIM; unverified, since a network may not take them over USSD.
GENERIC = (
    ("cf-status", "info", "Call forwarding: status", "*#21#"),
    ("cf-off", "other", "Turn off all call forwarding", "##002#"),
    ("cf-all", "other", "Forward all calls", "**21*NUMBER#"),
    ("cf-all-off", "other", "Stop forwarding all calls", "##21#"),
    ("cf-noreply-status", "info", "Forwarding on no answer: status", "*#61#"),
    ("cf-noreply", "other", "Forward on no answer after n seconds", "**61*NUMBER**SECONDS#"),
    ("cf-unreachable-status", "info", "Forwarding when unreachable: status", "*#62#"),
    ("cf-unreachable", "other", "Forward when unreachable", "**62*NUMBER#"),
    ("cf-busy-status", "info", "Forwarding when busy: status", "*#67#"),
    ("cf-busy", "other", "Forward when busy", "**67*NUMBER#"),
    ("clir-status", "info", "Hide own number: status", "*#31#"),
    ("clir-on", "other", "Hide own number", "*31#"),
    ("clir-off", "other", "Show own number", "#31#"),
    ("clip-status", "info", "Caller ID display: status", "*#30#"),
    ("cw-status", "info", "Call waiting: status", "*#43#"),
    ("cw-on", "other", "Call waiting on", "*43#"),
    ("cw-off", "other", "Call waiting off", "#43#"),
    ("bar-out-status", "info", "Barring of outgoing calls: status", "*#33#"),
    ("bar-out-intl-status", "info", "Barring of outgoing international calls: status", "*#331#"),
    ("bar-in-status", "info", "Barring of incoming calls: status", "*#35#"),
    ("bar-in-roaming-status", "info", "Barring of incoming calls while roaming: status", "*#351#"),
)


def _load_world() -> tuple[dict[str, str], tuple[Carrier, ...]]:
    try:
        with open(os.path.join(os.path.dirname(__file__), "ussd_world.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}, ()
    carriers = tuple(Carrier(c["id"], c["name"], c["country"], tuple(c["plmns"]), (), tuple(tuple(x) for x in c["codes"]))
                     for c in data.get("carriers", []))
    return dict(data.get("countries", {})), carriers


_countries, _world = _load_world()
COUNTRIES: dict[str, str] = {"DE": "Germany", **_countries}
CARRIERS: dict[str, Carrier] = {c.id: c for c in GERMANY + _world}
BUILTIN: list[dict] = [{"id": f"{c.id}.{key}", "carrier": c.id, "kind": kind, "label": label, "code": code, "unverified": bool(unsure)}
                       for c in CARRIERS.values() for key, kind, label, code, *unsure in c.codes]
BUILTIN += [{"id": f"any.{key}", "carrier": ANY, "kind": kind, "label": label, "code": code, "unverified": True}
            for key, kind, label, code in GENERIC]
_BY_PLMN: dict[str, list[Carrier]] = {}
_BY_MCC: dict[str, list[Carrier]] = {}
for _c in CARRIERS.values():
    for _p in _c.plmns:
        _BY_PLMN.setdefault(_p, []).append(_c)
    for _m in {p[:3] for p in _c.plmns}:
        _BY_MCC.setdefault(_m, []).append(_c)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def _matches(c: Carrier, name: str) -> bool:
    if c.match:
        return any(re.search(p, name) for p in c.match)
    a, b = _norm(c.name), _norm(name)
    return a == b or (len(a) >= 4 and a in b)


def detect(imsi: str | None, spn: str | None = None, operator: str | None = None) -> str | None:
    """Carrier id for a SIM: brand by provider name where known, else the operator that owns the IMSI's PLMN."""
    imsi = imsi or ""
    cands = _BY_PLMN.get(imsi[:6]) or _BY_PLMN.get(imsi[:5]) or []
    # The network name only tells brands apart on their host's PLMN; the SIM's own name is trusted country-wide.
    for name, pools in ((spn, (cands, _BY_MCC.get(imsi[:3], []))), (operator, (cands,))):
        name = (name or "").strip().lower()
        if not name:
            continue
        for pool in pools:
            for c in pool:
                if _matches(c, name):
                    return c.id
    return cands[0].id if cands else None


def carrier_list() -> list[dict]:
    return [{"id": c.id, "name": c.name, "country": c.country} for c in CARRIERS.values()]


def merge_codes(rows: list[dict]) -> list[dict]:
    """Built-in codes overlaid with the user's rows (edits and tombstones share the built-in id)."""
    by_id = {r["id"]: r for r in rows}
    out = []
    for b in BUILTIN:
        r = by_id.pop(b["id"], None)
        if r is None:
            out.append({**b, "builtin": True, "modified": False})
        elif not r["deleted"]:
            out.append({**b, "kind": r["kind"], "label": r["label"], "code": r["code"], "unverified": bool(r.get("unverified")),
                        "builtin": True, "modified": True})
    for r in by_id.values():
        if not r["deleted"]:
            out.append({"id": r["id"], "carrier": r["carrier"], "kind": r["kind"], "label": r["label"], "code": r["code"],
                        "unverified": bool(r.get("unverified")), "builtin": False, "modified": False})
    return out


def balance_code(codes: list[dict], carrier: str | None) -> str | None:
    """The carrier's first runnable balance code that is not unverified, else one offered for every SIM."""
    for bucket in (carrier, ANY):
        for c in codes:
            if bucket and c["carrier"] == bucket and c["kind"] == "balance" and not c.get("unverified") and RUN_RE.fullmatch(c["code"]):
                return c["code"]
    return None


_CURRENCIES = {
    "€": "EUR", "eur": "EUR", "euro": "EUR", "$": "USD", "usd": "USD", "£": "GBP", "gbp": "GBP", "chf": "CHF",
    "pln": "PLN", "zł": "PLN", "zl": "PLN", "czk": "CZK", "kč": "CZK", "huf": "HUF", "ft": "HUF", "ron": "RON", "lei": "RON",
    "bgn": "BGN", "sek": "SEK", "nok": "NOK", "dkk": "DKK", "try": "TRY", "tl": "TRY", "₺": "TRY", "uah": "UAH", "грн": "UAH",
    "₴": "UAH", "rub": "RUB", "руб": "RUB", "₽": "RUB", "byn": "BYN", "ils": "ILS", "₪": "ILS", "inr": "INR", "₹": "INR",
    "zar": "ZAR", "ngn": "NGN", "₦": "NGN", "kes": "KES", "ksh": "KES", "ghs": "GHS", "aud": "AUD", "sgd": "SGD", "hkd": "HKD",
    "brl": "BRL", "r$": "BRL",
}
_CUR = "(" + "|".join(re.escape(k) for k in sorted(_CURRENCIES, key=len, reverse=True)) + ")"
# The lookarounds keep dates (31.12.2026) and grouped thousands from being read as amounts.
_NUM = r"(?<![\d.,])(-?\d{1,7}(?:[.,]\d{1,2})?)(?![.,]?\d)"
_NUM_CUR = re.compile(_NUM + r"\s*" + _CUR + r"(?![a-zа-я])")
_CUR_NUM = re.compile(r"(?<![a-zа-я])" + _CUR + r"\s*" + _NUM)
_KEYWORD = re.compile(r"guthaben|kontostand|balance|credit|saldo|solde|crédit|tegoed|bakiye|баланс|рахунку")
_PLAIN = re.compile(r"\D{0,24}?" + _NUM)


def parse_balance(text: str, need_keyword: bool = False) -> tuple[float | None, str | None]:
    """(amount, ISO currency) from a balance reply; prefers the first amount after a word like 'Guthaben'."""
    low = (text or "").lower()
    kw = _KEYWORD.search(low)
    if need_keyword and not kw:
        return None, None
    for start in ([kw.start()] if kw else []) + [0]:
        hits = [m for m in (_NUM_CUR.search(low, start), _CUR_NUM.search(low, start)) if m]
        if hits:
            m = min(hits, key=lambda m: m.start())
            num, cur = (m.group(1), m.group(2)) if m.re is _NUM_CUR else (m.group(2), m.group(1))
            return float(num.replace(",", ".")), _CURRENCIES[cur]
    if kw:
        m = _PLAIN.match(low, kw.end())
        if m:
            return float(m.group(1).replace(",", ".")), None
    return None, None
