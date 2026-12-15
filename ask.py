#!/usr/bin/env python3
"""ask the graph. run in a fresh terminal to prove memory survived the restart.

  python ask.py "which customers have no second factor?"
  python ask.py --tenant=maple "is daniel under attack?"
  python ask.py --domain=playbook "what do we do about an mfa flood?"
"""
import asyncio
import sys
import time

from memory import Memory, get_logger, display_text

log = get_logger("ask")


async def main():
    args = sys.argv[1:]
    tenant, domains = "harbor", None
    while args and args[0].startswith("--"):
        flag = args.pop(0)
        if flag.startswith("--tenant="):
            tenant = flag.split("=", 1)[1]
        elif flag.startswith("--domain="):
            domains = [flag.split("=", 1)[1]]
    question = " ".join(args) or "Which customers have no second factor enrolled?"

    mem = Memory(tenant)
    t = time.time()
    hits = await mem.recall(question, domains=domains, limit=8, mode="insight")
    log.info('tenant=%s question="%s" hits=%d time=%.1fs', tenant, question, len(hits), time.time() - t)
    if not hits:
        log.warning("no memory found for this tenant, run python load.py %s first", tenant)
        return
    for i, h in enumerate(hits, 1):
        print(f"  {i:>2}  {h['dataset']:<20} {display_text(h['text'])}")


if __name__ == "__main__":
    asyncio.run(main())
