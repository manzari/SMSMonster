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
    el = gsm.find(f"{tag}/ussd")
    if el is None or not el.text:
        return None
    code = el.text.strip()
    if el.get("replacement"):
        code = code.replace(el.get("replacement"), "CODE")
    return code if pattern.fullmatch(code) and len(code) <= 40 else None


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
            plmns, balance, topup = [], None, None
            for gsm in prov.findall("gsm"):
                plmns += [n.get("mcc", "") + n.get("mnc", "") for n in gsm.findall("network-id")]
                balance = balance or ussd(gsm, "balance-check", BALANCE)
                topup = topup or ussd(gsm, "balance-top-up", TOPUP)
            plmns = sorted({p for p in plmns if p.isdigit() and 5 <= len(p) <= 6})
            if not name or not plmns or not (balance or topup):
                continue
            cid = base = f"{cc}-{slug(name)}"
            n = 2
            while cid in seen:
                cid, n = f"{base}-{n}", n + 1
            seen.add(cid)
            entry = {"id": cid, "name": name, "country": cc.upper(), "plmns": plmns}
            if balance:
                entry["balance"] = balance
            if topup:
                entry["topup"] = topup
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
