"""
shared memory for identity guardian. one cognee graph per bank, split into domains.

  <tenant>__customers   who each customer is, and the action catalogue
  <tenant>__playbook    breach lessons, access rules, and what to do per attack type
  <tenant>__alerts      the live list: ALERT, RESOLVED and REFUSED entries the agents write
  <tenant>__devmemory   the entire checkpoint excerpt (stretch goal, optional)

every fact goes in as one short sentence. dumping raw json gives cognee nothing to link
and gives the agents nothing they can parse back out.

import this from the agents:
    from memory import Memory, FakeMemory, load_events

    mem = Memory("harbor")
    await mem.add_alert("daniel.okafor", "mfa_flood", "20 denied prompts in 18 min", "L2")
    alerts = await mem.open_alerts("daniel.okafor")
    steps = await mem.playbook_for("mfa_flood")

see memory/README.md for every helper.
"""
import asyncio
import datetime
import json
import logging
import os
import pathlib
import re
import secrets
import sys
import threading
import time
import warnings

# ------------------------------------------------------------------ quiet mode
# cognee, gliner, transformers and torch are chatty. this keeps their output to nothing
# unless something is actually broken, so the terminal reads like a service log.
# set IG_DEBUG=1 to see everything again. must run before cognee is first imported.
if not os.environ.get("IG_DEBUG"):
    os.environ.setdefault("LOG_LEVEL", "CRITICAL")
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    os.environ.setdefault("TELEMETRY_DISABLED", "1")
    warnings.filterwarnings("ignore")


def get_logger(component):
    """one log format for every script: time, level, component, message"""
    root = logging.getLogger("guardian")
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(
            "%(asctime)s  %(levelname)-5s  %(name)-17s %(message)s", "%H:%M:%S"))
        root.addHandler(handler)
        root.setLevel(logging.DEBUG if os.environ.get("IG_DEBUG") else logging.INFO)
        root.propagate = False   # cognee reconfigures the root logger, stay out of its way
    return logging.getLogger(f"guardian.{component}")


log = get_logger("memory")


def display_text(text, width=150):
    """a recalled chunk as one clean line: drops the [dataset] label header, folds whitespace"""
    lines = text.strip().splitlines()
    if lines and lines[0].startswith("["):
        lines = lines[1:]
    flat = " ".join(" ".join(lines).split())
    return flat if len(flat) <= width else flat[: width - 3] + "..."

ROOT = pathlib.Path(__file__).resolve().parents[1]   # repo root, where data/ lives
DOMAINS = ("customers", "playbook", "alerts", "devmemory")
TENANTS = ("harbor", "maple")


def dataset_for(tenant, domain):
    assert domain in DOMAINS, f"unknown domain {domain}"
    return f"{tenant}__{domain}"


# ---------------------------------------------------------------- source files
def load_bank(tenant):
    return json.loads((ROOT / "data" / tenant / "customers.json").read_text())


def load_events(tenant):
    return json.loads((ROOT / "data" / tenant / "events.json").read_text())


def load_lessons(tenant):
    return (ROOT / "data" / tenant / "breach_lessons.md").read_text()


# ------------------------------------------------------- source to sentences
def customer_sentences(bank):
    out = []
    for c in bank["customers"]:
        out.append(
            f"Customer {c['customer_id']} is {c['name']}, a {c['segment']} customer of "
            f"{bank['bank']}. Their mfa method is {c['mfa_method']}. "
            f"Their usual locations are {'; '.join(c['usual_locations'])}. "
            f"Their usual devices are {'; '.join(c['usual_devices'])}. "
            f"Their saved payees are {'; '.join(c['saved_payees'])}. "
            f"Their transfer limit is {c['transfer_limit_usd']} dollars. "
            f"Their account state is {c['account_state']}."
            + (f" WARNING: {c['customer_id']} has no second factor enrolled."
               if c["mfa_method"] == "none" else "")
            + (f" WARNING: {c['customer_id']} has sms as their only second factor."
               if c["mfa_method"] == "sms" else "")
        )
    return out


