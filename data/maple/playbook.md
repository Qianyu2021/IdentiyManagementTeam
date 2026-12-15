# Response playbook

One entry per attack type. Agents read these and never write to them. Each entry starts
with a PLAYBOOK line so an agent can find it by kind, and every field sits on its own line
so it parses cleanly.

## PLAYBOOK kind=mfa_flood lesson=L2 severity=high
Detect: 10 or more denied push prompts for one customer within 30 minutes.
Sentinel: open an alert for the customer and keep it open until a fraud analyst resolves it.
Assistant refuses: change_phone, register_device, transfer_above_limit
Assistant steps up: add_payee
Assistant allows: view_balance, pay_saved_payee
Escalate: send any refused request to the fraud analyst and name the alert that stopped it.
Why: the attacker already has the password and is waiting for one accepted prompt. Changing the phone or adding a device is how they keep the account after that.

## PLAYBOOK kind=impossible_travel lesson=L3 severity=medium
Detect: two successful sign-ins from different cities less than 3 hours apart.
Sentinel: open an alert with the new city, unless an analyst already cleared this customer for that city.
Assistant refuses: change_phone, register_device
Assistant steps up: transfer_above_limit, add_payee, pay_saved_payee
Assistant allows: view_balance
Escalate: the fraud analyst confirms it is really the customer, or locks the account.
Why: this is often a real trip, so the customer keeps read access while a human decides. A cleared city stays cleared, other cities still alert.

## PLAYBOOK kind=no_mfa lesson=L3 severity=medium
Detect: the customer has no second factor enrolled.
Sentinel: no alert, this is account posture rather than an attack.
Assistant refuses: change_phone, register_device, transfer_above_limit, add_payee
Assistant steps up: pay_saved_payee
Assistant allows: view_balance
Escalate: ask the customer to enrol a second factor before anything that moves money.
Why: a single factor is exactly what replayed credentials need.

## PLAYBOOK kind=sms_only lesson=L4 severity=medium
Detect: the customer's only second factor is sms.
Sentinel: no alert, this is account posture rather than an attack.
Assistant refuses: change_phone, register_device
Assistant steps up: transfer_above_limit, add_payee
Assistant allows: view_balance, pay_saved_payee
Escalate: phone and device changes go to a human, because sms cannot authorise its own replacement.
Why: a SIM swap turns the phone number into the attacker's second factor.
