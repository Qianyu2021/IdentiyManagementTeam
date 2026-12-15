#!/usr/bin/env python3
"""wipe the alerts log for one bank, keep customers and the playbook.

run before every rehearsal and before the live demo. otherwise anna's analyst correction
from the last run is still in memory, sentinel never flags her, and the override beat has
nothing to override.

  python -m memory.reset_alerts            harbor
  python -m memory.reset_alerts maple
"""
import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))   # so `python memory/x.py` also works
import asyncio
import sys

from memory import Memory, get_logger, dataset_for

log = get_logger("reset")


async def main():
    tenant = sys.argv[1] if len(sys.argv) > 1 else "harbor"
    try:
        await Memory(tenant).forget("alerts")
        log.info("%s cleared, customers and playbook kept", dataset_for(tenant, "alerts"))
    except Exception:
        log.info("%s already empty, nothing to clear", dataset_for(tenant, "alerts"))


if __name__ == "__main__":
    asyncio.run(main())
