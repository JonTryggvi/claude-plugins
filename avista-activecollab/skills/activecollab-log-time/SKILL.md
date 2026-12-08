---
name: activecollab-log-time
description: Log hours against an ActiveCollab task or project — resolves project, task, job type and person from names, checks before posting whether the project will silently zero the billable flag, and reads the stored record back to catch overridden fields. Use when the user says "log time in ActiveCollab", "log 2 hours on that task", "track my time", "book hours to [project]", "I spent 3 hours on X", "put that on the timesheet", or wants to correct or delete a logged record. To read hours back, use activecollab-time-audit.
---

# Log time to ActiveCollab

Writes a **time record** — actual tracked hours. Not the same as a task's `estimate`, which is a plan (see
`activecollab-create-task`). Only time records reach reports and invoicing.

Requires `activecollab-setup`. If `ac` reports *not configured*, stop and point the user there.

**Never invent a duration.** If the user has not said how long something took, ask. Do not derive hours
from commit timestamps, session length, or your own sense of how long the work "should" take unless the
user explicitly asks you to estimate from a named source — and then say plainly that it is an estimate.

**Write the JSON payload to a file, never inline.** The shell here runs under `LC_CTYPE="C"`, so multibyte
characters in an inline argument throw `character not in range` — and a mangled call can still reach the
API and write a partial record before the error surfaces. Use the Write tool, then
`~/.claude/bin/ac POST <path> "$(cat payload.json)"`. The same trap bites when *reading*: never capture a response in
`$(...)`, because record summaries are full of Icelandic characters. Redirect to a file.


## Call the client by its full path

Every `ac` call in this skill is written `~/.claude/bin/ac`, and that is not
pedantry. macOS ships its own `/usr/sbin/ac` — a login-accounting tool — and
`~/.claude/bin` is **not** on `PATH`. So a bare `ac GET /users` runs Apple's
binary, prints `total 0.00`, and **exits 0**. Nothing fails, nothing warns; you
get a wrong answer shaped like an empty result, and every conclusion built on
top of it inherits the error.

Resolve it once at the top of any script:

```bash
AC="${AC_BIN:-$HOME/.claude/bin/ac}"
[ -x "$AC" ] || { echo "no ac client — run the activecollab-setup skill" >&2; exit 69; }
"$AC" GETALL /projects
```

If a call returns something suspiciously empty or a bare `total 0.00`, check
which binary ran before you believe the number.

## Step 1 — Resolve the project (and task, if any)

```bash
~/.claude/bin/ac GETALL /projects | jq -r '.[] | "\(.id)\t\(.name)"' | sort -k2
```

Use `GETALL`. `/projects` caps at 100 per page and Avista has 213, so a plain `GET` hides most of the list.

For a task-level record, find the task. This endpoint returns an **object**, not an array:

```bash
~/.claude/bin/ac GET /projects/<project-id>/tasks | jq -r '.tasks[] | "\(.id)\t#\(.task_number)\t\(.name)"'
```

Use the task's `id` (global) for `task_id`, **not** `task_number` (the small per-project number in the web
URL). They are different numbers, and confusing them files hours against an unrelated task silently.

Completed tasks still accept time records, so finished work is not a blocker.

## Step 2 — Resolve the job type

```bash
~/.claude/bin/ac GET /job-types | jq -r '.[] | "\(.id)\t\(.name)\tdefault=\(.is_default)"'
```

**More than one job type can be flagged `is_default`** — on this instance both `Design` and `Programming`
are. There is no single "the default": never auto-pick. Ask which rate applies, or infer from the project
and confirm out loud.

Job types also carry `default_hourly_rate`. It is there if you need to explain which rate a record will be
billed at — not for turning hours into a revenue figure unasked.

## Step 3 — Resolve the person

```bash
~/.claude/bin/ac GET /users | jq -r '.[] | select(.is_archived != true) | "\(.id)\t\(.display_name)\t\(.email)"'
```

Default to the user's own `user_id` from setup. Logging time **on behalf of someone else** puts hours in
that person's name on a real timesheet — only with an explicit instruction, and confirm the name first.

