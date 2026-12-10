# avista-hub-ops

Triage avistaconnect ERP alerts, chase orders that never reached DK+, Business Central or Uniconta, and read a client's ERP through the hub. All of it runs from Claude Code over SSH.

| Skill | Purpose |
|---|---|
| `alert-triage` | Read the hub's Slack alerts, classify each one, check the orders against the ERP, and propose fixes. |
| `order-sync-triage` | Diagnose one order end to end, then backfill the ERP number or re-deliver the webhook once, on approval. |
| `erp-lookup` | Read-only ERP queries through the production hub's own routes. |
| `avista-hub-ops-overview` | What the plugin does and what it needs. |

## `scripts/hubops.py`

Standard library only. It runs PHP on the remote host from stdin (`wp eval-file -` on the hub, `php` with `wp-load.php` on client sites), so nothing is written to the remote disk.

```
clients                          client_key, hub post and ERP for every live client
lookup KEY ORDER                 does the ERP already hold this web order?
get KEY ROUTE [name=value ...]   an allow-listed read route on the hub, called as the client
errors PATTERN [--lines N]       matching lines from the hub's php_errors.log
order HOST ORDER [--root DIR]    the order's sync meta, webhooks and recent deliveries on the site
redeliver HOST ORDER --webhook ID --yes [--root DIR]
                                 WRITE: one synchronous webhook delivery with wp_mail blocked
```

`HUB_SSH` overrides the hub's SSH alias (default `avistaconnect.com`). `HUBOPS_MAX` raises the 20,000-character output cap on `get`.

## Private reference

Client specifics live in `~/.claude/avista-hub/reference.md` on each machine (mode 600): client names, hub post ids, site hosts, header names, the alert channel and known open issues. **Never commit it here.** This repo is mirrored to a public repository for the marketplace.
