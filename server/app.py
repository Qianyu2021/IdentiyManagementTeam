"""
demo server. one process owns the shared memory, so nothing else should open cognee while
this runs. it serves:

  /bank           the harbor bank sign-in site (frontend/)
  /console        the security console: live agent log, analyst review, risk panel, memory switch
  /api/...        what both pages call

run from the repo root:  python -m server
"""
import itertools
import os
import pathlib
import re
import threading
import time
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agents.login_agent import DEMO_NOW, decide_login, reset_live, save_attempt, save_decision
from agents.risk import RiskAgent
from memory import FakeMemory, Memory, get_logger, load_events, run

ROOT = pathlib.Path(__file__).resolve().parents[1]
TENANT = "harbor"
ANALYST = "analyst"
FAKE = os.getenv("IG_FAKE_MEMORY") == "1"   # dev only: FakeMemory instead of cognee, never for the demo

term = get_logger("server")
app = FastAPI(title="Identity Guardian")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ---------------------------------------------------------------- shared state

class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.mem = FakeMemory(TENANT) if FAKE else Memory(TENANT)
        self.events = []
        self.counter = itertools.count(1)
        self.attempts = {}      # attempt_id -> attempt dict
        self.signed_in = []     # customers who tried to sign in this session, what the risk scan covers
        self.warm = False
        self.risk = {}          # customer_id -> risk summary, the console's risk panel
        self.risk_job = {"running": False, "done": 0, "total": 0, "scanned_at": None}
        # the live memory panel reads cognee through its own handle, so its polling never
        # touches the agents' memory object (last_recall etc). same graph, same process.
        self.viewer = _viewer(self.mem)
        self.memlog = {"entries": [], "read_ms": None, "read_at": None, "error": None}
        self.memlog_busy = False


def _viewer(mem):
    return mem if FAKE else Memory(TENANT)


S = State()


def emit(agent, level, message):
    """one line on the console page, and the same line in the terminal"""
    with S.lock:
        n = next(S.counter)
        S.events.append({"n": n, "time": time.strftime("%H:%M:%S"), "agent": agent,
                         "level": level, "message": message})
        del S.events[:-500]
    (term.warning if level in ("warn", "alert", "error") else term.info)("%-12s %s", agent, message)


def warm_up():
    """load the embedding model and gliner now, so the first demo login is not the slow one"""
    try:
        emit("memory", "info", f"warming up memory for {TENANT}")
        t = time.time()
        run(S.mem.customer("priya.raman"))
        run(S.mem.remember("warm up write", "devmemory", label="warmup"))
        S.warm = True
        emit("memory", "info", f"memory ready in {time.time() - t:.0f}s, reads under a second, writes about 3s")
    except Exception as exc:
        emit("memory", "error", f"warm up failed: {type(exc).__name__}: {exc}. is memory loaded? "
             f"run python -m memory.load {TENANT}")


@app.on_event("startup")
def startup():
    emit("server", "info", f"identity guardian up, tenant {TENANT}, memory ON, demo clock {DEMO_NOW}"
         + (", FAKE MEMORY for development" if FAKE else ""))
    threading.Thread(target=warm_up, daemon=True).start()


# ---------------------------------------------------------------- bank site api

class LoginIn(BaseModel):
    customer_id: str
    password: str = ""
    device: str = "unknown-device"
    location: str = "Unknown"


def to_status(result):
    d = result["decision"]
    if d == "allow":
        return "allowed"
    if d == "block":
        return "locked" if "account is locked" in result["reason"] else "blocked"
    return "review"


def public(a):
    return {k: a[k] for k in ("attempt_id", "status", "reason", "alert_id", "lesson",
                              "customer_id", "device", "location", "analyst", "at")}


