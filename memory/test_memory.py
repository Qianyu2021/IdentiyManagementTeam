#!/usr/bin/env python3
"""
checks the data files and the sentence contract without needing cognee.

the agents parse the sentences this module produces, so if a field stops coming out
cleanly here it will break sentinel and the assistant. run after any data change:
  python -m memory.test_memory
"""
import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))   # so `python memory/x.py` also works
import asyncio
import re
import sys

from memory import (FakeMemory, load_bank, load_events, customer_sentences,
                    action_sentences, rule_sentences, lesson_blocks, playbook_blocks,
                    dataset_for, TENANTS)

FAILED = []


def check(name, ok, detail=""):
    print(("  pass  " if ok else "  FAIL  ") + name + ("" if ok else f"  {detail}"))
    if not ok:
        FAILED.append(name)


async def main():
    for tenant in TENANTS:
        bank = load_bank(tenant)
        events = load_events(tenant)
        print(f"\n{bank['bank']} ({tenant}) source files")
        check("20 customers", len(bank["customers"]) == 20, len(bank["customers"]))
        check("6 actions", len(bank["actions"]) == 6, len(bank["actions"]))
        check("rules present", len(bank["rules"]) >= 6, len(bank["rules"]))
        check("200 events", len(events) == 200, len(events))
        check("two customers with no mfa",
              sum(1 for c in bank["customers"] if c["mfa_method"] == "none") == 2)
        check("some sms only customers",
              sum(1 for c in bank["customers"] if c["mfa_method"] == "sms") >= 2)
        check("every rule cites a lesson",
              all(re.fullmatch(r"L[1-4]", r["lesson"]) for r in bank["rules"]))
        check("every event has an id and a kind",
              all(e.get("event_id") and e.get("kind") for e in events))

        flood = [e for e in events if e["outcome"] == "denied"]
        check("mfa flood planted", len(flood) == 20, len(flood))
        check("flood hits one customer", len({e["customer_id"] for e in flood}) == 1)

        logins = [e for e in events if e["kind"] == "login" and e["outcome"] == "success"]
        cities = {}
        for e in logins:
            cities.setdefault(e["customer_id"], set()).add(e["location"])
        travellers = [c for c, s in cities.items() if len(s) > 1]
        check("impossible travel planted", len(travellers) == 1, travellers)

    print("\nsentence contract, the agents depend on these")
    bank = load_bank("harbor")
    sents = customer_sentences(bank)
    daniel = next(s for s in sents if "daniel.okafor" in s)
    check("mfa method parses", re.search(r"mfa method is (\w+)", daniel).group(1) == "app_push")
    loc = re.search(r"usual locations are ([^.]+)\.", daniel).group(1)
    check("city stays whole", loc.split(";")[0].strip() == "San Francisco, US", loc)
    check("account state parses", re.search(r"account state is (\w+)", daniel).group(1) == "active")
    check("transfer limit parses", "transfer limit is 2000 dollars" in daniel, daniel[-200:])
    check("payees parse", "Saved payees" in daniel or "saved payees are" in daniel)

    nomfa = next(s for s in sents if "joan.pavlik" in s)
    check("no mfa warned", "has no second factor enrolled" in nomfa)
    sms = next(s for s in sents if "lena.fischer" in s)
    check("sms only warned", "sms as their only second factor" in sms)

    acts = action_sentences(bank)
    check("critical actions marked",
          sum(1 for a in acts if "critical risk action" in a) == 3, acts)
    check("change_phone is critical",
          any("change_phone" in a and "critical" in a for a in acts))

    rules = rule_sentences(bank)
    check("rules name their lesson", all("breach lesson L" in r for r in rules))
    check("r5 covers sms self authorisation",
          any(r.startswith("Access rule r5") and "sms" in r for r in rules))

    pbs = playbook_blocks("harbor")
    check("four playbook entries", len(pbs) == 4, len(pbs))
    blocks = lesson_blocks("harbor")
    check("four lessons", len(blocks) == 4, len(blocks))
    check("each lesson names its rules",
          all("Justifies rules" in b for b in blocks if b.startswith("## Lesson")))

    print("\nfake memory behaves like the real one")
    fm = FakeMemory("harbor")
    hits = await fm.recall("who is daniel", domains=["customers"])
    check("recall returns dataset tagged hits",
          hits and hits[0]["dataset"] == dataset_for("harbor", "customers"))
    check("playbook recallable", bool(await fm.recall("push fatigue", domains=["playbook"])))
    check("alerts start empty for a fresh bank", len(FakeMemory("maple").store["alerts"]) == 0)

    print("\nhelpers: customers and playbook")
    d = await fm.customer("daniel.okafor")
    check("customer() parses daniel", d and d["mfa_method"] == "app_push", d)
    check("customer() keeps the city whole", d and d["usual_locations"] == ["San Francisco, US"])
    check("customer() parses limit", d and d["transfer_limit_usd"] == 2000)
    check("customer() unknown is None", await fm.customer("nobody.here") is None)
    acts = await fm.actions()
    check("actions() has six", len(acts) == 6, list(acts))
    check("change_phone is critical", acts.get("change_phone", {}).get("risk") == "critical")
    pb = await fm.playbook_for("mfa_flood")
    check("playbook_for mfa_flood", pb and pb["lesson"] == "L2", pb)
    check("mfa_flood refuses phone change", pb and "change_phone" in pb["refuse"])
    check("mfa_flood still allows balance", pb and "view_balance" in pb["allow"])
    pt = await fm.playbook_for("impossible_travel")
    check("playbook_for impossible_travel", pt and "transfer_above_limit" in pt["step_up"], pt)
    check("playbook_for unknown is None", await fm.playbook_for("nope") is None)
    check("lesson() returns L4 text", "support desk" in (await fm.lesson("L4") or ""))

    rl = await fm.rules()
    check("rules() has 8 rules", len(rl) == 8, list(rl))
    check("r1 except_for view_balance", rl.get("r1", {}).get("except_for") == ["view_balance"], rl.get("r1"))
    check("r5 mentions change_phone or register_device",
          "change_phone or register_device" in rl.get("r5", {}).get("when", ""), rl.get("r5"))
    check("rules() off is empty", await FakeMemory("harbor", enabled=False).rules() == {})

    print("\nhelpers: use case 1, stop the attacker")
    aid = await fm.add_alert("daniel.okafor", "mfa_flood", "20 denied prompts in 18 min", "L2")
    check("add_alert returns an id", aid.startswith("A-"), aid)
    op = await fm.open_alerts("daniel.okafor")
    check("daniel has one open alert", len(op) == 1 and op[0]["id"] == aid, op)
    check("alert keeps its detail", op and op[0]["detail"] == "20 denied prompts in 18 min")
    check("status is alert", await fm.account_status("daniel.okafor") == "alert")
    await fm.log_refusal("daniel.okafor", "change_phone", aid, "requested via chat")
    log = await fm.alert_log("daniel.okafor")
    check("refusal is in the log", any(e["type"] == "REFUSED" and e["alert"] == aid for e in log))
    await fm.log_attempt("daniel.okafor", aid, 11, "blocked")
    await fm.log_attempt("daniel.okafor", aid, 12, "blocked")
    check("attempt count is the highest total logged", await fm.attempt_count("daniel.okafor") == 12)
    check("attempts never open or close an alert", aid in [a["id"] for a in await fm.open_alerts("daniel.okafor")])
    check("other customers unaffected", await fm.open_alerts("priya.raman") == [])

    print("\nhelpers: use case 2, the human corrects it")
    tid = await fm.add_alert("anna.kowalski", "impossible_travel",
                             "San Francisco then London 120 min apart", "L3")
    check("anna flagged", await fm.account_status("anna.kowalski") == "alert")
    await fm.resolve_alert(tid, "anna.kowalski", "priya", "allow", "London, GB", "travelling")
    check("anna has no open alerts after review", await fm.open_alerts("anna.kowalski") == [])
    check("anna active again", await fm.account_status("anna.kowalski") == "active")
    check("london is cleared", await fm.is_cleared("anna.kowalski", "London, GB"))
    check("lagos is not cleared", not await fm.is_cleared("anna.kowalski", "Lagos, NG"))
    check("daniel still under attack", await fm.account_status("daniel.okafor") == "alert")

    print("\nhelpers: analyst locks instead")
    lid = await fm.add_alert("ben.novak", "impossible_travel", "Boston then Kyiv", "L3")
    await fm.resolve_alert(lid, "ben.novak", "priya", "lock", "Kyiv, UA", "not him")
    check("lock decision locks the account", await fm.account_status("ben.novak") == "locked")

    print("\nmemory off, the before/after")
    off = FakeMemory("harbor", alert_lines=fm.store["alerts"], enabled=False)
    check("off: no open alerts for daniel", await off.open_alerts("daniel.okafor") == [])
    check("off: no customer profile", await off.customer("daniel.okafor") is None)
    check("off: no playbook", await off.playbook_for("mfa_flood") is None)
    await off.add_alert("daniel.okafor", "mfa_flood", "x", "L2")
    check("off: writes are dropped", len(off.store["alerts"]) == len(fm.store["alerts"]))

    print("\ntenant isolation")
    maple = FakeMemory("maple")
    check("maple has no daniel", await maple.customer("daniel.okafor") is None)
    check("maple has no harbor alerts", await maple.open_alerts("daniel.okafor") == [])

    print("\n" + ("all checks passed" if not FAILED
                  else f"{len(FAILED)} FAILED: {', '.join(FAILED)}"))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
