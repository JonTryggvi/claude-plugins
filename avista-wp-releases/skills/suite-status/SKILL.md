---
name: suite-status
description: One table of where every Avista plugin in the suite stands — latest release, newest beta above it, commits on main since the release, local branch and uncommitted work, open pull requests, and remote branches not merged and without a PR. Read-only, about 35 seconds. Use when the user asks "where does the suite stand", "what's released and what's in beta", "which plugins have unreleased work", "what PRs are open across the plugins", "status of all our plugins", "what's left before we release", or before planning releases or a rollout across the suite.
---

# Suite status

Each session that needed this used to build it by hand, with 25–100 commands over 40–85 minutes. One
script now does it:

```bash
python3 -I "${CLAUDE_SKILL_DIR}/scripts/suite_status.py" [--only avista-core avista-digital-id] [--json] [--no-fetch]
```

It looks at every git checkout under the test bed's plugins folder
(`~/dev/flywheel-new/avistaplugindev/app/public/wp-content/plugins`; pass `--plugins` for another) whose
`origin` is `Avista/…`. For each one it runs `git fetch` and two `gh` calls (release list, PR list), so
expect about 14 API requests for the suite. It changes nothing.

## Reading the table

| Column | Meaning |
|---|---|
| latest | Newest published, non-pre-release tag: what sites install |
| beta | Newest pre-release above `latest`: what staging can run |
| main since | Commits on `origin/main` after `latest`. Work that's merged but not released |
| local | Checkout's branch, uncommitted files, ahead/behind `origin/main`, and the header version when it differs from `latest` |
| open PRs | Open pull requests (drafts marked) |
| unmerged, no PR | `origin` branches not in `main` and with no open PR, newest first. Count shown past three |

`--json` gives every field, including all unmerged branches.

## What to say about it

Answer the question that was asked, using the table. For example:

- "Merged, not released": rows with a non-zero **main since**.
- "Betas waiting to go stable": a **beta** with no newer commits needed.
- "Loose work": **unmerged, no PR**. Name the newest few. Don't propose deleting branches; that's the
  user's call.
- A checkout with uncommitted files or on a feature branch: say so before anyone releases from it.
  `release-plugin` refuses a dirty tree anyway.

Production versions per site are `fleet-inventory`'s job. Put the two side by side only when asked.
