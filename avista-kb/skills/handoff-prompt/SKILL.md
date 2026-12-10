---
name: handoff-prompt
description: Write the brief that hands work to another session — usually a session in a different repo (a plugin, Avista Core, avistaconnect, a site's shell repo) — and start that session in its own folder, or give the brief as one paste-ready block. Use when the user says "write me a prompt for that", "write a prompt I can take to the right project", "a prompt for the avistaconnect session", "generate a handoff prompt for the next session", "scope it for a new session", "new session for the next phase?", "we're in the wrong project for this", or when work turns out to belong to a repo other than the one this session runs in. For the KB's own feature pages, use kb-handoff.
---

# Hand work to another session

The user hands work across sessions all the time. A fix turns out to belong in Core while the session runs
in a site's shell repo, or the next phase needs a fresh context. Each brief used to be written from scratch.
This skill writes it in one shape, so the receiving session starts working, not asking.

This is different from `kb-handoff`. That one keeps a feature's KB page current for a colleague who comes
later. This one briefs a session that starts now. If the feature has a KB page, link it from the brief
instead of retelling it.

## Step 1 — Where the work goes

- **Which repo or folder.** Name it from what was found: the plugin that owns the code, the hub repo, the
  site's shell repo. Check that the path exists on this Mac. The house rule is that work on a repo happens
  in a session in that repo's folder, so this is never "do it from here".
- **Which session.** If a session for that repo already exists and has the context (the app lists linked
  sessions), the brief goes to it as a message. Otherwise it goes to a new session.
- **Fresh or forked.** A brief that stands on its own is a fresh session. Fork only when the receiving work
  leans on this conversation and it's still short.

## Step 2 — Write the brief

Use this shape. Leave out a section that would be empty; never pad one.

```markdown
# Handoff — <outcome in a few words>

## Why you are being asked
<What happened, with dates and numbers, and what is wrong or wanted. One short paragraph. Say which
session or site it came from.>

## Where things stand
| repo / site | branch | state |
|---|---|---|
| `<path or ssh host>` | `<branch @ short sha>` | <clean / uncommitted X / PR #n open> |

## Read first, in this order
1. <KB page `features/<slug>/handoff.md`, if the KB tracks it>
2. <memory files or docs by name, files with paths>

## What to do
1. <steps, each one checkable>

## Constraints
- <report-only / no commits until discussed / never on production / which test bed>
- <what is already decided and must not be reopened>

## Time
ActiveCollab: project <name>, task <name or "create one">, job type <type>. Log it with
activecollab-log-time when done.

## Done when
<the observable result: tests pass, the PR is open, a report with findings X and Y>
```

Rules for the content:

- **Facts, not "based on the findings".** Put the evidence in the brief itself: the order ID, the error
  line, the query that showed it. The receiving session can't see this conversation.
- **Check before you state.** Branch, sha and PR state come from `git`/`gh` now, not from memory.
- **Always include the Time section** when the work is billable. The user has had to ask for it ("make sure
  the time tracking is involved").
- **No secrets.** Refer to `1Password: Shared / <item>`. Never paste a token, key or password.
- Write in the language the user uses with that repo; most briefs are in English.

## Step 3 — Deliver it

- **A session in another folder:** start it with the app's session tool, `cwd` set to that repo, and the
  brief as its prompt. If the user only asked for "a prompt", offer that once instead of pasting.
- **An existing session:** send the brief to it as a message.
- **Elsewhere** (another machine, the user wants to paste it themselves): give it as one fenced block. Use
  four backticks if the brief contains code fences.

Then stop. Don't start the work here as well.