def action_sentences(bank):
    return [
        f"Action {a['id']} ({a['name']}) is a {a['risk']} risk action that a customer can "
        f"ask the banking assistant to carry out."
        for a in bank["actions"]
    ]


def rule_sentences(bank):
    out = []
    for r in bank["rules"]:
        extra = (f" This rule does not apply to {', '.join(r['except_for'])}."
                 if r["except_for"] else "")
        out.append(
            f"Access rule {r['id']}: when {r['when']}, the decision is {r['action']}, "
            f"because {r['why']}. This rule comes from breach lesson {r['lesson']}.{extra}"
        )
    return out


def load_playbook(tenant):
    return (ROOT / "data" / tenant / "playbook.md").read_text()


def playbook_blocks(tenant):
    """one block per attack type, each starting with its PLAYBOOK line"""
    blocks = [b.strip() for b in load_playbook(tenant).split("\n## ") if b.strip()]
    return [b for b in blocks if b.startswith("PLAYBOOK ")]


def lesson_blocks(tenant):
    """one block per lesson. the file preamble is skipped, it is formatting notes."""
    text = load_lessons(tenant)
    blocks = [b.strip() for b in text.split("\n## ") if b.strip()]
    return ["## " + b for b in blocks if b.startswith("Lesson L")]


# ------------------------------------------------------------- entry formats
# the alerts dataset is an append-only log. nothing is ever edited: an alert counts as
# open until a RESOLVED entry with the same id exists. every entry is one line with
# fixed key=value fields so any agent can parse it back out.
#
#   ALERT id=A-3F2C customer=daniel.okafor kind=mfa_flood lesson=L2 at=... | detail
#   RESOLVED id=A-3F2C customer=anna.kowalski decision=allow city="London, GB" analyst=priya at=... | note
#   REFUSED customer=daniel.okafor action=change_phone alert=A-3F2C at=... | note
#   ATTEMPT customer=daniel.okafor alert=A-3F2C n=12 at=... | note   (live count of denied prompts)
#   INTEL id=I-7A1B customer=* city="Lagos, NG" action=block source=google_advisory at=... | note
#                                                         (outside threat intel, applies to everyone)

ALERT_RE = re.compile(
    r"ALERT id=(?P<id>\S+) customer=(?P<customer>\S+) kind=(?P<kind>\S+) "
    r"lesson=(?P<lesson>\S+) at=(?P<at>\S+)(?: \| (?P<detail>[^\n]*))?")
RESOLVED_RE = re.compile(
    r'RESOLVED id=(?P<id>\S+) customer=(?P<customer>\S+) decision=(?P<decision>\S+) '
    r'city="(?P<city>[^"]*)" analyst=(?P<analyst>\S+) at=(?P<at>\S+)(?: \| (?P<note>[^\n]*))?')
REFUSED_RE = re.compile(
    r"REFUSED customer=(?P<customer>\S+) action=(?P<action>\S+) alert=(?P<alert>\S+) "
    r"at=(?P<at>\S+)(?: \| (?P<note>[^\n]*))?")

ATTEMPT_RE = re.compile(
    r"ATTEMPT customer=(?P<customer>\S+) alert=(?P<alert>\S+) n=(?P<n>\d+) "
    r"at=(?P<at>\S+)(?: \| (?P<note>[^\n]*))?")

INTEL_RE = re.compile(
    r'INTEL id=(?P<id>\S+) customer=(?P<customer>\S+) city="(?P<city>[^"]*)" action=(?P<action>\S+) '
    r"source=(?P<feed>\S+) at=(?P<at>\S+)(?: \| (?P<note>[^\n]*))?")


def _now():
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def _new_id(prefix="A"):
    return f"{prefix}-{secrets.token_hex(2).upper()}"


def _field(text, pattern):
    m = re.search(pattern, text, re.I)
    return m.group(1).strip() if m else None


def _semi(value):
    return [x.strip() for x in value.split(";")] if value else []


def _comma(value):
    return [x.strip() for x in value.split(",") if x.strip()] if value else []


