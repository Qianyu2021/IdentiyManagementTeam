"""synthetic attack telemetry for the demo. events match data/harbor/events.json."""
import datetime

START = "2026-12-15T22:00:00"


def _event(i, ts, customer_id, ip, location):
    return {"ts": ts.isoformat(timespec="seconds"), "tenant": "harbor", "customer_id": customer_id,
            "kind": "login", "outcome": "denied", "location": location, "device": "unknown-device",
            "ip": ip, "amount_usd": None, "payee": None, "event_id": f"SIM-{i:04d}"}


def brute_force_events(customer_id, n=8, start=None):
    """n denied logins one minute apart from one ip in an unusual city"""
    t0 = datetime.datetime.fromisoformat(start or START)
    return [_event(i, t0 + datetime.timedelta(minutes=i), customer_id, "198.51.100.77", "Lagos, NG")
            for i in range(n)]


def password_spray_events(customer_ids, ip="198.51.100.66", start=None):
    """one denied login per customer from one ip, one minute apart"""
    t0 = datetime.datetime.fromisoformat(start or START)
    return [_event(100 + i, t0 + datetime.timedelta(minutes=i), c, ip, "Lagos, NG")
            for i, c in enumerate(customer_ids)]
