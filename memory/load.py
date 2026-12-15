#!/usr/bin/env python3
"""load the sources into cognee. run once, then quit the terminal.

  python -m memory.load                          both banks, everything
  python -m memory.load harbor                   one bank
  python -m memory.load harbor --only=playbook   one dataset
"""
import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))   # so `python memory/x.py` also works
import asyncio
import sys

from memory import ingest_all, get_logger, TENANTS

log = get_logger("load")


async def main():
    args = sys.argv[1:]
    only = None
    for a in list(args):
        if a.startswith("--only="):
            only = a.split("=", 1)[1].split(",")
            args.remove(a)
    tenants = args or list(TENANTS)
    log.info("loading tenants=%s datasets=%s", ",".join(tenants), ",".join(only) if only else "all")
    await ingest_all(tenants, only=only)
    log.info('verify from a fresh terminal: python -m memory.ask "which customers have no second factor?"')


if __name__ == "__main__":
    asyncio.run(main())
