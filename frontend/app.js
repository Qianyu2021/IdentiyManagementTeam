// harbor bank front end. talks to the backend over the contract in frontend/README.md.
// open with ?mock=1 to run without a backend, ?api=http://host:port to point elsewhere.

const params = new URLSearchParams(location.search);
// served by the demo server at /bank, talk to that same server. opened any other way, assume :8000
const SAME_ORIGIN = location.protocol.startsWith("http") && location.pathname.startsWith("/bank");
const API = (params.get("api") || window.HARBOR_API || (SAME_ORIGIN ? location.origin : "http://localhost:8000")).replace(/\/$/, "");
const MOCK = params.get("mock") === "1";
const PATHS = {
  login: "/api/login",
  attempt: (id) => `/api/login/${encodeURIComponent(id)}`,
};
const POLL_MS = 1500;
const MIN_CHECK_MS = 900;   // keep "checking" on screen long enough to read
const HELP_LINE = "1-800-555-0142";

// display details for the demo customers. decisions never come from here, only from the backend.
const PEOPLE = {
  "daniel.okafor": {
    name: "Daniel Okafor", first: "Daniel", device: "iPhone-2000", location: "San Francisco, US",
    accounts: [["Everyday Checking", "4417", 2914.03], ["Savings", "9032", 6120.00]],
    activity: [["Metro Water", "Dec 13", -38.60], ["Northline Telecom", "Dec 12", -71.00],
               ["Payroll deposit", "Dec 12", 2875.00], ["Greenfield Gas", "Dec 10", -52.44]],
  },
  "anna.kowalski": {
    name: "Anna Kowalski", first: "Anna", device: "Pixel-2001", location: "San Francisco, US",
    accounts: [["Premier Checking", "4821", 12480.16], ["Savings", "7710", 38205.40]],
    activity: [["Heathrow Express, London", "Dec 15", -31.40], ["Greenfield Gas", "Dec 13", -84.20],
               ["Payroll deposit", "Dec 12", 4150.00], ["Northline Telecom", "Dec 11", -62.00]],
  },
  "priya.raman": {
    name: "Priya Raman", first: "Priya", device: "MacBook-2002", location: "Austin, US",
    accounts: [["Everyday Checking", "2268", 3206.77], ["Savings", "5514", 9940.12]],
    activity: [["Sunrise Rentals, rent", "Dec 14", -1650.00], ["Metro Water", "Dec 13", -41.18],
               ["Payroll deposit", "Dec 12", 3280.00], ["Greenfield Gas", "Dec 9", -56.90]],
  },
  "joan.pavlik": {
    name: "Joan Pavlik", first: "Joan", device: "iPhone-2018", location: "Dallas, US",
    accounts: [["Everyday Checking", "3350", 1822.45], ["Savings", "6641", 4310.00]],
    activity: [["Lone Star Electric", "Dec 14", -96.12], ["Payroll deposit", "Dec 12", 2410.00],
               ["Metro Water", "Dec 11", -33.80], ["Greenfield Gas", "Dec 9", -47.25]],
  },
  "walter.reyes": {
    name: "Walter Reyes", first: "Walter", device: "Pixel-2019", location: "Chicago, US",
    accounts: [["Everyday Checking", "5127", 2240.90], ["Savings", "8803", 11750.25]],
    activity: [["Lakeshore Transit", "Dec 14", -24.00], ["Payroll deposit", "Dec 12", 3015.00],
               ["Northline Telecom", "Dec 11", -68.00], ["Metro Water", "Dec 8", -39.15]],
  },
  "lena.fischer": {
    name: "Lena Fischer", first: "Lena", device: "Pixel-2004", location: "Chicago, US",
    accounts: [["Everyday Checking", "7742", 4105.38], ["Savings", "1196", 15620.00]],
    activity: [["Prairie Grocers", "Dec 14", -112.47], ["Payroll deposit", "Dec 12", 3640.00],
               ["Greenfield Gas", "Dec 10", -58.10], ["Northline Telecom", "Dec 9", -64.00]],
  },
  "ben.novak": {
    name: "Ben Novak", first: "Ben", device: "MacBook-2011", location: "Boston, US",
    accounts: [["Everyday Checking", "2985", 2788.16], ["Savings", "4408", 7305.60]],
    activity: [["Harbor Line Transit", "Dec 14", -35.00], ["Payroll deposit", "Dec 12", 2990.00],
               ["Metro Water", "Dec 11", -44.30], ["Greenfield Gas", "Dec 9", -61.75]],
  },
};

const PRESETS = {
  attacker: { username: "daniel.okafor", device: "unknown-device", location: "Unknown" },
  anna:     { username: "anna.kowalski", device: "Pixel-2001",     location: "London, GB" },
  priya:    { username: "priya.raman",   device: "MacBook-2002",   location: "Austin, US" },
  priyalagos: { username: "priya.raman",  device: "MacBook-2002",   location: "Lagos, NG" },
  joan:     { username: "joan.pavlik",   device: "iPhone-2018",    location: "Miami, US" },
  lena:     { username: "lena.fischer",  device: "Pixel-2004",     location: "Lagos, NG" },
  walter:   { username: "walter.reyes",  device: "Pixel-2019",     location: "Chicago, US" },
  ben:      { username: "ben.novak",     device: "MacBook-2011",   location: "Denver, US" },
};