def parse_customer(customer_id, text):
    m = re.search(rf"Customer {re.escape(customer_id)} is ([^,]+), a (\w+) customer", text)
    if not m:
        return None
    limit = _field(text, r"transfer limit is (\d+) dollars")
    return {
        "customer_id": customer_id,
        "name": m.group(1).strip(),
        "segment": m.group(2),
        "mfa_method": _field(text, r"mfa method is (\w+)"),
        "usual_locations": _semi(_field(text, r"usual locations are ([^.]+)\.")),
        "usual_devices": _semi(_field(text, r"usual devices are ([^.]+)\.")),
        "saved_payees": _semi(_field(text, r"saved payees are ([^.]+)\.")),
        "transfer_limit_usd": int(limit) if limit else None,
        "account_state": _field(text, r"account state is (\w+)"),
    }


def parse_playbook(text):
    m = re.search(r"PLAYBOOK kind=(\S+) lesson=(\S+) severity=(\S+)", text)
    if not m:
        return None

    def line(name):
        m = re.search(rf"^{name}: (.+)$", text, re.M)
        return m.group(1).strip() if m else None

    return {
        "kind": m.group(1), "lesson": m.group(2), "severity": m.group(3),
        "detect": line("Detect"), "sentinel": line("Sentinel"),
        "refuse": _comma(line("Assistant refuses")),
        "step_up": _comma(line("Assistant steps up")),
        "allow": _comma(line("Assistant allows")),
        "escalate": line("Escalate"), "why": line("Why"),
    }


RULE_RE = re.compile(
    r"Access rule (\w+): when (.+?), the decision is (\w+), because (.+?)\. "
    r"This rule comes from breach lesson (\w+)\.(?: This rule does not apply to ([^.]+)\.)?")


def parse_rules(text):
    """every access rule inside one recalled chunk"""
    return [{"id": m.group(1), "when": m.group(2), "action": m.group(3), "why": m.group(4),
             "lesson": m.group(5), "except_for": _comma(m.group(6))}
            for m in RULE_RE.finditer(text)]


def parse_log(text):
    """every ALERT, RESOLVED, REFUSED and ATTEMPT entry inside one recalled chunk"""
    out = []
    for kind, rx in (("ALERT", ALERT_RE), ("RESOLVED", RESOLVED_RE), ("REFUSED", REFUSED_RE),
                     ("ATTEMPT", ATTEMPT_RE), ("INTEL", INTEL_RE)):
        for m in rx.finditer(text):
            e = {k: (v or "").strip() for k, v in m.groupdict().items()}
            e["type"] = kind
            e["raw"] = m.group(0).strip()
            out.append(e)
    return out


