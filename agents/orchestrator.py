"""thin orchestrator: parse the request, verify, assess, authorize, log refusals."""
import re
import secrets

from .identity import IdentityAgent, ORDER
from .risk import RiskAgent


def parse_amount(text):
    """first number in the text as whole dollars, or None. "$1,500", "1500" and "50 dollars" all work."""
    m = re.search(r"\$?(\d[\d,]*(?:\.\d+)?)", text)
    if not m:
        return None
    return int(float(m.group(1).replace(",", "")))


def _small_transfers(actions, text, verdict):
    """a small transfer for a verified customer is a payment to a saved payee, not a limit breach."""
    if "transfer_above_limit" not in actions or "limit" in text.lower():
        return actions
    amount = parse_amount(text)
    limit = (verdict["profile"] or {}).get("transfer_limit_usd")
    if not verdict["verified"] or amount is None or limit is None or amount > limit:
        return actions
    out = []
    for a in actions:
        a = "pay_saved_payee" if a == "transfer_above_limit" else a
        if a not in out:
            out.append(a)
    return out


def parse_actions(text):
    """map free text to action ids by keyword, in order of first mention."""
    t = text.lower()
    rules = [
        ("view_balance", ["balance"]),
        ("change_phone", ["phone number", "change my phone", "new number"]),
        ("register_device", ["add device"] + ([] if "phone number" in t else ["new device", "register", "new phone"])),
        ("transfer_above_limit", ["limit", "transfer"]),
        ("add_payee", ["new payee", "add payee", "add a payee"]),
    ]
    adding_payee = any(k in t for k in ("new payee", "add payee", "add a payee"))
    if not adding_payee:
        rules.append(("pay_saved_payee", ["pay", "bill"]))
    found = []
    for action, words in rules:
        pos = [t.find(w) for w in words if w in t]
        if pos:
            found.append((min(pos), action))
    return [a for _, a in sorted(found)]


def latest_login(events, customer_id):
    """location and device of the customer's last successful login, or None."""
    logins = [e for e in events if e["customer_id"] == customer_id
              and e["kind"] == "login" and e["outcome"] == "success"]
    if not logins:
        return None
    last = max(logins, key=lambda e: e["ts"])
    return {"location": last["location"], "device": last["device"]}


def _sentence(d):
    if d["decision"] == "allow":
        return f"{d['action']}: allowed."
    top = [x for x in d["reasons"] if x["decision"] == d["decision"]]
    # prefer an open alert, then an identity failure, then rules and playbooks.
    r = (next((x for x in top if x["alert_id"]), None)
         or next((x for x in top if x["by"] == "identity"), None) or top[0])
    verb = "refused" if d["decision"] == "refuse" else "needs step-up"
    if r["alert_id"]:
        cite = f"open alert {r['alert_id']} ({r['id']}, lesson {r['lesson']})"
    elif r["by"] == "identity":
        return f"{d['action']}: {verb}, identity not verified: {r['why']}."
    elif r["by"] == "playbook":
        cite = f"playbook {r['id']}, lesson {r['lesson']}"
    else:
        cite = f"rule {r['id']}, lesson {r['lesson']}: {r['why']}"
    return f"{d['action']}: {verb}, {cite}."


async def handle_request(mem, customer_id, text, events=None, actions=None,
                         risk_agent=None, identity_agent=None):
    """run one customer request through both agents and return a RequestResult."""
    identity = identity_agent or IdentityAgent(mem)
    risk = risk_agent or RiskAgent(mem)
    actions = actions if actions is not None else parse_actions(text)
    login = latest_login(events, customer_id) if events else None
    # unique id per call, so identical rapid requests are not deduped in the alert log.
    rid = secrets.token_hex(3)
    verdict = await identity.verify(customer_id, login)
    actions = _small_transfers(actions, text, verdict)
    report = await risk.assess(customer_id)
    decisions, new_alerts = [], []
    for a in actions:
        d = await identity.authorize(a, verdict, report)
        decisions.append(d)
        if d["decision"] == "refuse":
            alert = next((r["alert_id"] for r in d["reasons"] if r["alert_id"]), None)
            await mem.log_refusal(customer_id, a, alert or "none", f"request {rid}: {text}")
    alert_id = await risk.check_velocity(customer_id)
    if alert_id:
        new_alerts.append(alert_id)
    overall = max((d["decision"] for d in decisions), key=ORDER.get, default="none")
    reply = " ".join(_sentence(d) for d in decisions) or "No recognised action in that request."
    return {"request_id": rid, "customer_id": customer_id, "text": text, "actions": actions, "identity": verdict,
            "risk": report, "decisions": decisions, "overall": overall,
            "new_alerts": new_alerts, "reply": reply}
