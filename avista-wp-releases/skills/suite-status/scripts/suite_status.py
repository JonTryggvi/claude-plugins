#!/usr/bin/env python3
"""One table of where every Avista plugin in the suite stands.

  suite_status.py [--plugins DIR] [--only SLUG ...] [--json] [--no-fetch]

For each git checkout in DIR (default: the avistaplugindev bed's plugins folder) whose origin is
github.com:Avista/…, it reports:

  local     branch, uncommitted files, ahead/behind origin/main, header version
  released  latest release, newest pre-release above it, and whether main has moved since that tag
  open      open pull requests, and remote branches not merged into main

Read-only. Runs `git fetch` per repo (unless --no-fetch) and two `gh` calls per repo: release list and
pr list, so 7 repos means 14 GitHub API requests.
"""
import argparse, json, re, subprocess, sys
from pathlib import Path

DEFAULT = Path.home() / "dev/flywheel-new/avistaplugindev/app/public/wp-content/plugins"


def sh(args, cwd=None):
  p = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
  return p.stdout.strip() if p.returncode == 0 else ""


def vt(v):
  m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(?:-([a-z]+)\.?(\d+))?", v or "")
  if not m:
    return (0, 0, 0, 0, 0)
  pre = m.group(4)
  return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, int(m.group(5) or 0))


def header_version(d: Path) -> str:
  for f in [d / f"{d.name}.php", *sorted(d.glob("*.php"))]:
    if f.is_file():
      m = re.search(r"^\s*\*?\s*Version:\s*(\S+)", f.read_text(errors="replace")[:4000], re.M)
      if m:
        return m.group(1)
  return ""


def repo_status(d: Path, fetch: bool) -> dict:
  remote = sh(["git", "remote", "get-url", "origin"], d)
  m = re.search(r"[:/](Avista/[^/]+?)(?:\.git)?$", remote)
  if not m:
    return None
  slug = m.group(1)
  if fetch:
    sh(["git", "fetch", "-q", "--prune", "--tags", "origin"], d)
  ab = sh(["git", "rev-list", "--left-right", "--count", "HEAD...origin/main"], d).split()
  rels = json.loads(sh(["gh", "release", "list", "-R", slug, "-L", "30", "--json",
                        "tagName,isPrerelease,isDraft,isLatest,publishedAt"]) or "[]")
  rels = [r for r in rels if not r["isDraft"]]
  latest = max((r for r in rels if not r["isPrerelease"]), key=lambda r: vt(r["tagName"]), default=None)
  pres = [r for r in rels if r["isPrerelease"] and (not latest or vt(r["tagName"]) > vt(latest["tagName"]))]
  beta = max(pres, key=lambda r: vt(r["tagName"]), default=None)
  since = ""
  if latest:
    since = sh(["git", "rev-list", "--count", f"{latest['tagName']}..origin/main"], d)
  prs = json.loads(sh(["gh", "pr", "list", "-R", slug, "--state", "open", "--json",
                       "number,title,headRefName,isDraft"]) or "[]")
  # origin only, newest first; other remotes (old clones) are not the suite's state
  unmerged = [b.removeprefix("origin/") for b in
              sh(["git", "for-each-ref", "--sort=-committerdate", "--no-merged=origin/main",
                  "--format=%(refname:short)", "refs/remotes/origin/"], d).splitlines()
              if b and b != "origin/HEAD" and b != "origin"]
  pr_heads = {p["headRefName"] for p in prs}
  return {
    "plugin": d.name, "repo": slug,
    "branch": sh(["git", "branch", "--show-current"], d) or "(detached)",
    "dirty": len([l for l in sh(["git", "status", "--porcelain"], d).splitlines() if l.strip()]),
    "ahead": int(ab[0]) if len(ab) == 2 else None, "behind": int(ab[1]) if len(ab) == 2 else None,
    "header": header_version(d),
    "latest": latest["tagName"] if latest else None,
    "beta": beta["tagName"] if beta else None,
    "main_commits_since_latest": int(since) if since.isdigit() else None,
    "open_prs": [{"n": p["number"], "title": p["title"], "branch": p["headRefName"], "draft": p["isDraft"]} for p in prs],
    "unmerged_without_pr": [b for b in unmerged if b not in pr_heads],
  }


def unmerged_cell(branches, show=3):
  if not branches:
    return "-"
  head = ", ".join(branches[:show])
  return head if len(branches) <= show else f"{len(branches)}: {head}, …"


def table(rows):
  out = ["| plugin | latest | beta | main since | local | open PRs | unmerged, no PR |",
         "|---|---|---|---|---|---|---|"]
  for r in rows:
    local = r["branch"]
    if r["dirty"]:
      local += f", {r['dirty']} uncommitted"
    if r["ahead"]:
      local += f", {r['ahead']} ahead"
    if r["behind"]:
      local += f", {r['behind']} behind"
    if r["header"] and r["latest"] and r["header"].lstrip("v") != r["latest"].lstrip("v"):
      local += f", header {r['header']}"
    prs = ", ".join(f"#{p['n']}" + (" (draft)" if p["draft"] else "") for p in r["open_prs"]) or "-"
    since = r["main_commits_since_latest"]
    out.append(f"| {r['plugin']} | {r['latest'] or '-'} | {r['beta'] or '-'} | "
               f"{'-' if since is None else (str(since) + ' commits' if since else 'none')} | {local} | {prs} | "
               f"{unmerged_cell(r['unmerged_without_pr'])} |")
  return "\n".join(out)


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--plugins", default=str(DEFAULT))
  ap.add_argument("--only", nargs="*")
  ap.add_argument("--json", action="store_true")
  ap.add_argument("--no-fetch", action="store_true")
  a = ap.parse_args()
  base = Path(a.plugins).expanduser()
  if not base.is_dir():
    sys.exit(f"no plugins folder at {base}. Pass --plugins.")
  if not sh(["gh", "auth", "status"]) and subprocess.run(["gh", "auth", "status"], capture_output=True).returncode:
    sys.exit("gh is not signed in. Run gh auth login (the Avista account).")
  rows = []
  for d in sorted(p for p in base.iterdir() if (p / ".git").exists()):
    if a.only and d.name not in a.only:
      continue
    r = repo_status(d, not a.no_fetch)
    if r:
      rows.append(r)
  print(json.dumps(rows, indent=1) if a.json else table(rows))


if __name__ == "__main__":
  main()