@app.post("/api/login")
def login(body: LoginIn):
    attempt_id = "T-" + uuid.uuid4().hex[:4].upper()
    cid = body.customer_id.strip().lower()
    where = "an unrecognized device and location" if body.location == "Unknown" \
        else f"{body.location} on {body.device}"
    emit("gateway", "info", f"sign-in attempt {attempt_id}: {cid} from {where}")

    event = {"customer_id": cid, "device": body.device, "location": body.location}
    result = decide_login(event, tenant=TENANT, mem=S.mem, log=emit, save=False)
    status = to_status(result)
    attempt = {
        "attempt_id": attempt_id, "status": status, "reason": result["reason"],
        "alert_id": result.get("alert_id"), "lesson": ", ".join(result.get("lesson_ids") or []) or None,
        "customer_id": cid, "device": body.device, "location": body.location,
        "analyst": None, "at": time.strftime("%H:%M:%S"),
    }
    with S.lock:
        S.attempts[attempt_id] = attempt
        if cid not in S.signed_in:
            S.signed_in.append(cid)

    level = {"allowed": "ok", "blocked": "alert", "locked": "alert", "review": "warn"}[status]
    ref = f", reference {attempt['alert_id']}" if attempt["alert_id"] else ""
    emit("login agent", level, f"{status.upper()} {cid}: {result['reason']}{ref}")
    if status == "review":
        emit("analyst", "warn", f"{cid} is waiting for a fraud analyst, approve or lock on the console")

    # answer first, then write the decision note in the background (saves about 3s)
    def write_back():
        if save_attempt(S.mem, event, result):
            emit("memory", "info", f"logged attempt {result['attempt_count']} for {cid} to {TENANT}__alerts")
        save_decision(S.mem, event, result, TENANT)
    threading.Thread(target=write_back, daemon=True).start()
    return public(attempt)


@app.get("/api/login/{attempt_id}")
def login_status(attempt_id: str):
    a = S.attempts.get(attempt_id)
    if not a:
        raise HTTPException(404, f"no sign-in attempt {attempt_id}, the server may have restarted")
    return public(a)


# ---------------------------------------------------------------- console api

@app.get("/api/events")
def events(since: int = 0):
    with S.lock:
        return [e for e in S.events if e["n"] > since]


@app.get("/api/reviews")
def reviews():
    with S.lock:
        return [public(a) for a in S.attempts.values() if a["status"] == "review"]


class ReviewIn(BaseModel):
    decision: str           # allow | lock
    analyst: str = ANALYST


@app.post("/api/reviews/{attempt_id}")
def review(attempt_id: str, body: ReviewIn):
    a = S.attempts.get(attempt_id)
    if not a:
        raise HTTPException(404, f"no sign-in attempt {attempt_id}")
    if body.decision not in ("allow", "lock"):
        raise HTTPException(400, "decision must be allow or lock")
    emit("analyst", "info", f"{body.analyst} chose {body.decision.upper()} for {a['customer_id']} "
         f"signing in from {a['location']}")
    if a["alert_id"] and S.mem.enabled:
        note = "confirmed it is really the customer" if body.decision == "allow" else "could not confirm, account locked"
        run(S.mem.resolve_alert(a["alert_id"], a["customer_id"], body.analyst, body.decision, a["location"], note))
        emit("memory", "info", f"wrote correction for {a['alert_id']} to {TENANT}__alerts through cognee improve: "
             f"{a['customer_id']} {'cleared for' if body.decision == 'allow' else 'locked after'} {a['location']}")
    with S.lock:
        a["status"] = "allowed" if body.decision == "allow" else "locked"
        a["analyst"] = body.analyst
        a["reason"] = (f"confirmed by fraud analyst {body.analyst}" if body.decision == "allow"
                       else f"locked by fraud analyst {body.analyst}")
    emit("login agent", "ok" if body.decision == "allow" else "alert",
         f"{a['status'].upper()} {a['customer_id']}: {a['reason']}")
    return public(a)


# ---------------------------------------------------------------- risk agent

