"""
demo server. one process owns the shared memory, so nothing else should open cognee while
this runs. it serves:

  /bank           the harbor bank sign-in site (frontend/)
  /console        the security console: live agent log, analyst review, memory switch
  /api/...        what both pages call

run from the repo root:  python -m server
"""
import itertools
import os
import pathlib
import threading
import time
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agents.login_agent import DEMO_NOW, decide_login, reset_live, save_attempt, save_decision
from memory import FakeMemory, Memory, get_logger, run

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
        self.warm = False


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
        return "locked" if "locked" in result["reason"] else "blocked"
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
    emit("server", "info", f"demo reset: {cleared}, customers and playbook kept")
    return state()


# ---------------------------------------------------------------- pages

app.mount("/bank", StaticFiles(directory=ROOT / "frontend", html=True), name="bank")


@app.get("/console")
def console():
    return FileResponse(pathlib.Path(__file__).with_name("console.html"))


@app.get("/")
def home():
    return RedirectResponse("/console")
