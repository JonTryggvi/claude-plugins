---
name: kb-private
description: Mark the current Claude session private for the Avista knowledge base, so the avista-kb plugin takes no further action in it — no setup prompt, no Track work picker, no handoff update, no site notes, no reminders — or turn that off again. Use when the user says "make this session private", "private session", "don't track this session", "keep this out of the knowledge base", "no knowledge base for this one", "stop asking about the knowledge base", "kb private", or later "track this session again", "turn private off", "this session isn't private any more".
---

# Private session

A private session is one the avista-kb plugin leaves alone. It lasts for this session only, including
after compaction and resume. A new session starts normal again.

The helper ships with `kb-pickup` in this plugin:

```bash
KB="${CLAUDE_SKILL_DIR}/../kb-pickup/scripts/kb"
```

## Turn it on

Run exactly this, so the plugin's hook can also see it:

```bash
"$KB" private on
```

- `private=on session=…`: done.
- `PRIVATE_VIA_HOOK on`: this Claude Code build doesn't give Bash the session id, so the plugin's hook
  records it from the command instead. Done as well.

Tell the user in one line: `This session is private: the knowledge base plugin won't do anything more
in it. Say "track this session again" to undo.`

From then on, for the rest of the session:

- Don't offer the Track work picker, setup, or the Finished picker.
- Don't update any handoff, site page or note at session end, and don't commit, push or open pull
  requests in the knowledge base.
- Don't mention the knowledge base or `[avista-kb]` hook lines unless the user asks.
- A read-only lookup the user explicitly asks for (`kb-pickup`) is fine: it writes nothing.
- If the user explicitly asks to write to the knowledge base ("update the handoff", "track this"),
  say the session is private and ask whether to turn private off. Write only after they say yes.

Work already committed to the knowledge base earlier in this session stays as it is. Don't undo it
unless the user asks.

## Turn it off

```bash
"$KB" private off
```

Say in one line that the plugin is back on for this session. The normal kb-handoff rules apply again,
but don't raise a Track work picker straight away: wait for the next natural pause after real work.

## Check

`"$KB" private status` prints `private=on` or `private=off`.