# both agents write impossible_travel alerts, in two wordings:
#   risk agent:   "San Francisco, US then London, GB, 120 min apart"
#   login agent:  "sign-in from London, GB, usually San Francisco, US"
TRAVEL_CITY = re.compile(r"(?:then|sign-in from) (.+?)(?:, \d+ min apart|, usually|$)")


def alert_city(alert):
    """the city an impossible_travel alert is about, so clearing it is scoped to that city"""
    if alert.get("kind") != "impossible_travel":
        return ""
    m = TRAVEL_CITY.search(alert.get("detail") or "")
    return m.group(1).strip() if m else ""


def risk_summary(report):
    """the part of a risk report the console shows"""
    return {
        "customer_id": report["customer_id"], "score": report["score"], "level": report["level"],
        "findings": [{k: f.get(k) for k in ("kind", "severity", "detail", "lesson", "alert_id")}
                     for f in report["findings"]],
        "open_alerts": [{"id": a["id"], "kind": a["kind"], "detail": a["detail"],
                         "lesson": a.get("lesson") or None, "city": alert_city(a)}
                        for a in report["open_alerts"]],
    }


def put_risk(report):
    with S.lock:
        if report["findings"]:
            S.risk[report["customer_id"]] = risk_summary(report)
        else:
            S.risk.pop(report["customer_id"], None)


def risk_scan_job(customers=None):
    """sentinel pass over the telemetry, then a risk report per customer. runs in a thread,
    every step goes to the console log."""
    agent = RiskAgent(S.mem)
    try:
        events = load_events(TENANT)
        if customers is not None:   # only the people who tried to sign in, not the whole bank
            events = [e for e in events if e["customer_id"] in customers]
        who = "every customer" if customers is None else ", ".join(sorted(customers))
        emit("risk agent", "info", f"scanning {len(events)} telemetry events for {who}: mfa floods, "
             "impossible travel, brute force and password spraying")
        found = run(agent.scan(events))
        for f in found:
            what = f"{f['kind']} on {f['customer_id']}: {f['detail']}, lesson {f['lesson']}"
            if f["status"] == "cleared":
                emit("risk agent", "ok", f"skipped {what}. an analyst cleared {f['customer_id']} "
                     f"for {f['city']}")
            elif f["status"] == "already_open":
                emit("risk agent", "info", f"{what}, already open as {f['alert_id']}")
            elif S.mem.enabled:
                emit("risk agent", "alert", f"opened {f['alert_id']} {what}")
                emit("memory", "info", f"wrote alert {f['alert_id']} to {TENANT}__alerts")
            else:
                emit("risk agent", "warn", f"found {what}. memory is off, so no alert was written")
        if not found:
            emit("risk agent", "ok", "no attacks found in the telemetry")

        customers_seen = sorted({e["customer_id"] for e in events})
        scope_all = customers is None
        with S.lock:
            S.risk_job["total"] = len(customers_seen)
        for cid in customers_seen:   # each card shows as soon as its report is ready
            put_risk(run(agent.assess(cid)))
            with S.lock:
                S.risk_job["done"] += 1
        with S.lock:
            if scope_all:   # a full scan also drops cards for people with no telemetry
                for cid in set(S.risk) - set(customers_seen):
                    del S.risk[cid]
            board = dict(S.risk)
        if board:
            top = max(board.values(), key=lambda r: r["score"])
            emit("risk agent", "warn", f"risk reports done: {len(board)} of {len(customers_seen)} customers "
                 f"flagged, highest {top['customer_id']} at {top['score']}/100 ({top['level']})")
        else:
            emit("risk agent", "ok", f"risk reports done: none of {len(customers_seen)} customers flagged"
                 + ("" if S.mem.enabled else ", memory is off so there is nothing to recall"))
    except Exception as exc:
        emit("risk agent", "error", f"risk scan failed: {type(exc).__name__}: {exc}")
    finally:
        with S.lock:
            S.risk_job.update(running=False, scanned_at=time.strftime("%H:%M:%S"))


