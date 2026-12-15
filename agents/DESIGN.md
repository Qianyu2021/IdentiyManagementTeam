# Agents design: Identity Agent + Risk Agent

Two agents share one Cognee memory per bank (via the `memory` package) and a thin
orchestrator. Deterministic only, no LLM. Read `memory/README.md` and `AGENTS.md` first:
all decision-time facts come from memory helpers, never from `data/*/customers.json` or
`playbook.md`. Raw telemetry (`load_events`) may be read directly. Code style: no em dashes,
lowercase comments. Every memory call is async; all agent methods are async.

```
customer request ("change my phone and raise my limit")
        |
   orchestrator.handle_request(mem, customer_id, text)
        |-- parse_actions(text)                       -> ["change_phone", "transfer_above_limit"]
        |-- IdentityAgent.verify(customer_id, login)  -> IdentityVerdict
        |-- RiskAgent.assess(customer_id)             -> RiskReport
        |-- IdentityAgent.authorize(action, verdict, report) per action -> ActionDecision
        |-- log_refusal(...) for each refused action  (written to memory)
        |-- RiskAgent.check_velocity(customer_id)     -> may open a request_burst alert
        v
   RequestResult

RiskAgent.scan(events) runs independently (the Sentinel pass): detectors over telemetry,
opens alerts in memory. A human analyst resolves alerts with mem.resolve_alert (UI).
```

## Files

```
memory/core.py          + parse_rules(text), MemoryHelpers.rules()   (helper, owned by memory)
agents/__init__.py      exports IdentityAgent, RiskAgent, handle_request, parse_actions, simulate_*
agents/rules.py         eval_condition(cond, ctx) -> bool | None
agents/identity.py      IdentityAgent
agents/risk.py          RiskAgent + detectors (pure functions over event lists)
agents/simulate.py      synthetic attack telemetry for the demo
agents/orchestrator.py  parse_actions, handle_request, latest_login
app.py                  streamlit ui
tests/test_agents.py    pytest, FakeMemory only
```

## Memory addition: `rules()`

Rule sentences in memory look like (see `rule_sentences` in core.py):

`Access rule r1: when customer.account_state is locked, the decision is refuse, because the account is locked, only balance stays readable. This rule comes from breach lesson L2. This rule does not apply to view_balance.`

`parse_rules(text) -> list[dict]` finds every rule in a chunk;
`await mem.rules() -> {rule_id: {"id","when","action","why","lesson","except_for": [...], "source"}}`
(recall `"Access rule"` in domain `playbook`, limit 40). Empty dict when memory is off.
Add checks to `memory/test_memory.py` (8 rules parsed from FakeMemory, r1 except_for ==
["view_balance"], r5 when contains "change_phone or register_device", off -> {}).

## Rule conditions (`agents/rules.py`)

`eval_condition(when, ctx)`; ctx = `{"customer": {...profile, "account_state": live status},
"action": {"id","risk"}, "login": {"location","device"} | None}`.
Split on ` and `; all clauses must hold. Clauses:
- `login.location is not a usual location for the customer` -> login location not in customer usual_locations (False if no login)
- `login.device is not a usual device for the customer` -> same for devices
- `<obj>.<field> is not <value>` -> ctx value != value
- `<obj>.<field> is <v1> or <v2> ...` -> ctx value in values
- anything else -> return None (unknown, rule skipped and reported)

## Shapes

Decision levels, ordered: `allow` < `step_up` < `refuse`. Most restrictive wins.

```python
IdentityVerdict = {
  "customer_id": str, "verified": bool,          # False when memory has no profile
  "profile": dict | None,                        # mem.customer(...)
  "account_state": "active" | "alert" | "locked",# mem.account_status(...)
  "mfa_method": str | None,
  "login": {"location","device"} | None,
  "known_location": bool | None, "known_device": bool | None,
  "notes": [str],
}

Finding = {"kind": str, "severity": "low"|"medium"|"high"|"critical",
           "detail": str, "lesson": str | None, "source": str,   # dataset name or "telemetry"
           "alert_id": str | None}

RiskReport = {
  "customer_id": str, "score": int (0-100), "level": "low"|"medium"|"high"|"critical",
  "findings": [Finding],
  "open_alerts": [alert dicts from mem.open_alerts],
  "constraints": [{"kind","lesson","alert_id"|None,"refuse":[..],"step_up":[..],"allow":[..],"source"}],
  "history": [alert_log entries],                # past ALERT/RESOLVED/REFUSED, the incident history
  "lessons": {lesson_id: text},                   # mem.lesson for every cited lesson
}

ActionDecision = {"action": str, "risk": str | None, "decision": "allow"|"step_up"|"refuse",
                  "reasons": [{"by": "rule"|"playbook", "id": str, "lesson": str|None,
                               "decision": str, "why": str, "source": str,
                               "alert_id": str|None}]}

RequestResult = {"customer_id", "text", "actions": [str], "identity": IdentityVerdict,
                 "risk": RiskReport, "decisions": [ActionDecision],
                 "overall": "allow"|"step_up"|"refuse"|"none", "new_alerts": [str], "reply": str}
```

## Risk Agent (`agents/risk.py`)

