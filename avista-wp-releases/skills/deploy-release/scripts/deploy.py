#!/usr/bin/env python3
"""Install GitHub releases of Avista plugins and themes on client sites over SSH.

  deploy.py sites [QUERY]                         sites this machine can reach, and where from
  deploy.py plan  --site S [--site S] --release OWNER/REPO[@TAG] [--release ...]
  deploy.py apply (same arguments) --yes          install, verify, purge caches
  deploy.py rollback --site S --slug SLUG --yes   put back the newest backup of SLUG

`plan` only reads. `apply` re-runs the plan, refuses on any blocker, then works site by site
in the order given and stops at the first site that fails. On each site it backs up every
directory it will replace, turns maintenance mode on, installs in dependency order, and turns
maintenance mode off again whatever happened (a shell trap). It then checks versions, active
state, new PHP fatals, the front page and maintenance mode, and purges the caches.

Site details come, in this order, from the knowledge base site pages (ssh_host, wp_root,
home_url), the fleet map (~/.claude/avista-wp-fleet/ssh-hosts.json) and ~/.ssh/config.
A site found in none of them is refused: run setup-site-access, never guess a host.

Exit codes: 0 ok, 1 usage, 2 blocked by the plan, 3 a site failed during apply, 4 not found.
"""
import argparse, hashlib, io, json, os, re, shlex, subprocess, sys, tempfile, time, zipfile
from pathlib import Path

HOME = Path.home()
CACHE = Path(os.environ.get("AVISTA_DEPLOY_CACHE", HOME / ".cache/avista-deploy"))
FLEET = HOME / ".claude/avista-wp-fleet/ssh-hosts.json"
KB_CONF = HOME / ".claude/avista-kb/config"

# Installed first to last. Core is what the others check for on load; ERP onboarding
# reads Core's settings and MyAccount's hooks. Anything not listed goes after, themes last.
DEP_ORDER = [
  "avista-core",
  "avista-digital-id",
  "avista-commerce-myaccount",
  "avista-commerce-subscriptions",
  "avista-erp-onboarding",
]


def die(msg, code=1):
  print(msg, file=sys.stderr)
  sys.exit(code)


def run(cmd, inp=None, check=True):
  p = subprocess.run(cmd, input=inp, capture_output=True, text=True)
  if check and p.returncode:
    die(f"{cmd[0]} failed ({p.returncode}): {p.stderr.strip()[:400]}", 1)
  return p


# ---------- site registry ----------

def kb_dir():
  d = os.environ.get("AVISTA_KB_DIR")
  if not d and KB_CONF.exists():
    m = re.search(r"^path=(.+)$", KB_CONF.read_text(), re.M)
    d = m and m.group(1).strip()
  return Path(d).expanduser() if d else None


def frontmatter(text):
  m = re.match(r"---\n(.*?)\n---", text, re.S)
  out = {}
  for line in (m.group(1).splitlines() if m else []):
    k = re.match(r'^([a-z_]+):\s*"?([^"\n]*)"?\s*$', line)
    if k and k.group(2):
      out[k.group(1)] = k.group(2)
  return out


def registry():
  sites = {}

  def add(host, src, **kw):
    if not host:
      return
    e = sites.setdefault(host, {"ssh_host": host, "sources": []})
    for k, v in kw.items():
      if v and not e.get(k):
        e[k] = v
    e["sources"].append(src)

  kb = kb_dir()
  if kb and (kb / "sites").is_dir():
    for f in sorted((kb / "sites").glob("*.md")):
      fm = frontmatter(f.read_text())
      add(fm.get("ssh_host"), "kb", domain=fm.get("domain"), wp_root=fm.get("wp_root"),
          home_url=fm.get("home_url"), kb_home_url=fm.get("home_url"))
  if FLEET.exists():
    for r in json.loads(FLEET.read_text()):
      root = re.sub(r"^/home/[^/]+", "~", r.get("wp_root") or "")
      add(r.get("ssh_host"), "fleet", domain=r.get("domain"), wp_root=root or None,
          home_url=r.get("home_url"))
  cfg = HOME / ".ssh/config"
  if cfg.exists():
    for line in cfg.read_text().splitlines():
      m = re.match(r"^\s*Host\s+(.+)$", line, re.I)
      if not m:
        continue
      for h in m.group(1).split():
        if "*" not in h and ("tempurl.host" in h or h in sites):
          add(h, "ssh_config")
  return sites


