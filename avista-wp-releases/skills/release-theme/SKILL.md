---
name: release-theme
description: Ship a new version of an Avista WordPress theme via GitHub Releases — bump version, commit, push, tag and release as a pre-release, verify the built zip, then mark it Latest. Also cuts beta pre-releases that the updater never offers to production. Use when the user says "release the theme", "ship a theme release", "publish a new theme version", "tag and release the theme", "bump the theme version", "cut a theme beta", "ship a theme beta", "theme pre-release", "do a full circle", "full PR circle", "full release circle", or when ready to deploy theme updates through the PUC auto-updater pipeline. Do not use for plugins (release-plugin handles those) or for themes that don't have the auto-updater wired up (run setup-theme-autoupdate first).
---

# Ship a new theme release

Bump the theme's `style.css` version, commit and push, create the GitHub release as a **pre-release**, verify the workflow attached the right zip, and only then mark it **Latest**. The theme must already have the auto-updater wired up — if it doesn't, route the user to `setup-theme-autoupdate` first.

Two modes, as in `release-plugin`:

- **Normal release** (`vX.Y.Z`), the default. It ends with the release marked Latest.
- **Beta** (`vX.Y.Z-beta.N`). It stays a pre-release and is never marked Latest. Only sites with `define( 'AVISTA_UPDATE_CHANNEL', 'beta' );` are offered it. The full beta rules are in `release-plugin` → "Beta mode" and apply here unchanged.

"Do a full circle" / "full PR circle" / "full release circle" are nicknames for this end-to-end flow — they mean run the workflow below from pre-flight through verify, not just one of the steps.

**Marking a release Latest is a fleet-wide rollout.** WPMU DEV Hub Automate with "update all" installs whatever the updater offers, on its schedule (mostly Sundays 00:00 UTC). To keep a site off a release, switch that site's Automate setting in the Hub to selected plugins/themes. See `release-plugin` → "What marking a release Latest does".

## Workflow

### Step 1 — Pre-flight

- **Branch.** A normal release ships from `main`. A beta ships from the branch that holds the work (a feature branch pushed to `origin`, or `main`). Record it as `BRANCH`. The working tree is clean.
- **The branch is in sync with `origin`.** Run `git fetch origin "$BRANCH" --tags --quiet`, then verify `git rev-parse HEAD` equals `git rev-parse "origin/$BRANCH"`. If local is behind, the release would ship stale code — stop and tell the user to `git pull --rebase` and rerun. If local is ahead with commits that aren't on the remote, those commits would be in the release; confirm with the user that's intended. (`--tags` matters: release tags are created on the remote by `gh release create` and are never pulled back automatically.)
- The theme's `style.css` has a valid `Version:` header (read it; record the current value).
- **The build workflow fires for pre-releases.** The scaffold is `.github/workflows/release-theme.yml`, but check the trigger, not the filename:

  ```bash
  grep -nE "types:|prerelease|if:" .github/workflows/*.yml
  ```

  It must trigger on `release: types: [published]`, which fires for pre-releases too. Stop and fix the workflow first if the only trigger is `released`, or if anything is guarded by `github.event.release.prerelease`. The scaffolded workflow uploads with `softprops/action-gh-release@v2`. When v2 finds an existing release it keeps that release's `prerelease` flag (`src/github.ts`, read 2026-10-20), so a pre-release stays a pre-release. For a beta, the workflow file must exist on `BRANCH`.
- `gh` CLI is authenticated (`gh auth status`).
- **Switch `gh` to the correct account for this repo.** Check the remote URL with `git config --get remote.origin.url`, then:
  - `*github.com[:/]JonTryggvi*` → `gh auth switch --user JonTryggvi`
  - `*github.com-avista[:/]Avista*` or `*github.com[:/]Avista*` → `gh auth switch --user jontryggviAvista`
  Do this silently — only report if the switch fails. Confirm the active account with `gh api user --jq .login`.
