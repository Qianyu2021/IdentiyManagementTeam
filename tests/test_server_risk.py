"""console risk panel api, FakeMemory only. run: python -m pytest tests/test_server_risk.py -q"""
import os
import time

os.environ["IG_FAKE_MEMORY"] = "1"   # before the server module builds its memory

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from server import app as server  # noqa: E402

client = TestClient(server.app)


@pytest.fixture(autouse=True)
def fresh():
    server.S.mem.enabled = True
    client.post("/api/reset")
    yield
    server.S.mem.enabled = True


def scan():
    assert client.post("/api/risk/scan?all=1").status_code == 200
    for _ in range(200):
        r = client.get("/api/risk").json()
        if not r["running"]:
            return r
        time.sleep(0.05)
    raise AssertionError("risk scan did not finish")


def board(r):
    return {c["customer_id"]: c for c in r["customers"]}


def log():
    return [e["message"] for e in client.get("/api/events").json() if e["agent"] == "risk agent"]


def test_scan_fills_the_panel_highest_risk_first():
    r = scan()
    b = board(r)
    assert r["customers"][0]["customer_id"] == "daniel.okafor"
    assert (b["daniel.okafor"]["score"], b["daniel.okafor"]["level"]) == (40, "high")
    assert [a["kind"] for a in b["daniel.okafor"]["open_alerts"]] == ["mfa_flood"]
    travel = b["anna.kowalski"]["open_alerts"][0]
    assert (travel["kind"], travel["city"]) == ("impossible_travel", "London, GB")
    assert {"ben.novak", "lena.fischer", "tom.whitfield"} <= set(b)   # sms only posture
    assert r["scanned_at"] and r["done"] == r["total"] > 0
    assert any(m.startswith("opened ") and "mfa_flood on daniel.okafor" in m for m in log())


def test_second_scan_opens_nothing_new():
    scan()
    scan()
    assert any("already open as" in m for m in log())
    assert len(server.run(server.S.mem.open_alerts("daniel.okafor"))) == 1


def test_clearing_travel_is_remembered_by_the_next_scan():
    aid = board(scan())["anna.kowalski"]["open_alerts"][0]["id"]
    res = client.post(f"/api/risk/alerts/{aid}", json={"customer_id": "anna.kowalski", "decision": "allow"})
    assert res.status_code == 200
    assert "anna.kowalski" not in board(res.json())   # no findings left, off the panel
    assert server.run(server.S.mem.is_cleared("anna.kowalski", "London, GB"))
    scan()
    assert any(m.startswith("skipped impossible_travel on anna.kowalski") for m in log())
    assert "anna.kowalski" not in board(client.get("/api/risk").json())


def test_lock_keeps_the_customer_high_risk():
    aid = board(scan())["daniel.okafor"]["open_alerts"][0]["id"]
    res = client.post(f"/api/risk/alerts/{aid}", json={"customer_id": "daniel.okafor", "decision": "lock"})
    d = board(res.json())["daniel.okafor"]
    assert d["open_alerts"] == []
    assert [f["kind"] for f in d["findings"]] == ["past_lock"]
    assert server.run(server.S.mem.account_status("daniel.okafor")) == "locked"


def test_review_rejects_bad_input():
    aid = board(scan())["daniel.okafor"]["open_alerts"][0]["id"]
    assert client.post(f"/api/risk/alerts/{aid}",
                       json={"customer_id": "daniel.okafor", "decision": "maybe"}).status_code == 400
    assert client.post("/api/risk/alerts/A-0000",
                       json={"customer_id": "daniel.okafor", "decision": "allow"}).status_code == 404
    assert client.post(f"/api/risk/alerts/{aid}",
                       json={"customer_id": "anna.kowalski", "decision": "allow"}).status_code == 404


def test_memory_off_writes_nothing_and_flags_nobody():
    client.post("/api/memory", json={"enabled": False})
    r = scan()
    assert r["customers"] == []
    assert any("memory is off, so no alert was written" in m for m in log())
    client.post("/api/memory", json={"enabled": True})
    assert server.run(server.S.mem.open_alerts("daniel.okafor")) == []


def test_alert_city_reads_both_wordings():
    city = server.alert_city
    assert city({"kind": "impossible_travel", "detail": "San Francisco, US then London, GB, 120 min apart"}) == "London, GB"
    assert city({"kind": "impossible_travel",
                 "detail": "sign-in from Lagos, NG, usually San Francisco, US"}) == "Lagos, NG"
    assert city({"kind": "mfa_flood", "detail": "20 denied push prompts in 19 min"}) == ""


def scoped_scan():
    assert client.post("/api/risk/scan").status_code == 200
    for _ in range(200):
        r = client.get("/api/risk").json()
        if not r["running"]:
            return r
        time.sleep(0.05)
    raise AssertionError("risk scan did not finish")


def test_scan_with_nobody_signed_in_does_nothing():
    r = scoped_scan()
    assert r["customers"] == [] and r["scanned_at"] is None
    assert any("nobody has tried to sign in" in m for m in log())


def test_scan_covers_only_the_customer_who_signed_in():
    client.post("/api/login", json={"customer_id": "daniel.okafor", "device": "iPhone-2000", "location": "Unknown"})
    r = scoped_scan()
    assert list(board(r)) == ["daniel.okafor"]
    assert r["scope"] == "daniel.okafor"
    assert server.run(server.S.mem.open_alerts("anna.kowalski")) == []


def test_memory_log_shows_what_the_agents_wrote():
    client.post("/api/login", json={"customer_id": "daniel.okafor", "device": "iPhone-2000", "location": "Unknown"})
    for _ in range(100):   # the attempt and decision notes are written in the background
        r = client.get("/api/memory/log").json()
        if r["counts"].get("ATTEMPT"):
            break
        time.sleep(0.05)
    assert r["dataset"] == "harbor__alerts"
    assert r["counts"].get("ALERT") == 1 and r["counts"].get("ATTEMPT") == 1
    assert r["entries"][0]["at"] >= r["entries"][-1]["at"]   # newest first
    assert client.post("/api/reset").status_code == 200
    assert client.get("/api/memory/log").json()["entries"] == []


def test_memory_log_still_reads_when_agent_memory_is_off():
    client.post("/api/login", json={"customer_id": "daniel.okafor", "device": "iPhone-2000", "location": "Unknown"})
    server.S.mem.enabled = False
    r = client.get("/api/memory/log").json()
    assert r["agents_use_memory"] is False


def test_threat_intel_blocks_the_city_for_everyone_from_the_next_sign_in():
    before = client.post("/api/login", json={"customer_id": "priya.raman", "device": "MacBook-2002", "location": "Lagos, NG"}).json()
    assert before["status"] != "blocked" or "threat intel" not in before["reason"]
    assert client.post("/api/intel", json={"city": "Lagos, NG", "source": "google_scam_alert"}).status_code == 200
    after = client.post("/api/login", json={"customer_id": "priya.raman", "device": "MacBook-2002", "location": "Lagos, NG"}).json()
    assert after["status"] == "blocked" and "threat intel" in after["reason"]
    austin = client.post("/api/login", json={"customer_id": "priya.raman", "device": "MacBook-2002", "location": "Austin, US"}).json()
    assert "threat intel" not in austin["reason"]
    r = client.get("/api/memory/log").json()
    assert r["counts"].get("INTEL") == 1


def test_threat_intel_rejects_a_bad_city_and_needs_memory_on():
    assert client.post("/api/intel", json={"city": "Lagos"}).status_code == 400
    server.S.mem.enabled = False
    assert client.post("/api/intel", json={"city": "Lagos, NG"}).status_code == 409