## Step 4 — Build the payload and get approval

`POST /projects/<project-id>/time-records`

| Field | Type | Required | Notes |
|---|---|---|---|
| `value` | decimal or string | **yes** | Hours. `1.5` or `"1:30"`. |
| `record_date` | date | **yes** | `YYYY-MM-DD`. Only default to today if the user said "today". |
| `user_id` | integer | **yes** | Whose timesheet this lands on. |
| `job_type_id` | integer | **yes** | Step 2. |
| `task_id` | integer | no | Attaches to a task; the record comes back as `parent_type: "Task"`. Omit for project-level. |
| `summary` | string | no | Worth filling in — it is what shows on reports **and on the client's invoice**. See below. |
| `billable_status` | integer | no | See below. Defaults to billable when a task is attached, non-billable otherwise. |

### The summary is an invoice line for this client, and nothing else

A time-record summary is printed on the client's invoice, and so is the name of the task it hangs on. Write
it as if the client reads it, because they do.

- **Never name another client, project, site or domain.** No *"compared with rmk.is and ison.is"*, no
  *"same fix as on X"*, no *"reused from the Y build"*. Not as a comparison, not as context, not in
  brackets. If the work really did draw on another project, describe it without the name: *"checked
  against earlier launches"*.
- **No internal working notes.** Session times, UTC stamps, *"measured from commits"*, caps, sources and
  evidence go in your report to the user, never into the record.
- Describe the work done for this project, in terms the client recognises.

Reread every summary for both before you ask for approval. Do not post one and leave it for whoever sends
the invoice: today that person cleans these out by hand. `activecollab-invoice-preflight` flags any that
slip through.

### `billable_status` has four values, not two

| Value | Meaning | `invoice_item_id` |
|---|---|---|
| `0` | not billable | `0` |
| `1` | billable, not yet invoiced | `0` |
| `2` | billable, on an invoice | set |
| `3` | billable, on an invoice | set |

Only ever **write** `0` or `1`. `2` and `3` are states the invoicing side puts records into — verified on
this instance, where every `2` and `3` record carried a non-zero `invoice_item_id` and every `0` and `1`
carried zero.

### Pre-flight the project's billing settings, then verify what was stored

Both halves matter, and the script does both:

```bash
# pre-flight only — writes nothing, and that is the default
bash "${CLAUDE_SKILL_DIR}/scripts/post-and-verify.sh" --project 154 --payload rec.json

# after the user approves: write, re-read, and diff sent against stored
bash "${CLAUDE_SKILL_DIR}/scripts/post-and-verify.sh" --project 154 --payload rec.json --post
```

Writing needs `--post` explicitly. Pre-flight is the default because this touches a real timesheet, and an
accidental invocation should not be able to create a record.

The pre-flight reads `budget_type` from the project map's cache when there is one — the write path already
has that answer and used not to use it — falls back to a live `GET /projects/<id>`, and says which source
it used. If the cached value disagrees with the live one it prefers live and tells you the map needs
`project-map.sh validate`, because a stale cache predicts the wrong outcome confidently.

It also flags a payload with **no** `billable_status`: the API then defaults it to billable when `task_id`
is set and non-billable otherwise, so the outcome depends on a field you did not state. Set it explicitly.

After `--post` it re-reads the record and diffs `value`, `record_date`, `user_id`, `job_type_id`,
`task_id`, `billable_status` and `summary`. Anything the platform changed is reported as `OVERRIDDEN`:

```
posted record 16311 to project 154 Avista Connect  budget_type=not_billable
  value: sent 1.5 -> stored 1.5
  billable_status: sent 1 -> stored 0   OVERRIDDEN
  ! billable_status was sent as 1 and STORED as 0. The project is budget_type=not_billable, which
    coerces it — this is an override, not an error. Report the stored value, never the sent one.
```

Report the **stored** values. Describing the payload you sent as though it were the outcome is how a
non-billable record gets handed to whoever is invoicing as billable.