class MemoryHelpers:
    """the six calls the agents should use instead of raw remember and recall.
    shared by Memory and FakeMemory, so code written against one runs on the other."""

    # ---- customers ----
    async def customer(self, customer_id):
        """parsed profile dict, or None if memory has nothing on them"""
        hits = await self.recall(f"Customer {customer_id} profile", domains=["customers"], limit=40)
        for h in hits:
            c = parse_customer(customer_id, h["text"])
            if c:
                c["source"] = h["dataset"]
                return c
        return None

    async def actions(self):
        """the action catalogue: {action_id: {name, risk}}"""
        hits = await self.recall("Action risk the banking assistant can carry out",
                                 domains=["customers"], limit=40)
        out = {}
        for h in hits:
            for m in re.finditer(r"Action (\w+) \(([^)]+)\) is a (\w+) risk action", h["text"]):
                out[m.group(1)] = {"id": m.group(1), "name": m.group(2), "risk": m.group(3)}
        return out

    # ---- playbook ----
    async def playbook_for(self, kind):
        """response steps for one attack type: mfa_flood, impossible_travel, no_mfa, sms_only"""
        hits = await self.recall(f"PLAYBOOK kind={kind}", domains=["playbook"], limit=40)
        for h in hits:
            if f"PLAYBOOK kind={kind} " in h["text"]:
                pb = parse_playbook(h["text"][h["text"].index(f"PLAYBOOK kind={kind} "):])
                if pb:
                    pb["source"] = h["dataset"]
                    return pb
        return None

    async def rules(self):
        """the access rules: {rule_id: {id, when, action, why, lesson, except_for, source}}"""
        hits = await self.recall("Access rule", domains=["playbook"], limit=40)
        out = {}
        for h in hits:
            for r in parse_rules(h["text"]):
                r["source"] = h["dataset"]
                out[r["id"]] = r
        return out

    async def lesson(self, lesson_id):
        """the full text of one breach lesson, e.g. "L2" """
        hits = await self.recall(f"Lesson {lesson_id}", domains=["playbook"], limit=40)
        for h in hits:
            if f"Lesson {lesson_id}:" in h["text"]:
                return h["text"][h["text"].index(f"Lesson {lesson_id}:"):]
        return None

    # ---- alerts log ----
    async def alert_log(self, customer_id=None):
        """every entry for one customer (or everyone), oldest first"""
        q = f"customer={customer_id}" if customer_id else "ALERT RESOLVED REFUSED ATTEMPT INTEL"
        hits = await self.recall(q, domains=["alerts"], limit=100)
        seen, out = set(), []
        for h in hits:
            for e in parse_log(h["text"]):
                if e["raw"] in seen:
                    continue
                if customer_id and e["customer"] != customer_id:
                    continue
                seen.add(e["raw"])
                e["source"] = h["dataset"]
                out.append(e)
        return sorted(out, key=lambda e: e["at"])

    async def open_alerts(self, customer_id):
        log = await self.alert_log(customer_id)
        resolved = {e["id"] for e in log if e["type"] == "RESOLVED"}
        return [e for e in log if e["type"] == "ALERT" and e["id"] not in resolved]

    async def add_alert(self, customer_id, kind, detail, lesson):
        """sentinel writes an attack. returns the alert id other agents will cite."""
        alert_id = _new_id("A")
        await self.remember(
            f"ALERT id={alert_id} customer={customer_id} kind={kind} lesson={lesson} "
            f"at={_now()} | {detail}", "alerts", label="alert")
        return alert_id

    async def resolve_alert(self, alert_id, customer_id, analyst, decision="allow",
                            city="", note=""):
        """the fraud analyst's call. decision is allow (really them) or lock.
        goes through improve, so cognee also runs its feedback loop over the alerts."""
        assert decision in ("allow", "lock"), decision
        entry = (f'RESOLVED id={alert_id} customer={customer_id} decision={decision} '
                 f'city="{city}" analyst={analyst} at={_now()} | {note}')
        await self.improve(entry, label="analyst_correction")
        return entry

    async def log_refusal(self, customer_id, action, alert_id="none", note=""):
        """the assistant writes back what it refused, so sentinel sees the attempt"""
        await self.remember(
            f"REFUSED customer={customer_id} action={action} alert={alert_id} "
            f"at={_now()} | {note}", "alerts", label="refusal")

    async def log_attempt(self, customer_id, alert_id, n, note=""):
        """sentinel counts a live sign-in attempt. n is the running total of denied prompts,
        so the next agent that reads memory sees "tried 12 times", not a stale 10."""
        await self.remember(
            f"ATTEMPT customer={customer_id} alert={alert_id or 'none'} n={int(n)} "
            f"at={_now()} | {note}", "alerts", label="attempt")

    async def attempt_count(self, customer_id):
        """highest running total logged for this customer, 0 if none"""
        log = await self.alert_log(customer_id)
        return max([int(e["n"]) for e in log if e["type"] == "ATTEMPT"] or [0])

    async def add_intel(self, city, source, note, action="block"):
        """outside threat intel, e.g. a scam advisory naming a city. written live, and every
        agent that recalls intel_for(city) acts on it from the next request on."""
        intel_id = _new_id("I")
        city = city.strip()
        source = re.sub(r"\s+", "_", source.strip()) or "analyst"
        note = " ".join(note.split())
        await self.remember(
            f'INTEL id={intel_id} customer=* city="{city}" action={action} source={source} '
            f"at={_now()} | {note}", "alerts", label="threat_intel")
        return intel_id

    async def intel_for(self, city):
        """threat intel entries that name this city (matched on the city name, not country)"""
        want = (city or "").split(",")[0].strip().lower()
        if not want:
            return []
        hits = await self.recall(f'INTEL city="{city}" threat intel advisory', domains=["alerts"], limit=50)
        out, seen = [], set()
        for h in hits:
            for e in parse_log(h["text"]):
                if (e["type"] == "INTEL" and e["raw"] not in seen
                        and e["city"].split(",")[0].strip().lower() == want):
                    seen.add(e["raw"])
                    e["source"] = h["dataset"]
                    out.append(e)
        return sorted(out, key=lambda e: e["at"])

    async def is_cleared(self, customer_id, city):
        """has an analyst confirmed this customer from this city? scoped to the city on
        purpose: clearing anna for london must not stop an alert from lagos."""
        want = city.split(",")[0].strip().lower()
        for e in await self.alert_log(customer_id):
            if (e["type"] == "RESOLVED" and e["decision"] == "allow"
                    and e["city"].split(",")[0].strip().lower() == want):
                return True
        return False

    async def account_status(self, customer_id):
        """locked if an analyst locked it, alert if anything is open, else active"""
        log = await self.alert_log(customer_id)
        if any(e["type"] == "RESOLVED" and e["decision"] == "lock" for e in log):
            return "locked"
        resolved = {e["id"] for e in log if e["type"] == "RESOLVED"}
        if any(e["type"] == "ALERT" and e["id"] not in resolved for e in log):
            return "alert"
        return "active"


