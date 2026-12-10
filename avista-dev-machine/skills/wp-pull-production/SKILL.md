---
name: wp-pull-production
description: Refresh a Local (by Flywheel) site from a production WordPress site over SSH and make the copy safe — back up the Local database, take a lean production dump (bulk log and queue tables as schema only, database password never leaving the server), import, search-replace the URLs, then switch off importers, caches, security and outbound-mail plugins, online payment gateways, WooCommerce webhooks and pending scheduled actions, and point media at production. Optionally syncs plugins and themes without touching local git checkouts. Use when the user says "pull production to local", "refresh the local site from prod", "get a fresh copy of the live database", "I need production data locally", or "sync local with live". Never into a test bed.
---

# Pull production into a Local site

Past pulls (one shop and one hub client, for example) were improvised each time: a lean dump that
skips bulk tables, rsync, `search-replace`, then deactivating the plugins that would act on the copy.
This skill does that in one script, built on `local-wp`'s `localwp.py`.

**A copy of production holds customer data.** It stays on this Mac in the Local site. Don't attach it to
anything, commit it, or upload it. The script deletes the production dump after import unless you pass
`--keep-dump`.

## Step 1 — Which sites

- **Production:** the SSH host and WordPress root, from the site's KB page or the fleet map. Run
  `deploy.py sites <name>` from `avista-wp-releases` to look it up, and follow `wp-prod-ssh-ops` Step 0 if
  the host is missing.
- **Local:** an existing Local site, by name or domain (`localwp.py sites`). Create it in Local first if
  it doesn't exist; this script doesn't create sites. Test beds (`avistacommerce`, `avistaplugindev`) and
  any domain not ending in `.test` or `.local` are refused.

## Step 2 — Plan (read-only)

```bash
python3 -I "${CLAUDE_SKILL_DIR}/scripts/pull.py" plan --host <ssh-host> --local <local site> [--root ~/site/public_html] [--code]
```

It shows production's home URL, table prefix, database size and how much will actually come over. Bulk
tables come over as schema only: Action Scheduler, logs, events, sessions, form entries, analytics,
search indexes. It names the Local site whose **whole database will be replaced**, and with `--code` the
local git checkouts that rsync will leave alone.

Show the user the plan and get a yes before running.

## Step 3 — Run

```bash
python3 -I "${CLAUDE_SKILL_DIR}/scripts/pull.py" run --host <ssh-host> --local <local site> [--code] [--blank <option> …] --yes
```

In order, it:

1. dumps the Local database to `~/.cache/avista-pull/` (owner-only); this is the way back;
2. takes the lean production dump, reading the database credentials on the server;
3. imports it, then search-replaces production's home URL and `//domain` with the Local site's, skipping
   `guid`;
4. makes the copy safe:
   - deactivates WP All Import and its add-ons, Hummingbird, Defender, Wordfence, other caches and
     every SMTP or SendGrid plugin;
   - turns off every payment gateway except bank transfer, cheque and cash on delivery;
   - pauses WooCommerce webhooks and cancels pending scheduled actions;
   - sets the site to discourage search engines;
   - blanks each `--blank` option;
   - adds `mu-plugins/avista-prod-media.php` so media loads from production instead of copying uploads;
5. with `--code`, rsyncs production's `plugins/` and `themes/`, skipping caches and every folder that is
   a git checkout locally;
6. flushes the cache and deletes the production dump.

The report lists `credential_like_options_left`: options that look like tokens, API keys or hub URLs.
**Read it before placing a test order.** A copy that still holds the hub token can push a test order
into the client's real ERP. Blank those with `--blank` on the next run, or with
`localwp.py wp option update <name> ''`, after checking with the user which ones matter.

Mail from the copy goes to Local's Mailpit once the SMTP plugins are off. Check that with a password
reset to a test account.

## If something fails

Each step stops at the first failure and says where things are:

- dump failed: Local is untouched;
- import failed: restore with `localwp.py mysql --site <local> < <backup file>`.

Nothing is ever written to production. The production side is read-only (`mysqldump`, `rsync` from it).
