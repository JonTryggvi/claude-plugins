#!/usr/bin/env python3
"""Sort a project's Claude Code desktop sessions into archive candidates and keepers.

  session_candidates.py LISTING --folder PATH [--group NAME] [--days 7] [--merged-only]

LISTING is the file the session list was saved to (list_sessions with limit 500 is too big to read
inline, so the app saves it to a file and prints the path), or - for stdin. The JSON array may have
text around it.

A session belongs to the project when its cwd is the folder, is inside it (worktrees under
.claude/worktrees included), or is a worktree of it. It is a candidate when nothing is waiting on it:

  - not working, not waiting on the user, not failed, not unread
  - no open pull request
  - and either its PR is merged or closed, or it has been quiet for --days

Everything else is listed as kept, with the reason. Prints numbered JSON rows, oldest first, so the
user can answer "archive 1-10".
"""
import argparse, json, sys
from datetime import datetime, timezone
from pathlib import Path


def load(src):
  t = sys.stdin.read() if src == "-" else Path(src).read_text()
  return json.loads(t[t.index("["): t.rindex("]") + 1])


def age_days(ts, now):
  if not ts:
    return None
  return round((now - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 86400, 1)


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("listing")
  ap.add_argument("--folder", help="project folder; sessions in it or its worktrees")
  ap.add_argument("--group", help="sidebar group name instead of (or as well as) a folder")
  ap.add_argument("--days", type=float, default=7)
  ap.add_argument("--merged-only", action="store_true", help="only sessions whose PR is merged or closed")
  a = ap.parse_args()
  if not a.folder and not a.group:
    sys.exit("give --folder, --group or both")
  folder = str(Path(a.folder).expanduser().resolve()).rstrip("/") if a.folder else None
  now = datetime.now(timezone.utc)
  rows = [r for r in load(a.listing) if not r.get("isArchived")]
  def belongs(r):
    cwd = (r.get("cwd") or "").rstrip("/")
    if folder and (cwd == folder or cwd.startswith(folder + "/")):
      return True
    g = r.get("group") or {}
    return bool(a.group) and a.group.lower() in ((g.get("name") or "").lower(), (g.get("id") or "").lower())
  mine = [r for r in rows if belongs(r)]
  cands, kept = [], []
  for r in mine:
    age = age_days(r.get("lastActivityAt"), now)
    pr = (r.get("prState") or "").lower()
    row = {"sessionId": r["sessionId"], "title": r.get("title"), "days_quiet": age,
           "branch": r.get("branch"), "pr": r.get("prNumber"), "pr_state": pr or None,
           "worktree": "/.claude/worktrees/" in (r.get("cwd") or "")}
    why = None
    if r.get("isRunning") or r.get("state") == "working":
      why = "working"
    elif r.get("state") in ("needs_input", "failed", "unread"):
      why = r["state"]
    elif r.get("pinned"):
      why = "pinned"
    elif pr == "open":
      why = f"PR #{r.get('prNumber')} open"
    elif pr in ("merged", "closed"):
      row["reason"] = f"PR #{r.get('prNumber')} {pr}"
    elif a.merged_only:
      why = "no merged PR"
    elif age is not None and age >= a.days:
      row["reason"] = f"quiet {age} days"
    else:
      why = f"active {age} days ago"
    if why:
      row["kept_because"] = why
      kept.append(row)
    else:
      cands.append(row)
  cands.sort(key=lambda r: -(r["days_quiet"] or 0))
  for i, r in enumerate(cands, 1):
    r["n"] = i
  print(json.dumps({"folder": folder, "group": a.group, "listed": len(rows), "in_folder": len(mine),
                    "candidates": cands, "kept": kept}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
  main()
