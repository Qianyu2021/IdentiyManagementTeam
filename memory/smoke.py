#!/usr/bin/env python3
"""runs every helper against real cognee once and times it.
run after python -m memory.load, then python -m memory.reset_alerts so the demo starts clean."""
import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))   # so `python memory/x.py` also works
import asyncio
import time

from memory import Memory, get_logger

log = get_logger("smoke")


async def timed(kind, label, coro, describe=lambda r: ""):
    t = time.time()
    out = await coro
    log.info("%-5s %-30s %6.2fs  %s", kind, label, time.time() - t, describe(out))
    return out


async def main():
    mem = Memory("harbor")
    log.info("smoke test against real cognee, tenant=harbor")

    d = await timed("read", "customer(daniel.okafor)", mem.customer("daniel.okafor"),
                    lambda c: f"{c['name']}, mfa={c['mfa_method']}" if c else "NOT FOUND")
    pb = await timed("read", "playbook_for(mfa_flood)", mem.playbook_for("mfa_flood"),
                     lambda p: f"refuses {', '.join(p['refuse'])}" if p else "NOT FOUND")
    aid = await timed("write", "add_alert(daniel.okafor)", mem.add_alert(
        "daniel.okafor", "mfa_flood", "smoke test, 20 denied prompts", "L2"), lambda a: a)
    op = await timed("read", "open_alerts(daniel.okafor)", mem.open_alerts("daniel.okafor"),
                     lambda o: f"{len(o)} open: {', '.join(a['id'] for a in o)}")
    await timed("write", "resolve_alert", mem.resolve_alert(
        aid, "daniel.okafor", "smoke", "allow", "", "test"), lambda r: "allow")
    st = await timed("read", "account_status(daniel.okafor)",
                     mem.account_status("daniel.okafor"), lambda s: s)

    ok = bool(d and pb and "change_phone" in pb["refuse"]
              and any(a["id"] == aid for a in op) and st == "active")
    if ok:
        log.info("result=PASS  next: python -m memory.reset_alerts harbor")
    else:
        log.error("result=FAIL  paste this output")


if __name__ == "__main__":
    asyncio.run(main())
