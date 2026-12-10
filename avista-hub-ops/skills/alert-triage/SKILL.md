---
name: alert-triage
description: Triage the avistaconnect hub's ERP alerts in Slack — read the alert channel directly (no searching for it), pull out each alert's client, order and error, discard alerts sent by a developer's local hub, check each order against the ERP, and return one numbered list of causes and proposed fixes. Use when the user says "error on slack", "new <client> error on slack", "the all seeing eye", "#theallseeingeye", "DK order api error", "Error in createing BC order", "health alert", "CREDENTIAL PROBLEM", "UNREACHABLE", "BC export failed", or pastes an alert. Read-only; fixes go through order-sync-triage on approval.
---

# Hub alerts in Slack

The hub posts ERP failures and health-monitor findings to one Slack channel. Sessions used to spend three to five Slack searches finding that channel before reading it. Don't search. The channel id is in the private reference.

## 1. Read the reference, then the channel

- Read the private client reference: its "Slack alerts" section (channel id, message shapes, error classes) and its per-client table. Set `H="<this skill's base directory>/../../scripts/hubops.py"`. Run `python3 -I "$H" reference` and read the file it prints (the private client reference in the knowledge base; see the overview skill for how it is found). If it prints a NOTE, pass it on. If it fails, tell the user to run the avista-kb `kb-setup` skill. Don't copy the reference from a colleague or rebuild it from memory files.
- Read the channel with the Slack connector's read-channel tool and that **channel id**. Go back to the alert the user mentioned, or 48 hours when they didn't say. If the user pasted the alert, start from the paste and read the channel only for context.

## 2. Parse each alert

For every alert, note:
- **client**: the client key or name in the text, or the `(client <post id>)` label;
- **order**: Woo order id. `VEF-<id>` in BC, `web_<id>` in DK+;
- **error text** and its **class**: timeout, 400, 401/403, 404, 503, health `auth` / `unreachable`, held (`duplicate_check_unavailable`), total mismatch.

**Discard alerts from a local hub.** A developer's avistaconnect.test posts to the same channel and looks identical. The post id in the message tells them apart: the reference lists hub and local ids. For a client not listed there, compare with the live list:

```bash
H="<this skill's base directory>/../../scripts/hubops.py"
python3 -I "$H" clients
```

Twice an alert from a local hub was blamed on production, and once a hub flag was switched off on that wrong basis.

## 3. Classify

Use the reference's error classes and recurring-causes table. The rules that went wrong before:
- **A timeout means "unknown"**, not "failed". DK+ usually created the invoice. Look it up.
- **A DK+ 400 "Unable to connect" / "operation has timed out" created nothing.** These are 400s, not 5xx.
- **A health `auth` alert is not proof of an expired secret.** Check for a TLS reset in the hub's log, and get token-request evidence, before anyone rotates.
- `DK invoice recovered` means the hub already backfilled it. No action.

For each order:

```bash
python3 -I "$H" lookup <client_key> <order-id>
python3 -I "$H" errors "VEF-<order-id>"      # or "web_<order-id>" for DK+
```

## 4. Report

One numbered list, newest first, so the user can answer by number:

```
1. <client> · order <id> · <error class> · ERP has it: yes/no · cause · proposed action
```

Proposed actions are one of: no action (already recovered), backfill the number, client fixes data then re-push, re-push, rotate credentials (the client's admin does it), code fix in the hub (brief for an AvistaConnect session).

Group repeated alerts for the same cause (one expired secret can mean 100+ orders) instead of listing each one.

## 5. Hand off

- Fixes go through `order-sync-triage`, one approval for the listed orders.
- A message to the client goes through the voice skill, naming only that client's orders.
- Don't poll the hub's public URL more often than every 10 minutes: its WAF locks out the IP.
