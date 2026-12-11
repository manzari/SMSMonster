import json

import pytest
from starlette.testclient import TestClient

from conftest import wait_for
from fake_sim800 import DeadPort, FakeSim800, opener
from smsmonster.api import create_app
from smsmonster.db import Database
from smsmonster.manager import ModemManager

INCOMING = "07911326040000F0040B911346610089F60000208062917314080CC8F71D14969741F977FD07"


@pytest.fixture
def fake():
    return FakeSim800()


@pytest.fixture
def client(settings, db, bus, fake):
    manager = ModemManager(settings, db, bus, open_port=opener(fake), discover=lambda: ["/dev/fake0"])
    app = create_app(settings, db, bus, manager)
    with TestClient(app) as c:
        wait_for(lambda: c.get("/api/modems").json() and c.get("/api/modems").json()[0]["status"] == "ready")
        wait_for(lambda: c.get("/api/modems").json()[0]["registration"] == "home")
        yield c


def test_health_and_modems(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["modems"] == 1 and h["ready"] == 1 and h["auth"] is False
    modems = client.get("/api/modems").json()
    assert modems[0]["imei"] == "861234567890123"
    assert modems[0]["operator"] == "Telekom.de"
    one = client.get("/api/modems/861234567890123").json()
    assert one["id"] == "861234567890123"
    assert client.get("/api/modems/nope").status_code == 404


def test_patch_modem(client, db):
    r = client.patch("/api/modems/861234567890123", json={"name": "Office", "phone_number": "+4915112345678"})
    assert r.status_code == 200 and r.json()["name"] == "Office"
    assert db.get_modem("861234567890123")["phone_number"] == "+4915112345678"


def test_send_and_list(client, fake, db):
    r = client.post("/api/messages", json={"to": "+31641600986", "text": "hello"})
    assert r.status_code == 202
    mid = r.json()["id"]
    wait_for(lambda: client.get(f"/api/messages/{mid}").json()["status"] == "sent")
    assert fake.sent[0].endswith("E8329BFD06")
    assert client.get("/api/messages?direction=out").json()[0]["id"] == mid
    assert client.get("/api/messages?search=hell").json()[0]["id"] == mid
    assert client.get("/api/messages?direction=in").json() == []
    assert client.get("/api/stats").json()["sent"] == 1
    assert client.delete(f"/api/messages/{mid}").status_code == 204
    assert client.get(f"/api/messages/{mid}").status_code == 404


def test_send_validation(client):
    assert client.post("/api/messages", json={"text": "x"}).status_code == 400
    assert client.post("/api/messages", json={"to": "+1", "text": ""}).status_code == 400
    assert client.post("/api/messages", json={"to": "+1", "text": "x", "modem_id": "nope"}).status_code == 404
    assert client.post("/api/messages", content=b"not json", headers={"Content-Type": "application/json"}).status_code == 400


def test_receive_and_sse(client, fake):
    with client.stream("GET", "/api/events") as stream:
        lines = stream.iter_lines()
        assert next(l for l in lines if l.startswith("event:")) == "event: hello"
        fake.deliver_sms(INCOMING)
        while True:
            line = next(lines)
            if line == "event: message.received":
                data = json.loads(next(lines)[len("data: "):])
                break
    assert data["text"] == "How are you?"
    rows = client.get("/api/messages?direction=in").json()
    assert rows[0]["number"] == "+31641600986"


def test_at_and_ussd_endpoints(client):
    r = client.post("/api/modems/861234567890123/at", json={"command": "AT+CSQ"})
    assert r.json()["response"] == ["+CSQ: 20,0"]
    assert client.post("/api/modems/861234567890123/at", json={"command": "rm -rf"}).status_code == 400
    r = client.post("/api/modems/861234567890123/ussd", json={"code": "*100#"})
    assert r.json()["text"] == "Your balance is 5.00 EUR"


def test_carrier_and_balance(client, fake, db):
    url = "/api/modems/861234567890123"
    m = client.get(url).json()
    assert (m["carrier"], m["carrier_name"], m["carrier_manual"], m["balance"]) == ("de-telekom", "Telekom", False, None)
    fake.ussd_reply = '+CUSD: 0,"Ihr Guthaben: 12,34 EUR",15'
    r = client.post(url + "/balance")
    assert r.status_code == 200
    assert (r.json()["code"], r.json()["balance"], r.json()["currency"]) == ("*100#", 12.34, "EUR")
    assert r.json()["modem"]["balance"] == 12.34 and client.get(url).json()["balance_checked_at"]
    client.patch(url, json={"name": "Office", "phone_number": "+4915112345678"})
    r = client.patch(url, json={"carrier": "de-kaufland-mobil"})
    assert r.json()["carrier"] == "de-kaufland-mobil" and r.json()["carrier_manual"] is True
    assert r.json()["name"] == "Office" and r.json()["phone_number"] == "+4915112345678"  # untouched by a partial update
    assert db.get_modem("861234567890123")["carrier"] == "de-kaufland-mobil"
    assert client.post(url + "/balance").status_code == 200 and fake.ussd[-1] == "*144#"
    client.patch(url, json={"carrier": "de-lebara"})
    assert client.patch("/api/ussd-codes/de-lebara.balance", json={"unverified": True}).json()["unverified"] is True
    assert client.post(url + "/balance").status_code == 409  # an unverified code is not used
    client.patch(url, json={"carrier": "de-1und1"})
    assert client.post(url + "/balance").status_code == 409
    r = client.patch("/api/ussd-codes/de-1und1.balance", json={"unverified": False})
    assert (r.json()["unverified"], r.json()["modified"], r.json()["code"]) == (False, True, "*100#")
    assert client.post(url + "/balance").status_code == 200
    assert client.patch(url, json={"carrier": "nope"}).status_code == 400
    assert client.patch(url, json={"carrier": ""}).json()["carrier"] == "de-telekom"
    assert client.delete("/api/ussd-codes/de-telekom.balance").status_code == 204
    assert client.post(url + "/balance").status_code == 409


def test_ussd_codes_crud(client):
    listed = client.get("/api/ussd-codes").json()
    codes = {c["id"]: c for c in listed["codes"]}
    assert codes["de-telekom.balance"] == {"id": "de-telekom.balance", "carrier": "de-telekom", "kind": "balance", "label": "Balance",
                                           "code": "*100#", "unverified": False, "builtin": True, "modified": False}
    assert codes["de-telekom.debit15"]["unverified"] is True and codes["any.cf-status"]["unverified"] is True
    assert {"id": "de-telekom", "name": "Telekom", "country": "DE"} in listed["carriers"]
    assert listed["countries"]["DE"] == "Germany" and "balance" in listed["kinds"]
    r = client.patch("/api/ussd-codes/de-telekom.balance", json={"code": "*100*1#", "carrier": "de-o2"})
    assert r.status_code == 200
    assert (r.json()["code"], r.json()["label"], r.json()["carrier"], r.json()["modified"]) == ("*100*1#", "Balance", "de-telekom", True)
    assert client.patch("/api/ussd-codes/de-telekom.balance", json={"code": "rm -rf"}).status_code == 400
    assert client.patch("/api/ussd-codes/de-telekom.balance", json={"kind": "bogus"}).status_code == 400
    assert client.patch("/api/ussd-codes/de-telekom.balance", json={"unverified": "no"}).status_code == 400
    r = client.patch("/api/ussd-codes/de-telekom.debit15", json={"label": "Direct debit 15"})
    assert (r.json()["label"], r.json()["unverified"]) == ("Direct debit 15", True)  # an edit alone does not accept the code
    assert client.patch("/api/ussd-codes/de-telekom.debit15", json={"unverified": False}).json()["unverified"] is False
    assert client.patch("/api/ussd-codes/nope", json={"code": "*1#"}).status_code == 404
    r = client.post("/api/ussd-codes", json={"carrier": "de-telekom", "kind": "data", "label": "Data left", "code": "*123#"})
    assert r.status_code == 201 and r.json()["builtin"] is False and r.json()["unverified"] is False
    cid = r.json()["id"]
    assert client.post("/api/ussd-codes", json={"carrier": "*", "label": "Voucher", "code": "*1*CODE#"}).json()["kind"] == "other"
    assert client.post("/api/ussd-codes", json={"carrier": "nope", "label": "x", "code": "*1#"}).status_code == 400
    assert client.post("/api/ussd-codes", json={"carrier": "*", "label": "", "code": "*1#"}).status_code == 400
    assert client.post("/api/ussd-codes", json={"carrier": "*", "label": "x", "code": "CODE"}).status_code == 400
    assert client.delete("/api/ussd-codes/de-telekom.topup").status_code == 204  # built-in: hidden
    assert client.delete("/api/ussd-codes/de-telekom.topup").status_code == 404
    codes = {c["id"]: c for c in client.get("/api/ussd-codes").json()["codes"]}
    assert "de-telekom.topup" not in codes and codes[cid]["label"] == "Data left"
    assert codes["de-telekom.balance"]["code"] == "*100*1#"
    restored = {c["id"]: c for c in client.post("/api/ussd-codes/reset", json={"carrier": "de-telekom"}).json()["codes"]}
    assert restored["de-telekom.balance"]["code"] == "*100#" and "de-telekom.topup" in restored and cid in restored
    assert (restored["de-telekom.debit15"]["label"], restored["de-telekom.debit15"]["unverified"]) == ("Top up 15 EUR by direct debit (PIN2)", True)
    assert client.delete(f"/api/ussd-codes/{cid}").status_code == 204
    assert client.delete(f"/api/ussd-codes/{cid}").status_code == 404
    assert client.post("/api/ussd-codes/reset", json={"carrier": "nope"}).status_code == 404


def test_retry_failed(client, db):
    row = db.insert_message(direction="out", modem_id="861234567890123", number="+31641600986", text="x", status="failed", attempts=3)
    r = client.post(f"/api/messages/{row['id']}/retry")
    assert r.status_code == 200
    wait_for(lambda: client.get(f"/api/messages/{row['id']}").json()["status"] == "sent")


def test_webhooks_crud(client):
    r = client.post("/api/webhooks", json={"url": "http://example.invalid/hook", "events": ["message.received"], "secret": "s3"})
    assert r.status_code == 201
    wid = r.json()["id"]
    assert client.post("/api/webhooks", json={"url": "ftp://x", "events": ["message.received"]}).status_code == 400
    assert client.post("/api/webhooks", json={"url": "http://x", "events": ["nope"]}).status_code == 400
    listed = client.get("/api/webhooks").json()
    assert listed["webhooks"][0]["id"] == wid and "message.sent" in listed["events"]
    r = client.patch(f"/api/webhooks/{wid}", json={"enabled": False, "events": ["*"]})
    assert r.json()["enabled"] is False and r.json()["events"] == ["*"]
    assert client.delete(f"/api/webhooks/{wid}").status_code == 204
    assert client.delete(f"/api/webhooks/{wid}").status_code == 404


def test_auth(settings, db, bus, fake):
    settings.api_token = "secret-token"
    manager = ModemManager(settings, db, bus, open_port=opener(fake), discover=lambda: [])
    app = create_app(settings, db, bus, manager)
    with TestClient(app) as c:
        assert c.get("/api/health").json() == {"status": "ok", "version": c.get("/api/health").json()["version"], "auth": True}
        assert c.get("/api/modems").status_code == 401
        assert c.get("/api/modems", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert c.get("/api/health", headers={"Authorization": "Bearer secret-token"}).json()["modems"] == 0
        assert c.get("/api/health", headers={"X-API-Key": "secret-token"}).status_code == 200
        assert c.get("/api/health?token=secret-token").status_code == 200
        assert c.get("/").status_code == 200  # UI itself is public, it asks for the token
        assert c.post("/api/messages", json={"to": "+1", "text": "x"}, headers={"X-API-Key": "secret-token"}).status_code == 503


def test_ingress_bypass(settings, db, bus, fake):
    settings.api_token = "secret-token"
    settings.trust_ingress = True
    manager = ModemManager(settings, db, bus, open_port=opener(fake), discover=lambda: [])
    app = create_app(settings, db, bus, manager)
    with TestClient(app, client=("172.30.32.2", 1234)) as c:
        assert c.get("/api/modems").status_code == 401
        assert c.get("/api/modems", headers={"X-Ingress-Path": "/api/hassio_ingress/abc"}).status_code == 200
    db2 = Database(settings.db_path)  # the first app's lifespan closed `db`
    app = create_app(settings, db2, bus, ModemManager(settings, db2, bus, open_port=opener(fake), discover=lambda: []))
    with TestClient(app, client=("10.0.0.5", 1234)) as c:
        assert c.get("/api/modems", headers={"X-Ingress-Path": "/api/hassio_ingress/abc"}).status_code == 401


def test_discover_keeps_url_devices(tmp_path):
    from smsmonster.manager import discover_devices
    assert discover_devices(["socket://host:5555", str(tmp_path / "missing")]) == ["socket://host:5555"]


def test_ignore_and_restore_device(settings, db, bus, fake):
    devices = ["/dev/fake0", "/dev/notamodem"]
    open_port = lambda dev, baud: opener(fake)(dev, baud) if dev == "/dev/fake0" else DeadPort()  # noqa: E731
    manager = ModemManager(settings, db, bus, open_port=open_port, discover=lambda: list(devices))
    app = create_app(settings, db, bus, manager)
    with TestClient(app) as c:
        wait_for(lambda: len(c.get("/api/modems").json()) == 2)
        r = c.post("/api/modems/notamodem/ignore")
        assert r.status_code == 200 and r.json()["device"] == "/dev/notamodem"
        assert [m["device"] for m in c.get("/api/modems").json()] == ["/dev/fake0"]
        assert [d["device"] for d in c.get("/api/ignored").json()] == ["/dev/notamodem"]
        assert c.post("/api/modems/notamodem/ignore").status_code == 404
        manager.scan()
        assert len(c.get("/api/modems").json()) == 1
        assert db.list_ignored_devices()[0]["device"] == "/dev/notamodem"
        assert c.delete("/api/ignored").status_code == 400
        assert c.delete("/api/ignored?device=/dev/other").status_code == 404
        assert c.delete("/api/ignored?device=/dev/notamodem").status_code == 204
        wait_for(lambda: len(c.get("/api/modems").json()) == 2)
        assert c.get("/api/ignored").json() == []


def test_ignored_devices_survive_restart(settings, db, bus, fake):
    db.ignore_device("/dev/notamodem")
    manager = ModemManager(settings, db, bus, open_port=opener(fake), discover=lambda: ["/dev/fake0", "/dev/notamodem"])
    manager.scan()
    try:
        assert [w.device for w in manager.list()] == ["/dev/fake0"]
    finally:
        manager.stop()


def test_ntfy_webhook_crud(client):
    r = client.post("/api/webhooks", json={"type": "ntfy", "url": "https://ntfy.sh/alerts", "events": ["message.received"], "secret": "tk_abc"})
    assert r.status_code == 201 and r.json()["type"] == "ntfy"
    wid = r.json()["id"]
    assert client.post("/api/webhooks", json={"type": "pigeon", "url": "https://ntfy.sh/x"}).status_code == 400
    assert client.patch(f"/api/webhooks/{wid}", json={"type": "pigeon"}).status_code == 400
    listed = client.get("/api/webhooks").json()
    assert listed["types"] == ["webhook", "ntfy"]
    assert client.post("/api/webhooks", json={"url": "http://example.invalid/h"}).json()["type"] == "webhook"
