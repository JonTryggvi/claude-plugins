---
name: customer-login-triage
description: Find out why a customer can't sign in to an Avista WooCommerce site (emailed code, magic link, Kenni eID or password) — trace the account, every mail sent to it and the sign-in requests in the access log in one read-only call, then match the pattern (code never sent, mail suppressed or bounced, link opened by a mail scanner, double submit, spent handle, rate limits, wrong or duplicate email, blocked account, no password ever set). Use when the user says "X can't log in", "kemst ekki inn", "a customer didn't get the login code", "the magic link is invalid", "another user having issues logging in", "customer login problems in this email", or forwards a client's login complaint. Read-only; fixes go to the plugin repo.
---

# Why can't this customer sign in?

The same chase has come up in about a dozen sessions: find the account, then the mail, then the
access log, then work out what happened in between. This skill does that in one call and gives you a
pattern table to match against.

**The login model is Core's, not this skill's.** Avista sites move invoice customers off passwords onto an
emailed code, a magic link or Kenni eID, and keep a password route reachable for staff. The reasons and
the current state are in Avista Core's `docs/auth/login-model.md`. Read it there before you explain the
model to a client. Don't restate it from memory.

## Step 0

Follow `wp-prod-ssh-ops` Step 0 for the site (SSH entry, WP-CLI check). This skill needs only `php` and
`wp-load.php`.

## Step 1 — Trace (read-only, one ssh call)

```bash
"${CLAUDE_SKILL_DIR}/scripts/login_trace.sh" <ssh-host> <customer email or login> [hours=48]
```

It returns:

- **account:** id, roles, registered date, whether it has a password, any block or lock meta, a parent
  account, and other users with the same email;
- **mail:** each Gravity SMTP event to that address in the window, with status, service (usually
  SendGrid) and subject, the event log for anything not `sent`, and whether the address is suppressed;
- **requests:** access-log lines for the sign-in paths, with status codes. Query strings are cut, so
  codes and tokens never print. These lines are site-wide; narrow them to the customer's IP once a mail
  time or a complaint gives you one (`grep <ip>` over SSH).

## Step 2 — Match the pattern

| What the trace shows | What happened | Next |
|---|---|---|
| No account, or the account has another address | They typed an address we don't have. B2B buyers often use a personal one | Tell the user which address the account has. Moving it is a decision for the client |
| Two users share the email | The sign-in picks one of them | Name both IDs. Merging them is a decision, not a fix |
| A code request in the log but **no mail event** | The request never sent anything: a rate limit, a spent handle, or a bug | Compare times against the limits in the code (ACMA's `Login_Flow`: `LINK_LIMIT` per IP, `TARGET_LIMIT` per account). A "sent" page with no mail after a successful sign-in is the spent-handle resend bug |
| Mail event `failed`, or the address suppressed | Provider refused or bounced it | The event log says why. Removing a suppression is the client's or our call, not automatic |
| Mail `sent`, then the link is "invalid" or "already used" | A mail scanner (Safe Links, Mimecast) opened the link before the person did, and used it up | Check for a GET on the link from a datacenter IP seconds after the send. The fix belongs in the plugin (confirm step or code), not on the site |
| Code POST answered 499, then later POSTs refused | Double submit: the first request signed them in, but the browser dropped it | Known pattern. They can request a new code. The fix is in the plugin's form |
| Many 200s on the code form with no session | Wrong or expired code typed repeatedly | Check the code's lifetime in the mail template against the gap between send and use |
| Block or lock meta on the account | Signed out on purpose (an ERP block, for example) | Say which flag. Don't clear it |
| No password ever set, and they try `wp-login.php` | Expected under the passwordless model | Point them to the code or eID route. See the login model |

When nothing matches, say what the trace does show, with times, and what you couldn't see (another
mail plugin, a rotated log, Cloudflare in front).

## Step 3 — Report and route

1. **To the user:** the timeline in UTC, the pattern, and the evidence lines. Mask IPs and addresses
   when you quote log lines into anything that leaves the chat.
2. **A reply to the client** goes through `client-thread` and the user's voice skill, as a draft. Leave
   out log details, other customers and internal names.
3. **A plugin bug** (Core or ACMA) is fixed in that plugin's repo. Write the brief with `handoff-prompt`
   and put the evidence in it. Don't patch the plugin on production from here.

Read-only throughout. Don't change accounts, suppressions or settings as part of a diagnosis.
