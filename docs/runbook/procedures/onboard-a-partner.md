# Onboard a partner

**When:** a new trading partner starts. **Takes:** an hour, plus the time to agree on the details.

[partner-onboarding.md](../../partner-onboarding.md) says what to tell the partner and what to set up. This is
the order for a safe start:

1. Agree on the rules in that document, above all: **upload as `.tmp`, then rename.**
2. Get one real sample of each message type, and check it: `uv run edi validate sample.edi`
3. Create the account and the folder, as described there. Start with `active: false` in `partner.yaml`.
4. Write the mapping files, and set `silent_after_hours`.
5. Change to `active: true`. Send the samples as the partner:
   `make send FILE=sample.edi PARTNER=partner-c`
6. Check on the dashboard that each is *Delivered*, and compare the JSON with the original.
7. Let the partner send a file themselves and fetch the CONTRL from `outbox`.
8. Commit the folder in `mappings/partners`.
9. Watch them for a week in Grafana, [Partners](http://localhost:3001/d/hub-partners).

**To stop:** `active: false`. Their files then stay in the inbox.
