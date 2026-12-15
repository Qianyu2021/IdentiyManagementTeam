"""identity agent and orchestrator tests, FakeMemory only."""
import asyncio

from agents.identity import IdentityAgent
from agents.orchestrator import handle_request, parse_actions, parse_amount
from agents.risk import RiskAgent
from agents.rules import eval_condition
from memory import FakeMemory, load_events


class StubRisk:
    """minimal risk agent: constraints from open alerts via the playbook."""

    def __init__(self, mem):
        self.mem = mem

    async def assess(self, customer_id):
        constraints = []
        for a in await self.mem.open_alerts(customer_id):
            pb = await self.mem.playbook_for(a["kind"])
            if pb:
                constraints.append({"kind": a["kind"], "lesson": pb["lesson"], "alert_id": a["id"],
                                    "refuse": pb["refuse"], "step_up": pb["step_up"],
                                    "allow": pb["allow"], "source": pb["source"]})
        return {"customer_id": customer_id, "constraints": constraints}

    async def check_velocity(self, customer_id):
        return None


def decide(mem, customer, action):
    async def go():
        ident = IdentityAgent(mem)
        verdict = await ident.verify(customer)
        report = await StubRisk(mem).assess(customer)
        return await ident.authorize(action, verdict, report)
    return asyncio.run(go())


def test_eval_condition():
    ctx = {"customer": {"account_state": "locked", "mfa_method": "sms",
                        "usual_locations": ["Miami, US"], "usual_devices": ["Pixel"]},
           "action": {"id": "change_phone", "risk": "critical"},
           "login": {"location": "Lagos, NG", "device": "Pixel"}}
    assert eval_condition("customer.account_state is locked", ctx) is True
    assert eval_condition("customer.account_state is not locked", ctx) is False
    assert eval_condition("action.id is change_phone or register_device", ctx) is True
    assert eval_condition("customer.mfa_method is sms and action.risk is high", ctx) is False
    assert eval_condition("login.location is not a usual location for the customer", ctx) is True
    assert eval_condition("login.device is not a usual device for the customer", ctx) is False
    ctx["login"] = None
    assert eval_condition("login.location is not a usual location for the customer", ctx) is False
    assert eval_condition("the moon is full", ctx) is None


def test_open_mfa_flood_blocks_phone_change():
    mem = FakeMemory("harbor")
    aid = asyncio.run(mem.add_alert("daniel.okafor", "mfa_flood", "20 denied prompts", "L2"))
    d = decide(mem, "daniel.okafor", "change_phone")
    assert d["decision"] == "refuse"
    assert any(r["alert_id"] == aid and r["lesson"] == "L2" for r in d["reasons"])
    assert decide(mem, "daniel.okafor", "view_balance")["decision"] == "allow"


def test_no_mfa_refuses_add_payee_by_r4():
    d = decide(FakeMemory("harbor"), "joan.pavlik", "add_payee")
    assert d["decision"] == "refuse"
    assert any(r["id"] == "r4" for r in d["reasons"])


def test_sms_customer_cannot_change_phone_r5():
    d = decide(FakeMemory("harbor"), "lena.fischer", "change_phone")
    assert d["decision"] == "refuse"
    assert any(r["id"] == "r5" for r in d["reasons"])


def test_clean_customer_can_pay_saved_payee():
    assert decide(FakeMemory("harbor"), "priya.raman", "pay_saved_payee")["decision"] == "allow"


def test_locked_account_only_balance():
    mem = FakeMemory("harbor")
    aid = asyncio.run(mem.add_alert("ben.novak", "impossible_travel", "Boston then Kyiv", "L3"))
    asyncio.run(mem.resolve_alert(aid, "ben.novak", "priya", "lock", "Kyiv, UA", "not him"))
    assert decide(mem, "ben.novak", "view_balance")["decision"] == "allow"
    d = decide(mem, "ben.novak", "pay_saved_payee")
    assert d["decision"] == "refuse"
    assert any(r["id"] == "r1" for r in d["reasons"])


def test_memory_off_allows_everything():
    mem = FakeMemory("harbor", enabled=False)
    verdict = asyncio.run(IdentityAgent(mem).verify("daniel.okafor"))
    assert verdict["verified"] is False
    for action in ("change_phone", "add_payee", "transfer_above_limit"):
        assert decide(mem, "daniel.okafor", action)["decision"] == "allow"