# ------------------------------------------------------------- cognee plumbing
# pinned to cognee 1.6.13:
#   remember(data, dataset_name, *, self_improvement=True, ...)   data can be a list
#   recall(query_text, query_type=None, *, datasets=[...], top_k=15, ...)
#   improve(dataset, ...)
#   forget(*, dataset=...)
# with no llm key cognee extracts the graph locally with gliner, so recall reads the
# stored chunks back (no llm needed). completion style answers only run with a key.


def _has_llm_key():
    key = os.environ.get("LLM_API_KEY", "")
    return bool(key) and not key.startswith("sk-...")


def _query_type(mode):
    from cognee.modules.search.types import SearchType
    if mode == "insight" and _has_llm_key():
        return SearchType.HYBRID_COMPLETION
    return SearchType.CHUNKS


def _as_text(result):
    for attr in ("text", "content"):
        val = getattr(result, attr, None)
        if isinstance(val, str) and val:
            return val
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for key in ("text", "content", "answer", "description", "name"):
            if isinstance(result.get(key), str):
                return result[key]
        return json.dumps(result, default=str)[:1500]
    return str(result)[:1500]


class Memory(MemoryHelpers):
    """cognee facade. mode "facts" returns stored sentences the agents parse.
    mode "insight" returns a written answer when an llm key is set, else the same facts."""

    backend = "cognee"

    def __init__(self, tenant, enabled=True):
        assert tenant in TENANTS, f"unknown tenant {tenant}"
        self.tenant = tenant
        # the before/after toggle. off means no reads and no writes at all, so the agents
        # genuinely know nothing. never fake it with an if that returns the opposite answer.
        self.enabled = enabled
        self.last_recall = []
        self.last_marker = None   # cognee's own notes, e.g. memory still warming up

    async def remember(self, text, domain, label=""):
        """store one fact, or a list of facts in a single call"""
        if not self.enabled:
            return None
        import cognee
        dataset = dataset_for(self.tenant, domain)
        items = text if isinstance(text, list) else [text]
        body = [f"[{dataset}] {label}\n{t}".strip() for t in items]
        await cognee.remember(body if len(body) > 1 else body[0], dataset,
                              self_improvement=False)
        return dataset

    async def recall(self, question, domains=None, limit=8, mode="facts"):
        if not self.enabled:
            self.last_recall = []
            return []
        import cognee
        hits = []
        for domain in list(domains or DOMAINS):
            dataset = dataset_for(self.tenant, domain)
            try:
                out = await cognee.recall(question, _query_type(mode),
                                          datasets=[dataset], top_k=limit)
            except Exception as exc:
                # a dataset that was never written is normal, e.g. maple state
                log.debug("recall %s skipped: %s", dataset, type(exc).__name__)
                continue
            for r in out or []:
                if getattr(r, "source", None) == "system":
                    self.last_marker = getattr(r, "text", str(r))
                    continue
                hits.append({"dataset": dataset, "domain": domain, "text": _as_text(r)})
        self.last_recall = hits
        return hits

    async def improve(self, correction, label="analyst_correction"):
        """write the analyst correction, then run cognee's improve loop over the alerts"""
        if not self.enabled:
            return
        import cognee
        await self.remember(correction, "alerts", label)
        try:
            await cognee.improve(dataset_for(self.tenant, "alerts"))
        except Exception as exc:
            # improve may want an llm for some stages, the correction is stored either way
            log.debug("improve skipped: %s: %s", type(exc).__name__, exc)

    async def forget(self, domain):
        import cognee
        await cognee.forget(dataset=dataset_for(self.tenant, domain))


