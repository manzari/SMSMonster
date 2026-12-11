import time

import pytest

from conftest import wait_for
from fake_sim800 import FakeSim800, opener
from smsmonster import pdu
from smsmonster.modem import ModemError, ModemTimeout, ModemWorker

INCOMING = "07911326040000F0040B911346610089F60000208062917314080CC8F71D14969741F977FD07"


def start_worker(fake, settings, db, bus):
    w = ModemWorker("/dev/fake0", settings, db, bus, open_port=opener(fake))
    w.start()
    wait_for(lambda: w.ready)
    return w


def test_init_and_status(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        st = w.state
        assert st.id == st.imei == "861234567890123"
        assert st.model == "SIMCOM_SIM800C"
        assert st.firmware == "1418B05SIM800C24"
        assert st.iccid == "89490200001234567890"
        assert st.phone_number == "+491701234567"
        wait_for(lambda: w.state.registration == "home")
        assert st.operator == "Telekom.de"
        assert st.rssi == 20 and st.signal_dbm == -73
        assert "AT+CMGF=0" in fake.commands
        assert any(c.startswith("AT+CNMI=2,1") for c in fake.commands)
        assert db.get_modem(st.imei)["model"] == "SIMCOM_SIM800C"
    finally:
        w.stop()
        w.join(3)
        assert fake.closed


def test_baudrate_probing(settings, db, bus):
    settings.baudrates = [115200, 9600]
    fake = FakeSim800(baudrate=9600)
    w = start_worker(fake, settings, db, bus)
    try:
        assert w.state.baudrate == 9600
        assert fake.opened == 2
    finally:
        w.stop()
        w.join(3)


def test_receive_sms_via_cmti(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        idx = fake.deliver_sms(INCOMING)
        msg = wait_for(lambda: (db.list_messages(direction="in") or [None])[0])
        assert msg["number"] == "+31641600986"
        assert msg["text"] == "How are you?"
        assert msg["status"] == "received"
        assert msg["modem_id"] == "861234567890123"
        assert msg["received_at"].startswith("2002-08-26T19:37:41")
        wait_for(lambda: idx in fake.deleted)
        assert w.state.counters["received"] == 1
    finally:
        w.stop()
        w.join(3)


def test_sweep_picks_up_stored_messages(settings, db, bus):
    fake = FakeSim800()
    fake.inbox[3] = INCOMING  # stored before we connected, no CMTI
    w = start_worker(fake, settings, db, bus)
    try:
        msg = wait_for(lambda: (db.list_messages(direction="in") or [None])[0])
        assert msg["text"] == "How are you?"
        wait_for(lambda: 3 in fake.deleted)
    finally:
        w.stop()
        w.join(3)


def test_receive_multipart(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        text = "A" * 200
        parts = pdu.encode_submit("+491701234567", text, ref=7)
        # convert submit PDUs into deliver PDUs: swap header/sender, keep UD
        for p in parts:
            raw = bytes.fromhex(p.hex)
            ud = raw[1 + 1 + 1 + 2 + 6 + 3:]  # after smsc, fo, mr, addr(2+6), pid, dcs, vp
            tpdu = bytes([0x44]) + pdu.encode_address("+491701234567") + bytes([0x00, 0x00]) + bytes.fromhex("42501210000000") + ud
            fake.deliver_sms("00" + tpdu.hex())
            time.sleep(0.1)
        msg = wait_for(lambda: (db.list_messages(direction="in") or [None])[0])
        assert msg["text"] == text
        assert msg["parts_total"] == 2 and msg["parts_received"] == 2
        assert len(db.list_messages(direction="in")) == 1
    finally:
        w.stop()
        w.join(3)


def test_incomplete_multipart_is_flushed_after_timeout(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        tpdu = bytes([0x44]) + pdu.encode_address("+491701234567") + bytes([0x00, 0x08]) + bytes.fromhex("42501210000000")
        udh = bytes([0x05, 0x00, 0x03, 9, 2, 1])
        body = "part one".encode("utf-16-be")
        tpdu += bytes([len(udh) + len(body)]) + udh + body
        fake.deliver_sms("00" + tpdu.hex())
        msg = wait_for(lambda: (db.list_messages(direction="in") or [None])[0], timeout=6)
        assert msg["text"] == "part one"
        assert msg["parts_total"] == 2 and msg["parts_received"] == 1
    finally:
        w.stop()
        w.join(3)


def test_send_sms(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        db.insert_message(direction="out", modem_id=None, number="+31641600986", text="hello", status="queued")
        msg = wait_for(lambda: (lambda m: m if m and m["status"] == "sent" else None)(db.list_messages(direction="out")[0]))
        assert fake.sent == ["0011000B911346610089F60000A705E8329BFD06"]
        assert msg["modem_id"] == "861234567890123"
        assert msg["reference"] == 1
        assert msg["sent_at"]
        assert w.state.counters["sent"] == 1
    finally:
        w.stop()
        w.join(3)


def test_send_multipart_unicode(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        text = "Grüße 😀 " * 20
        db.insert_message(direction="out", modem_id=None, number="+31641600986", text=text, status="queued")
        wait_for(lambda: db.list_messages(direction="out")[0]["status"] == "sent")
        assert len(fake.sent) == 3
        assert "".join(pdu.decode_pdu(p).text for p in fake.sent) == text
    finally:
        w.stop()
        w.join(3)


def test_send_failure_retries_then_fails(settings, db, bus):
    settings.send_retries = 2
    fake = FakeSim800(cms_error=331)
    w = start_worker(fake, settings, db, bus)
    try:
        w._next_send = 0
        db.insert_message(direction="out", modem_id=None, number="+31641600986", text="hello", status="queued")
        first = wait_for(lambda: (lambda m: m if m["attempts"] == 1 and m["status"] != "sending" else None)(db.list_messages(direction="out")[0]))
        assert first["status"] == "queued" and "331" in first["error"]
        w._next_send = 0  # skip the retry backoff
        msg = wait_for(lambda: (lambda m: m if m["status"] == "failed" else None)(db.list_messages(direction="out")[0]))
        assert msg["attempts"] == 2
        assert "no network service" in msg["error"]
        wait_for(lambda: w.state.counters["failed"] == 1)
    finally:
        w.stop()
        w.join(3)


def test_sim_pin_entered(settings, db, bus):
    settings.sim_pin = "1234"
    fake = FakeSim800(sim="SIM PIN", pin="1234")
    w = start_worker(fake, settings, db, bus)
    try:
        assert 'AT+CPIN="1234"' in fake.commands
    finally:
        w.stop()
        w.join(3)


def test_sim_pin_missing(settings, db, bus):
    fake = FakeSim800(sim="SIM PIN", pin="1234")
    w = ModemWorker("/dev/fake0", settings, db, bus, open_port=opener(fake))
    w.start()
    try:
        wait_for(lambda: w.state.status == "sim_pin_required")
        assert "SIM PIN" in w.state.last_error
    finally:
        w.stop()
        w.join(3)


def test_no_sim(settings, db, bus):
    fake = FakeSim800(sim="NONE")
    w = ModemWorker("/dev/fake0", settings, db, bus, open_port=opener(fake))
    w.start()
    try:
        wait_for(lambda: w.state.status == "no_sim")
        assert w.port_open
        assert w.submit(lambda m: m.job_at("AT+CPIN?")).result(5) == ["CME error 10: SIM not inserted"]
        fake.sim = "READY"  # SIM inserted: picked up on the next periodic check
        w._next_init = 0
        wait_for(lambda: w.ready)
        assert fake.opened == 1
    finally:
        w.stop()
        w.join(3)


def test_incoming_call_logged_and_hung_up(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        fake.ring("+491709999999")
        msg = wait_for(lambda: (db.list_messages(kind="call") or [None])[0])
        assert msg["number"] == "+491709999999" and msg["direction"] == "in"
        wait_for(lambda: "ATH" in fake.commands)
    finally:
        w.stop()
        w.join(3)


def test_jobs_at_and_ussd(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        assert w.submit(lambda m: m.job_at("AT+CSQ")).result(5) == ["+CSQ: 20,0"]
        assert w.submit(lambda m: m.job_at("AT+BOGUS")).result(5) == ["ERROR"]
        res = w.submit(lambda m: m.job_ussd("*100#")).result(5)
        assert res["text"] == "Your balance is 5.00 EUR" and res["status"] == 0
        fake.ussd_reply = '+CUSD: 0,"00480069",72'
        assert w.submit(lambda m: m.job_ussd("*100#")).result(5)["text"] == "Hi"
    finally:
        w.stop()
        w.join(3)


def deliver_pdu(sender, text):
    septets = pdu.gsm7_encode(text)
    tpdu = bytes([0x04]) + pdu.encode_address(sender) + bytes([0x00, 0x00]) + bytes.fromhex("42501210000000") + bytes([len(septets)]) + pdu.pack7(septets)
    return "00" + tpdu.hex()


def test_carrier_detection_and_override(settings, db, bus):
    fake = FakeSim800(spn="congstar")
    w = start_worker(fake, settings, db, bus)
    try:
        wait_for(lambda: w.state.carrier == "de-congstar")
        assert w.state.spn == "congstar" and w.state.carrier_name == "congstar" and not w.state.carrier_manual
        w.set_carrier("de-kaufland-mobil")
        assert w.state.carrier == "de-kaufland-mobil" and w.state.carrier_manual
        w.set_carrier(None)
        assert w.state.carrier == "de-congstar" and not w.state.carrier_manual
        assert fake.ussd == []  # balance checks are off unless configured
    finally:
        w.stop()
        w.join(3)


def test_carrier_falls_back_to_network_operator(settings, db, bus):
    fake = FakeSim800(imsi="262021234567890", operator="Vodafone.de")  # no readable SPN
    w = start_worker(fake, settings, db, bus)
    try:
        wait_for(lambda: w.state.carrier == "de-vodafone")
        assert w.state.spn is None and fake.commands.count("AT+CSPN?") >= 1
    finally:
        w.stop()
        w.join(3)


def test_balance_job_multiline_menu_reply(settings, db, bus):
    fake = FakeSim800()
    fake.ussd_reply = '+CUSD: 1,"Ihr Guthaben\nbetraegt 12,34 EUR.\n1 Aufladen",15'
    w = start_worker(fake, settings, db, bus)
    try:
        wait_for(lambda: w.state.carrier == "de-telekom")
        res = w.submit(lambda m: m.job_balance()).result(5)
        assert res == {"code": "*100#", "balance": 12.34, "currency": "EUR", "text": "Ihr Guthaben\nbetraegt 12,34 EUR.\n1 Aufladen"}
        assert "AT+CUSD=2" in fake.commands  # the menu session is closed again
        st = w.state
        assert st.balance == 12.34 and st.balance_currency == "EUR" and st.balance_checked_at
        assert st.balance_text == "Ihr Guthaben betraegt 12,34 EUR. 1 Aufladen"
        assert db.get_modem(st.imei)["balance"] == 12.34
        assert w.submit(lambda m: m.job_at("AT+CSQ")).result(5) == ["+CSQ: 20,0"]  # nothing of the reply is left in the buffer
    finally:
        w.stop()
        w.join(3)


def test_balance_without_code_or_amount(settings, db, bus):
    fake = FakeSim800(imsi="999991234567890", operator="Nowhere")
    fake.ussd_reply = '+CUSD: 0,"Ihre Anfrage wird bearbeitet.",15'
    w = start_worker(fake, settings, db, bus)
    try:
        assert w.state.carrier is None
        with pytest.raises(ModemError, match="no balance code"):
            w.submit(lambda m: m.job_balance()).result(5)
        res = w.submit(lambda m: m.job_balance("*100#")).result(5)
        assert res["balance"] is None and w.state.balance is None
        assert w.state.balance_text == "Ihre Anfrage wird bearbeitet." and w.state.balance_checked_at
        fake.deliver_sms(deliver_pdu("+491701234567", "Paket 15 EUR gebucht"))
        fake.deliver_sms(deliver_pdu("+491701234567", "Ihr Guthaben: 7,50 EUR"))  # the balance arrives as an SMS
        wait_for(lambda: w.state.balance == 7.5)
        assert w.state.balance_currency == "EUR" and len(db.list_messages(direction="in")) == 2
    finally:
        w.stop()
        w.join(3)


def test_auto_balance_after_n_messages(settings, db, bus):
    settings.balance_check = True
    settings.balance_check_messages = 2
    fake = FakeSim800()
    fake.ussd_reply = '+CUSD: 0,"Guthaben: 10,00 EUR",15'
    w = start_worker(fake, settings, db, bus)
    try:
        wait_for(lambda: w.state.balance == 10.0)  # never checked before: checked once the modem is registered
        assert fake.ussd == ["*100#"]
        fake.ussd_reply = '+CUSD: 0,"Guthaben: 9,82 EUR",15'
        db.insert_message(direction="out", modem_id=None, number="+31641600986", text="one", status="queued")
        wait_for(lambda: w.state.counters["sent"] == 1)
        time.sleep(0.6)
        assert len(fake.ussd) == 1  # one message is below the threshold
        db.insert_message(direction="out", modem_id=None, number="+31641600986", text="two", status="queued")
        wait_for(lambda: w.state.balance == 9.82)
        time.sleep(0.6)
        assert len(fake.ussd) == 2
    finally:
        w.stop()
        w.join(3)


def test_auto_balance_after_max_age(settings, db, bus):
    settings.balance_check = True
    settings.balance_check_messages = 0
    settings.balance_check_interval = 1
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        wait_for(lambda: len(fake.ussd) >= 2, timeout=6)
        assert w.state.balance == 5.0
    finally:
        w.stop()
        w.join(3)


def test_auto_balance_backs_off_after_failure(settings, db, bus):
    w = start_worker(FakeSim800(), settings, db, bus)
    try:
        def no_reply(code, timeout=30):
            raise ModemTimeout("no USSD response")

        w.job_ussd = no_reply
        settings.balance_check = True
        wait_for(lambda: w._next_balance > time.monotonic() + 600)
        assert w.state.balance_checked_at is None and w.ready
    finally:
        w.stop()
        w.join(3)


def test_balance_survives_restart_but_not_a_sim_swap(settings, db, bus):
    w = start_worker(FakeSim800(), settings, db, bus)
    try:
        w.submit(lambda m: m.job_balance()).result(5)
        db.set_modem_carrier(w.state.imei, "de-congstar")
    finally:
        w.stop()
        w.join(3)
    w = start_worker(FakeSim800(), settings, db, bus)
    try:
        assert w.state.balance == 5.0 and w.state.balance_checked_at
        assert w.state.carrier == "de-congstar" and w.state.carrier_manual  # pinned carriers are known before "ready"
    finally:
        w.stop()
        w.join(3)
    w = start_worker(FakeSim800(iccid="89490200009999999999"), settings, db, bus)
    try:
        assert w.state.balance is None and w.state.balance_checked_at is None
        assert w.state.carrier == "de-telekom" and not w.state.carrier_manual
    finally:
        w.stop()
        w.join(3)


def test_reset_job_reinitialises(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        w.submit(lambda m: m.job_reset()).result(5)
        assert "AT+CFUN=1,1" in fake.commands
        assert w.state.status == "connecting"
        w._next_init = 0
        wait_for(lambda: w.ready)
    finally:
        w.stop()
        w.join(3)


def test_reconnect_after_power_down(settings, db, bus):
    fake = FakeSim800()
    w = start_worker(fake, settings, db, bus)
    try:
        fake.push("NORMAL POWER DOWN")
        wait_for(lambda: w.state.status == "disconnected")
        wait_for(lambda: w.ready, timeout=10)
        assert fake.opened >= 2
    finally:
        w.stop()
        w.join(3)
