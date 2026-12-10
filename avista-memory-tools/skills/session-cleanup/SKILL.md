---
name: session-cleanup
description: Archive a project's finished and stale Claude Code desktop sessions in one pass — list every session once, sort them into candidates (PR merged or closed, or quiet for a week, with nothing waiting) and keepers (working, waiting on the user, unread, pinned, open PR), show one numbered list, and archive only the numbers the user picks. Use when the user says "clean up the sessions in this project", "archive old sessions", "archive stale or finished sessions", "go over the sessions here and archive the old ones", "tidy the sidebar", or answers a cleanup list with "archive 1-10". Archive only, never delete.
---

# Clean up a project's sessions

Past cleanups each rebuilt the same thing: page through the session list, guess which are done, and
archive in many single calls. That came to about 500 archive calls over 13 runs, and one project was
cleaned four times. This skill lists once, sorts with a script, and asks once.

## Step 1 — List everything once

Call `list_sessions` with `limit: 500` (and `include_archived: false`). It returns every active session,
175 on 2026-12-10, so you don't need to page. The result is too big to read inline, so the app saves it
to a file and prints the path. Use that path. Don't call it again with smaller limits.

## Step 2 — Sort

```bash
python3 -I "${CLAUDE_SKILL_DIR}/scripts/session_candidates.py" <saved file> --folder <project folder> [--group <sidebar group>] [--days 7]
```

- `--folder` is the session's working folder, usually the project root. Sessions in its worktrees
  (`.claude/worktrees/…`) count too.
- `--group` picks a sidebar group instead, when the user means a group ("the sessions in that group").
- `--merged-only` keeps it to sessions whose PR is merged or closed.

A **candidate** has nothing waiting on it and either a merged or closed PR, or no activity for `--days`.
**Kept** rows say why: working, needs input, failed, unread, pinned, an open PR, or active recently.
This session is never in the list.

## Step 3 — One numbered list, then archive what's picked

Show the candidates as one numbered list, oldest first, one line each: title, days quiet, and the
reason (for example "PR #42 merged"). Then give the kept ones in a single line with counts by reason.
Ask once. The user answers with numbers ("archive 1-10", "all but 4").

Archive exactly those with `archive_session`, giving a short `reason` (the same as on the list). The app
may ask for approval on each call; that's its rule. A call that comes back "not archived" (the session
is working, pinned, open on screen or holds unsaved changes) goes into the report, and you don't retry it.

Never archive on your own judgement, never delete, and never archive the session you're in.

## Step 4 — Report

Report the count archived, the count refused with the reason for each, and the count kept. Archived
sessions can be reopened from the Archived list.

If the user wants this to happen on its own when PRs merge, point to the app's **auto-archive on PR
close** setting instead of running cleanups more often.