class FakeMemory(MemoryHelpers):
    """same interface, no cognee. use it to build and test agents and ui while the real
    load is still running. never use it in the demo, the whole point is the real graph."""

    backend = "fake"

    def __init__(self, tenant="harbor", alert_lines=(), enabled=True):
        self.tenant = tenant
        self.enabled = enabled
        bank = load_bank(tenant)
        self.store = {
            "customers": customer_sentences(bank) + action_sentences(bank),
            "playbook": lesson_blocks(tenant) + rule_sentences(bank) + playbook_blocks(tenant),
            "alerts": list(alert_lines),
            "devmemory": [],
        }
        self.last_recall = []

    async def remember(self, text, domain, label=""):
        if not self.enabled:
            return None
        self.store[domain].extend(text if isinstance(text, list) else [text])
        return dataset_for(self.tenant, domain)

    async def recall(self, question, domains=None, limit=8, mode="facts"):
        if not self.enabled:
            self.last_recall = []
            return []
        hits = [{"dataset": dataset_for(self.tenant, d), "domain": d, "text": t}
                for d in list(domains or DOMAINS) for t in self.store[d]][:200]
        self.last_recall = hits
        return hits

    async def improve(self, correction, label="analyst_correction"):
        await self.remember(correction, "alerts", label)

    async def forget(self, domain):
        self.store[domain] = []


# ------------------------------------------------------------------- ingest
async def ingest(tenant, verbose=True, only=None):
    """load the sources into cognee. each group is one remember call holding a list,
    and every item in the list is still stored as its own short fact."""
    mem = Memory(tenant)
    bank = load_bank(tenant)

    groups = [
        ("customers", customer_sentences(bank), f"{bank['bank']} customer profile"),
        ("customers", action_sentences(bank), f"{bank['bank']} action catalogue"),
        ("playbook", lesson_blocks(tenant), "breach lesson"),
        ("playbook", rule_sentences(bank), f"{bank['bank']} access rule"),
        ("playbook", playbook_blocks(tenant), "response playbook"),
    ]
    started = time.time()
    total = 0
    for domain, items, label in groups:
        if only and domain not in only:
            continue
        t = time.time()
        await mem.remember(items, domain, label=label)
        total += len(items)
        if verbose:
            log.info("%-7s %-24s %-30s %3d facts  %5.1fs",
                     tenant, dataset_for(tenant, domain), label, len(items), time.time() - t)
    if verbose:
        log.info("%-7s load complete, %d facts persisted in %.1fs",
                 tenant, total, time.time() - started)
    return mem


async def ingest_all(tenants=TENANTS, only=None):
    for t in tenants:
        await ingest(t, only=only)


# ------------------------------------------------------------------ helpers
def cite(hits, n=3):
    seen, out = set(), []
    for h in hits[:n]:
        if h["dataset"] not in seen:
            seen.add(h["dataset"])
            out.append(h["dataset"])
    return ", ".join(out) or "no memory hit"


_loop = None
_loop_lock = threading.Lock()


def run(coro):
    """run a memory coroutine from sync code, e.g. a streamlit button.

    do not use asyncio.run in the ui. it opens a new event loop per call, and cognee keeps
    its database connections bound to the first loop it ran on, so the second click fails.
    this keeps one loop alive in a background thread for the whole process.
    """
    global _loop
    with _loop_lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="guardian-loop").start()
    return asyncio.run_coroutine_threadsafe(coro, _loop).result()
