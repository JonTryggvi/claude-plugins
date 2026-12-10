---
name: erp-lookup
description: Read a client's ERP (DK+, Business Central or Uniconta) through the production avistaconnect hub — customers by kennitala, ledgers, price contracts and discounts, items and web visibility, stock, invoice PDFs, BC OData tables, Uniconta tables — with a bundled script that only allows read routes and keeps the client's credentials on the server. Use when the user asks "is this customer in DK+", "has the client marked the products for the web", "check the price contract in BC", "what does Uniconta say for this debtor", "look up kennitala X", "did they create the item", or any question answered by reading the ERP. Not for writes; not for metered registry lookups.
---

# Read the ERP through the hub

Sessions used to write a new one-off script for every ERP question: a `bcq.sh`, a `new DkPlusApi(131)` one-shot, a local-hub require. Use the script instead. It runs on the **production** hub over SSH, calls the hub's own read routes as the client (the client's header pair is read and used on the server, never printed), and refuses anything that isn't on its read-only allow-list.

```bash
H="<this skill's base directory>/../../scripts/hubops.py"
python3 -I "$H" clients                                   # client_key, post, ERP for every live client
python3 -I "$H" get <client_key> <route> [name=value ...]
python3 -I "$H" lookup <client_key> <order-id>            # is this web order in the ERP?
```

Client specifics (which ERP each client uses, custom BC namespaces, field names, quirks) are in the private client reference, section "Read-only query recipes". Read it first for that client. Run `python3 -I "$H" reference` and read the file it prints (the private client reference in the knowledge base; see the overview skill for how it is found). If it prints a NOTE, pass it on. If it fails, tell the user to run the avista-kb `kb-setup` skill. Don't copy the reference from a colleague or rebuild it from memory files.

## Common reads

| Question | Route |
|---|---|
| Customer by kennitala | `<ns>/<key>/customers` with `kennitala=<kt>` **and** `filter=CompanyRegNo eq '<kt>'` (DK+ and BC honour the first, Uniconta the second) |
| Customer ledger | DK+ `avista-dk-plus/get-customer-transactions/<key>` `customer_no=…`; BC `avista-bc-cloud/get-user-ledgers/<key>` `customer_no=…`; Uniconta `avista-uniconta/<key>/customer-transactions` |
| Price contract, discounts | `avista-bc-cloud/user-discounts/<key>` `ssn=…`; `avista-dk-plus/get-user-discounts/<key>`; `avista-uniconta/<key>/user-discounts` `customer=…` |
| Items, web visibility | `avista-dk-plus/get-items-paged/<key>` `page=1 per_page=100`; `avista-dk-plus/get-item-search/<key>` `q=…`; `avista-bc-cloud/get-items/<key>`; `avista-uniconta/<key>/tables/InvItemClient` |
| Any BC table | `avista-bc-cloud/bc-odata-tables/<key>/<entity>` with `$filter=… $top=… $select=…` |
| Any allowed Uniconta table | `avista-uniconta/<key>/tables/<Table>` `page=1 per_page=200` |
| What the client has switched on | `avista/client-capabilities/<key>` |

Example, one BC item by number (single-quote each argument so the shell leaves `$filter` alone):

```bash
python3 -I "$H" get <key> 'avista-bc-cloud/bc-odata-tables/<key>/items' "\$filter=number eq '<item-no>'" '$top=1'
```

Output is JSON, cut at 20,000 characters. Set `HUBOPS_MAX` to raise the limit, and narrow the query with `$select` and `$top` rather than reading whole tables.

## Reading the answers

- **Prove absence with a positive control.** Run the same query for a record you know exists. A filter the ERP didn't understand can return nothing, and on Uniconta it can return the whole table.
- `total_count` higher than the rows returned, with no match, means a configuration problem, not a missing customer.
- BC custom APIs name fields differently from the standard API (`externalDocumentNo` vs `externalDocumentNumber`). Probe one row without `$select` to see the real field names.
- BC bodies with `code: Internal_ServerError` are often permission errors: read the message, not the code.
- The data is the client's. Report what the integration sees, not a judgement on their bookkeeping or balances. Never offer to enter data in their ERP.

## Refused on purpose

- **Writes**, including GET routes that write (`register-bc-webhooks`, `get-bc-meta` stores meta), `update-customer`, `create-customer`, `order-send`.
- **Routes that print secrets** (`get_global`, `delivery-note-hook-url`).
- **Metered registry lookups** (`avista-registry`, `avista-skatturinn`). These spend Skatturinn quota or paid Ferli credits. Ask before running one by hand, and count the calls first.
- **The local hub.** avistaconnect.test talks to the same live ERPs with stale configuration, and some of its write guards have holes. Read production through this script instead.