`RiskAgent(mem)`.

Pure detectors (take a list of event dicts, return Finding-like dicts with `customer_id`):
| kind | rule | lesson | severity |
|---|---|---|---|
| mfa_flood | >= 10 `mfa_challenge` `denied` for one customer within 30 min | L2 | high |
| impossible_travel | two consecutive successful logins, different `location`, < 3 h apart; detail "A then B, N min apart"; carries `city` = new location | L3 | medium |
| brute_force | >= 5 `login` `denied` for one customer within 15 min (repeated wrong passwords) | L1 | high |
| password_spray | one `ip` with `login` `denied` against >= 3 distinct customers within 15 min (one finding per targeted customer) | L1 | high |

`await scan(events) -> list[Finding]` runs all detectors; for each finding opens an alert with
`mem.add_alert(customer, kind, detail, lesson)` unless an open alert of the same kind already
exists for that customer, or (impossible_travel) `await mem.is_cleared(customer, city)`.
Returned findings carry the alert_id (new or existing) and a `status`: "opened" | "already_open" | "cleared".

`await check_velocity(customer_id, window_min=10, threshold=3)` -> alert_id | None: counts
REFUSED entries for that customer in `mem.alert_log` within the window (by `at`); at or above
threshold and no open `request_burst` alert -> `add_alert(customer, "request_burst",
"N refused requests in M min", "L2")`.

`await assess(customer_id) -> RiskReport`:
- open alerts -> finding each (severity from `playbook_for(kind)["severity"]`, else "high"), and
  a constraint from `playbook_for(kind)` if one exists
- posture from `mem.customer`: mfa_method none -> `playbook_for("no_mfa")`, sms -> `playbook_for("sms_only")`,
  finding (medium) + constraint (alert_id None)
- history = `mem.alert_log(customer_id)`; past RESOLVED decision=lock -> finding (high);
  REFUSED entries count -> finding (low) if any
- score: high 40, critical 60, medium 20, low 5 per finding, capped 100. level: >=60 critical,
  >=40 high, >=20 medium, else low
- lessons: `mem.lesson(id)` for every lesson cited (skip None)

## Identity Agent (`agents/identity.py`)

`IdentityAgent(mem)`.
`await verify(customer_id, login=None) -> IdentityVerdict` using `mem.customer`, `mem.account_status`.
Unknown customer -> verified False, note "no profile in memory, nothing to check against".

`await authorize(action_id, verdict, report) -> ActionDecision`:
1. `actions = await mem.actions()` (cache per agent); risk = actions.get(action_id, {}).get("risk")
2. for every rule in `await mem.rules()` (cache): skip if action in except_for; evaluate `when`
   with ctx; True -> reason (by "rule").
3. for every constraint in report: action in refuse -> refuse reason; in step_up -> step_up
   reason (by "playbook", id = kind, alert_id from constraint).
4. decision = most restrictive reason, allow when none.
Memory off: everything comes back empty, so it allows. That is the intended honest
before/after demo, do not special-case `mem.enabled`.

## Orchestrator (`agents/orchestrator.py`)

`parse_actions(text) -> list[str]` keyword matching, case-insensitive, order of first match,
deduped: balance -> view_balance; "phone number"/"change my phone"/"new number" -> change_phone;
"new device"/"register"/"add device"/"new phone" (when not "phone number") -> register_device;
"limit" or "transfer" -> transfer_above_limit; "new payee"/"add payee"/"add a payee" -> add_payee;
"pay"/"bill" (and not add payee) -> pay_saved_payee.

`latest_login(events, customer_id)` -> {"location","device"} from the last successful login, or None.

`await handle_request(mem, customer_id, text, events=None, actions=None) -> RequestResult`
(flow above; `actions` overrides parsing). reply: one plain sentence per action citing the
alert id / lesson / rule id, e.g. "change_phone: refused, open alert A-3F2C (mfa_flood, lesson L2)."
Refused actions are written with `mem.log_refusal(customer, action, alert_id or "none", "request: <text>")`.
overall = most restrictive decision, "none" if no actions parsed.

## Simulation (`agents/simulate.py`)

Synthetic telemetry the UI injects for the demo (events are telemetry, not memory):
- `brute_force_events(customer_id, n=8, start=None)` denied logins 1 min apart, same ip, an unusual city.
- `password_spray_events(customer_ids, ip="198.51.100.66", start=None)` one denied login per customer, 1 min apart.
Event dicts match `data/harbor/events.json` fields; event_id prefix "SIM-". Default start
"2026-12-15T22:00:00".

## Demo beats (harbor)
1. Risk scan of `load_events("harbor")` -> mfa_flood for daniel.okafor, impossible_travel for anna.kowalski.
2. daniel.okafor: "change my phone number and raise my limit to $10,000" -> both refused, cite alert + L2.
3. Same request 3 times -> request_burst alert opened by the Risk Agent (velocity).
4. Analyst clears anna.kowalski for "London, GB" -> "pay my electricity bill" no longer blocked by the alert.
5. Simulate brute force on walter.reyes (no mfa) -> brute_force alert, L1.
6. Memory OFF -> agent agrees to everything. That is the before/after.
