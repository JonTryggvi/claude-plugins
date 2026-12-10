---
name: wp-security-audit
description: Read-only security pass over a production WordPress site — exposed files and user enumeration from outside, security headers, custom REST routes with a missing or __return_true permission check, risky files in uploads (and whether they're downloadable), recently changed PHP files, wp-config flags and permissions, pending updates, administrators, Defender, and SPF/DMARC — then a numbered findings list by severity and a report in the site's shell repo. Use when the user says "security audit", "audit the production site", "is this site secure", "check the site for vulnerabilities", "öryggisúttekt", "plan an in-depth security audit", or after a suspected compromise. Changes nothing; fixes are separate, approved steps.
---

# Security audit of a production site

Past audits each rebuilt the same checks by hand: a curl loop over exposed paths, header checks, a find
in uploads, a REST route review, and `dig` for SPF and DMARC. One script now runs them all, so the
session's time goes into judging the findings instead.

## Step 0

Follow `wp-prod-ssh-ops` Step 0 for the site: SSH entry, WP-CLI check, the shell repo's CLAUDE.md. The
script needs only `php` with `wp-load.php` on the server.

## Step 1 — Run it (read-only)

```bash
python3 -I "${CLAUDE_SKILL_DIR}/scripts/wp_audit.py" --host <ssh-host> --url https://<site> [--days 45] [--json]
```

- **Outside:** about 14 GET requests to the live site, plus one HEAD for each group of risky upload
  files. That's light, but it's still live traffic; don't loop it.
- **Server:** one ssh call. It writes a temp PHP file in `/tmp` and removes it.
- **DNS:** `dig` for SPF and DMARC.

Keep `--json` output in the shell repo as evidence: `production-notes/security-audit-<date>.json`.

## Step 2 — Judge the findings

The script is a sieve, not a verdict. Before you report a finding, check it:

- **Custom REST routes** with `__return_true` or no permission check are listed one by one. Many are
  meant to be public: an eID callback, an email-verify link. Each of those must then validate its own
  input (a signed token, a nonce, a state parameter). Read the callback's code (`grep` the route in
  `wp-content`) and say which it is. Vendor routes that are public by design (WooCommerce Store API,
  Jetpack) are summarised as info.
- **Upload files** are fetched from outside. A `403` or `404` means present but not served. Only `200`
  is exposure.
- **Recently changed PHP:** tie each one to an update, a WP Code Box save or a deploy. Anything you
  can't tie to something is the finding that matters most.
- **Pending updates:** say whether each is security-relevant from the plugin's changelog, if you can
  read it. Don't guess.

## Step 3 — Report

Write `production-notes/security-audit-<date>.md` in the shell repo and commit it locally (no remote).
It holds:

1. a numbered findings list, high first, each with its evidence and what fixing it would take;
2. what was checked and found fine, in one short list;
3. what this pass can't see: the server config beyond WordPress, Cloudflare/WAF rules, other sites on
   the host, the database contents.

Give the user the same numbered list in chat, so they can answer by number.

## Fixes

Nothing in this skill changes the site. Each fix is its own step, approved by the user:

- snippets and config go through `wp-prod-ssh-ops`;
- plugin code goes to its repo with `handoff-prompt`;
- DNS goes to whoever runs the domain.

A summary for the client is a draft through `client-thread`. It never names another client or site.