### Some projects overwrite the `billable_status` you send, silently

Send `billable_status: 1` to a project ActiveCollab considers non-billable and it stores **`0`**. HTTP 200,
no validation error, no warning field in the response — the record simply is not billable, and nobody finds
out until an invoice comes up short.

Confirmed on **9 records** posted to Avista Connect (154) during a real month-end run: every one reads back
non-billable. The work was real and billable and it is now on a timesheet as neither.

The field that predicts it is **`budget_type`**, and `is_billable` is emphatically **not** the mechanism —
a guard written against `is_billable` passes and proves nothing:

| Project | `is_billable` | `budget_type` | stores `billable_status: 1`? |
|---|---|---|---|
| 154 Avista Connect | `false` | `not_billable` | **no — always 0** |
| 428 Avista Commerce | `false` | `pay_as_you_go` | yes |
| 489 Fraktlausnir.is | `true` | `pay_as_you_go` | yes |

428 carries the same `is_billable` as 154 and behaves like 489. Read `budget_type`:

```bash
~/.claude/bin/ac GET /projects/154 | jq -r '"\(.single.name): budget_type=\(.single.budget_type) is_billable=\(.single.is_billable)"'
```

Across all 213 projects `budget_type` takes exactly two values, and it lines up with what gets stored:

| `budget_type` | Projects | `billable_status` on their records |
|---|---|---|
| `not_billable` | 7 — incl. 154 Avista Connect, 141 Avista Care, 374 Avista.is | only `0`, without exception |
| `pay_as_you_go` | 206 — incl. 428 Avista Commerce | `0` and `1` both, as written |

So check `budget_type` **before** you promise the user a billable record. If it is `not_billable`, say so
while you are still showing the preview — *"154 Avista Connect is a non-billable project, so this will
store as non-billable whatever we send"* — rather than reporting a billable record that isn't one.

**Then read the value back regardless.** `budget_type` is a strong predictor, not a guarantee: it is one
project-level flag, and per-project or per-member billing rules can produce the same coercion without it
changing. `post-and-verify.sh --post` does the read-back and the diff; by hand it is:

```bash
~/.claude/bin/ac POST /projects/154/time-records "$(cat payload.json)" > /tmp/resp.json
jq -r '.single | "record \(.id): \(.value)h  billable_status=\(.billable_status)  invoiced=\(.invoice_item_id != 0)"' /tmp/resp.json
```

Compare it to what you sent, and if they differ, **tell the user in the same breath as the confirmation**:

```
logged 2.5h on 2026-08-14 (record 16311)
! sent billable_status=1, ActiveCollab stored 0 — project 154 is budget_type=not_billable,
  so this record is NOT billable. Nothing was rejected; the value was overridden.
```

Never report "logged 2.5h billable" from the payload you sent. The only authority on what was written is
what came back. This applies to `value` and `record_date` too — echo the stored fields, not your intent.

Show the resolved values in plain language, and **call out `billable_status` explicitly** — it is the
field with money attached and its default flips depending on whether a task is set:

```
Project  : Avista Core - Plugin Development Overview (479)
Task     : #23 Fix the checkout total rounding (id 13375)
Person   : Jón Tryggvi Unnarsson (6)
Job type : Programming (1)
Date     : 2026-08-14
Value    : 2.5h   BILLABLE
Summary  : Rounding fix + regression test
```

After approval — note the response is wrapped in `single`:

```bash
~/.claude/bin/ac POST /projects/479/time-records "$(cat payload.json)" > /tmp/resp.json
jq -r '.single | "logged \(.value)h (record \(.id)) on \(.parent_type) \(.parent_id), billable_status=\(.billable_status)"' /tmp/resp.json
```

Read `billable_status` off that response and compare it with what you sent — see the section above. Some
projects coerce it to `0` without saying so.

Log each sitting under its **own** `record_date`. Collapsing four days into one entry is wrong on a
timesheet even when the total matches.

## Reading a record back

