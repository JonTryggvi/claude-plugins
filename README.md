# Avista Claude plugins

Source code for the Claude plugins Avista distributes through its organization marketplace. Each subdirectory is a self-contained plugin — bundle of skills, optional MCP servers, agents, hooks, etc. — with a `.claude-plugin/plugin.json` manifest at its root.

## Layout

| Plugin | Purpose |
|---|---|
| [`avista-dev-machine/`](avista-dev-machine/) | Onboard an Avista developer's Mac — base tooling and shell config, SSH keys and `gh` multi-account auth, then the agent layer (plugins, shared `~/.claude/CLAUDE.md`, `~/.claude/.env` token store). |
| [`avista-wp-releases/`](avista-wp-releases/) | Auto-updater scaffolding and release workflow for Avista WordPress plugins and themes. (Machine onboarding moved to `avista-dev-machine`.) |
| [`avista-wp-prod-ops/`](avista-wp-prod-ops/) | Operate safely on Avista WordPress sites whose code lives on production over SSH — inspect-first triage, mandatory git backup of DB-stored code, and WP Code Box 2 snippet install/update without the admin UI. |
| [`avista-wpgb-trp-fix/`](avista-wpgb-trp-fix/) | Fix the recurring bug where WP Grid Builder facets and pagination return the default language on TranslatePress sites. Ships a transport-aware filter pair plus a ready-to-deploy PHP snippet. |
| [`avista-memory-tools/`](avista-memory-tools/) | Maintenance tools for the agent-instructions, memory, and git-hygiene layers — CLAUDE.md bootstrap, CLAUDE.md audit, memory store linter, pre-push sync check, skill-bundle release workflow. |
| [`avista-clarity/`](avista-clarity/) | Connect projects to Avista Clarity and push their pages for client review. Finds or creates the project by URL, links the repo with `.clarity.json`, syncs pages from the folder or the live sitemap, and deploys static sites to Cloudflare first when they aren't live. |
| [`avista-mail/`](avista-mail/) | Gmail drafts and replies through the Gmail API so links stay real — the connector rewrites every link to a `google.com/url?q=` redirect — written in each person's own voice from a local profile built from their sent mail. |
| [`avista-kb/`](avista-kb/) | Pick up and hand off work through the Avista knowledge base — an index in git of where each feature's code lives (repo, laptop or server-only), which sites run it, and what state it is in. |
| [`avista-activecollab/`](avista-activecollab/) | Run the task loop in Avista's self-hosted ActiveCollab — create tasks with a runnable prompt as the brief, start them, measure hours from git and session time, log them, and reconcile a whole period before invoicing. |
| [`avista-wp-fleet/`](avista-wp-fleet/) | Treat Avista's WPMU DEV sites as one fleet — test what the Hub API key can reach, map sites to CRM customers, and inventory which sites run which versions of our plugins. |
| [`avista-wp-performance/`](avista-wp-performance/) | Diagnose-first, approval-gated fixes for slow WordPress + Breakdance sites — a read-only audit, then a bot firewall, Breakdance render profiling, render micro-optimizations and a slow-upload fix. |
| [`avista-wp-algolia-chunker/`](avista-wp-algolia-chunker/) | Keep WordPress + Algolia records under the 100KB limit by chunking long text through wp-search-with-algolia's `content` path, or a standalone word-boundary chunker for custom attributes. |
| [`avista-design-systems/`](avista-design-systems/) | Brand documents and client reports in the org's Claude Design design systems, rendered to a print-ready PDF with the system's real tokens, logo and web fonts. |
| [`avista-repo-audit/`](avista-repo-audit/) | Read-only security audit of an untrusted external repo before anyone clones, installs or runs it — prompt injection, install hooks, supply-chain payloads, exfiltration and persistence. |
| [`avista-hub-ops/`](avista-hub-ops/) | Triage avistaconnect ERP alerts from Slack, diagnose and safely re-push orders that never reached DK+, Business Central or Uniconta, and read a client's ERP through the hub. Client specifics stay in a private per-machine reference. |
| [`avista-chess/`](avista-chess/) | Import chess.com and lichess games, analyze them with Stockfish, and run a local coaching dashboard. |

## Working in this repo

Each plugin is its own directory tree. To iterate on one:

```bash
cd avista-memory-tools/
# edit skills/<skill-name>/SKILL.md, references/, etc.
# when ready to ship, invoke the release skill in a Claude Code session:
#   /release-skill-bundle   (or "release this plugin")
```

The `release-skill-bundle` skill (inside `avista-memory-tools`) runs the pre-flight checks (reserved words, skill-name/directory match, JSON validity, `main` in sync with `origin/main`), bumps `plugin.json`, and lands the bump through a squash-merged release PR. Use it rather than hand-rolling the branch/commit/PR — the pre-flight is the point.

