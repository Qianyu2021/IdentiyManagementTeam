"""identity guardian demo ui. run with: .venv/bin/streamlit run app.py"""
import inspect

import pandas as pd
import streamlit as st

from agents import RiskAgent, handle_request, brute_force_events, password_spray_events
from memory import Memory, FakeMemory, run, load_events

st.set_page_config(page_title="Identity Guardian", layout="wide")

BANK = "harbor"
CUSTOMERS = [
    "daniel.okafor", "anna.kowalski", "joan.pavlik", "walter.reyes",
    "lena.fischer", "tom.whitfield", "ben.novak", "priya.raman",
]
OTHER = "other (type below)"
SPRAY_TARGETS = ["joan.pavlik", "ben.novak", "tom.whitfield"]
DEFAULT_REQUEST = "change my phone number and raise my limit to $10,000"
COLORS = {"allow": "#1e8e3e", "step_up": "#e8710a", "refuse": "#d93025", "none": "#5f6368"}

FINDING_COLS = ["customer_id", "kind", "severity", "lesson", "status", "alert_id", "detail"]
REPORT_FINDING_COLS = ["kind", "severity", "detail", "lesson", "source", "alert_id"]
CONSTRAINT_COLS = ["kind", "lesson", "alert_id", "refuse", "step_up", "allow", "source"]
HISTORY_COLS = ["at", "type", "id", "customer", "kind", "action", "lesson",
                "decision", "city", "analyst", "detail"]
REASON_COLS = ["by", "id", "lesson", "decision", "why", "source", "alert_id"]


def _cell(v):
    """make one table cell plain text so streamlit never trips on mixed types."""
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return str(v)


def table(rows, cols):
    """show a list of dicts as a table with fixed columns, missing cells left blank."""
    data = [{c: _cell(r.get(c)) for c in cols} for r in rows or []]
    st.dataframe(pd.DataFrame(data, columns=cols), hide_index=True)


def call(label, factory):
    """run a memory or agent call. factory builds the call so construction errors are caught too.
    coroutines go through run(), never asyncio.run. errors show as st.error, not a crash."""
    try:
        out = factory()
        if inspect.iscoroutine(out):
            out = run(out)
        return out
    except Exception as exc:
        st.error(f"{label} failed: {type(exc).__name__}: {exc}")
        return None


def badge(text, color):
    """a big coloured box, used for the overall decision and the per-action decisions."""
    return (f'<span style="background:{color};color:white;padding:4px 10px;border-radius:6px;'
            f'font-weight:700">{text}</span>')


# ---- session state: telemetry and memory objects ----
if "events" not in st.session_state:
    st.session_state.events = call("load telemetry", lambda: load_events(BANK)) or []

# ---- sidebar ----
with st.sidebar:
    st.markdown(f"**Bank:** {BANK}")
    memory_on = st.toggle("Memory ON", value=True)
    use_fake = st.checkbox("Use FakeMemory (dev)", value=False)

    st.divider()
    st.subheader("Telemetry")
    st.caption(f"{len(st.session_state.events)} events")
    if st.button("Simulate brute force on walter.reyes"):
        new = call("brute force sim", lambda: brute_force_events("walter.reyes")) or []
        st.session_state.events = st.session_state.events + new
    if st.button("Simulate password spray"):
        new = call("password spray sim", lambda: password_spray_events(SPRAY_TARGETS)) or []
        st.session_state.events = st.session_state.events + new
    if st.button("Reset telemetry"):
        st.session_state.events = call("load telemetry", lambda: load_events(BANK)) or []

# one memory object per mode, kept in session_state so it survives reruns.
if use_fake:
    mode = "fake"
elif memory_on:
    mode = "on"
else:
    mode = "off"

