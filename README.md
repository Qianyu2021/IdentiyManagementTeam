# Identity Guardian

Agents that share one memory to stop account takeovers at a bank. Sentinel watches logins and
writes attacks to memory. The banking Assistant checks memory before every action. A fraud
analyst corrects memory, and every agent follows the correction. Memory is Cognee, it survives
restarts, and each bank's memory is isolated.

Built for Agentic AI Hackathon 2.0, Track 3: Multi-Agent Teams With Shared Memory.

## Layout

```
memory/     shared memory layer: Cognee wrapper, playbook and alerts helpers, scripts
data/       sample data per bank: customers, breach lessons, response playbook, login events
AGENTS.md   rules for coding agents working in this repo
```

## Quickstart

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m memory.test_memory        # 70 checks, no cognee needed
python -m memory.load harbor        # load memory, about 2 minutes on first run
python -m memory.smoke              # every helper against real cognee, prints result=PASS
python -m memory.reset_alerts harbor
```

Full setup, the API, and the two demo use cases are in [memory/README.md](memory/README.md).