def heal_fleet_home(host, home):
  """The fleet map is this Mac's own cache of the Hub. When a site answers with a different home URL
  on the standard root, rewrite that one entry so the next run doesn't warn again. Local file only."""
  if not home or not FLEET.exists():
    return False
  rows = json.loads(FLEET.read_text())
  hit = [r for r in rows if r.get("ssh_host") == host and r.get("home_url") != home]
  if not hit:
    return False
  backup = FLEET.with_name(FLEET.name + ".bak")
  backup.write_bytes(FLEET.read_bytes())
  os.chmod(backup, 0o600)
  for r in hit:
    r["home_url"] = home
    r["domain"] = re.sub(r"^https?://(www\.)?|/.*$", "", home)
  fd = os.open(FLEET, os.O_WRONLY | os.O_TRUNC)
  with os.fdopen(fd, "w") as fh:
    json.dump(rows, fh, indent=1, ensure_ascii=False)
  return True


def resolve(query):
  sites = registry()
  q = query.lower()
  if q in sites:
    return sites[q]
  hits = [e for h, e in sites.items()
          if q == (e.get("domain") or "").lower()
          or h.split(".")[0] in (q, f"{q}-is", f"{q}-store")
          or (e.get("domain") or "").lower().split(".")[0] == q]
  if "stag" not in q:
    prod = [e for e in hits if not is_staging(e["ssh_host"])]
    hits = prod or hits
  if len(hits) == 1:
    return hits[0]
  if not hits:
    die(f"no site matches '{query}'. Known: run `deploy.py sites`. A site that is missing needs "
        "setup-site-access (and a KB site page), never a guessed host.", 4)
  die(f"'{query}' is ambiguous: {', '.join(e['ssh_host'] for e in hits)}. Pass the ssh host.", 4)


def is_staging(host):
  return bool(re.search(r"(\.staging\.|-stage\b|staging)", host))


# ---------- releases ----------

def gh_json(args):
  return json.loads(run(["gh", *args]).stdout or "null")


def fetch_release(spec):
  repo, _, tag = spec.partition("@")
  if "/" not in repo:
    die(f"--release wants OWNER/REPO[@TAG], got {spec}")
  if not tag or tag == "latest":
    tag = gh_json(["api", f"repos/{repo}/releases/latest", "--jq", "{t:.tag_name}"])["t"]
  rel = gh_json(["release", "view", tag, "-R", repo, "--json", "tagName,isPrerelease,isDraft,assets"])
  zips = [a for a in rel["assets"] if a["name"].endswith(".zip")]
  if len(zips) != 1:
    die(f"{repo}@{tag}: expected exactly one zip asset, found {[a['name'] for a in zips]}", 2)
  dest = CACHE / repo.replace("/", "__") / tag
  z = dest / zips[0]["name"]
  if not z.exists():
    dest.mkdir(parents=True, exist_ok=True)
    run(["gh", "release", "download", tag, "-R", repo, "-p", zips[0]["name"], "-D", str(dest), "--clobber"])
  info = inspect_zip(z)
  info.update(repo=repo, tag=tag, prerelease=rel["isPrerelease"] or rel["isDraft"], zip=str(z))
  return info


