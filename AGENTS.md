# Instructions for coding agents

This repo is Identity Guardian, a hackathon project: a Sentinel agent and a banking
Assistant agent share one Cognee memory per bank, and a human fraud analyst corrects it.

Before writing any code that reads or writes memory, read `memory/README.md` in full. It is
the contract for the memory layer: setup, the API with return shapes, the exact calls for
both demo use cases, and the rules below in more detail.

Hard rules:

1. Import from the `memory` package (`from memory import Memory, run`) and use its helpers (`customer`, `actions`, `playbook_for`,
   `add_alert`, `open_alerts`, `log_refusal`, `resolve_alert`, `is_cleared`,
   `account_status`). Do not call cognee directly and do not hand-write alert strings.
2. Never read `data/*/customers.json` or `data/*/playbook.md` at decision time. All facts
   come from memory. The project is disqualified if it works the same with Cognee removed.
3. The memory-off demo toggle is `Memory("harbor", enabled=False)`. Never fake it.
4. From Streamlit or other sync code, call memory through `run(coro)` from `memory`,
   never `asyncio.run`.
5. Do not edit the parsers in `memory/core.py` or the wording in `data/*/playbook.md` without running
   `python -m memory.test_memory` afterwards. It must print `all checks passed`.
6. Build and test against `FakeMemory("harbor")` while developing. It has the same
   interface and needs no Cognee.
7. Do not add an `LLM_API_KEY` to `.env`. The memory layer runs keyless on purpose.
8. Code style for this repo: no em dashes, lowercase comments.
