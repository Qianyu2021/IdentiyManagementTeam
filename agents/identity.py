"""identity agent: who is this customer, and may they do this action. facts come from memory."""
from .rules import eval_condition

ORDER = {"allow": 0, "step_up": 1, "refuse": 2}


class IdentityAgent:
    def __init__(self, mem):
        self.mem = mem
        self._actions = None
        self._rules = None

    async def verify(self, customer_id, login=None):
        """check the customer against their profile in memory."""
        profile = await self.mem.customer(customer_id)
        verdict = {"customer_id": customer_id, "verified": profile is not None, "profile": profile,
                   "account_state": await self.mem.account_status(customer_id),
                   "mfa_method": None, "login": login,
                   "known_location": None, "known_device": None, "cleared_location": False,
                   "notes": []}
        if not profile:
            verdict["notes"].append("no profile in memory, nothing to check against")
            return verdict
        verdict["mfa_method"] = profile.get("mfa_method")
        if login:
            verdict["known_location"] = login.get("location") in profile["usual_locations"]
            verdict["known_device"] = login.get("device") in profile["usual_devices"]
            # an analyst who confirmed the customer in this city makes the city known
            if not verdict["known_location"] and login.get("location") and \
                    await self.mem.is_cleared(customer_id, login["location"]):
                verdict["known_location"] = verdict["cleared_location"] = True
                verdict["notes"].append(f"{login['location']} cleared by a fraud analyst")
            if not verdict["known_location"]:
                verdict["notes"].append(f"login from unusual location {login.get('location')}")
            if not verdict["known_device"]:
                verdict["notes"].append(f"login from unrecognised device {login.get('device')}")
        return verdict

    async def authorize(self, action_id, verdict, report):
        """decide allow, step_up or refuse for one action, with every reason."""
        if self._actions is None:
            self._actions = await self.mem.actions()
            self._rules = await self.mem.rules()
        risk = self._actions.get(action_id, {}).get("risk")
        customer = {**(verdict["profile"] or {}), "account_state": verdict["account_state"]}
        if verdict.get("cleared_location"):
            customer["usual_locations"] = [*customer.get("usual_locations", []),
                                           verdict["login"]["location"]]
        ctx = {"customer": customer,
               "action": {"id": action_id, "risk": risk}, "login": verdict["login"]}
        reasons = []
        for rule in self._rules.values():
            if action_id in rule["except_for"]:
                continue
            if eval_condition(rule["when"], ctx):
                reasons.append({"by": "rule", "id": rule["id"], "lesson": rule["lesson"],
                                "decision": rule["action"], "why": rule["why"],
                                "source": rule.get("source", "playbook"), "alert_id": None})
        for c in report["constraints"]:
            for level in ("refuse", "step_up"):
                if action_id in c[level]:
                    reasons.append({"by": "playbook", "id": c["kind"], "lesson": c["lesson"],
                                    "decision": level, "why": f"playbook for {c['kind']} says {level}",
                                    "source": c["source"], "alert_id": c.get("alert_id")})
        # unknown customer asking for anything above low risk: nothing to verify against, so refuse.
        if not verdict["verified"] and risk and risk != "low":
            reasons.append({"by": "identity", "id": "unverified", "lesson": None, "decision": "refuse",
                            "why": "no profile for this customer in memory, identity cannot be verified",
                            "source": "identity", "alert_id": None})
        decision =max((r["decision"] for r in reasons), key=ORDER.get, default="allow")
        return {"action": action_id, "risk": risk, "decision": decision, "reasons": reasons}
