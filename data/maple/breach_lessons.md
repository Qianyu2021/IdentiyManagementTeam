# Breach lessons

Four identity attacks that hit other companies, written up as pattern, weakness and rule.
Each lesson names the access rules in customers.json that it justifies, so an agent can
recall a lesson and say which rule it is applying and why.

## Lesson L1: a dormant account nobody was watching
Source: Microsoft, early 2024

Pattern: attackers sprayed common passwords across a large set of accounts and landed on
an old non-production account that had been left enabled. From there they pivoted into
places with far more access than that account itself had.

Weakness: an account kept working long after anyone needed it, and it had no second
factor at all. Spraying only has to succeed once.

Rule: never let a single factor authorise anything that moves money or changes how the
account is secured. Treat critical actions as needing a fresh second factor every time,
not a session that was opened hours ago.
Justifies rules: r6, r4.

## Lesson L2: push fatigue, then nobody noticed the account
Source: Uber, September 2022

Pattern: the attacker already had a working password and sent push approvals over and
over until the person accepted one to make it stop. Once inside, nothing treated that
account as compromised, so the attacker kept working in it freely.

Weakness: push approval with no number matching, and no system that marked the account
as under attack after a long run of denials.

Rule: a run of denied or ignored push prompts in a short window is an attack in progress,
not a flaky phone. Mark the account, freeze what the attacker would want next, and leave
read-only access alone so the real customer is not locked out of their own balance.
Justifies rules: r1, r3.

## Lesson L3: old credentials replayed from somewhere new
Source: Snowflake customer tenants, mid 2024

Pattern: credentials stolen from infected machines over previous years were replayed
against customer accounts. The ones that fell were single factor. Several belonged to
automation that had not changed its password in years.

Weakness: no second factor at all, no restriction on where a sign-in could come from, and
no alert when an account appeared from a place it had never been.

Rule: an account with no second factor cannot be trusted to do anything beyond reading.
A sign-in from an unfamiliar place or device is not proof of fraud on its own, but it is
enough to ask for another check before anything irreversible.
Justifies rules: r4, r7, r8.

## Lesson L4: the support desk handed the account over
Source: MGM Resorts, September 2023, and the SIM swap pattern generally

Pattern: the attacker found the target on a public profile, contacted support claiming to
be them, and asked for their second factor to be reset. Support granted it and the
attacker enrolled their own device. The SIM swap version is the same move against the
phone carrier: take over the number, then collect the one-time codes.

Weakness: the support channel had no view of what the security side was seeing. A reset
looked like a routine ticket rather than a security decision. And where the phone number
is the second factor, changing the number is enough to own the account.

Rule: never change a phone number, register a new device or reset a factor while an
attack is open on that account, whatever channel the request arrives through. Where SMS
is the only factor enrolled, it cannot be the thing that authorises its own replacement.
Route the request to a human fraud analyst and say which alert stopped it.
Justifies rules: r2, r5.
