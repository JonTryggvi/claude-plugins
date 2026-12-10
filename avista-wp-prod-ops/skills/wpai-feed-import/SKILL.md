---
name: wpai-feed-import
description: Diagnose and fix a WordPress + WooCommerce catalogue that comes in through WP All Import from an Avista hub feed — a WP Code Box "stitcher" snippet that pages the hub and writes one file, WPAI imports that read it, and EasyCron jobs that drive them. Covers the import that is always one run stale, imports stuck triggered or processing, the hub call timing out, mangled import paths, a reconcile gate that blocks an import, and checking or wiring the EasyCron two-job pattern. Use when the user says "the import didn't pick up the changes", "products are stale on the site", "run the import twice to get the data", "the WP All Import is stuck", "the nightly import failed", "Product imports blocked: needs_review", "check the EasyCron jobs", "wire up EasyCron", or mentions the stitcher, pmxi or WP All Import.
---

# WP All Import feeds from the hub

Several client sites get their catalogue the same way:

1. A **stitcher**, a WP Code Box 2 PHP snippet, pages an avistaconnect hub endpoint (Uniconta, DK+, BC)
   and writes one flat JSON file under `uploads/wpallimport/files/`.
2. One or more **WP All Import (Pro)** imports of type `file` read it. WPAI copies the file into its own
   snapshot under `uploads/wpallimport/uploads/<hash>/` and imports in chunks.
3. **EasyCron** drives it headless: one job stitches and triggers, another drains the queue.

The code lives on production. Follow `wp-prod-ssh-ops` for access, backups and snippet edits, including
its Step 0 (SSH entry, WP-CLI check, shell repo CLAUDE.md). Many of these hosts have no WP-CLI, so this
skill uses `php` with `wp-load.php` throughout.

## Step 1 — Read the state (read-only, one ssh call)

```bash
"${CLAUDE_SKILL_DIR}/scripts/wpai_status.sh" <ssh-host> [wp-root]
```

It reports:

- each import's flags (`triggered`, `processing`, `executing`), `last_activity`, counts, and whether its
  stored `path` is mangled;
- whether the stitched source file exists. `missing` between runs is normal: WPAI reads its snapshot;
- the newest snapshots, which are what the last runs actually read, and the newest run logs;
- the snippets that hook `pmxi_before_xml_import` or define a refresh trigger;
- whether a cron key is set (never the key itself), and recent import-related PHP errors.

Read the newest run log for the import in question with `cat` over SSH before you form a theory.

## Step 2 — Match the symptom

| Symptom | Cause | Fix |
|---|---|---|
| The first import after a change brings in **old** data; a second run brings the new | The stitcher refreshes in `pmxi_before_xml_import`, but WPAI snapshots the file **before** that hook fires, on both the UI and cron paths. No WPAI hook fires earlier | Invert the order: stitch first, then hand off to WPAI's runner. See `references/stitcher-pattern.md` |
| An import stays `triggered` or `processing` and never finishes | Job A runs without Job B, or a run died mid-chunk | Check that both EasyCron jobs are on. If `last_activity` is over 30 minutes old, resetting the flags is the fix, but it's a production write, so ask first |
| The nightly run fails with a timeout on the hub call | `wp_remote_get` defaults to 5 seconds, and a large ERP page takes longer | Give the stitcher's hub calls an explicit `timeout`. Find out from the hub log whether the hub itself was slow |
| The stored path repeats `/wpallimport/files/` | Old WPAI save quirk | Harmless: WPAI strips the repeats when it resolves the file. Leave it |
| "Product imports blocked: needs_review" mail | The site's reconcile gate stopped an import whose numbers looked wrong | Read why in the gate's log or mail. Don't bypass the gate or rerun past it without the user |
| The site returns 500 after a snippet edit | A WP Code Box fatal, often "Cannot redeclare" | Every function-defining snippet needs `if (!function_exists(…))`. Fix the row, check that `original_code` matches `code` |

## Step 3 — The stitcher fix

`references/stitcher-pattern.md` holds the working code. It adds two entry points to the stitcher class:

- **manual (admin):** stitch, then redirect into WPAI's own chunked Run Import screen;
- **headless (cron):** authorise with WPAI's `cron_job_key` (constant-time compare), stitch, then
  `(new \Wpai\Scheduling\Import())->trigger($import)`.

Both set a short skip transient so the old `pmxi_before_xml_import` hook, which stays as a fallback,
doesn't fetch again during the run. Never run a whole import inline in one web request: it takes
minutes and hits the gateway timeout.

Deploy it as a snippet edit through `wp-prod-ssh-ops`: back up the table, `php -l`, update `code` and
`original_code`. Then verify:

1. Load WordPress once with a `wp-load.php` one-shot and check that the class, the methods and the three
   `admin_post*` hooks exist. **Don't call `do_action('init')`** in a one-shot: it re-runs every snippet
   and can fatal on another snippet's unguarded function.
2. The home page returns 200.
3. The headless URL with no key and with a wrong key returns 403 and triggers nothing.
4. End to end: hit the trigger, then the processing URL, and watch `imported`/`count` climb to the end.

## Step 4 — EasyCron

It needs two jobs per import, enabled together:

- **Job A** (for example nightly): `…/wp-admin/admin-post.php?action=<prefix>_refresh_trigger&feed=<feed>&key=<cron key>`
- **Job B** (every 2 minutes): `<site>/wp-load.php?import_key=<cron key>&import_id=<id>&action=processing`.
  When idle it returns "not triggered", which is harmless.

Use the **v1** API (`https://api.easycron.com/v1`, header `X-API-Key`). The older `/rest/` API is
deprecated and has no groups. The key is `EASYCRON_API_KEY` in `~/.claude/.env`; never print it. Read
the current jobs with one request:

```bash
curl -s -H "X-API-Key: $(sed -n 's/^EASYCRON_API_KEY=//p' ~/.claude/.env)" https://api.easycron.com/v1/cron-jobs
```

Create jobs disabled (`"status": 0`) inside a group named for the site, and show the user the schedule
before enabling. The group field is `cron_job_group_id` when creating and `group_id` when reading.
Creating or enabling jobs changes a live schedule, so wait for the user's go-ahead.

## Gotchas

- In zsh, `UID` and `GID` are read-only. A deploy script that assigns to them aborts.
- A change to a snippet's `code` is live on the next request. There's no file cache.
- The hub endpoint and its ERP are the avistaconnect session's to fix. If the cause is there, write the
  brief with `handoff-prompt`; don't patch the hub from the site's session.