mem_key = f"memory_{mode}"
if mem_key not in st.session_state:
    try:
        if mode == "fake":
            st.session_state[mem_key] = FakeMemory(BANK)
        elif mode == "on":
            st.session_state[mem_key] = Memory(BANK)
        else:
            st.session_state[mem_key] = Memory(BANK, enabled=False)
    except Exception as exc:
        st.error(f"could not build memory ({mode}): {type(exc).__name__}: {exc}")
        st.stop()
mem = st.session_state[mem_key]
events = st.session_state.events

st.title("Identity Guardian")
st.caption(f"memory mode: {mode} | backend: {mem.backend} | enabled: {mem.enabled}")

tab_risk, tab_req, tab_analyst, tab_log = st.tabs(
    ["Risk Agent", "Customer request", "Fraud analyst", "Memory log"])

# ---- 1. risk agent ----
with tab_risk:
    st.subheader("Sentinel scan over telemetry")
    st.caption(f"{len(events)} events. the scan opens alerts in memory.")
    if st.button("Run risk scan"):
        with st.spinner("scanning telemetry..."):
            findings = call("risk scan", lambda: RiskAgent(mem).scan(events))
        if findings is not None:
            st.session_state.findings = findings
    if "findings" in st.session_state:
        table(st.session_state.findings, FINDING_COLS)

    st.divider()
    st.subheader("Assess a customer")
    risk_cid = st.selectbox("Customer", CUSTOMERS, key="risk_customer")
    if st.button("Assess"):
        with st.spinner("assessing..."):
            report = call("assess", lambda: RiskAgent(mem).assess(risk_cid))
        if report is not None:
            st.session_state.report = report

    report = st.session_state.get("report")
    if report:
        st.caption(f"report for {report['customer_id']}")
        c1, c2 = st.columns(2)
        c1.metric("Risk score", f"{report['score']} / 100")
        c2.metric("Level", report["level"])

        st.markdown("**Findings**")
        table(report["findings"], REPORT_FINDING_COLS)
        st.markdown("**Constraints**")
        table(report["constraints"], CONSTRAINT_COLS)
        st.markdown("**History**")
        table(report["history"], HISTORY_COLS)
        with st.expander("Lessons"):
            for lid, text in (report.get("lessons") or {}).items():
                st.markdown(f"**{lid}**")
                st.write(text)

# ---- 2. customer request (identity agent) ----
with tab_req:
    st.subheader("Identity Agent: customer request")
    choice = st.selectbox("Customer", CUSTOMERS + [OTHER], key="req_choice")
    if choice == OTHER:
        req_cid = st.text_input("Customer id", key="req_other").strip()
    else:
        req_cid = choice
    text = st.text_input("Request", value=DEFAULT_REQUEST, key="req_text")

    if st.button("Send"):
        if not req_cid:
            st.warning("enter a customer id first")
        else:
            with st.spinner("checking identity, risk and memory..."):
                result = call("request", lambda: handle_request(
                    mem, req_cid, text, events=events))
            if result is not None:
                st.session_state.result = result
                st.session_state.result_alerts = []
                if result["new_alerts"]:
                    # fetch the open alerts once so the warnings can show kind and detail.
                    st.session_state.result_alerts = call(
                        "open alerts", lambda: mem.open_alerts(req_cid)) or []

    res = st.session_state.get("result")
    if res:
        st.caption(f"customer {res['customer_id']}")
        overall = res["overall"]
        label = overall.replace("_", " ").upper()
        st.markdown(
            f'<div style="background:{COLORS.get(overall, COLORS["none"])};color:white;'
            f'padding:16px;border-radius:8px;text-align:center;font-size:28px;font-weight:700">'
            f'{label}</div>', unsafe_allow_html=True)

        st.write(res["reply"])
        known_alerts = st.session_state.get("result_alerts") or []
        for aid in res["new_alerts"]:
            hit = next((a for a in known_alerts if a.get("id") == aid), None)
            if hit:
                st.warning(f"Risk Agent opened alert {aid}: {hit.get('kind')} ({hit.get('detail')})")
            else:
                st.warning(f"Risk Agent opened alert {aid}")

        st.markdown("**Identity verdict**")
        iv = res["identity"]
        c1, c2, c3 = st.columns(3)
        c1.metric("Verified", "yes" if iv["verified"] else "no")
        c2.metric("Account state", iv["account_state"])
        c3.metric("MFA method", iv["mfa_method"] or "n/a")
        login = iv["login"] or {}
        st.caption(
            f"login: {login.get('location', '-')} / {login.get('device', '-')} | "
            f"known location: {iv['known_location']} | known device: {iv['known_device']}")
        if iv["notes"]:
            st.caption("\n".join(f"- {note}" for note in iv["notes"]))

        risk = res["risk"]
        st.metric("Risk score", f"{risk['score']} / 100",
                  delta=risk["level"], delta_color="off")

        st.markdown("**Action decisions**")
        if not res["decisions"]:
            st.caption("no action recognised in the request")
        for d in res["decisions"]:
            color = COLORS.get(d["decision"], COLORS["none"])
            st.markdown(
                f"**{d['action']}** (risk {d['risk'] or 'unknown'}): "
                f"{badge(d['decision'].replace('_', ' ').upper(), color)}",
                unsafe_allow_html=True)
            if d["reasons"]:
                table(d["reasons"], REASON_COLS)
            else:
                st.caption("no rule or playbook applies")

