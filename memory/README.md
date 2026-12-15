# Identity Guardian: shared memory layer

Every agent reads and writes one Cognee graph per bank through the `memory` package. Sentinel writes
alerts, the banking Assistant reads them before acting, and the fraud analyst writes
corrections that every agent then follows. This file is the contract between memory and the
agents. If you are a coding agent, read all of it before writing code that touches memory.

## Setup

Tested on macOS (Apple silicon) with Python 3.13 and cognee 1.6.13. No LLM key is needed:
with no key, Cognee extracts the graph locally with GLiNER and embeds locally.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Do not put an `LLM_API_KEY` in `.env`. Any key, including a placeholder like `sk-...`, makes
Cognee try OpenAI instead of the local extractor.

The first run downloads about 1.3 GB of models into `~/.cache/huggingface` (GLiNER and the
embedding model). Do it early, on good wifi. Later runs load from cache.

### macOS without Homebrew: OpenSSL fix

If any Cognee command fails with `Library not loaded: /opt/homebrew/opt/openssl@3/lib/libssl.3.dylib`,
Cognee's graph engine expects Homebrew's OpenSSL. Point that path at the OpenSSL that ships
with python.org Python:

```sh
sudo mkdir -p /opt/homebrew/opt/openssl@3/lib
sudo ln -sf /Library/Frameworks/Python.framework/Versions/3.13/lib/libssl.3.dylib /opt/homebrew/opt/openssl@3/lib/libssl.3.dylib
sudo ln -sf /Library/Frameworks/Python.framework/Versions/3.13/lib/libcrypto.3.dylib /opt/homebrew/opt/openssl@3/lib/libcrypto.3.dylib
rm -rf .venv/lib/python3.13/site-packages/cognee/.cognee_system
```

With Homebrew, `brew install openssl@3` does the same. `DYLD_LIBRARY_PATH` does not work,
python.org Python ignores it.

## Load and verify

```sh
python -m memory.test_memory          # 70 checks, no cognee needed, run after any change
python -m memory.load harbor          # load the sources into cognee, about 2 minutes
python -m memory.smoke         # every helper against real cognee, must print result=PASS
python -m memory.reset_alerts harbor  # clear the smoke test's alert
```

Then prove persistence from a fresh terminal:

```sh
python -m memory.ask "which customers have no second factor enrolled?"
```

It must list joan.pavlik and walter.reyes. That is the restart proof judges look for.

Memory lives on the machine that ran the load, inside `.venv`. Do not copy the database to
another machine; run `python -m memory.load harbor` there instead. The load is deterministic from the files in
`data/`, so every machine gets the same memory.

## Datasets

One set per bank. `harbor` is the demo bank, `maple` exists only to prove isolation.

| Dataset | Holds | Who writes |
|---|---|---|
| `harbor__customers` | 20 customer profiles, the 6 action catalogue entries | the load only |
| `harbor__playbook` | 4 breach lessons, 8 access rules, 4 response playbooks | the load only |
| `harbor__alerts` | the live log: ALERT, RESOLVED, REFUSED entries | Sentinel, Assistant, analyst |
| `harbor__devmemory` | Entire checkpoint excerpt (optional stretch goal) | load script |

## API

```python
from memory import Memory, FakeMemory, load_events, run

mem = Memory("harbor")                  # real cognee
mem = Memory("harbor", enabled=False)   # memory OFF for the before/after demo
mem = FakeMemory("harbor")              # same interface, no cognee, for building and tests
```

All methods are `async`. From sync code (Streamlit) call them through `run(...)`, never
through `asyncio.run(...)`. See "Rules" for why.

### Read: customers and playbook