- **Record the current Latest release**, the newest *non*-pre-release:

  ```bash
  R=<owner>/<repo>
  LATEST=$(gh api "repos/$R/releases/latest" --jq .tag_name)
  ```

  A `404` means no stable release yet, so treat `LATEST` as empty. Do **not** use `git describe --tags`, which reports the nearest beta as "the last release".
- **Nothing shipped or in flight is left out** (normal release). Once `LATEST` is known:

  ```bash
  git merge-base --is-ancestor "$LATEST" HEAD || echo "HEAD does not contain $LATEST"
  for t in $(git tag -l 'v*-beta.*'); do
    [ "$(printf '%s\n%s\n' "$LATEST" "$t" | sort -V | tail -1)" = "$t" ] \
      && ! git merge-base --is-ancestor "$t" HEAD && echo "beta not in HEAD: $t"
  done
  git branch -r --no-merged "origin/$BRANCH" --sort=-committerdate \
    --format='%(committerdate:short) %(refname:short)' | head -10
  ```

  - `HEAD does not contain $LATEST` stops the release. The fixes in `LATEST` were cut from another branch and this release would drop them. Merge `LATEST` into `main` first.
  - A beta above `LATEST` that `HEAD` doesn't contain is work this release leaves out. Ask whether it belongs before bumping. Promoting the wrong branch is how a v1.2.0 had to be recut on 2026-10-30.
  - Unmerged branches newer than `LATEST`: list them in the Step 2 summary. Ask only when the user's description of the release covers their work. Don't block on them.
- **Production drift**, when this request also asks to install the release. Before bumping, run `deploy-release`'s read-only plan against the current Latest for the sites the request names:

  ```bash
  python3 -I <deploy-release>/scripts/deploy.py plan --site <site> --release "$R@$LATEST"
  ```

  A drift warning means a site runs files that differ from its release, usually a hand edit made on production. Get that change into `BRANCH` before cutting the release, or the install wipes it.
- **Check the updater.** Run `grep -n "name_regex\|vcs_update_detection_strategies" functions.php inc/*.php 2>/dev/null`. Record the asset regex as `THEME_RE`, e.g. `'/islandiamagica\.zip($|[?&#])/i'`. If there is no `vcs_update_detection_strategies` filter, the installed updater still has PUC's tag fallback. In that case, do not cut a beta that outranks `LATEST` until the theme has the retrofit (`setup-theme-autoupdate` → "Retrofit an existing updater"). Having the filter in the source is not enough. The rule holds until the first release carrying it has reached the fleet, about a week under Hub Automate.
- **The tests passed on this exact commit**, the one you are about to bump: `SHA=$(git rev-parse HEAD)` after the sync check. The bump commit only changes the version, so this run is the gate. The test workflows are the ones under `.github/workflows/` that run on `push` or `pull_request`, i.e. everything except the build workflow:

  ```bash
  grep -nA3 "^on:" .github/workflows/*.yml
  SHA=$(git rev-parse HEAD)
  gh run list -R "$R" --workflow <test-workflow>.yml --commit "$SHA" \
    --json event,status,conclusion,databaseId --jq '.[] | [.event, .status, .conclusion, .databaseId] | @tsv'
  ```

  Every run listed must be `completed` with `success`. A failure stops the release: name the failing job and show `gh run view <databaseId> -R "$R" --log-failed`. A run still in progress: `gh run watch <databaseId> -R "$R" --exit-status`, or ask. No run for this commit: never assume green. Commits ahead of `origin` have none, so push `BRANCH` first, once the user has confirmed them, and wait for the run. A commit already on `origin` with no run gets `gh workflow run <test-workflow>.yml -R "$R" --ref "$BRANCH"` if the workflow has `workflow_dispatch`; otherwise ask. That includes a beta branch with no PR open when the tests run on `push` only for `main`: pushing it starts nothing. No test workflow at all: say so in the report and carry on. The reason is in `release-plugin` → Step 1: ACMA shipped two releases on a red "Tests" run.
- **A pull request merged for the release needs green checks.** The full-circle nicknames don't include merging a PR. If the user asks for one to be merged first, `gh pr checks <number> -R "$R"` must pass in full (`--watch` waits for pending checks). After the merge, pull `main` and run Step 1 again: the merge commit has a run of its own.

