---
name: avista-hub-ops-overview
description: Overview of the avista-hub-ops plugin — what its three skills do, the bundled hubops script, the private reference file it needs, and its safety rules. Use when the user asks "what does avista-hub-ops do", "how do I triage ERP alerts", "what's in this plugin", or right after installing it.
---

# avista-hub-ops — overview

Client storefronts never talk to an ERP directly. A WooCommerce webhook sends each order to the avistaconnect hub, the hub calls DK+, Business Central or Uniconta, and then writes the ERP's number back onto the order. This plugin covers the three jobs that kept coming back in sessions:
1. reading the hub's Slack alerts;
2. chasing an order that never arrived;
3. reading a client's ERP.

Before this plugin, each session rebuilt them from scratch.

## What's in the box

| Skill | What it does | When to use it |
|---|---|---|
| `alert-triage` | Reads the alert channel by id (no searching), parses client, order and error per alert, drops alerts from a developer's local hub, checks each order against the ERP, and returns one numbered list of causes and fixes. | "error on slack", an alert pasted in, a health alert. |
| `order-sync-triage` | Reads the order's sync meta and webhook deliveries on the site, checks whether the ERP has it anyway, reads the hub's error log, then on approval backfills the number or re-delivers the webhook once. | "order X isn't in DK+/BC/Uniconta", "re-push", "stuck in processing". |
| `erp-lookup` | Read-only ERP questions through the production hub: customers by kennitala, ledgers, price contracts, items and web visibility, BC OData and Uniconta tables. | "is this customer in DK+", "did they mark the items for the web". |

All three use `scripts/hubops.py`. Run `python3 -I scripts/hubops.py --help` for its commands.

## Prerequisites

- SSH to the hub (`ssh avistaconnect.com` must work: a Host block in `~/.ssh/config`) and to the client sites. `avista-dev-machine:setup-site-access` sets these up.
- **The private reference** `~/.claude/avista-hub/reference.md`. It holds client specifics: hub post ids, site hosts, ERP per client, header names, the alert channel id, the catalogue of recurring causes and the open questions. It stays out of this repo because the marketplace mirror is public. Copy it from a colleague's machine, or rebuild it from the knowledge base. Never commit it.
- The Slack connector, for `alert-triage`.

## Safety rules

- Everything is read-only except `hubops.py redeliver`. That command refuses orders the ERP already numbered, delivers one webhook synchronously with no status change, blocks `wp_mail` for its own process, and needs `--yes` after the user approves the order list.
- No status flips: they email the customer. No resends from the local hub: it talks to the live ERPs.
- Credentials are read and used on the server. Allow-listed routes only. No metered registry calls.
- Don't poll the hub's public URL more often than every 10 minutes: its WAF locks out the IP.
