---
name: order-sync-triage
description: Find out why a WooCommerce order did not reach the client's ERP (DK+, Business Central or Uniconta) through the avistaconnect hub, and fix it without a duplicate document or a customer email — read the order's sync meta and webhook deliveries on the site, check whether the ERP holds the order anyway, read the hub's error log, then backfill the meta or re-deliver the webhook once, on approval. Use when the user says "order X didn't land in DK+/BC/Uniconta", "pöntun stopp", "no VEF number", "the order isn't in BC", "re-push the order", "resend to the ERP", "stuck in processing", or after alert-triage names an order. Read-only until the user approves a write.
---

# Order didn't reach the ERP

The flow is: a WooCommerce webhook on the client site POSTs the order to the avistaconnect hub, the hub calls the ERP, then writes the ERP's number back onto the order through the site's Woo REST API. A failure can happen at any of the three hops. **WooCommerce never retries**, and the hub answers 200 even when the ERP rejected the order, so the Woo log says `200 OK` for orders that never arrived.

## Before you start

- **Client specifics** (hub post ids, site SSH hosts, which ERP, the client's quirks, the catalogue of recurring causes) are in the private client reference. Read its per-client table and its "Recurring causes" section. Run `python3 -I "$H" reference` and read the file it prints (the private client reference in the knowledge base; see the overview skill for how it is found). If it prints a NOTE, pass it on. If it fails, tell the user to run the avista-kb `kb-setup` skill. Don't copy the reference from a colleague or rebuild it from memory files. (`$H` is set in the next step.)
- The script, from this skill's base directory:

  ```bash
  H="<this skill's base directory>/../../scripts/hubops.py"
  ```

  Every command except `redeliver` is read-only. `python3 -I "$H" --help` lists them.
- Identify the `client_key` (never a post id: hub and local ids differ), the site's SSH host and the order id.

## 1. Read the order on the site

```bash
python3 -I "$H" order <site-ssh-host> <order-id>            # --root DIR if WordPress isn't in ~/site/public_html
```

This works on sites without WP-CLI. It shows:
- the order's status;
- the sync meta: `_order_bc_data` holds BC's reply or error, `_order_exported` / `_order_exported_uniconta` mean it was sent, and `_dk_invoice_id`, `_dk_order_id`, `_uniconta_order_*` hold the ERP's numbers;
- the webhooks (id, topic, target, failure count);
- the Action Scheduler deliveries for this order.

It reads meta through `wc_get_order()`, so HPOS sites are covered. `wp post meta get` sees nothing on HPOS sites.

## 2. Does the ERP hold it anyway?

```bash
python3 -I "$H" lookup <client_key> <order-id>
```

- **DK+**: invoices with reference `web_<id>`. After a cURL 28 timeout DK+ usually *did* create the invoice. Only the reply was lost.
- **BC**: `salesOrders` (and `salesInvoices` where the client's API has them) by `VEF-<id>`. The script tries both `externalDocumentNumber` and `externalDocumentNo`, because custom APIs differ. If the client's API has no invoices (404), a posted order won't show. Then check the site's order status and notes instead.
- **Uniconta**: orders and invoices by `OrderNumber`. Read-back lags up to about 10 minutes after insert.

An empty result is only evidence if the same query finds a neighbouring order that you know exists. Run one as a positive control before you say "not in the ERP".

## 3. What did the hub say?

```bash
python3 -I "$H" errors "VEF-<id>"        # BC
python3 -I "$H" errors "web_<id>"        # DK+
python3 -I "$H" errors "BC Error" --lines 20
```

## 4. Decide

| What you found | Do |
|---|---|
| The ERP has the document, the site has no number | **Backfill, never re-push.** Set the number on the order (`$order->update_meta_data()` + `save()` on HPOS sites) and add a private order note. A write: get a yes first. |
| The ERP rejected it for a data reason (item missing or blocked, customer blocked, bad date, unknown property, shipment method…) | The data is fixed first: by the client in their ERP, or on the site. Re-delivering before that just fails again. The reference's causes table names the fix. |
| Transport failure, hub maintenance, timeout with no document, or the hub held it (`duplicate_check_unavailable`) | Re-deliver once (step 5). |
| Credentials (AADSTS7000222/7000215, `Bearer false`, dead DK+ key) | The client or Jón rotates the secret, then re-deliver everything that failed meanwhile. A TLS reset to `login.microsoftonline.com` is not an expired secret: don't rotate on it. |

Never extend "nothing was created" from one error class to another. A DK+ 400 "Unable to connect" created nothing. A timeout is unknown until you look.

## 5. Re-deliver (write, needs approval per order list)

Show the user the numbered list of orders, the reason each one is safe to re-push, and the webhook id. Then, on a yes:

```bash
python3 -I "$H" redeliver <site-ssh-host> <order-id> --webhook <id> --yes
```

The script:
- refuses when the order already carries an ERP number or export flag;
- delivers that one webhook synchronously, with no status change;
- blocks `wp_mail` for its own process and reports any email it stopped (`emails_blocked`). The hub's write-back arrives as a separate REST request that the block doesn't cover. It only sets meta and changes no status, so WooCommerce sends nothing, but a site plugin that emails on meta updates would. If `emails_blocked` is non-empty, tell the user what was stopped;
- prints the hub's response and the sync meta afterwards. The hub writes the number back over REST, so if the meta is still empty, run `order` again a minute later.

Re-run `lookup` to confirm the ERP now has it.

Never use these instead:
- **A status flip** (processing → on-hold → processing). It emails the customer, and on some sites fires eKey or stock side effects.
- **A resend from the local hub** (avistaconnect.test). It talks to the live ERPs, and its write guards have holes.
- **A re-push of an order the ERP already has.** Under some DK+ strategies that creates a second sales order.

**Batches:** list stuck orders right before and right after. Orders placed during the batch get missed otherwise.

## 6. Close out

- Write one line in the site's production notes or project memory: the order, the cause, what was done.
- A client email goes through the voice skill. It names this client's orders only.
- If the cause is in the hub's code, write a brief for a session in the AvistaConnect repo. Don't change the hub from here.
- Don't poll the hub's public URL more often than every 10 minutes: its WAF locks out the IP. SSH reads are fine.