def inspect_zip(path):
  with zipfile.ZipFile(path) as zf:
    names = zf.namelist()
    tops = {n.split("/")[0] for n in names if n.strip("/")}
    if len(tops) != 1:
      die(f"{path.name}: zip must hold one top folder, has {sorted(tops)[:5]}", 2)
    slug = tops.pop()
    kind, version = "plugin", None
    if f"{slug}/style.css" in names and b"Theme Name:" in zf.read(f"{slug}/style.css")[:4000]:
      kind = "theme"
      version = header(zf.read(f"{slug}/style.css"))
    else:
      for n in names:
        if n.count("/") == 1 and n.endswith(".php"):
          head = zf.read(n)[:8000]
          if b"Plugin Name:" in head:
            version = header(head)
            break
    if not version:
      die(f"{path.name}: no plugin or theme header with a Version found", 2)
    needs_vendor = f"{slug}/composer.json" in names
    if needs_vendor and f"{slug}/vendor/autoload.php" not in names:
      die(f"{path.name}: has composer.json but no vendor/autoload.php — a source zip, never install it", 2)
    sums = {n[len(slug) + 1:]: hashlib.md5(zf.read(n)).hexdigest()
            for n in names if not n.endswith("/") and "/vendor/" not in n}
  return {"slug": slug, "kind": kind, "version": version, "sums": sums}


def header(raw):
  m = re.search(rb"^[ \t/*#@]*Version:\s*([^\r\n]+)", raw, re.M)
  return m.group(1).decode().strip() if m else None


def order_key(rel):
  s = rel["slug"]
  return (rel["kind"] == "theme", DEP_ORDER.index(s) if s in DEP_ORDER else len(DEP_ORDER), s)


def vtuple(v):
  base, _, pre = v.partition("-")
  nums = [int(x) for x in re.findall(r"\d+", base)[:3]]
  return (*nums, 0 if pre else 1, pre)


# ---------- remote ----------

def ssh(host, script, env=None, timeout=600):
  pre = "".join(f"export {k}={shlex.quote(str(v))}\n" for k, v in (env or {}).items())
  try:
    p = subprocess.run(["ssh", "-o", "ConnectTimeout=20", "-o", "BatchMode=yes", host, "bash -s"],
                       input=pre + script, capture_output=True, text=True, timeout=timeout)
  except subprocess.TimeoutExpired:
    return 124, "", "timed out"
  err = "\n".join(l for l in p.stderr.splitlines()
                  if not re.search(r"post-quantum|key exchange|store now|upgraded", l))
  return p.returncode, p.stdout, err


PROBE = r"""
set -u
ROOT="${ROOT/#\~/$HOME}"
cd "$ROOT" 2>/dev/null || { echo '{"error":"wp_root not found"}'; exit 0; }
[ -f wp-config.php ] || { echo '{"error":"no wp-config.php in wp_root"}'; exit 0; }
printf '{"home":"%s",' "$(wp option get home 2>/dev/null)"
printf '"maintenance":%s,' "$(wp maintenance-mode is-active >/dev/null 2>&1 && echo true || echo false)"
printf '"plugins":%s,' "$(wp plugin list --fields=name,status,version --format=json 2>/dev/null || echo [])"
printf '"themes":%s}\n' "$(wp theme list --fields=name,status,version --format=json 2>/dev/null || echo [])"
for s in $SLUGS; do
  for d in "wp-content/plugins/$s" "wp-content/themes/$s"; do
    [ -d "$d" ] || continue
    echo "SUMS $s"
    php -r '$d = $argv[1]; $n = strlen($d) + 1;
      $it = new RecursiveIteratorIterator(new RecursiveDirectoryIterator($d, FilesystemIterator::SKIP_DOTS));
      foreach ($it as $f) { $p = substr($f->getPathname(), $n);
        if (strpos($p, "vendor/") === 0 || strpos($p, ".git/") === 0) continue;
        echo md5_file($f->getPathname()), "  ", $p, "\n"; }' "$d"
  done
done
"""


def probe(site, rels):
  code, out, err = ssh(site["ssh_host"], PROBE, {"ROOT": site["wp_root"], "SLUGS": " ".join(r["slug"] for r in rels)}, 120)
  if code or not out.strip():
    return {"error": f"ssh failed ({code}): {err.strip()[:300]}"}
  lines = out.splitlines()
  state = json.loads(lines[0])
  sums, cur = {}, None
  for l in lines[1:]:
    if l.startswith("SUMS "):
      cur = l[5:].strip()
      sums[cur] = {}
    elif cur and "  " in l:
      h, f = l.split("  ", 1)
      sums[cur][f] = h
  state["sums"] = sums
  return state