## Conventions

- **Plugin names** are kebab-case, prefixed `avista-` for org clarity. The directory name, the `name:` field in `plugin.json`, and the `name:` field in each `SKILL.md` frontmatter must all match.
- **Skill names** inside a plugin are kebab-case, lowercase alphanumeric + hyphens only, no consecutive hyphens, no leading/trailing hyphens. The SKILL.md `name:` frontmatter must match the parent directory name. The Avista marketplace **rejects skill names containing the reserved word `claude` (case-insensitive)** — use `agent-md-*`, `skill-bundle`, or similar substitutes.
- **Versioning** uses semver in `plugin.json`. Bump on every release. There are no git tags; each release is the squash-merged PR titled `chore(<plugin>): release v<version>`. To see what is unreleased for a plugin, diff from the last commit that changed its `plugin.json` `version`, not from the last release-titled commit.
- **Commits** use conventional format with the plugin as scope: `chore(avista-memory-tools): release v0.2.0`, `feat(avista-wp-releases): add release-theme skill`, etc. Feature work lands on `main` directly or through its own PR; version bumps always go through a release PR. Push feature commits to `origin/main` before cutting a release, or the squash merge relabels them under the release subject.
- **Overview entry point.** Every plugin ships an overview skill named `<plugin>-overview` (e.g. `avista-wp-releases-overview`, at `skills/<plugin>-overview/SKILL.md`) holding a comprehensive summary — what it bundles, what each skill does, the order to use them, prerequisites. It's reachable as `/<plugin>-overview` in the slash menu (typing `/avista` clusters all of them) and surfaces when the user asks "what does this plugin do?". Skill names share a **flat namespace** in the desktop app, so the name must be globally unique — do NOT use a bare generic name like `overview` (it collides with other vendors' plugins) and do NOT also ship a `commands/overview.md` (a command and a skill claiming the same `/name` collide and the invocation silently no-ops). The skill alone is the entry point. This keeps a real overview discoverable in-session, since the marketplace install flow only shows the one-line description, not the README.
- **Build artifacts** (`.plugin` files, `.zip` upload bundles, `dist/`, `build/`) are git-ignored. Regenerate them on demand via the release skill.
- **Zip shape for manual marketplace upload** (fallback only — see Distribution) matters: the zip must contain a single top-level wrapper directory matching the plugin name, with all contents inside. A flat zip is silently rejected as "Plugin validation failed." The `release-skill-bundle` skill builds the correct shape; if zipping manually, run from the parent of the plugin directory: `cd ~/Dropbox/dev/claude-plugins && zip -r /tmp/<name>.zip <name> -x ...`.

## Adding a new plugin

1. Scaffold the directory with the `cowork-plugin-management:create-cowork-plugin` skill in a Cowork session, or copy the structure of an existing plugin and adapt.
2. Place the new plugin as a top-level subdirectory of this repo (`./avista-<name>/`).
3. Add an entry to the Layout table above and to `.claude-plugin/marketplace.json` — the marketplace only lists plugins named there.
4. Add a `<plugin>-overview` skill (see the Overview entry point convention above) so the plugin is self-describing in-session.
5. Check every skill `name:` for the reserved word `claude` before proposing it — a rename after merge costs a second release.
6. Commit with `feat(<plugin-name>): scaffold plugin`.
7. When ready, ship with `release-skill-bundle`.

## Distribution

The `avista` org marketplace reads from `JonTryggvi/claude-plugins`, a GitHub-Action mirror of `Avista/claude-plugins`. Once a release PR merges to `Avista/claude-plugins` `main`, the catalog updates on its own — no upload.

Each member's installed copy does not refresh by itself, and the steps differ by client:

- **Claude Code CLI:** `/plugin marketplace update avista`, then `/plugin update <plugin>@avista`, then `/reload-plugins`. Or set `"autoUpdate": true` on the `avista` marketplace in `~/.claude/settings.json`.
- **Desktop app:** Sync the marketplace in the admin UI (Org settings → Plugins), then fully quit (Cmd-Q) and relaunch. A new chat does not re-index skills, and the app has no `/plugin` commands.

The manual `.zip` upload through the admin UI remains as a fallback, mainly for a brand-new plugin's first publish or when the sync is broken; `release-skill-bundle` builds the zip in the right shape.

## Useful skills for working here

- `avista-memory-tools:release-skill-bundle` — pre-flight checks, version bump, squash-merged release PR, marketplace sync (or zip fallback).
- `cowork-plugin-management:create-cowork-plugin` — guided new-plugin scaffolding.
- `cowork-plugin-management:cowork-plugin-customizer` — adapt an existing plugin to evolving conventions.