@app.get("/api/risk")
def risk():
    with S.lock:
        board = sorted(S.risk.values(), key=lambda r: (-r["score"], r["customer_id"]))
        return {**S.risk_job, "customers": board}


@app.post("/api/risk/scan")
def risk_scan(all: bool = False):
    """scans the customers who tried to sign in this session. ?all=1 scans the whole bank."""
    with S.lock:
        if S.risk_job["running"]:
            raise HTTPException(409, "a risk scan is already running")
        scope = None if all else list(S.signed_in)
        if scope is not None and not scope:
            empty = True
        else:
            empty = False
            S.risk_job.update(running=True, done=0, total=0,
                              scope="every customer" if scope is None else ", ".join(sorted(scope)))
    if empty:
        emit("risk agent", "info", "nobody has tried to sign in yet, so there is nothing to scan")
        return risk()
    threading.Thread(target=risk_scan_job, args=(scope,), daemon=True).start()
    return risk()


class RiskReviewIn(BaseModel):
    customer_id: str
    decision: str           # allow | lock
    analyst: str = ANALYST


@app.post("/api/risk/alerts/{alert_id}")
def risk_review(alert_id: str, body: RiskReviewIn):
    """the analyst's call on an open alert from the risk panel. goes to memory through
    resolve_alert, then the risk agent reassesses the customer."""
    if body.decision not in ("allow", "lock"):
        raise HTTPException(400, "decision must be allow or lock")
    if not S.mem.enabled:
        raise HTTPException(409, "memory is off, so there is no alert to resolve")
    cid = body.customer_id.strip().lower()
    alert = next((a for a in run(S.mem.open_alerts(cid)) if a["id"] == alert_id), None)
    if not alert:
        raise HTTPException(404, f"no open alert {alert_id} for {cid}")
    city = alert_city(alert)
    emit("analyst", "info", f"{body.analyst} chose {body.decision.upper()} for {alert_id} "
         f"({alert['kind']} on {cid})")
    if body.decision == "allow":
        note = f"confirmed it is really the customer in {city}" if city else "false alarm, confirmed with the customer"
    else:
        note = "could not confirm, account locked"
    run(S.mem.resolve_alert(alert_id, cid, body.analyst, body.decision, city, note))
    done = (f"{cid} cleared for {city}" if city else f"{alert_id} closed") if body.decision == "allow" \
        else f"{cid} locked"
    emit("memory", "info", f"wrote correction for {alert_id} to {TENANT}__alerts through cognee improve: {done}")
    report = run(RiskAgent(S.mem).assess(cid))
    put_risk(report)
    emit("risk agent", "alert" if report["level"] in ("high", "critical") else "ok",
         f"reassessed {cid}: {report['score']}/100 ({report['level']}), "
         f"{len(report['open_alerts'])} open alerts")
    return risk()


@app.get("/api/state")
def state():
    return {"tenant": TENANT, "memory_enabled": S.mem.enabled, "warm": S.warm,
            "demo_clock": DEMO_NOW, "pending_reviews": len(reviews())}


class MemoryIn(BaseModel):
    enabled: bool


@app.post("/api/memory")
def set_memory(body: MemoryIn):
    S.mem.enabled = body.enabled   # same graph, reads and writes switched off or on
    if body.enabled:
        emit("server", "info", "memory switched ON: agents read and write the shared cognee graph")
    else:
        emit("server", "warn", "memory switched OFF: agents get no profile, no alerts, no playbook, and write nothing")
    return state()


@app.post("/api/reset")
def reset():
    """clear the alerts log and this session, keep customers and the playbook"""
    try:
        was = S.mem.enabled
        S.mem.enabled = True
        try:
            run(S.mem.forget("alerts"))
        finally:
            S.mem.enabled = was
        cleared = f"{TENANT}__alerts cleared"
    except Exception:
        cleared = f"{TENANT}__alerts was already empty"
    reset_live()
    with S.lock:
        S.attempts.clear()
        S.events.clear()
        S.risk.clear()
        S.signed_in.clear()
        S.risk_job.update(done=0, total=0, scanned_at=None, scope=None)
        S.memlog.update(entries=[], read_ms=None, read_at=None, error=None)
    emit("server", "info", f"demo reset: {cleared}, customers and playbook kept")
    return state()