def drift(rel, installed_version, remote_sums):
  """Files on the site that differ from the release zip of the version it claims to run."""
  if not remote_sums:
    return {"checked": False, "why": "could not read the files on the site"}
  tag = f"v{installed_version}"
  try:
    old = fetch_release(f"{rel['repo']}@{tag}")
  except SystemExit:
    return {"checked": False, "why": f"no release {tag} to compare with"}
  a, b = old["sums"], remote_sums
  changed = sorted(f for f in a if f in b and a[f] != b[f])
  added = sorted(f for f in b if f not in a)
  missing = sorted(f for f in a if f not in b)
  return {"checked": True, "against": tag, "changed": changed[:15], "added": added[:15],
          "missing": missing[:15], "clean": not (changed or added or missing)}


def make_plan(args):
  rels = sorted((fetch_release(s) for s in args.release), key=order_key)
  plan = {"releases": [{k: r[k] for k in ("repo", "tag", "slug", "kind", "version", "prerelease")} for r in rels],
          "sites": [], "blockers": [], "warnings": []}
  for q in args.site:
    site = resolve(q)
    if not site.get("wp_root"):
      site["wp_root"] = "~/site/public_html"
      plan["warnings"].append(f"{site['ssh_host']}: wp_root not in the KB or fleet map; assuming ~/site/public_html")
    st = probe(site, rels)
    entry = {"site": q, "ssh_host": site["ssh_host"], "wp_root": site["wp_root"],
             "home_url": site.get("home_url"), "staging": is_staging(site["ssh_host"]),
             "sources": site["sources"], "steps": []}
    plan["sites"].append(entry)
    if "error" in st:
      plan["blockers"].append(f"{q}: {st['error']}")
      continue
    want = re.sub(r"^https?://|/$", "", site.get("home_url") or "")
    got = re.sub(r"^https?://|/$", "", st.get("home") or "")
    entry["home"] = st.get("home")
    if want and got != want and site["wp_root"] == "~/site/public_html":
      healed = heal_fleet_home(site["ssh_host"], st.get("home"))
      kb_stale = site.get("kb_home_url") and re.sub(r"^https?://|/$", "", site["kb_home_url"]) != got
      note = f"{q}: the site answers as {got}; the registry said {want} (standard wp_root)."
      if healed:
        note += " Fixed the fleet map's home_url and domain in place."
      if kb_stale:
        note += f" The KB page sites/{site.get('domain') or q}.md still says {want}: update it through kb-handoff."
      plan["warnings"].append(note)
    elif want and got != want:
      plan["blockers"].append(f"{q}: wp_root {site['wp_root']} is a WordPress for {got or 'nothing'}, not {want}. "
                              "The registry is wrong for this site; fix its KB page or fleet map before deploying.")
    if st["maintenance"]:
      plan["blockers"].append(f"{q}: maintenance mode is already ON — find out why before deploying")
    for r in rels:
      lst = st["plugins"] if r["kind"] == "plugin" else st["themes"]
      have = next((x for x in lst if x["name"] == r["slug"]), None)
      step = {"slug": r["slug"], "kind": r["kind"], "from": have and have["version"], "to": r["version"],
              "status": have and have["status"], "zip": r["zip"]}
      if r["prerelease"] and not entry["staging"]:
        plan["blockers"].append(f"{q}: {r['repo']}@{r['tag']} is a pre-release; production gets Latest releases only")
      if not have:
        if not args.allow_new:
          plan["blockers"].append(f"{q}: {r['slug']} is not installed there (pass --allow-new only if the request said to add it)")
        step["action"] = "install-new"
      elif have["version"] == r["version"]:
        step["action"] = "skip-same"
        d = drift(r, have["version"], st["sums"].get(r["slug"], {}))
        step["drift"] = d
        if d.get("checked") and not d["clean"]:
          plan["warnings"].append(f"{q}: {r['slug']} {have['version']} differs from its release "
                                  f"(changed {d['changed'][:5]}, added {d['added'][:5]}, missing {d['missing'][:5]})")
      elif vtuple(have["version"]) > vtuple(r["version"]):
        plan["blockers"].append(f"{q}: {r['slug']} would go DOWN {have['version']} → {r['version']}")
        step["action"] = "downgrade"
      else:
        step["action"] = "upgrade"
        if "-" in have["version"]:
          plan["warnings"].append(f"{q}: {r['slug']} currently runs a pre-release ({have['version']})")
        d = drift(r, have["version"], st["sums"].get(r["slug"], {}))
        step["drift"] = d
        if d.get("checked") and not d["clean"] and not args.allow_drift:
          plan["blockers"].append(f"{q}: {r['slug']} {have['version']} on the site differs from its release "
                                  f"(changed {d['changed'][:5]}, added {d['added'][:5]}, missing {d['missing'][:5]}). "
                                  "--force would overwrite hand edits; back them into git first, or pass --allow-drift.")
        elif not d.get("checked"):
          plan["warnings"].append(f"{q}: {r['slug']}: drift not checked ({d['why']})")
      entry["steps"].append(step)
  return plan