// ---------------------------------------------------------------- api

function normalize(r) {
  // tolerant of field names, so small backend differences do not break the page
  const raw = String(r.status ?? r.decision ?? r.result ?? r.outcome ?? "").toLowerCase();
  let status = "error";
  if (["allowed", "allow", "ok", "success", "active"].includes(raw)) status = "allowed";
  else if (["blocked", "block", "refused", "refuse", "denied", "deny", "locked", "lock"].includes(raw)) status = "blocked";
  else if (["review", "pending", "push_back", "step_up", "hold", "alert"].includes(raw)) status = "review";
  return {
    status,
    locked: ["locked", "lock"].includes(raw),
    attemptId: r.attempt_id ?? r.attemptId ?? r.id ?? r.alert_id ?? null,
    alertId: r.alert_id ?? r.alertId ?? r.alert?.id ?? null,
    reason: r.reason ?? r.message ?? r.detail ?? "",
    analyst: r.analyst ?? r.resolved_by ?? null,
    name: r.customer_name ?? r.name ?? null,
  };
}

async function http(method, path, body) {
  const res = await fetch(API + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`${method} ${path} returned ${res.status}`);
  return res.json();
}

const realApi = {
  login: (body) => http("POST", PATHS.login, body),
  attempt: (id) => http("GET", PATHS.attempt(id)),
};

// mock backend, for building the page before the real one is up
const mockApi = (() => {
  const attempts = {};
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  return {
    async login(b) {
      await sleep(1800);
      const id = "T-" + Math.random().toString(16).slice(2, 6).toUpperCase();
      let r;
      if (b.customer_id === "daniel.okafor" && b.device !== PEOPLE["daniel.okafor"].device) {
        r = { status: "blocked", alert_id: "A-3F2C", reason: "20 denied sign-in prompts in 18 minutes" };
      } else if (b.customer_id === "anna.kowalski" && b.location !== PEOPLE["anna.kowalski"].location) {
        r = { status: "review", alert_id: "A-91B0", reason: "San Francisco, then London 2 hours later" };
      } else {
        r = { status: "allowed" };
      }
      attempts[id] = { ...r, attempt_id: id, at: Date.now() };
      return attempts[id];
    },
    async attempt(id) {
      const a = attempts[id];
      if (a.status === "review" && Date.now() - a.at > 8000) Object.assign(a, { status: "allowed", analyst: "fraud team" });
      return a;
    },
  };
})();

const api = MOCK ? mockApi : realApi;

// ---------------------------------------------------------------- ui

const $ = (id) => document.getElementById(id);
const els = {
  gate: $("gate"), form: $("signin"), username: $("username"), password: $("password"),
  context: $("context"), formError: $("form-error"),
  status: $("status"), beacon: $("beacon"), title: $("status-title"), body: $("status-body"),
  facts: $("status-facts"), back: $("status-back"),
  account: $("account"), whoName: $("who-name"), greeting: $("greeting"), verified: $("verified"),
  accountsRows: $("accounts-rows"), activityRows: $("activity-rows"), signout: $("signout"),
  demoToggle: $("demo-toggle"), demo: $("demo"), demoApi: $("demo-api"),
};

let ctx = { device: null, location: null };
let pollTimer = null;
let session = 0;   // bumps on every new sign-in so a stale poll never touches the screen

function money(n) {
  const s = Math.abs(n).toLocaleString("en-US", { style: "currency", currency: "USD" });
  return n < 0 ? `−${s}` : s;
}

function contextFor(username) {
  if (ctx.device && ctx.location) return ctx;
  const p = PEOPLE[username];
  return p ? { device: p.device, location: p.location } : { device: "unknown-device", location: "Unknown" };
}

function describeContext(c) {
  if (!c.location || c.location === "Unknown") return "Signing in from an unrecognized device and location";
  return `Signing in from ${c.location} on ${c.device}`;
}

function showForm() {
  session++;
  clearTimeout(pollTimer);
  els.status.hidden = true;
  els.form.hidden = false;
  els.account.hidden = true;
  els.gate.hidden = false;
  els.formError.textContent = "";
  els.form.querySelector("button[type=submit]").disabled = false;
}

function setFacts(rows) {
  els.facts.innerHTML = "";
  for (const [k, v] of rows) {
    if (!v) continue;
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd"); dd.textContent = v;
    els.facts.append(dt, dd);
  }
}

function showStatus(state, title, body, facts = [], backLabel = null) {
  els.form.hidden = true;
  els.status.hidden = false;
  els.beacon.dataset.state = state;
  els.title.textContent = title;
  els.body.textContent = body;
  setFacts(facts);
  els.back.hidden = !backLabel;
  if (backLabel) els.back.textContent = backLabel;
}

