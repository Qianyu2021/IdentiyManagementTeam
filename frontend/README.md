# Harbor Bank front end

The customer side of the demo: the bank's sign-in page. Daniel's attacker, Anna in London,
and Priya at home all sign in here, while the backend console shows what the agents are doing.

Plain HTML, CSS and JavaScript. No build step.

## Run it

```sh
python3 -m http.server 5500 -d frontend
```

Then open one of these:

| URL | Use |
|---|---|
| `http://localhost:5500/` | real backend at `http://localhost:8000` |
| `http://localhost:5500/?api=http://localhost:9000` | real backend somewhere else |
| `http://localhost:5500/?mock=1` | no backend, built-in mock, for building and rehearsing |

The small Demo button in the bottom right corner fills in who is signing in and from where:

| Preset | customer_id | device | location | Expected |
|---|---|---|---|---|
| Attacker, as Daniel | daniel.okafor | unknown-device | Unknown | blocked |
| Anna, from London | anna.kowalski | Pixel-2001 | London, GB | review, then allowed after the analyst approves |
| Priya, at home | priya.raman | MacBook-2002 | Austin, US | allowed |

## What the backend needs to provide

The page calls two endpoints. Everything else (the live log, the analyst buttons, the
memory toggle) lives on the backend's console page.

### `POST /api/login`

Request:

```json
{"customer_id": "anna.kowalski", "password": "harbor-demo", "device": "Pixel-2001", "location": "London, GB"}
```

Response:

```json
{
  "attempt_id": "T-8C21",
  "status": "review",
  "reason": "San Francisco, then London 2 hours later",
  "alert_id": "A-91B0"
}
```

`status` is one of:

| status | Page shows |
|---|---|
| `allowed` | the account page |
| `blocked` | "We blocked this sign-in", with `reason` and `alert_id` as the reference |
| `review` | "We're checking it's really you", then polls until the analyst decides |
| `locked` | "We couldn't confirm this sign-in" |

`reason` is shown to the customer as "What we noticed", so write it in plain words, like
`20 denied sign-in prompts in 18 minutes`. `alert_id` is shown as the reference number. Use
the same id the console shows, so the judges can match the two screens.

The page also accepts `allow`, `block`, `pending` and a few other spellings, but stick to the
four above.

### `GET /api/login/{attempt_id}`

Same response shape as the login call. The page polls it every 1.5 seconds while the status
is `review`. When the analyst approves on the console, return `allowed`. When they lock the
account, return `locked`. Optionally include `"analyst": "priya"`.

### CORS

The page runs on port 5500 and the backend on 8000, so the backend has to allow it. For
FastAPI:

```python
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
```

Or serve this folder from the backend itself and open it on the backend's own port:

```python
from fastapi.staticfiles import StaticFiles
app.mount("/bank", StaticFiles(directory="frontend", html=True), name="bank")
```

## Timing

A login that writes an alert to memory takes about 3 seconds once the backend is warm, and
about 10 seconds for the first write after the backend starts. The page shows "Checking this
sign-in" for as long as the call takes, so warm the backend up before the demo.

## Files

```
frontend/index.html   markup for sign in, outcome, and account
frontend/styles.css   harbor palette; the beacon colour is the sign-in outcome
frontend/app.js       api calls, mock backend, presets, rendering
```

Account balances and activity on the account page are display only, written into `app.js`.
Every security decision comes from the backend.