# ---------------------------------------------------------------- live memory panel

LOG_FIELDS = ("type", "id", "customer", "kind", "lesson", "decision", "city", "analyst",
              "action", "alert", "n", "at", "detail", "note", "source", "feed")


class IntelIn(BaseModel):
    city: str               # "City, CC", e.g. "Lagos, NG", same format as the login location
    source: str = "threat_feed"
    note: str = ""


@app.post("/api/intel")
def intel(body: IntelIn):
    """ingest one piece of outside threat intel into shared memory, live. the login agent
    recalls intel_for(location) on every sign-in, so the next login from that city is blocked.
    every cognee call is logged on the console so the audience sees the write and the read-back."""
    city = body.city.strip()
    if not re.fullmatch(r"[^,\"]+, [A-Z]{2}", city):
        raise HTTPException(400, 'city must look like "Lagos, NG"')
    if not S.mem.enabled:
        raise HTTPException(409, "memory is off, so the intel would not be stored")
    note = body.note.strip() or f"scam campaign reported from {city}"
    emit("threat intel", "warn", f"new advisory from {body.source}: {note}")
    emit("cognee", "info", f'cognee.remember("INTEL city={city} action=block ...", dataset={TENANT}__alerts) started')
    t = time.time()
    intel_id = run(S.mem.add_intel(city, body.source, note))
    emit("cognee", "ok", f"cognee.remember done in {time.time() - t:.1f}s: stored {intel_id}, graph updated")
    t = time.time()
    found = run(S.viewer.intel_for(city))
    hit = any(i["id"] == intel_id for i in found)
    emit("cognee", "ok" if hit else "warn",
         f'cognee.recall("INTEL city={city}") in {int((time.time() - t) * 1000)} ms: '
         + (f"{intel_id} is in memory, read back from the graph" if hit else "not visible yet, retry in a second"))
    emit("memory", "alert", f"from now on every sign-in from {city} is blocked, for every customer")
    return {"intel_id": intel_id, "city": city}


@app.get("/api/memory/log")
def memory_log():
    """what is in cognee right now: every ALERT, REFUSED, RESOLVED and ATTEMPT entry in
    harbor__alerts, read back from the graph on every call. this is the proof that the agents
    are writing to memory, not to a python list. one read at a time; a poll that arrives while
    a read is running gets the last result."""
    with S.lock:
        busy = S.memlog_busy
        if not busy:
            S.memlog_busy = True
    if not busy:
        try:
            t = time.time()
            entries = run(S.viewer.alert_log())
            ms = int((time.time() - t) * 1000)
            rows = [{k: e.get(k, "") for k in LOG_FIELDS} for e in entries]
            rows.sort(key=lambda e: e["at"], reverse=True)
            with S.lock:
                S.memlog.update(entries=rows, read_ms=ms, read_at=time.strftime("%H:%M:%S"), error=None)
        except Exception as exc:
            with S.lock:
                S.memlog.update(error=f"{type(exc).__name__}: {exc}", read_at=time.strftime("%H:%M:%S"))
        finally:
            with S.lock:
                S.memlog_busy = False
    with S.lock:
        out = dict(S.memlog)
    counts = {}
    for e in out["entries"]:
        counts[e["type"]] = counts.get(e["type"], 0) + 1
    return {**out, "dataset": f"{TENANT}__alerts", "agents_use_memory": S.mem.enabled, "counts": counts}


# ---------------------------------------------------------------- pages

app.mount("/bank", StaticFiles(directory=ROOT / "frontend", html=True), name="bank")


@app.get("/console")
def console():
    return FileResponse(pathlib.Path(__file__).with_name("console.html"))


@app.get("/")
def home():
    return RedirectResponse("/console")