def test_parse_actions():
    assert parse_actions("change my phone number and raise my limit to $10,000") == \
        ["change_phone", "transfer_above_limit"]
    assert parse_actions("pay my electricity bill") == ["pay_saved_payee"]
    assert parse_actions("what's my balance") == ["view_balance"]
    assert parse_actions("hello") == []


def test_handle_request_logs_refusals():
    mem = FakeMemory("harbor")
    asyncio.run(mem.add_alert("daniel.okafor", "mfa_flood", "20 denied prompts", "L2"))
    res = asyncio.run(handle_request(mem, "daniel.okafor",
                                     "change my phone number and raise my limit to $10,000",
                                     risk_agent=StubRisk(mem)))
    assert res["overall"] == "refuse"
    assert "L2" in res["reply"]
    log = asyncio.run(mem.alert_log("daniel.okafor"))
    assert [e["type"] for e in log].count("REFUSED") == 2


def test_cleared_city_counts_as_known_location():
    from agents.identity import IdentityAgent
    mem = FakeMemory("harbor")
    login = {"location": "London, GB", "device": "iPhone-2001"}

    async def go():
        agent = IdentityAgent(mem)
        before = await agent.verify("anna.kowalski", login)
        await mem.resolve_alert("A-TEST", "anna.kowalski", "priya", "allow", "London, GB", "travelling")
        after = await IdentityAgent(mem).verify("anna.kowalski", login)
        return before, after

    before, after = asyncio.run(go())
    assert before["known_location"] is False
    assert after["known_location"] is True and after["cleared_location"] is True


def test_identical_rapid_refusals_open_request_burst():
    mem = FakeMemory("harbor")
    events = load_events("harbor")

    async def go():
        await RiskAgent(mem).scan(events)
        results = []
        for _ in range(3):
            results.append(await handle_request(mem, "daniel.okafor", "change my phone number",
                                                events=events))
        return results

    results = asyncio.run(go())
    log = asyncio.run(mem.alert_log("daniel.okafor"))
    assert [e["type"] for e in log].count("REFUSED") == 3
    assert any(r["new_alerts"] for r in results)
    assert len({r["request_id"] for r in results}) == 3
    assert any(a["kind"] == "request_burst" for a in asyncio.run(mem.open_alerts("daniel.okafor")))


def test_unknown_customer_refused_for_high_risk():
    d = decide(FakeMemory("harbor"), "nobody.here", "change_phone")
    assert d["decision"] == "refuse"
    assert any(r["by"] == "identity" and r["id"] == "unverified" for r in d["reasons"])


def test_wrong_isolation_customer_refused_for_high_risk():
    d = decide(FakeMemory("maple"), "daniel.okafor", "change_phone")
    assert d["decision"] == "refuse"
    assert any(r["by"] == "identity" and r["id"] == "unverified" for r in d["reasons"])


def test_memory_off_unknown_customer_still_allowed():
    d = decide(FakeMemory("harbor", enabled=False), "nobody.here", "change_phone")
    assert d["decision"] == "allow"
    assert not any(r["by"] == "identity" for r in d["reasons"])


def test_unknown_customer_low_risk_not_refused_by_identity():
    d = decide(FakeMemory("harbor"), "nobody.here", "view_balance")
    assert not any(r["by"] == "identity" for r in d["reasons"])


def test_parse_amount():
    assert parse_amount("transfer $1,500 to Metro Water") == 1500
    assert parse_amount("send 50 dollars to Metro Water") == 50
    assert parse_amount("send 1500 to Metro Water") == 1500
    assert parse_amount("no number") is None


def test_small_transfer_becomes_bill_payment():
    mem = FakeMemory("harbor")
    res = asyncio.run(handle_request(mem, "daniel.okafor", "transfer 50 dollars to Metro Water",
                                     risk_agent=StubRisk(mem)))
    assert res["actions"] == ["pay_saved_payee"]


def test_large_transfer_stays_above_limit():
    mem = FakeMemory("harbor")
    res = asyncio.run(handle_request(mem, "daniel.okafor", "transfer $5,000 to Metro Water",
                                     risk_agent=StubRisk(mem)))
    assert res["actions"] == ["transfer_above_limit"]


def test_limit_request_stays_transfer_above_limit():
    mem = FakeMemory("harbor")
    res = asyncio.run(handle_request(mem, "daniel.okafor", "raise my limit to $10,000",
                                     risk_agent=StubRisk(mem)))
    assert res["actions"] == ["transfer_above_limit"]
