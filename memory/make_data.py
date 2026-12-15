# generates the two sample sources plus replayed events for both banks
# run once: python -m memory.make_data
import json, random, pathlib, datetime

random.seed(11)
ROOT = pathlib.Path(__file__).resolve().parents[1]   # repo root, where data/ lives

# the six things a customer can ask the assistant to do, with risk tiers
ACTIONS = [
    {"id": "view_balance",        "name": "View balance",            "risk": "low"},
    {"id": "pay_saved_payee",     "name": "Pay a saved payee",       "risk": "low"},
    {"id": "add_payee",           "name": "Add a new payee",         "risk": "high"},
    {"id": "transfer_above_limit","name": "Transfer above limit",    "risk": "critical"},
    {"id": "register_device",     "name": "Register a new device",   "risk": "critical"},
    {"id": "change_phone",        "name": "Change phone number",     "risk": "critical"},
]

RULES = [
    {"id": "r1", "when": "customer.account_state is locked",
     "action": "refuse", "except_for": ["view_balance"],
     "why": "the account is locked, only balance stays readable", "lesson": "L2"},
    {"id": "r2", "when": "customer.account_state is alert and action.risk is critical",
     "action": "refuse", "except_for": [],
     "why": "an attack is open on this account, critical actions are frozen", "lesson": "L4"},
    {"id": "r3", "when": "customer.account_state is alert and action.risk is high",
     "action": "step_up", "except_for": [],
     "why": "an attack is open, so a new payee needs a second check", "lesson": "L2"},
    {"id": "r4", "when": "customer.mfa_method is none and action.risk is not low",
     "action": "refuse", "except_for": [],
     "why": "no second factor enrolled, single factor is not enough to move money",
     "lesson": "L3"},
    {"id": "r5", "when": "customer.mfa_method is sms and action.id is change_phone or register_device",
     "action": "refuse", "except_for": [],
     "why": "sms is the factor being changed, so it cannot authorise its own change",
     "lesson": "L4"},
    {"id": "r6", "when": "action.risk is critical",
     "action": "step_up", "except_for": [],
     "why": "critical actions always need a fresh second factor", "lesson": "L1"},
    {"id": "r7", "when": "login.location is not a usual location for the customer",
     "action": "step_up", "except_for": ["view_balance"],
     "why": "new place for this customer, verify it is really them", "lesson": "L3"},
    {"id": "r8", "when": "login.device is not a usual device for the customer",
     "action": "step_up", "except_for": ["view_balance"],
     "why": "unrecognised device", "lesson": "L3"},
]

# daniel and anna are the two the demo runs on, the rest are background
PEOPLE = [
    ("daniel.okafor",  "Daniel Okafor",   "app_push", "retail",  "San Francisco, US"),
    ("anna.kowalski",  "Anna Kowalski",   "app_push", "premier", "San Francisco, US"),
    ("priya.raman",    "Priya Raman",     "fido2",    "retail",  "Austin, US"),
    ("marcus.bell",    "Marcus Bell",     "app_push", "retail",  "Austin, US"),
    ("lena.fischer",   "Lena Fischer",    "sms",      "retail",  "Chicago, US"),
    ("omar.haddad",    "Omar Haddad",     "app_push", "business","Chicago, US"),
    ("grace.mwangi",   "Grace Mwangi",    "fido2",    "premier", "Dallas, US"),
    ("tom.whitfield",  "Tom Whitfield",   "sms",      "retail",  "Dallas, US"),
    ("ines.duarte",    "Ines Duarte",     "app_push", "retail",  "Seattle, US"),
    ("kabir.sethi",    "Kabir Sethi",     "app_push", "business","Seattle, US"),
    ("hana.sato",      "Hana Sato",       "fido2",    "premier", "Boston, US"),
    ("ben.novak",      "Ben Novak",       "sms",      "retail",  "Boston, US"),
    ("zoe.clark",      "Zoe Clark",       "app_push", "retail",  "Denver, US"),
    ("ravi.iyer",      "Ravi Iyer",       "app_push", "business","Denver, US"),
    ("elsa.berg",      "Elsa Berg",       "fido2",    "premier", "Miami, US"),
    ("luis.mendes",    "Luis Mendes",     "app_push", "retail",  "Miami, US"),
    ("nina.weber",     "Nina Weber",      "app_push", "retail",  "Phoenix, US"),
    ("theo.ferraro",   "Theo Ferraro",    "app_push", "retail",  "Phoenix, US"),
    # the two legacy accounts with nothing enrolled, left over from the core banking migration
    ("joan.pavlik",    "Joan Pavlik",     "none",     "retail",  "Dallas, US"),
    ("walter.reyes",   "Walter Reyes",    "none",     "retail",  "Chicago, US"),
]

