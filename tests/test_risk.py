"""risk agent tests, FakeMemory only. run: python -m pytest tests/test_risk.py -q"""
import asyncio
import importlib.util
import pathlib
import sys

from memory import FakeMemory, load_events


def _load(name):
    path = pathlib.Path(__file__).resolve().parent.parent / "agents" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_risk_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


risk, sim = _load("risk"), _load("simulate")
RiskAgent = risk.RiskAgent
run = asyncio.run


def kinds(findings):
    return {(f["kind"], f["customer_id"]) for f in findings}


def test_scan_harbor_finds_flood_and_travel():
    mem = FakeMemory("harbor")
    out = run(RiskAgent(mem).scan(load_events("harbor")))
    assert kinds(out) == {("mfa_flood", "daniel.okafor"), ("impossible_travel", "anna.kowalski")}
    assert all(f["status"] == "opened" and f["alert_id"] for f in out)
    travel = [f for f in out if f["kind"] == "impossible_travel"][0]
    assert travel["city"] == "London, GB"
    assert len(run(mem.open_alerts("daniel.okafor"))) + len(run(mem.open_alerts("anna.kowalski"))) == 2


def test_second_scan_opens_nothing():
    mem = FakeMemory("harbor")
    agent, ev = RiskAgent(mem), load_events("harbor")
    run(agent.scan(ev))
    again = run(agent.scan(ev))
    assert {f["status"] for f in again} == {"already_open"}
    assert len(run(mem.open_alerts("daniel.okafor"))) == 1


def test_cleared_city_opens_nothing():
    mem = FakeMemory("harbor")
    agent, ev = RiskAgent(mem), load_events("harbor")
    first = run(agent.scan(ev))
    aid = [f["alert_id"] for f in first if f["customer_id"] == "anna.kowalski"][0]
    run(mem.resolve_alert(aid, "anna.kowalski", "priya", "allow", "London, GB", "travelling"))
    again = run(RiskAgent(mem).scan(ev))
    anna = [f for f in again if f["customer_id"] == "anna.kowalski"]
    assert [f["status"] for f in anna] == ["cleared"]


def test_brute_force_and_threshold():
    mem = FakeMemory("harbor")
    out = run(RiskAgent(mem).scan(sim.brute_force_events("walter.reyes")))
    assert [(f["kind"], f["lesson"], f["customer_id"]) for f in out] == [("brute_force", "L1", "walter.reyes")]
    assert run(RiskAgent(FakeMemory("harbor")).scan(sim.brute_force_events("walter.reyes", n=4))) == []


def test_password_spray():
    mem = FakeMemory("harbor")
    ids = ["walter.reyes", "joan.pavlik", "elsa.berg"]
    out = run(RiskAgent(mem).scan(sim.password_spray_events(ids)))
    assert kinds(out) == {("password_spray", c) for c in ids}
    assert run(RiskAgent(FakeMemory("harbor")).scan(sim.password_spray_events(ids[:2]))) == []


def test_check_velocity():
    mem = FakeMemory("harbor")
    agent = RiskAgent(mem)
    # alert_log dedupes identical lines, so each refusal gets a distinct note
    for i in range(2):
        run(mem.log_refusal("daniel.okafor", "change_phone", "none", f"request {i}"))
    assert run(agent.check_velocity("daniel.okafor")) is None
    run(mem.log_refusal("daniel.okafor", "change_phone", "none", "request 2"))
    aid = run(agent.check_velocity("daniel.okafor"))
    assert aid
    assert [a["kind"] for a in run(mem.open_alerts("daniel.okafor"))] == ["request_burst"]
    assert run(agent.check_velocity("daniel.okafor")) is None


def test_assess_flooded_customer():
    mem = FakeMemory("harbor")
    agent = RiskAgent(mem)
    run(agent.scan(load_events("harbor")))
    rep = run(agent.assess("daniel.okafor"))
    assert rep["level"] in ("high", "critical")
    assert any("change_phone" in c["refuse"] for c in rep["constraints"])
    assert "L2" in rep["lessons"]
    assert rep["open_alerts"] and rep["open_alerts"][0]["kind"] == "mfa_flood"


def test_assess_no_mfa_posture():
    rep = run(RiskAgent(FakeMemory("harbor")).assess("joan.pavlik"))
    assert any(c["kind"] == "no_mfa" and c["alert_id"] is None for c in rep["constraints"])


def test_assess_memory_off():
    rep = run(RiskAgent(FakeMemory("harbor", enabled=False)).assess("daniel.okafor"))
    assert rep["score"] == 0 and rep["findings"] == []