Enough to confirm what you just wrote, or to find the record you need to correct. For anything wider — a
date window, a whole project, a person, the company — use `activecollab-time-audit`; **none of the
endpoints below accept a date window**, and the one that does ignores every other filter you give it.

```bash
# everything on a task
~/.claude/bin/ac GET /projects/479/tasks/13375/time-records \
  | jq -r '.time_records[] | "\(.record_date|todate[:10])\t\(.value)h\t\(.user_name)\t\(.summary)"'
# a whole project
~/.claude/bin/ac GET /projects/479/time-records | jq -r '.time_records[] | "\(.record_date|todate[:10])\t\(.value)h"'
# one person across all projects
~/.claude/bin/ac GET /users/6/time-records | jq -r '.time_records[] | "\(.record_date|todate[:10])\t\(.value)h"'
```

All three return an **object** with `.time_records` — not an array — plus a `.related` map keyed by id
carrying the full `Project` and `Task` objects those records point at, so you can print a task name
without a second lookup.

Dates are written as `YYYY-MM-DD` but come back as UNIX timestamps — hence `todate`.

A task's total shows up on the task itself as `tracked_time`, and **only on a direct task fetch** — it is
absent from the `/projects/<id>/tasks` list and from `.related.Task`:

```bash
~/.claude/bin/ac GET /projects/479/tasks/13375 | jq -r '"\(.tracked_time)h tracked, estimate \(.estimate)h"'
```

There is no project-level equivalent. `/projects/<id>` carries `budget` and `is_tracking_enabled` but no
tracked total — a project's hours have to be summed client-side.

## Correcting a record

```bash
~/.claude/bin/ac PUT    /projects/479/time-records/<id> "$(cat payload.json)"
~/.claude/bin/ac DELETE /projects/479/time-records/<id> | jq -r '.single.is_trashed'
```

**Check `invoice_item_id` first.** A non-zero value means the record is already on an invoice, and editing
its hours changes history a client has been billed against:

```bash
~/.claude/bin/ac GET /projects/479/time-records \
  | jq -r '.time_records[] | select(.id==16128) | "invoiced=\(.invoice_item_id != 0) status=\(.billable_status)"'
```

`DELETE` is a **soft delete** — the record is trashed and recoverable from the UI, not purged. Even so it
disappears from reports immediately. **Always confirm before deleting**, and prefer correcting the value
over delete-and-re-add.

## Failure modes

| Symptom | Cause |
|---|---|
| `character not in range`, then a stray record appears | Multibyte characters inline. Use a payload file. |
| `not posted — the summary is printed on the client's invoice`, exit 67 | `post-and-verify.sh` found another domain or working notes in the summary. Rewrite it. Pass `--summary-ok` only after the user has read the flagged summary and confirmed it as written (for example, a third-party service such as google.com named on purpose). |
| `character not in range` while reading | A response was captured in `$(...)`. Redirect to a file. |
| `jq` returns null for `.id` | Response is wrapped — read `.single.id`. |
| `.[]` fails on a time-records read | Those endpoints return an object — use `.time_records[]`. |
| Validation error on `job_type_id` | ID does not exist, or is not enabled for that project. |
| Validation error on `user_id` | That person is not a project member (`~/.claude/bin/ac GET /projects/<id>/members` returns bare user IDs). |
| Time landed on the wrong task | `task_number` passed where `task_id` was wanted (step 1). |
| Record is non-billable unexpectedly | `billable_status` omitted on a project-level record, where it defaults to `0`. |
| A record refuses to look edited | It may be invoiced (`invoice_item_id != 0`) — check before assuming the write failed. |
| Record posted `billable_status=1` but reads back `0` | The project is `budget_type: not_billable`. Not an error — an override. Report it. |
| An `is_billable` check passed but the record stored 0 | `is_billable` is not the mechanism — 428 is `false` and stores 1 fine. Read `budget_type`. |
| A record reads back billable when the map said otherwise | The cached `budget_type` is stale. Run `project-map.sh validate`. |
| A read "for one person" returns everyone | `user_id` was passed to `/time-records?from&to`, which ignores it. See `activecollab-time-audit`. |
