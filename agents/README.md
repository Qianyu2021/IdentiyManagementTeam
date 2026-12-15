# Login agent

Decides `allow`, `push_back` or `block` for a login and saves each decision to the shared
memory. It uses the `memory` package, so read `memory/README.md` for setup first.

## Key

The agent asks an OpenAI model. Put the key in `.env` (never commit it):

    OPENAI_API_KEY="sk-..."
    # optional: LOGIN_AGENT_MODEL="<model>"

Use this name, not `LLM_API_KEY`. `LLM_API_KEY` would switch Cognee off its local models.

## Checks

    python -m agents.test_login_agent   # 26 scenarios, FakeMemory, openai stubbed, no key needed

## Demo

    python -m agents.login_demo load                  # same as python -m memory.load harbor
    python -m agents.login_demo                       # allow, push_back, block
    python -m agents.login_demo recall daniel.okafor   # what memory says now

`python -m memory.reset_alerts harbor` clears saved login decisions along with the alerts.

## Call it

```python
from agents.login_agent import decide_login

result = decide_login({"customer_id": "anna.kowalski", "device": "Pixel-2001",
                       "location": "London, GB"})
# {"decision": "allow" | "push_back" | "block", "reason": "...", "rule_ids": [...],
#  "lesson_ids": [...], "memory_used": [...], "alert_id": "A-91B0" or None, "saved": True}
```

- `tenant` defaults to `"harbor"`, the demo bank.
- `ts` is optional. Without it the login is judged at `DEMO_NOW` (`2026-12-15T11:20:00`, right
  after Daniel's flood in the events file). The bank site sends no timestamp, so this is what
  makes the attacker's login land inside the flood. Override with the `DEMO_NOW` env var.
- `alert_id` is the reference the bank page and the console both show. The agent writes the
  alert itself: an `mfa_flood` alert when it blocks for a flood, an `impossible_travel` alert
  when it pushes back for a new city. A retry cites the alert that is already open instead
  of writing a second one.
- An open `impossible_travel` alert means a human is reviewing. It pushes back, never blocks.
  The analyst closes it with `resolve_alert(alert_id, customer_id, analyst, "allow" | "lock",
  city)`. After `allow` the next login from that city is allowed, after `lock` it is blocked.

- It is a plain sync function, safe to call from Streamlit. Do not call it from inside `run(...)`.
- It never raises. On any failure it returns `push_back` with the error as the reason.
- Once the model has answered, these always end in `block`: a locked account, an open alert,
  or 5 or more denied MFA prompts in the 10 minutes before the login.
- A city cleared with `resolve_alert(..., "allow", city)` counts as verified for the location.
- `use_memory=False` is `Memory(tenant, enabled=False)`: nothing is read and nothing is saved.

## Read login decisions from memory

```python
from agents.login_agent import login_history
from memory import Memory, run

run(login_history(Memory("harbor"), "daniel.okafor"))
# ["LOGIN DECISION 2026-12-15T11:12:00 harbor daniel.okafor: BLOCK - ... (rules: r8, lessons: L2)"]
```

They are stored in `<tenant>__alerts`. The alert helpers (`open_alerts`, `alert_log`) skip them.