If anything is dirty or missing, report it and stop — and do not release from a stale branch.

### Step 2 — Determine the next version

Compare the `style.css` version with `LATEST` and read `git log "$LATEST"..HEAD --oneline` (the whole history if `LATEST` is empty).

**Normal release:**

- **Header equals `LATEST`** → a normal bump, using the guide below.
- **Header carries `-beta.N`** → a promotion. Propose the bare `X.Y.Z`, after checking that it is above `LATEST` and that `gh release view vX.Y.Z -R "$R"` fails. If `vX.Y.Z` already exists, propose the next patch.
- **Header is a bare version above `LATEST`** → a bump was committed but never released. If `gh release view "v<header>"` finds nothing, offer to release the existing header version. If it finds a pre-release, offer to resume at Step 6.

**Beta:** `X.Y.Z-beta.N`. `X.Y.Z` is the final version this work will ship as, and `N` is one more than the highest `git tag -l "vX.Y.Z-beta.*" --sort=-v:refname`, starting at 1. Use only `-beta.N`, never a feature name in the version; the reason is in `release-plugin` → Step 2. Put the branch in the release title.

Semver guide:

- **major** (X.0.0) — breaking template changes, removed page templates, dropped post-type support, anything that would break a site running this theme.
- **minor** (x.Y.0) — new templates, new theme features, new hooks/filters.
- **patch** (x.y.Z) — CSS tweaks, bug fixes, copy changes, asset updates.

Show the mode, current version, `LATEST`, proposed version, and a one-line summary. For a normal release, say it reaches every Automate site within about a week.

**Releasing is not installing.** Install on a site only when the request you are answering now names it ("and install it on <site>"). Never take the sites from memory, a handoff or an earlier request. Without such words, the release ends at Step 7 or 8.

**STOP. Do not bump, commit, tag, or release until the user explicitly approves
THIS release.** Being asked earlier to make the code change is NOT approval to
ship it, and approval for a previous release does not carry to this one. Wait for
an explicit go-ahead on both the version and the act of releasing. If they
haven't said yes, hold here.

### Step 3 — Bump the version

Edit the `Version:` line in `style.css` (the top comment block, in the theme metadata). Use the bare version with no `v` prefix. A beta carries the whole `X.Y.Z-beta.N`. PUC reads `style.css` at the tag and lets its header outrank the tag name, so the two must agree. When promoting, replace the whole `X.Y.Z-beta.N` with `X.Y.Z`.

**Check how the version reaches the asset cache-buster before assuming this is the only edit:**

```
grep -rn "wp_get_theme()->get\|get_file_data\|_VERSION" functions.php inc/ | head
```

- **Derived** (`wp_get_theme()->get( 'Version' )` / `get_file_data()` — e.g. `islandiamagica`) → edit `style.css` only; it is the single source of truth that WP and the enqueues both read.
- **Hardcoded** (`define( '<X>_VERSION', '1.2.3' )` in `functions.php`) → edit `style.css` AND the constant, then confirm no stale references remain (search for the old string, including any `-beta.N`):

  ```
  grep -rn "<old-version>" --include="*.php" . | grep -v vendor/
  ```

Bumping only `style.css` when the enqueue cache-buster is hardcoded ships CSS/JS still tagged `?ver=<old>`, so browsers and asset-optimizing caches keep serving the previous assets — for a CSS-only release, a silent total failure.

### Step 4 — Commit and push

Run (or hand off to the user, depending on the environment):

```
git commit -am "chore: release v<NEW_VERSION>" && git push origin "$BRANCH"
```

If you have direct shell access on the user's machine (e.g. Claude Code on the local host), run it yourself. If you're in a sandboxed environment that can't write to the user's repo (e.g. Cowork, where the mounted `.git/index.lock` denies the operation), tell the user to run it in their own terminal and wait for confirmation.

The version-bump commit must be on the remote `BRANCH` before Step 5, which tags that exact commit.

