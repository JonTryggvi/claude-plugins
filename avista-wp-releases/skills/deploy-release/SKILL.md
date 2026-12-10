---
name: deploy-release
description: Install released Avista plugins or themes on one or more client sites over SSH, in dependency order (Core, Digital ID, MyAccount, Subscriptions, ERP onboarding, then themes), with a backup per directory, maintenance mode that always comes back off, and checks after each site for versions, active state, new PHP fatals, the front page and caches. Use when the user says "install it on <site>", "deploy to <site>", "put v0.31.1 on production", "install the release on X and Y", "roll out Core to these sites", "push the update to the site now", or "roll back the plugin on X". Not for cutting the release itself (release-plugin, release-theme) and never for a beta on production.
---

# Install a release on client sites

`scripts/deploy.py` does the work. It reads first (`plan`), installs only with `--yes` (`apply`), and can
put the previous version back (`rollback`). This replaces the hand-typed
`scp … && ssh … "wp maintenance-mode activate && wp plugin install --force …"` that sessions rebuilt
dozens of times.

```bash
D=<this skill's directory>/scripts/deploy.py
python3 -I $D sites [query]          # what this Mac can reach, and where the details come from
python3 -I $D plan  --site <site-a> --site <site-b> --release Avista/Avista-Core@v2.29.0 --release Avista/Avista-Commerce-MyAccount
python3 -I $D apply (same arguments) --yes
python3 -I $D rollback --site <site> --slug avista-commerce-myaccount --yes
```

`--release OWNER/REPO` without a tag means the current Latest. A tag may be given as `@vX.Y.Z`.

## Which sites: the user's words in this request

The sites come from **the request you are answering now**, never from memory, a handoff, or an earlier
request. "Release it" is not "install it". "Install it on site A" names one site, not A and B.
On 2026-11-10 a release meant for one store was installed on a second one, and the user had to stop it.
If the request names no site, ask which.

## Where site details come from

`deploy.py` looks the site up in this order and never guesses:

1. The knowledge base site page `sites/<domain>.md`: `ssh_host`, `wp_root`, `home_url`.
2. The fleet map `~/.claude/avista-wp-fleet/ssh-hosts.json` (built by `fleet-setup`).
3. A `Host` block in `~/.ssh/config`.

A site in none of them is refused (exit 4). Run `setup-site-access` for it and add its KB page. Don't
type a host or `-i ~/.ssh/<key> user@host` by hand. `plan` also checks that the WordPress it reaches
answers for the site you meant: a non-standard `wp_root` that serves another domain blocks, a stale
`home_url` on the standard root only warns.

**Gaps are fixed in the run that finds them**, so the next session doesn't trip on them:

- A stale fleet-map entry (the site answers on its live domain, the map still has a temporary one):
  `plan` rewrites that entry's `home_url` and `domain` in place, keeping `ssh-hosts.json.bak`, and says
  so. It's this Mac's own cache, so no approval is needed.
- A stale KB page: `plan` names it. Update it with `kb-handoff` in this same session.
- A site with no KB page: create it with `kb-handoff`'s Start step once the deploy is done.
- A site that resolves nowhere: run `setup-site-access` for it now, with the host and user from the
  person or the Hub, then plan again.

## Workflow

1. **Plan.** Run `plan` with the sites and releases from the request. It downloads each release zip once
   (cached in `~/.cache/avista-deploy/`), checks it is a built zip with `vendor/`, and reads each site.
   Blockers stop `apply`:
   - a pre-release aimed at a production site (staging hosts only);
   - a downgrade;
   - maintenance mode already on;
   - the plugin is not installed there (`--allow-new` only when the request says to add it);
   - **drift**: the site's files differ from the release zip of the version it claims to run, so
     `--force` would wipe a hand edit. Back the edit into git first (`wp-prod-ssh-ops`), or pass
     `--allow-drift` once the user has said the edit can go.
   Same version on a site is skipped, not an error.
2. **Show the plan and wait.** One line per site: each plugin `from → to`, warnings, blockers. Get an
   explicit yes for *these* sites and *these* versions. An earlier approval does not carry over.
3. **Apply.** `apply … --yes` re-runs the plan and refuses if anything changed into a blocker. Then, one
   site at a time:
   - backs up each directory it will replace to `~/avista-deploy-backups/<slug>-<old>-<stamp>.tgz` on the
     server, and installs nothing if a backup fails;
   - maintenance mode on, a shell `trap` turns it off whatever happens;
   - `wp plugin|theme install <zip> --force` in dependency order, stopping at the first failure;
   - `wp cache flush`, Hummingbird `clear_cache( false )` for minify (never the bare call, which resets
     Asset Optimization settings), and the WPMU DEV static cache purge, each guarded;
   - checks: every version is the new one, active plugins are still active, maintenance is off, no new
     fatal in `php_errors.log`, and the home page answers 200.
   It stops at the first site that fails and leaves later sites untouched.
4. **Report.** Per site: versions, backups, purges, the HTTP code and `x-cache`. Say plainly what failed.

## When something is wrong afterwards

`rollback --site S --slug P --yes` restores the newest backup of `P` under maintenance mode, keeps the
pulled copy next to the backups, and purges the static cache. Ask first: it is a production change.

Caveats `deploy.py` can't fix, so tell the user when they apply:

- After a CSS or JS change, Hummingbird's critical CSS and the asset CDN can keep the old bundle. Only
  **Hummingbird → Asset Optimization → Clear cache** in wp-admin reliably rebuilds it.
- Verify the front end on a clean URL. A `?nocache=` query bypasses the static cache and looks fixed when
  visitors still get the old page.
