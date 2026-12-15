#!/usr/bin/env python3
"""load the sources into cognee. run once, then quit the terminal.

  python load.py                          both banks, everything
  python load.py harbor                   one bank
  python load.py harbor --only=playbook   one dataset
"""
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
    log.info('verify from a fresh terminal: python ask.py "which customers have no second factor?"')


if __name__ == "__main__":
    asyncio.run(main())