APPLY = r"""
set -u
ROOT="${ROOT/#\~/$HOME}"
cd "$ROOT" || { echo 'RESULT {"ok":false,"error":"wp_root not found"}'; exit 0; }
LOG=""; for l in "$(dirname "$PWD")/logs/php_errors.log" "$HOME/logs/php_errors.log"; do [ -f "$l" ] && LOG="$l" && break; done
L0=$( [ -n "$LOG" ] && wc -l < "$LOG" || echo 0 )
mkdir -p "$HOME/avista-deploy-backups"
for item in $ITEMS; do
  kind=${item%%:*}; slug=${item#*:}; slug=${slug%%:*}
  [ -d "wp-content/${kind}s/$slug" ] || continue
  v=$(wp $kind get "$slug" --field=version 2>/dev/null || echo unknown)
  tar czf "$HOME/avista-deploy-backups/$slug-$v-$STAMP.tgz" -C "wp-content/${kind}s" "$slug" \
    && echo "BACKUP $HOME/avista-deploy-backups/$slug-$v-$STAMP.tgz" \
    || { echo 'RESULT {"ok":false,"error":"backup failed for '"$slug"', nothing installed"}'; exit 0; }
done
wp maintenance-mode activate >/dev/null 2>&1
trap 'wp maintenance-mode deactivate >/dev/null 2>&1' EXIT
ok=true; failed=""
for item in $ITEMS; do
  kind=${item%%:*}; rest=${item#*:}; slug=${rest%%:*}; zip=${rest#*:}
  if ! out=$(wp $kind install "$HOME/$UPLOAD/$zip" --force 2>&1); then ok=false; failed="$slug"; echo "INSTALLFAIL $slug $(echo "$out" | tail -3 | tr '\n' ' ')"; break; fi
  echo "INSTALLED $slug $(wp $kind get "$slug" --field=version 2>/dev/null)"
done
wp maintenance-mode deactivate >/dev/null 2>&1; trap - EXIT
rm -rf "$HOME/$UPLOAD"
wp cache flush >/dev/null 2>&1
wp eval '
  if ( class_exists( "\Hummingbird\Core\Utils" ) ) {
    foreach ( [ "page_cache", "minify", "critical_css" ] as $m ) {
      $o = \Hummingbird\Core\Utils::get_module( $m );
      if ( ! is_object( $o ) || ! method_exists( $o, "clear_cache" ) ) continue;
      $m === "minify" ? $o->clear_cache( false ) : $o->clear_cache();
    }
    echo "PURGE hummingbird\n";
  }
  if ( function_exists( "wpmudev_hosting_purge_static_cache" ) ) { wpmudev_hosting_purge_static_cache(); echo "PURGE static\n"; }
' 2>/dev/null
for item in $ITEMS; do kind=${item%%:*}; slug=${item#*:}; slug=${slug%%:*}
  echo "AFTER $slug $(wp $kind get "$slug" --fields=version,status --format=json 2>/dev/null)"
done
printf 'MAINT %s\n' "$(wp maintenance-mode is-active >/dev/null 2>&1 && echo on || echo off)"
[ -n "$LOG" ] && tail -n +"$((L0 + 1))" "$LOG" | grep -iE 'fatal|parse error' | tail -5 | sed 's/^/FATAL /'
echo "RESULT {\"ok\":$ok,\"failed\":\"$failed\"}"
"""