If the user prefers their own commit-and-push alias (e.g. `gsend`), that's fine — what matters is that the version-bump commit reaches the remote branch.

### Step 5 — Create the release as a pre-release

Only run this after the user approved the release in Step 2. If you skipped
that gate, go back and ask now.

Every release starts as a pre-release, in both modes, so no stable site can see it before its zip is attached and checked:

```bash
V=<NEW_VERSION>
gh release create "v$V" -R "$R" \
  --target "$(git rev-parse HEAD)" \
  --prerelease --latest=false \
  --title "v$V" \
  --notes "<one-line summary>"
```

Never pass `--latest` here. In the web UI (`https://github.com/<owner>/<repo>/releases/new`), tick **Set as a pre-release** and pick the right target.

### Step 6 — Verify the build and the zip

```bash
RUN=$(gh run list -R "$R" --event release --branch "v$V" --limit 1 --json databaseId --jq '.[0].databaseId')
gh run watch "$RUN" -R "$R" --exit-status        # empty RUN: not registered yet, retry in a few seconds
gh release view "v$V" -R "$R" --json isPrerelease,assets \
  --jq '.isPrerelease, (.assets[] | [.name, .state, .size, .digest] | @tsv)'
ASSET=<theme-slug>.zip
php -r 'exit(preg_match($argv[1], $argv[2]) ? 0 : 1);' -- "$THEME_RE" "$ASSET" && echo "matches THEME_RE"
TMP=$(mktemp -d) && gh release download "v$V" -R "$R" -p "$ASSET" -D "$TMP"
echo "local: sha256:$(shasum -a 256 "$TMP/$ASSET" | cut -d' ' -f1)"   # must equal the digest above
unzip -l "$TMP/$ASSET" | grep -E "  <theme-slug>/(style\.css|functions\.php|vendor/autoload\.php)$"
```

Success means all of the following:

- The workflow is green.
- The tests on the bump commit are green. Step 4's push started them alongside the build. Rerun the Step 1 test check with `SHA=$(git rev-parse HEAD)`, which is now the bump commit, and watch any run still in progress.
- Exactly one `<theme-slug>.zip` is attached with state `uploaded`, roughly the previous release's size.
- It matches the theme's regex.
- Its local sha256 equals GitHub's digest.
- The zip lists `style.css`, `functions.php` and `vendor/autoload.php` under the theme folder. The theme workflow does not assert `vendor/` itself, so this is the only check that it is there.

Report the sha256. Theme assets are unversioned, so a beta's zip has the same name as a final's. Nothing in the asset name keeps a beta from stable sites; only its pre-release flag does, and Step 7 checks that.

Common failures:

- `composer install` failed — investigate `composer.json`, fix on `main`, re-dispatch the workflow against the existing tag.
- `softprops/action-gh-release@v2` failed with `fail_on_unmatched_files: true` — usually means the build step's zip command failed silently. Inspect the "Build zip" step logs.
- `RELEASE_TAG` resolution fell through to an empty string — happens when the workflow was dispatched without a tag input from a context that doesn't carry `github.ref_name`. Re-dispatch with the tag input.
- `Cannot upload asset … to an immutable release` — the repo has GitHub's immutable releases on. This pipeline attaches assets after publishing, so they must stay off.

If anything failed, do not run Step 7 for a normal release.

### Step 7 — Mark it Latest (normal release) or confirm it stayed out (beta)

**Normal release**, only after Step 6 passed:

```bash
gh release edit "v$V" -R "$R" --prerelease=false --latest
gh api "repos/$R/releases/latest" --jq .tag_name     # must print v$V
```

The flip fires `released`/`edited`, not `published`, so the build does not run again.

**Beta.** Never run that edit. Assert instead:

```bash
gh api "repos/$R/releases/latest" --jq .tag_name                       # must still print $LATEST
gh release view "v$V" -R "$R" --json isPrerelease --jq .isPrerelease    # must print true
```

For a theme this is the **only** thing keeping a beta off stable sites. If either check fails, run `gh release edit "v$V" -R "$R" --prerelease --latest=false` and `gh release edit "$LATEST" -R "$R" --latest` at once, then tell the user.

