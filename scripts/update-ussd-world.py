#!/usr/bin/env python3
"""Regenerate src/smsmonster/ussd_world.json from GNOME's mobile-broadband-provider-info (public domain).

    docker run --rm -v "$PWD":/app -w /app python:3.12-slim python scripts/update-ussd-world.py

Pass a local serviceproviders.xml as the first argument to skip the download.
"""
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

URL = "https://raw.githubusercontent.com/GNOME/mobile-broadband-provider-info/main/serviceproviders.xml"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "smsmonster", "ussd_world.json")
SKIP = {"de"}  # Germany is curated by hand in carriers.py
BALANCE = re.compile(r"[0-9*#]{2,32}")
TOPUP = re.compile(r"[0-9*#]*CODE[0-9*#]*")


def ussd(gsm, tag, pattern):
    """All USSD codes of one balance-check / balance-top-up block, in file order."""
    out = []
    for el in gsm.findall(f"{tag}/ussd"):
        code = (el.text or "").strip()
        if el.get("replacement"):
            code = code.replace(el.get("replacement"), "CODE")
        if pattern.fullmatch(code) and len(code) <= 40 and code not in out:
            out.append(code)
    return out


def codes(balance, reply, topup):
    """[key, kind, label, code] rows: the first balance code is the one automatic checks use."""
    out = []
    for i, code in enumerate(balance):
        if reply:  # the code opens a menu that wants this answer, so it cannot be checked unattended
            out.append([f"balance{i + 1}" if i else "balance", "other", f"Balance (opens a menu, reply {reply})", code])
        elif i == 0:
            out.append(["balance", "balance", "Balance", code])
        else:
            out.append([f"balance{i + 1}", "info", "Balance (alternative)", code])
    for i, code in enumerate(topup):
        out.append([f"topup{i + 1}" if i else "topup", "topup", "Top up with voucher" + (" (alternative)" if i else ""), code])
    return out


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


def main():
    if len(sys.argv) > 1:
        with open(sys.argv[1], "rb") as f:
            raw = f.read()
    else:
        with urllib.request.urlopen(URL, timeout=60) as r:
            raw = r.read()
    root = ET.fromstring(raw)
    countries, carriers, seen = {}, [], set()
    for country in root.iter("country"):
        cc = country.get("code", "")
        if cc in SKIP:
            continue
        found = []
        for prov in country.findall("provider"):
            name = (prov.findtext("name") or "").strip()
            plmns, balance, topup, reply = [], [], [], ""
            for gsm in prov.findall("gsm"):
                plmns += [n.get("mcc", "") + n.get("mnc", "") for n in gsm.findall("network-id")]
                balance += [c for c in ussd(gsm, "balance-check", BALANCE) if c not in balance]
                topup += [c for c in ussd(gsm, "balance-top-up", TOPUP) if c not in topup]
                reply = reply or (gsm.findtext("balance-check/ussd-response") or "").strip()
            plmns = sorted({p for p in plmns if p.isdigit() and 5 <= len(p) <= 6})
            if not name or not (balance or topup):  # without a PLMN the carrier can only be picked by hand
                continue
            cid = base = f"{cc}-{slug(name)}"
            n = 2
            while cid in seen:
                cid, n = f"{base}-{n}", n + 1
            seen.add(cid)
            entry = {"id": cid, "name": name, "country": cc.upper(), "plmns": plmns,
                     "codes": codes(balance, reply if reply.isdigit() else "", topup)}
            found.append((prov.get("primary") != "true", entry))
        if found:
            countries[cc.upper()] = (country.findtext("name") or cc.upper()).strip()
            carriers += [e for _, e in sorted(found, key=lambda t: t[0])]
    with open(OUT, "w", encoding="utf-8") as f:
        f.write('{"source": ' + json.dumps(URL) + ',\n "countries": ' + json.dumps(countries, ensure_ascii=False, sort_keys=True) + ',\n "carriers": [\n')
        f.write(",\n".join("  " + json.dumps(c, ensure_ascii=False) for c in carriers))
        f.write("\n ]}\n")
    print(f"{len(carriers)} carriers in {len(countries)} countries -> {os.path.normpath(OUT)}")


if __name__ == "__main__":
    main()
