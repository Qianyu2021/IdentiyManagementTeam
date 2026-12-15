"""login agent demo. run from the repo root:

    python -m agents.login_demo load                  load harbor into memory
    python -m agents.login_demo                       three logins
    python -m agents.login_demo recall daniel.okafor   what memory says about a customer
"""
import sys

from agents.login_agent import decide_login, login_history
from memory import Memory, ingest, run

TENANT = "harbor"

LOGINS = [
    ("usual device and place, expect allow",
     {"customer_id": "lena.fischer", "device": "Pixel-2004", "location": "Chicago, US",
      "ts": "2026-12-15T09:00:00"}),
    ("new city, expect push_back",
     {"customer_id": "anna.kowalski", "device": "Pixel-2001", "location": "London, GB",
      "ts": "2026-12-15T14:00:00"}),
    ("during the MFA flood, expect block",
     {"customer_id": "daniel.okafor", "device": "unknown-device", "location": "Unknown",
      "ts": "2026-12-15T11:12:00"}),
]


def run_logins():
    for title, event in LOGINS:
        result = decide_login(event, TENANT)
        print(f"\n{event['customer_id']} from {event['device']} in {event['location']} ({title})")
        print(f"  decision: {result['decision']}")
        print(f"  reason:   {result['reason']}")
        print(f"  rules:    {', '.join(result['rule_ids']) or '-'}   "
              f"lessons: {', '.join(result['lesson_ids']) or '-'}   saved: {result['saved']}")
        print("  memory used:")
        for text in result["memory_used"] or ["-"]:
            print(f"    - {' '.join(text.split())[:160]}")


def show_memory(customer_id):
    mem = Memory(TENANT)
    print(f"Memory about {customer_id}:")
    print(f"  profile: {run(mem.customer(customer_id))}")
    print(f"  account status: {run(mem.account_status(customer_id))}")
    for text in run(login_history(mem, customer_id)) or ["no alerts or login decisions"]:
        print(f"  - {text}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["load"]:
        run(ingest(TENANT))
    elif len(args) == 2 and args[0] == "recall":
        show_memory(args[1])
    elif not args:
        run_logins()
    else:
        sys.exit(__doc__)
