"""risk agent: telemetry detectors, alert opening, velocity check and per customer assessment.
facts come from memory helpers only. see agents/DESIGN.md."""
import datetime
from collections import defaultdict

SEVERITY_POINTS = {"critical": 60, "high": 40, "medium": 20, "low": 5}


def _t(ts):
    return datetime.datetime.fromisoformat(ts)


def _finding(customer_id, kind, severity, detail, lesson, **extra):
    return {"customer_id": customer_id, "kind": kind, "severity": severity, "detail": detail,
            "lesson": lesson, "source": "telemetry", "alert_id": None, **extra}


def _burst(times, n, minutes):
    """first run of n timestamps inside one window of that many minutes, as (first, last, count)"""
    times = sorted(times)
    for i in range(len(times)):
        j = i
        while j + 1 < len(times) and (times[j + 1] - times[i]).total_seconds() <= minutes * 60:
            j += 1
        if j - i + 1 >= n:
            return times[i], times[j], j - i + 1
    return None


def _denied(events, kind):
    by = defaultdict(list)
    for e in events:
        if e["kind"] == kind and e["outcome"] == "denied":
            by[e["customer_id"]].append(e)
    return by


def mfa_flood(events, n=10, minutes=30):
    out = []
    for cid, evs in _denied(events, "mfa_challenge").items():
        b = _burst([_t(e["ts"]) for e in evs], n, minutes)
        if b:
            span = max(1, round((b[1] - b[0]).total_seconds() / 60))
            out.append(_finding(cid, "mfa_flood", "high",
                                f"{b[2]} denied push prompts in {span} min", "L2"))
    return out


def impossible_travel(events, hours=3):
    by = defaultdict(list)
    for e in events:
        if e["kind"] == "login" and e["outcome"] == "success":
            by[e["customer_id"]].append(e)
    out = []
    for cid, evs in by.items():
        evs.sort(key=lambda e: e["ts"])
        for a, b in zip(evs, evs[1:]):
            gap = (_t(b["ts"]) - _t(a["ts"])).total_seconds() / 60
            if a["location"] != b["location"] and gap < hours * 60:
                out.append(_finding(cid, "impossible_travel", "medium",
                                    f"{a['location']} then {b['location']}, {round(gap)} min apart",
                                    "L3", city=b["location"]))
    return out


def brute_force(events, n=5, minutes=15):
    out = []
    for cid, evs in _denied(events, "login").items():
        b = _burst([_t(e["ts"]) for e in evs], n, minutes)
        if b:
            out.append(_finding(cid, "brute_force", "high",
                                f"{b[2]} denied logins in {minutes} min", "L1"))
    return out


def password_spray(events, customers=3, minutes=15):
    by_ip = defaultdict(list)
    for e in events:
        if e["kind"] == "login" and e["outcome"] == "denied" and e.get("ip"):
            by_ip[e["ip"]].append(e)
    out = []
    for ip, evs in by_ip.items():
        evs.sort(key=lambda e: e["ts"])
        for i, first in enumerate(evs):
            win = [e for e in evs[i:] if (_t(e["ts"]) - _t(first["ts"])).total_seconds() <= minutes * 60]
            targets = list(dict.fromkeys(e["customer_id"] for e in win))
            if len(targets) >= customers:
                out += [_finding(c, "password_spray", "high",
                                 f"ip {ip} failed logins against {len(targets)} customers", "L1", ip=ip)
                        for c in targets]
                break
    return out


class RiskAgent:
    def __init__(self, mem):
        self.mem = mem

    async def scan(self, events):
        """run every detector, open an alert per new finding"""
        found = (mfa_flood(events) + impossible_travel(events) + brute_force(events)
                 + password_spray(events))
        seen, out = set(), []
        for f in found:
            key = (f["customer_id"], f["kind"], f.get("city"))
            if key in seen:
                continue
            seen.add(key)
            cid = f["customer_id"]
            existing = [a for a in await self.mem.open_alerts(cid) if a["kind"] == f["kind"]]
            if f["kind"] == "impossible_travel" and await self.mem.is_cleared(cid, f["city"]):
                f["status"] = "cleared"
            elif existing:
                f["status"], f["alert_id"] = "already_open", existing[0]["id"]
            else:
                f["status"] = "opened"
                f["alert_id"] = await self.mem.add_alert(cid, f["kind"], f["detail"], f["lesson"])
            out.append(f)
        return out

    async def check_velocity(self, customer_id, window_min=10, threshold=3):
        """open a request_burst alert when refusals pile up. window ends at the newest refusal."""
        log = await self.mem.alert_log(customer_id)
        times = [_t(e["at"]) for e in log if e["type"] == "REFUSED"]
        if not times:
            return None
        end = max(times)
        n = sum(1 for t in times if (end - t).total_seconds() <= window_min * 60)
        if n < threshold:
            return None
        if any(a["kind"] == "request_burst" for a in await self.mem.open_alerts(customer_id)):
            return None
        return await self.mem.add_alert(customer_id, "request_burst",
                                        f"{n} refused requests in {window_min} min", "L2")

    async def assess(self, customer_id):
        mem = self.mem
        findings, constraints = [], []

        def constraint(kind, pb, alert_id):
            constraints.append({"kind": kind, "lesson": pb.get("lesson"), "alert_id": alert_id,
                                "refuse": pb.get("refuse", []), "step_up": pb.get("step_up", []),
                                "allow": pb.get("allow", []), "source": pb.get("source")})

        opened = await mem.open_alerts(customer_id)
        for a in opened:
            pb = await mem.playbook_for(a["kind"])
            findings.append({"kind": a["kind"], "severity": pb["severity"] if pb else "high",
                             "detail": a["detail"], "lesson": a["lesson"] or None,
                             "source": a.get("source", "alerts"), "alert_id": a["id"]})
            if pb:
                constraint(a["kind"], pb, a["id"])

        cust = await mem.customer(customer_id)
        posture = {"none": "no_mfa", "sms": "sms_only"}.get((cust or {}).get("mfa_method"))
        if posture:
            pb = await mem.playbook_for(posture)
            if pb:
                findings.append({"kind": posture, "severity": "medium",
                                 "detail": f"mfa method is {cust['mfa_method']}",
                                 "lesson": pb.get("lesson"), "source": pb.get("source"),
                                 "alert_id": None})
                constraint(posture, pb, None)

        history = await mem.alert_log(customer_id)
        for e in history:
            if e["type"] == "RESOLVED" and e["decision"] == "lock":
                findings.append({"kind": "past_lock", "severity": "high",
                                 "detail": f"account locked by {e['analyst']} (alert {e['id']})",
                                 "lesson": None, "source": e.get("source", "alerts"),
                                 "alert_id": e["id"]})
        refused = [e for e in history if e["type"] == "REFUSED"]
        if refused:
            findings.append({"kind": "past_refusals", "severity": "low",
                             "detail": f"{len(refused)} refused requests on record",
                             "lesson": None, "source": "alerts", "alert_id": None})

        score = min(100, sum(SEVERITY_POINTS[f["severity"]] for f in findings))
        level = "critical" if score >= 60 else "high" if score >= 40 else "medium" if score >= 20 else "low"
        lessons = {}
        for lid in [f["lesson"] for f in findings] + [c["lesson"] for c in constraints]:
            if lid and lid not in lessons and (text := await mem.lesson(lid)):
                lessons[lid] = text
        return {"customer_id": customer_id, "score": score, "level": level, "findings": findings,
                "open_alerts": opened, "constraints": constraints, "history": history,
                "lessons": lessons}