def http_check(url):
  if not url:
    return {"checked": False}
  p = subprocess.run(["curl", "-sk", "-o", "/dev/null", "-D", "-", "-w", "CODE %{http_code}", "--max-time", "30", url],
                     capture_output=True, text=True)
  code = re.search(r"CODE (\d+)", p.stdout)
  xc = re.search(r"^x-cache:\s*(\S+)", p.stdout, re.I | re.M)
  return {"checked": True, "code": int(code.group(1)) if code else 0, "x_cache": xc and xc.group(1)}


def apply(args):
  plan = make_plan(args)
  if plan["blockers"]:
    print(json.dumps(plan, indent=2, default=str))
    die("blocked: nothing was installed", 2)
  stamp = time.strftime("%Y%m%d%H%M%S")
  report = []
  for s in plan["sites"]:
    todo = [st for st in s["steps"] if st["action"] in ("upgrade", "install-new")]
    if not todo:
      report.append({"site": s["site"], "skipped": "already on these versions"})
      continue
    upload = f"avista-deploy-upload-{stamp}"
    rc, _, err = ssh(s["ssh_host"], f'mkdir -p "$HOME/{upload}"', timeout=60)
    for st in todo:
      p = subprocess.run(["scp", "-q", "-o", "BatchMode=yes", st["zip"], f"{s['ssh_host']}:{upload}/"],
                         capture_output=True, text=True)
      if p.returncode:
        report.append({"site": s["site"], "ok": False, "error": f"upload failed: {p.stderr.strip()[:200]}"})
        print(json.dumps(report, indent=2))
        die("stopped: upload failed, nothing installed on this site", 3)
    items = " ".join(f"{st['kind']}:{st['slug']}:{Path(st['zip']).name}" for st in todo)
    code, out, err = ssh(s["ssh_host"], APPLY, {"ROOT": s["wp_root"], "ITEMS": items, "STAMP": stamp,
                                                "UPLOAD": upload})
    out_lines = out.splitlines()
    res = next((json.loads(l[7:]) for l in out_lines if l.startswith("RESULT ")), {"ok": False, "error": err[:300]})
    after = {l.split()[1]: json.loads(l.split(" ", 2)[2] or "{}") for l in out_lines if l.startswith("AFTER ")}
    entry = {"site": s["site"], "ssh_host": s["ssh_host"], **res,
             "backups": [l[7:] for l in out_lines if l.startswith("BACKUP ")],
             "installed": [l[10:] for l in out_lines if l.startswith("INSTALLED ")],
             "install_errors": [l[12:] for l in out_lines if l.startswith("INSTALLFAIL ")],
             "purged": [l[6:] for l in out_lines if l.startswith("PURGE ")],
             "maintenance": next((l[6:] for l in out_lines if l.startswith("MAINT ")), "unknown"),
             "new_fatals": [l[6:] for l in out_lines if l.startswith("FATAL ")],
             "http": http_check(s.get("home_url"))}
    problems = []
    for st in todo:
      a = after.get(st["slug"], {})
      if a.get("version") != st["to"]:
        problems.append(f"{st['slug']} reports {a.get('version')} not {st['to']}")
      if st["status"] and a.get("status") != st["status"]:
        problems.append(f"{st['slug']} was {st['status']}, now {a.get('status')}")
    if entry["maintenance"] != "off":
      problems.append(f"maintenance mode is {entry['maintenance']} — run `wp maintenance-mode deactivate` NOW")
    if entry["new_fatals"]:
      problems.append("new PHP fatals since the install")
    if entry["http"].get("checked") and entry["http"]["code"] != 200:
      problems.append(f"front page answered {entry['http']['code']}")
    entry["problems"] = problems
    entry["ok"] = bool(res.get("ok")) and not problems
    report.append(entry)
    if not entry["ok"]:
      print(json.dumps(report, indent=2))
      die(f"stopped at {s['site']}; later sites untouched. Backups listed above; `rollback` restores one.", 3)
  print(json.dumps(report, indent=2))