Then run `git fetch origin --tags --quiet` to pull the new tag locally.

### Step 8 — Confirm rollout

Optional. A beta is offered only to beta-channel sites, and only by a theme version that carries the channel code. Any other staging site needs a manual force-install (Step 9's commands, aimed at it).

On any site with the theme installed, go to **Appearance → Themes**. The theme card should show an "Update available" notice within ~12 hours (PUC throttles its check to ~12h). To force an immediate check, use **Dashboard → Updates → "Check again"** (or click PUC's update-check link if present). Note: the old `?wppuc_update_check=1` URL trick does **not** work in PUC v5 — its trigger is `?puc_check_for_updates=1&puc_slug=<slug>` guarded by a `check_admin_referer` nonce, so a hand-typed URL fails the nonce check.

To apply the update via WP-CLI, the reliable path is force-installing the release zip — `gh release download … && wp theme install <zip> --force` (see Step 9). Do **not** rely on `wp theme update <theme-directory>`: PUC's CLI check (`WpCliCheckTrigger` hooks `theme update/list/status` → throttled `maybeCheckForUpdates()`) usually reports "already updated", and a forced `checkForUpdates()` in a separate process doesn't carry over to `wp theme update` — the same limitation proven for the plugin variant. The admin "Update" button (Appearance → Themes) is best-effort, not guaranteed — it can report "the theme is at the latest version" even right after a check shows the update, because PUC authoritatively rewrites the `update_themes` transient from its persisted `puc_external_updates_theme-<slug>` state on read, and a throttled or momentarily asset-less GitHub response nulls that state. `wp theme install --force` (Step 9) is the only deterministic path.

### Step 9 — Install on sites (only when this request asks)

**Never install a beta on production.** Run this step only when the request you are answering names the sites. Use **`deploy-release`**: it resolves each site from the knowledge base and the fleet map (never from memory filenames or a typed host), installs in dependency order with a backup and maintenance mode that always comes back off, purges the caches and checks each site afterwards.

```bash
python3 -I <deploy-release>/scripts/deploy.py plan  --site <site> --release "$R@v$V"
python3 -I <deploy-release>/scripts/deploy.py apply --site <site> --release "$R@v$V" --yes   # after an explicit yes
```

Show the plan and wait for a yes for these sites and this version, then apply and report what `apply` returns. A site that `deploy.py` can't find needs `setup-site-access` and a KB site page, not a hand-typed SSH command. The cache caveats (Hummingbird critical CSS, the asset CDN, clean-URL checks) are in `deploy-release`.

The release flow ends here.

## Rollback

Same shape as the plugin rollback story:

1. Delete the GitHub release (not the tag).
2. Immediately cut a patch release with the fix.
3. Don't delete the tag unless you also want to retag from an older commit.

If the release is broken *before any site has updated*, it's safe to delete both release and tag, fix, and recut the same version. That includes anything that failed Step 6 while still a pre-release.

A broken beta: cut the next `-beta.N`. Deleting a beta does not move beta sites off it.

## Notes

- The `style.css` `Version:` line is what WP reads for theme metadata and PUC reads to detect updates. In derived themes the enqueue cache-buster follows it too; if the theme hardcodes a version constant (see Step 3), bump that in the same commit.
- Git tag format: `v<version>` (with `v`). `style.css` header: bare version. Do not unify — WP's header format does not accept `v` prefixes.
- Beta channel, version ordering, leaving the channel, and the WPMU DEV staging-push check: `release-plugin` → "Beta mode", and `setup-plugin-autoupdate` → `references/conventions.md` → "Update channels". Themes differ in one way: PUC caches their state in `puc_external_updates_theme-<slug>`.
- Themes use `screenshot.png` for the admin UI image. If you change it, the new screenshot only shows up after the user *updates* the theme (PUC includes it in the release asset).
- Child themes do *not* need their own release pipeline — they inherit the parent theme's update mechanism for any code they reference. They do need their own bump-and-release if they have independent versioning, but the autoupdater wiring lives on the parent.