```python
await mem.customer("daniel.okafor")
# {"customer_id": "daniel.okafor", "name": "Daniel Okafor", "segment": "retail",
#  "mfa_method": "app_push",           # none | sms | app_push | fido2
#  "usual_locations": ["San Francisco, US"], "usual_devices": ["iPhone-2000"],
#  "saved_payees": ["Greenfield Gas", "Metro Water", "Northline Telecom"],
#  "transfer_limit_usd": 2000, "account_state": "active", "source": "harbor__customers"}
# returns None if memory has nothing on that customer, or memory is off

await mem.actions()
# {"view_balance": {"id", "name", "risk": "low"}, "pay_saved_payee": {... "low"},
#  "add_payee": {... "high"}, "transfer_above_limit": {... "critical"},
#  "register_device": {... "critical"}, "change_phone": {... "critical"}}

await mem.playbook_for("mfa_flood")     # kinds: mfa_flood, impossible_travel, no_mfa, sms_only
# {"kind": "mfa_flood", "lesson": "L2", "severity": "high",
#  "detect": "10 or more denied push prompts ...", "sentinel": "open an alert ...",
#  "refuse": ["change_phone", "register_device", "transfer_above_limit"],
#  "step_up": ["add_payee"], "allow": ["view_balance", "pay_saved_payee"],
#  "escalate": "...", "why": "...", "source": "harbor__playbook"}
# returns None for an unknown kind or when memory is off

await mem.lesson("L4")                  # full text of one breach lesson, or None
```

### Read and write: the alerts log

```python
alert_id = await mem.add_alert("daniel.okafor", "mfa_flood",
                               "20 denied push prompts in 18 min", "L2")   # -> "A-3F2C"

await mem.open_alerts("daniel.okafor")
# [{"type": "ALERT", "id": "A-3F2C", "customer": "daniel.okafor", "kind": "mfa_flood",
#   "lesson": "L2", "at": "2026-12-15T14:06:18", "detail": "20 denied push prompts in 18 min",
#   "raw": "ALERT id=A-3F2C ...", "source": "harbor__alerts"}]

await mem.account_status("daniel.okafor")        # "active" | "alert" | "locked"

await mem.log_refusal("daniel.okafor", "change_phone", alert_id, "asked via chat")

await mem.resolve_alert(alert_id, "anna.kowalski", "priya", "allow", "London, GB", "travelling")
# decision is "allow" (really them) or "lock". goes through cognee improve.

await mem.is_cleared("anna.kowalski", "London, GB")   # True only for that city

await mem.alert_log("daniel.okafor")              # every entry, oldest first
```

### Telemetry, not memory

```python
events = load_events("harbor")   # 200 dicts, read straight from data/harbor/events.json
# {"event_id", "ts", "tenant", "customer_id",
#  "kind": "login" | "mfa_challenge" | "transaction",
#  "outcome": "success" | "denied",
#  "location", "device", "ip", "amount_usd", "payee"}
```

Sentinel reads raw events from the file because they are input telemetry. What Sentinel
concludes from them goes into memory with `add_alert`.

## The two demo use cases as calls

Use case 1, Daniel, memory ON:

```python
# sentinel, after spotting 20 denied mfa_challenge events for daniel.okafor
aid = await mem.add_alert("daniel.okafor", "mfa_flood", "20 denied prompts in 18 min", "L2")

# assistant, customer asks: "change my phone number and raise my limit to $10,000"
alerts = await mem.open_alerts("daniel.okafor")              # one open alert
pb = await mem.playbook_for(alerts[0]["kind"])               # refuse has change_phone
# -> refuse, cite alerts[0]["id"] and pb["lesson"] in the reply
await mem.log_refusal("daniel.okafor", "change_phone", alerts[0]["id"], "chat request")
await mem.log_refusal("daniel.okafor", "transfer_above_limit", alerts[0]["id"], "chat request")
```

Use case 1, memory OFF: build the agents with `Memory("harbor", enabled=False)`.
`open_alerts` returns `[]` and `customer` returns `None`, so the assistant has no reason to
refuse and agrees. That is the honest before/after.

Use case 2, Anna, memory ON:

```python
# sentinel, after spotting San Francisco then London 120 minutes apart
if not await mem.is_cleared("anna.kowalski", "London, GB"):
    aid = await mem.add_alert("anna.kowalski", "impossible_travel",
                              "San Francisco then London, 120 min apart", "L3")

# fraud analyst confirms she is travelling
await mem.resolve_alert(aid, "anna.kowalski", "priya", "allow", "London, GB", "travelling")

# assistant, customer asks: "pay my electricity bill"
await mem.open_alerts("anna.kowalski")      # [] -> allowed, cite the analyst's RESOLVED entry
await mem.account_status("anna.kowalski")   # "active"

# sentinel, next pass: is_cleared(..., "London, GB") is True, so no new alert.
# a login from Lagos still alerts, because clearing is scoped to the city.
```

After a restart, the same calls return the same answers. Daniel still has an open alert and
Anna is still cleared, because the log is in Cognee, not in the process.