function showAccount(username, verifiedNote) {
  clearTimeout(pollTimer);
  const p = PEOPLE[username] || { name: username, first: username, accounts: [], activity: [] };
  els.gate.hidden = true;
  els.account.hidden = false;
  els.whoName.textContent = p.name;
  els.greeting.textContent = `Good afternoon, ${p.first}`;
  els.verified.hidden = !verifiedNote;
  els.verified.textContent = verifiedNote || "";
  els.accountsRows.innerHTML = p.accounts.map(([n, last4, bal]) =>
    `<tr><td>${n}<span class="sub">Account ending ${last4}</span></td><td class="num">${money(bal)}</td></tr>`).join("");
  els.activityRows.innerHTML = p.activity.map(([n, d, amt]) =>
    `<tr><td>${n}<span class="sub">${d}</span></td><td class="num ${amt < 0 ? "out" : "in"}">${money(amt)}</td></tr>`).join("");
  window.scrollTo(0, 0);
}

function render(username, c, r, cameFromReview) {
  if (r.status === "allowed") {
    const note = cameFromReview
      ? `Our fraud team confirmed your sign-in from ${c.location}.`
      : null;
    showAccount(username, note);
    return;
  }
  if (r.status === "blocked") {
    if (cameFromReview || r.locked) {
      showStatus("blocked", "We couldn't confirm this sign-in",
        "Our fraud team locked this account to keep it safe. Call us and we'll help you get back in.",
        [["Reference", r.alertId], ["Call us", HELP_LINE]], "Back to sign in");
    } else {
      showStatus("blocked", "We blocked this sign-in",
        "Someone may be trying to get into this account. We stopped this sign-in and paused phone number, device and payee changes until our fraud team reviews it.",
        [["What we noticed", r.reason], ["Reference", r.alertId], ["Call us", HELP_LINE]], "Back to sign in");
    }
    return;
  }
  if (r.status === "review") {
    showStatus("review", "We're checking it's really you",
      `This sign-in from ${c.location} is new for your account, so a fraud specialist is reviewing it now. This page updates on its own.`,
      [["What we noticed", r.reason], ["Reference", r.alertId]], "Cancel sign-in");
    return;
  }
  showForm();
  els.formError.textContent = "Something went wrong signing you in. Try again.";
}

async function poll(username, c, attemptId, mySession) {
  if (mySession !== session) return;
  try {
    const r = normalize(await api.attempt(attemptId));
    if (mySession !== session) return;
    if (r.status === "review") {
      pollTimer = setTimeout(() => poll(username, c, attemptId, mySession), POLL_MS);
    } else {
      render(username, c, r, true);
    }
  } catch (err) {
    console.warn("poll failed, retrying", err);
    pollTimer = setTimeout(() => poll(username, c, attemptId, mySession), POLL_MS * 2);
  }
}

els.form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const username = els.username.value.trim().toLowerCase();
  if (!username) { els.formError.textContent = "Enter your username."; els.username.focus(); return; }
  if (!els.password.value) { els.formError.textContent = "Enter your password."; els.password.focus(); return; }

  const c = contextFor(username);
  const mySession = ++session;
  els.formError.textContent = "";
  showStatus("checking", "Checking this sign-in", "This takes a few seconds.");

  const started = Date.now();
  try {
    const raw = await api.login({ customer_id: username, password: els.password.value, device: c.device, location: c.location });
    const wait = MIN_CHECK_MS - (Date.now() - started);
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
    if (mySession !== session) return;
    const r = normalize(raw);
    render(username, c, r, false);
    if (r.status === "review" && r.attemptId) {
      pollTimer = setTimeout(() => poll(username, c, r.attemptId, mySession), POLL_MS);
    }
  } catch (err) {
    console.error(err);
    if (mySession !== session) return;
    showForm();
    els.formError.textContent = `Can't reach Harbor Bank at ${API}. Check that the backend is running.`;
  }
});

els.username.addEventListener("input", () => {
  ctx = { device: null, location: null };
  els.context.textContent = PEOPLE[els.username.value.trim().toLowerCase()]
    ? describeContext(contextFor(els.username.value.trim().toLowerCase())) : "";
});

els.back.addEventListener("click", showForm);
els.signout.addEventListener("click", () => { showForm(); els.password.value = ""; });

// presenter controls
els.demoToggle.addEventListener("click", () => {
  const open = els.demo.hidden;
  els.demo.hidden = !open;
  els.demoToggle.setAttribute("aria-expanded", String(open));
});
els.demo.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => {
  const p = PRESETS[b.dataset.preset];
  showForm();
  els.username.value = p.username;
  els.password.value = "harbor-demo";
  ctx = { device: p.device, location: p.location };
  els.context.textContent = describeContext(ctx);
  els.demo.hidden = true;
  els.demoToggle.setAttribute("aria-expanded", "false");
  els.form.querySelector("button[type=submit]").focus();
}));
els.demoApi.textContent = MOCK ? "Mock backend" : `Backend: ${API}`;
