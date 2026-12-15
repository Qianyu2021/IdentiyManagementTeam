#!/usr/bin/env python3
"""login agent checks against FakeMemory with the openai call stubbed out. no key, no cognee.
run from the repo root: python -m agents.test_login_agent"""
import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
import sys
import agents.login_agent as la
from memory import FakeMemory, run

def fake_llm(system, payload):
    # a well-behaved model that follows the prompt rules
    if "You have no memory" in system:
        return {"decision": "push_back", "reason": "unknown device and place", "rule_ids": [], "lesson_ids": [], "memory_used": []}
    f, e = payload["facts"], payload["event"]
    if f["account_status"] == "locked" or f["mfa_flood"] or f["attack_alerts"]:
        d = "block"
    elif f["pending_review"]:
        d = "push_back"
    elif (e["device"] not in f["usual_devices"]) or (e["location"] not in f["usual_locations"] and not f["analyst_cleared_this_city"]):
        d = "push_back"
    else:
        d = "allow"
    return {"decision": d, "reason": f"model says {d}", "rule_ids": [], "lesson_ids": [], "memory_used": [1]}

la.ask_llm = fake_llm
FAILED = []
def check(name, ok, detail=""):
    print(("  pass  " if ok else "  FAIL  ") + name + ("" if ok else f"   {detail}"))
    if not ok: FAILED.append(name)

mem = FakeMemory("harbor")
ATTACK = {"customer_id": "daniel.okafor", "device": "unknown-device", "location": "Unknown"}
ANNA = {"customer_id": "anna.kowalski", "device": "Pixel-2001", "location": "London, GB"}
PRIYA = {"customer_id": "priya.raman", "device": "MacBook-2002", "location": "Austin, US"}

print("default tenant and clock")
check("tenant defaults to harbor", la.decide_login.__defaults__[0] == "harbor")
check("no ts uses DEMO_NOW and finds the flood", la.count_denied_mfa("daniel.okafor", la.DEMO_NOW, "harbor") >= 5,
      la.count_denied_mfa("daniel.okafor", la.DEMO_NOW, "harbor"))

print("\nnormal day")
r = la.decide_login(PRIYA, mem=mem)
check("priya allowed", r["decision"] == "allow", r)
check("no alert for priya", r["alert_id"] is None)

print("\nuse case 1, attacker as daniel")
r1 = la.decide_login(ATTACK, mem=mem)
check("daniel blocked", r1["decision"] == "block", r1)
check("alert written and returned", bool(r1["alert_id"]) and r1["alert_id"].startswith("A-"), r1)
check("reason is factual", "denied sign-in prompts" in r1["reason"], r1["reason"])
check("lesson L2 cited", "L2" in r1["lesson_ids"], r1)
op = run(mem.open_alerts("daniel.okafor"))
check("one open mfa_flood alert", len(op) == 1 and op[0]["kind"] == "mfa_flood", op)
r2 = la.decide_login(ATTACK, mem=mem)
check("second try blocked again", r2["decision"] == "block")
check("cites the same alert, no duplicate", r2["alert_id"] == r1["alert_id"] and len(run(mem.open_alerts("daniel.okafor"))) == 1, r2)
check("real daniel also blocked while attack is open",
      la.decide_login({"customer_id": "daniel.okafor", "device": "iPhone-2000", "location": "San Francisco, US"}, mem=mem)["decision"] == "block")

print("\nuse case 2, anna in london")
a1 = la.decide_login(ANNA, mem=mem)
check("anna pushed back", a1["decision"] == "push_back", a1)
check("travel alert written", bool(a1["alert_id"]), a1)
ops = run(mem.open_alerts("anna.kowalski"))
check("one open impossible_travel alert", len(ops) == 1 and ops[0]["kind"] == "impossible_travel", ops)
check("anna not blocked by her own review", a1["decision"] != "block")
a2 = la.decide_login(ANNA, mem=mem)
check("retry while pending stays push_back", a2["decision"] == "push_back", a2)
check("retry reuses the review alert", a2["alert_id"] == a1["alert_id"] and len(run(mem.open_alerts("anna.kowalski"))) == 1)
run(mem.resolve_alert(a1["alert_id"], "anna.kowalski", "priya", "allow", "London, GB", "travelling"))
a3 = la.decide_login(ANNA, mem=mem)
check("after analyst approves, anna allowed", a3["decision"] == "allow", a3)
check("no new alert after approval", a3["alert_id"] is None and run(mem.open_alerts("anna.kowalski")) == [])
lagos = la.decide_login({**ANNA, "location": "Lagos, NG"}, mem=mem)
check("lagos still gets reviewed", lagos["decision"] == "push_back" and lagos["alert_id"], lagos)

print("\nrestart, same memory, fresh agent")
r3 = la.decide_login(ATTACK, mem=mem)
check("daniel still blocked with the same alert", r3["decision"] == "block" and r3["alert_id"] == r1["alert_id"], r3)

print("\nanalyst locks instead")
m2 = FakeMemory("harbor")
b1 = la.decide_login(ANNA, mem=m2)
run(m2.resolve_alert(b1["alert_id"], "anna.kowalski", "priya", "lock", "London, GB", "not her"))
b2 = la.decide_login(ANNA, mem=m2)
check("locked account blocked", b2["decision"] == "block" and "locked" in b2["reason"], b2)

print("\nmemory off")
off = FakeMemory("harbor", enabled=False)
o = la.decide_login(ATTACK, mem=off)
check("no alert, nothing saved", o["alert_id"] is None and o["saved"] is False, o)
check("decision comes from the event alone", o["decision"] in ("allow", "push_back"), o)

print("\nlogin decisions do not open alerts")
check("LOGIN DECISION lines ignored by open_alerts", all(a["type"] == "ALERT" for a in run(mem.open_alerts("priya.raman"))) and run(mem.open_alerts("priya.raman")) == [])

print("\n" + ("all agent checks passed" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
sys.exit(1 if FAILED else 0)
