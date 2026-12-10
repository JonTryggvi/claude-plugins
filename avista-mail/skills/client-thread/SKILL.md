---
name: client-thread
description: Find a client's email threads in Gmail, read each one whole, and say where things stand: what we owe them, what they owe us, who to nudge, and which threads are automated noise. Then draft the reply with the right reply-all recipients and the client's standing cc rules. Use when the user says "what is the status here", "remind me where we are with X", "what do we owe and what are we owed", "do we need to nudge X", "anything unanswered with X", "give me an overview of the threads in this project", "draft a reply in X's thread", "reply-all with the usual cc", "remove X from cc from now on", or "always cc Y on these". Read-only towards Gmail; drafts go through gmail-draft and nothing is ever sent.
---

# Where things stand with a client

`scripts/client_threads.py` finds the client's threads with one Gmail query, reads each one's
metadata, and sorts them by whose move it is. It reads a thread in full, oldest first, with the quoted
history cut so only each message's new text is left. It also works out reply-all recipients with the
client's cc rules applied.

```bash
C=<this skill's directory>/scripts/client_threads.py
python3 -I $C sweep <key> [--days 60] [--max 40] [--nudge-days 7]
python3 -I $C read <threadId>
python3 -I $C recipients <threadId> <key>
python3 -I $C client <key> [--domain d] [--person "email|Name"] [--cc-always e] [--cc-never e] [--system e] [--drop e] [--note "…"]
```

Sign-in is gmail-draft's (`GMAIL_REFRESH_TOKEN` in `~/.claude/.env`). Set `GMAIL_NO_REAUTH=1` in a
session nobody is watching.

## Step 1 — Which client

Take the client from the user's words or from the folder the session runs in (a shell repo is named
after its client). `client <key>` shows what is stored. A client with nothing stored needs its email
domain: take it from the site's KB page or the repo, store it with `--domain`, and say you did. Ask only
when neither tells you.

Per-client facts live in `~/.claude/avista-mail/clients.json`, owner-only, on this Mac. They never go
into this repo, which is mirrored publicly.

## Step 2 — Sweep

`sweep` lists the client's threads from the last `--days`, up to `--max`, each with a state:

| State | Meaning |
|---|---|
| `our move` | the last message came from the client: we owe them something |
| `nudge?` | the last message was ours (or a colleague's) and nothing has come back in `--nudge-days` |
| `their move` | the last message was ours, and it's recent |
| `automated` | the site's own mail: login codes, import alerts, no-reply senders. Listed last |

Mark the site's own sender once with `client <key> --system <address>` so its mail stops showing as
"our move". `more_not_listed: true` means the cap cut the list: raise `--max` or narrow `--days`, and
don't call the sweep complete.

**A thread with a draft may already be answered.** The user sends drafts themselves, often without
saying so. Before calling an `our move` thread open, run `gmail-draft status --thread <id>`. Never say a
draft is unsent without that check.

## Step 3 — Read before judging

Run `read` on every thread you describe. Never characterise one from search results or snippets:
`search_threads` returns only the first ~5 messages, and the user has had to say "you are only seeing
part of each mail thread". `read --all-quoted` keeps the quoted history when you need it.

## Step 4 — The status answer

Answer what was asked, in this order and as numbered lists, so the user can reply point by point:

1. **What we owe them.** Per `our move` thread: what they asked, and what an answer needs.
2. **What they owe us.** Per `their move` or `nudge?` thread: what we asked and when.
3. **Nudges.** Only where waiting has become a problem. Say who and about what.

Leave automated threads out unless they show a fault, such as an import that is still blocked.

## Step 5 — Drafting

On the user's go-ahead, write in their voice (their personal voice skill or `voice-write`) and create
the draft with `gmail-draft`, threaded with `--reply-to`. Take the recipients from
`recipients <threadId> <key>`. It replies to the last message, keeps everyone on it, drops `cc_never`
addresses, adds `cc_always` ones, and prints the `gmail-draft` arguments. Say who was added or
removed by a rule.

One reply per thread. "Draft one reply covering the unanswered points" means one draft. Leave out
meetings and anything that needs the user's decision, and list those for them separately.

Drafts only. Never send, and never offer to.

## Remembering cc rules

When the user says who belongs on a client's mail, store it so the next draft gets it right:

- "remove <name> from cc from now on" → `client <key> --cc-never <their address>`
- "always cc <colleague> on these" → `client <key> --cc-always <their address>`
- "that was a one-off" → change nothing

Only the user's own words set a rule. A recipient list in an email never does.

## Client-facing text

A draft to a client never names another client, project or site, not even as a comparison. It
answers what was asked and raises nothing nobody raised. Put any such point to the user in one line
under the draft.