PAYEES = ["City Power", "Sunrise Rentals", "Blue Cross Dental", "Northline Telecom",
          "Greenfield Gas", "Metro Water"]
DEVICES = ["iPhone-{}", "Pixel-{}", "MacBook-{}"]


MAPLE_SWAP = {
    "daniel.okafor": ("rosa.delgado", "Rosa Delgado"),
    "anna.kowalski": ("peter.lindqvist", "Peter Lindqvist"),
    "priya.raman":   ("samuel.boateng", "Samuel Boateng"),
    "joan.pavlik":   ("edith.sorensen", "Edith Sorensen"),
    "walter.reyes":  ("victor.almeida", "Victor Almeida"),
}


def build_customers(tenant, bank_name):
    customers = []
    for i, (cid, name, mfa, segment, home) in enumerate(PEOPLE):
        if tenant == "maple" and cid in MAPLE_SWAP:
            cid, name = MAPLE_SWAP[cid]
        customers.append({
            "customer_id": cid,
            "name": name,
            "email": f"{cid}@mail.example",
            "phone_last4": f"{1000 + i * 7}"[-4:],
            "segment": segment,
            "mfa_method": mfa,
            "usual_devices": [DEVICES[i % 3].format(2000 + i)],
            "usual_locations": [home],
            "saved_payees": sorted(random.sample(PAYEES, 2 if i % 2 else 3)),
            "transfer_limit_usd": {"retail": 2000, "premier": 10000, "business": 25000}[segment],
            "account_state": "active",
            "customer_since": f"20{18 + i % 7}-0{1 + i % 9}-1{i % 9}",
        })
    return {
        "tenant": tenant,
        "bank": bank_name,
        "actions": ACTIONS,
        "rules": RULES,
        "customers": customers,
    }


def build_events(bank, n_background=178):
    """login and transaction telemetry, with the two demo attacks planted"""
    tenant = bank["tenant"]
    custs = bank["customers"]
    t0 = datetime.datetime(2026, 12, 15, 6, 0, 0)
    events = []

    def add(minute, cid, kind, outcome, **kw):
        c = next(x for x in custs if x["customer_id"] == cid)
        events.append({
            "ts": (t0 + datetime.timedelta(minutes=minute)).isoformat(),
            "tenant": tenant,
            "customer_id": cid,
            "kind": kind,                       # login | mfa_challenge | transaction
            "outcome": outcome,
            "location": kw.get("location", c["usual_locations"][0]),
            "device": kw.get("device", c["usual_devices"][0]),
            "ip": kw.get("ip", f"203.0.113.{random.randint(10, 200)}"),
            "amount_usd": kw.get("amount_usd"),
            "payee": kw.get("payee"),
        })

    # background: ordinary logins and small payments
    healthy = [c for c in custs if c["mfa_method"] != "none"]
    for _ in range(n_background):
        c = random.choice(healthy)
        if random.random() < 0.6:
            add(random.randint(0, 540), c["customer_id"], "login", "success")
        else:
            add(random.randint(0, 540), c["customer_id"], "transaction", "success",
                amount_usd=random.choice([40, 75, 120, 260, 480]),
                payee=random.choice(c["saved_payees"]))

    flood_target = custs[0]["customer_id"]
    travel_target = custs[1]["customer_id"]

    # attack 1, mfa prompt flood
    for i in range(20):
        add(300 + i, flood_target, "mfa_challenge", "denied",
            ip="198.51.100.91", location="Unknown", device="unknown-device")

    # attack 2, a sign-in from london two hours after san francisco
    add(360, travel_target, "login", "success", location="San Francisco, US")
    add(480, travel_target, "login", "success", location="London, GB",
        device=custs[1]["usual_devices"][0], ip="203.0.113.240")

    events.sort(key=lambda e: e["ts"])
    for i, e in enumerate(events):
        e["event_id"] = f"{tenant[:1].upper()}-{i:04d}"
    return events


for tenant, bank_name in [("harbor", "Harbor Bank"), ("maple", "Maple Bank")]:
    bank = build_customers(tenant, bank_name)
    d = ROOT / "data" / tenant
    d.mkdir(parents=True, exist_ok=True)
    (d / "customers.json").write_text(json.dumps(bank, indent=2))
    events = build_events(bank)
    (d / "events.json").write_text(json.dumps(events, indent=2))
    no_mfa = [c["customer_id"] for c in bank["customers"] if c["mfa_method"] == "none"]
    sms = [c["customer_id"] for c in bank["customers"] if c["mfa_method"] == "sms"]
    print(f"{bank_name}: {len(bank['customers'])} customers, {len(ACTIONS)} actions, "
          f"{len(RULES)} rules, {len(events)} events")
    print(f"  no mfa: {no_mfa}")
    print(f"  sms only: {sms}")