# ---- 3. fraud analyst ----
with tab_analyst:
    st.subheader("Fraud analyst: resolve open alerts")
    flash = st.session_state.pop("flash", None)
    if flash:
        st.success("written to memory:")
        st.code(flash)

    a_cid = st.text_input("Customer id", value="daniel.okafor", key="analyst_cid").strip()
    # loaded alerts per customer id, so resolve forms persist across reruns.
    loaded = st.session_state.setdefault("analyst_alerts", {})
    if st.button("Load open alerts", disabled=not a_cid):
        loaded[a_cid] = call("open alerts", lambda: mem.open_alerts(a_cid)) or []
    if a_cid not in loaded:
        st.caption("click 'Load open alerts' to fetch this customer's alerts")
    alerts = loaded.get(a_cid, [])
    if a_cid in loaded and not alerts:
        st.caption("no open alerts for this customer")
    for a in alerts:
        with st.form(f"resolve_{a['id']}"):
            st.markdown(f"**{a['id']}** {a['kind']} (lesson {a['lesson']}): {a['detail']}")
            c1, c2 = st.columns(2)
            analyst = c1.text_input("Analyst", value="priya")
            decision = c2.selectbox("Decision", ["allow", "lock"])
            city = c1.text_input("City", value="London, GB")
            note = c2.text_input("Note")
            if st.form_submit_button("Resolve"):
                with st.spinner("writing correction and running improve..."):
                    entry = call("resolve", lambda: mem.resolve_alert(
                        a["id"], a_cid, analyst, decision, city, note))
                if entry is not None:
                    st.session_state.flash = entry
                    # reload this customer's list so the resolved alert drops out.
                    loaded[a_cid] = call("open alerts", lambda: mem.open_alerts(a_cid)) or []
                    st.rerun()

# ---- 4. memory log ----
with tab_log:
    st.subheader("Alerts log (newest first)")
    c1, c2, c3 = st.columns(3)
    c1.metric("Backend", mem.backend)
    c2.metric("Memory enabled", "yes" if mem.enabled else "no")
    c3.metric("Mode", mode)
    # logs kept per mode so a switched backend never shows another backend's log.
    logs = st.session_state.setdefault("memory_logs", {})
    if st.button("Load memory log"):
        logs[mode] = call("alert log", lambda: mem.alert_log())
    if mode not in logs:
        st.caption("click 'Load memory log' to fetch the log")
    elif logs[mode] is not None:
        log = sorted(logs[mode], key=lambda e: e.get("at", ""), reverse=True)
        table(log, HISTORY_COLS)