ROLLBACK = r"""
set -u
ROOT="${ROOT/#\~/$HOME}"
cd "$ROOT" || { echo 'RESULT {"ok":false,"error":"wp_root not found"}'; exit 0; }
B=$(ls -t "$HOME/avista-deploy-backups/$SLUG"-*.tgz 2>/dev/null | head -1)
[ -n "$B" ] || { echo 'RESULT {"ok":false,"error":"no backup for '"$SLUG"'"}'; exit 0; }
kind=plugin; [ -d "wp-content/themes/$SLUG" ] && kind=theme
D="wp-content/${kind}s"
wp maintenance-mode activate >/dev/null 2>&1
trap 'wp maintenance-mode deactivate >/dev/null 2>&1' EXIT
mv "$D/$SLUG" "$HOME/avista-deploy-backups/$SLUG-pulled-$(date +%Y%m%d%H%M%S)" && tar xzf "$B" -C "$D"
wp maintenance-mode deactivate >/dev/null 2>&1; trap - EXIT
wp cache flush >/dev/null 2>&1
wp eval 'if ( function_exists( "wpmudev_hosting_purge_static_cache" ) ) wpmudev_hosting_purge_static_cache();' 2>/dev/null
echo "RESULT {\"ok\":true,\"restored\":\"$B\",\"version\":\"$(wp $kind get "$SLUG" --field=version 2>/dev/null)\",\"maintenance\":\"$(wp maintenance-mode is-active >/dev/null 2>&1 && echo on || echo off)\"}"
"""


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="cmd", required=True)
  s = sub.add_parser("sites")
  s.add_argument("query", nargs="?")
  for name in ("plan", "apply"):
    p = sub.add_parser(name)
    p.add_argument("--site", action="append", required=True)
    p.add_argument("--release", action="append", required=True)
    p.add_argument("--allow-new", action="store_true")
    p.add_argument("--allow-drift", action="store_true")
    if name == "apply":
      p.add_argument("--yes", action="store_true")
  r = sub.add_parser("rollback")
  r.add_argument("--site", required=True)
  r.add_argument("--slug", required=True)
  r.add_argument("--yes", action="store_true")
  a = ap.parse_args()

  if a.cmd == "sites":
    rows = [e for e in registry().values()
            if not a.query or a.query.lower() in json.dumps(e).lower()]
    for e in sorted(rows, key=lambda e: e["ssh_host"]):
      print(f"{e['ssh_host']:42} {e.get('domain') or '-':28} {e.get('wp_root') or '-':24} "
            f"{'staging' if is_staging(e['ssh_host']) else 'prod':8} {'+'.join(sorted(set(e['sources'])))}")
  elif a.cmd == "plan":
    plan = make_plan(a)
    print(json.dumps(plan, indent=2, default=str))
    sys.exit(2 if plan["blockers"] else 0)
  elif a.cmd == "apply":
    if not a.yes:
      die("apply changes live sites: pass --yes once the user has approved this plan", 1)
    apply(a)
  elif a.cmd == "rollback":
    if not a.yes:
      die("rollback changes a live site: pass --yes once the user has approved it", 1)
    site = resolve(a.site)
    code, out, err = ssh(site["ssh_host"], ROLLBACK, {"ROOT": site.get("wp_root") or "~/site/public_html", "SLUG": a.slug})
    res = next((l[7:] for l in out.splitlines() if l.startswith("RESULT ")), json.dumps({"ok": False, "error": err[:300]}))
    print(res)
    sys.exit(0 if json.loads(res).get("ok") else 3)


if __name__ == "__main__":
  main()