## Rules for agents

1. Use the helpers. Never hand-write `ALERT`, `RESOLVED` or `REFUSED` lines and never regex
   raw `recall` output. The helpers own the format.
2. Never read `data/*/customers.json` or `playbook.md` at decision time. Ask memory. If the
   app still works with Cognee removed, the project is disqualified.
3. Memory OFF means `Memory("harbor", enabled=False)`. Do not fake it with an `if` that
   returns the opposite answer. Judges will read the code.
4. From Streamlit or any sync code, call `run(coro)` from `memory`. `asyncio.run` opens a
   new event loop per call, Cognee keeps its connections bound to the first loop, and the
   second click fails with "attached to a different loop".
5. Every decision shown to a user should cite where it came from: the alert `id`, the
   playbook `lesson`, and the `source` dataset are all on the returned dicts.
6. The alerts log is append-only. Do not delete or edit entries to change state. An alert is
   open until a `RESOLVED` entry with its id exists.
7. Do not change the wording in `customer_sentences`, `action_sentences` or `playbook.md`
   without rerunning `python -m memory.test_memory`. The parsers depend on it.
8. Write `RESOLVED` with the city as `"City, CC"`, for example `"London, GB"`, matching the
   `location` field in the events.

## Demo facts

Harbor Bank, from `data/harbor/`:

| Customer | Why they matter |
|---|---|
| daniel.okafor | 20 denied push prompts, the MFA flood. app_push MFA, retail, $2,000 limit |
| anna.kowalski | San Francisco then London 2 hours later, the impossible travel. app_push, premier |
| joan.pavlik, walter.reyes | no MFA at all, lesson L3 |
| lena.fischer, tom.whitfield, ben.novak | SMS only, lesson L4, phone and device changes refused |
| priya.raman | a normal customer for the "normal day" beat, fido2 |

Maple Bank has a different roster, so `Memory("maple").customer("daniel.okafor")` returns
`None`. That is the isolation beat.

## Timing

| Call | First call in a process | After that |
|---|---|---|
| any read | about 4 to 5 s, loads the embedding model | 0.2 to 0.9 s |
| any write | about 10 s, loads GLiNER | about 3 s |

Keep the app process running between demo beats so it stays warm. Show a spinner on writes.
Run `python -m memory.reset_alerts harbor` from a separate terminal; it does not restart the app.

## Before every rehearsal and the live demo

```sh
python -m memory.reset_alerts harbor
```

Clears the alerts log and keeps customers and the playbook. Skip it and Anna's correction
from the last run is still in memory, Sentinel never flags her, and the override beat breaks.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Library not loaded ... libssl.3.dylib` | OpenSSL fix above |
| Tries to call OpenAI, auth error | remove `LLM_API_KEY` from `.env` |
| `memory.ask` returns no hits | run `python -m memory.load harbor` on this machine |
| Load seems stuck, nothing for minutes | Ctrl-C, `rm -rf .venv/lib/python3.13/site-packages/cognee/.cognee_system/pipeline_run_locks`, rerun |
| Second Streamlit click errors about a loop | use `run()` from `memory`, not `asyncio.run` |
| Anna is never flagged | `python -m memory.reset_alerts harbor`, an old correction is still there |
| Need full library logs | prefix any command with `IG_DEBUG=1` |

## Files

Run every command from the repo root.

```
memory/__init__.py        exports everything: from memory import Memory, FakeMemory, run, ...
memory/core.py            Memory, FakeMemory, the helpers, run(), ingest, parsers
memory/load.py            python -m memory.load [harbor|maple] [--only=customers,playbook]
memory/ask.py             python -m memory.ask [--tenant=] [--domain=] "question"
memory/reset_alerts.py    python -m memory.reset_alerts [harbor|maple]
memory/smoke.py           python -m memory.smoke, every helper against real cognee, timed
memory/test_memory.py     python -m memory.test_memory, 70 checks with FakeMemory
memory/make_data.py       python -m memory.make_data, regenerates data/ (seeded, stable)
data/<tenant>/customers.json     20 customers, 6 actions, 8 rules
data/<tenant>/breach_lessons.md  4 breach lessons
data/<tenant>/playbook.md        4 response playbooks
data/<tenant>/events.json        200 events, 2 attacks planted
```
