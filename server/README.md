# Demo server

One FastAPI process that owns the shared memory and serves both demo screens.

```sh
python -m server        # from the repo root, port 8000
```

| URL | What it is |
|---|---|
| `/bank/` | the bank sign-in site from `frontend/` |
| `/console` | security console: live log of what each agent did, analyst review cards, risk panel, memory switch, reset |

## API

| Method | Path | Used by | Does |
|---|---|---|---|
| POST | `/api/login` | bank site | runs the login agent, returns `{attempt_id, status, reason, alert_id, lesson}` |
| GET | `/api/login/{attempt_id}` | bank site | the attempt's current status, polled while a human reviews |
| GET | `/api/events?since=n` | console | log lines after `n` |
| GET | `/api/reviews` | console | sign-ins waiting for an analyst |
| POST | `/api/reviews/{attempt_id}` | console | `{"decision": "allow" or "lock"}`, writes `resolve_alert` to memory |
| POST | `/api/memory` | console | `{"enabled": false}` switches memory off for the before/after |
| POST | `/api/risk/scan` | console | starts a Risk Agent scan in the background, 409 if one is running |
| GET | `/api/risk` | console | scan progress and the flagged customers, highest risk first |
| POST | `/api/risk/alerts/{alert_id}` | console | `{"customer_id", "decision": "allow" or "lock"}`, writes `resolve_alert`, reassesses the customer |
| GET | `/api/state` | console | tenant, memory on or off, warm |
| POST | `/api/reset` | console | clears the alerts log and the session, keeps customers and playbook |

`status` is `allowed`, `blocked`, `review` or `locked`.

## What happens on a sign-in

1. The login agent recalls the customer, open alerts and analyst corrections from memory.
2. It counts denied MFA prompts in the replayed telemetry at the demo clock, 11:20.
3. It decides allow, push back or block. An MFA flood or an open attack alert always blocks.
4. On a flood it writes an `mfa_flood` alert. On a first sign-in from a new city it writes an
   `impossible_travel` alert and the attempt waits on the console for an analyst.
5. The analyst's choice goes to memory through `resolve_alert`, so it survives a restart.

Every step shows on the console and in the terminal.

## Timing

The server warms memory up on start, which takes about 15 seconds; the console says
"Memory ready" when it is done. After that a sign-in takes 1 to 4 seconds, longer when it
writes an alert.

## Risk panel

Run risk scan on the console asks the Risk Agent to scan `data/harbor/events.json`. It opens
an alert in memory for each new attack, then writes a risk report for every customer in the
telemetry. Every step goes to the live log, and each flagged customer gets a card with their
score, findings and open alerts. Clearing or locking an alert from a card goes to memory
through `resolve_alert`, and the Risk Agent reassesses that customer. A cleared city stays
cleared on the next scan.

A scan takes about 45 seconds on real cognee, mostly the 18 risk reports. Cards appear as
each report finishes. Customers with no telemetry, such as joan.pavlik and walter.reyes, are
not on the panel.
