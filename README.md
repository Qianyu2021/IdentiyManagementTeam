# Identity Guardian

Agents that share one memory to stop account takeovers at a bank. Sentinel watches logins and
writes attacks to memory. The banking Assistant checks memory before every action. A fraud
analyst corrects memory, and every agent follows the correction. Memory is Cognee, it survives
restarts, and each bank's memory is isolated.

Built for Agentic AI Hackathon 2.0, Track 3: Multi-Agent Teams With Shared Memory.

## Layout

```
server/     demo server: owns memory, serves the bank site and the security console
frontend/   Harbor Bank sign-in site, what Daniel and Anna see
memory/     shared memory layer: Cognee wrapper, playbook and alerts helpers, scripts
agents/     Identity Agent, Risk Agent and the orchestrator (design in agents/DESIGN.md)
app.py      Streamlit demo
tests/      agent tests, run against FakeMemory
data/       sample data per bank: customers, breach lessons, response playbook, login events
AGENTS.md   rules for coding agents working in this repo
```

## Run the demo

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m memory.load harbor        # once per machine, about 2 minutes
python -m server                    # then open the two pages below
```

| Page | What it is |
|---|---|
| http://localhost:8000/bank/ | Harbor Bank sign-in, what the customer sees. Demo button bottom right |
| http://localhost:8000/console | security console: live agent log, analyst review, memory switch, reset |

Put them side by side. Click Reset demo on the console before each run.

The server is the only process that opens memory while it runs. Stop it before running any
`python -m memory.*` script, or use the console's Reset demo button instead of
`memory.reset_alerts`.

No OpenAI key is needed. With `OPENAI_API_KEY` in `.env` the login agent asks the model and
the known facts still override it; without one it applies the same rules directly.

To try the server without cognee: `IG_FAKE_MEMORY=1 python -m server`. Never for the demo.

Full memory setup, the API, and the two demo use cases are in [memory/README.md](memory/README.md).
The bank site and the two endpoints it needs from the backend are in [frontend/README.md](frontend/README.md).

## Agents

Two agents work through the shared Cognee memory. They are deterministic and need no LLM key.

- **Risk Agent** (`agents/risk.py`) scans login telemetry for MFA push floods, impossible
  travel, brute-force password guessing and password spraying. It opens an alert in memory
  for each attack, skipping alerts already open and cities an analyst has cleared. It also
  watches request velocity: repeated refused requests open a `request_burst` alert. For any
  customer it builds a risk report: open alerts, MFA posture, past incidents from the alerts
  log, the matching playbooks, and the breach lessons behind them.
- **Identity Agent** (`agents/identity.py`) handles a customer's request. It verifies the
  customer against their profile in memory, then decides allow, step-up or refuse for each
  action. It applies the access rules recalled from memory and the playbook constraints in
  the risk report. The most restrictive reason wins, and every reason cites a rule, an alert
  id and a lesson.
- **Orchestrator** (`agents/orchestrator.py`) parses the request into actions and runs both
  agents. It writes refusals back to memory and asks the Risk Agent to check velocity.

```sh
python -m pytest tests -q           # agent tests, FakeMemory, no cognee needed
streamlit run app.py                # demo; run python -m memory.load harbor first
```
