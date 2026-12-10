#!/usr/bin/env python3
"""Run an Avista plugin's tests/ suites on the local test bed and leave the bed as it was.

  bedtest.py run SLUG [--only GLOB] [--site avistaplugindev] [--keep-going]
  bedtest.py state [--site avistaplugindev]        the bed fingerprint, for a quick look
  bedtest.py restore DUMP --yes [--site ...]       load the dump taken before a run

`run` takes a database dump and a fingerprint of the bed, runs every tests/*.php of the plugin
(plain `php` first; a suite that exits 2 needs WordPress and is re-run with `wp eval-file`),
then fingerprints again and reports what the run changed: table row counts, active plugins,
theme, key options, maintenance mode, and the git state of every plugin checkout.

The bed is avistaplugindev. avistacommerce is a client mirror and is refused outright.

Exit codes: 0 all passed and the bed is unchanged, 1 usage, 5 a suite failed,
6 the suites passed but left the bed changed, 7 refused site.
"""
import argparse, fnmatch, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path

LOCALWP = Path(__file__).resolve().parents[2] / "local-wp/scripts/localwp.py"
DUMPS = Path(os.environ.get("AVISTA_BEDTEST_DIR", Path.home() / ".cache/avista-bedtest"))
DEFAULT_SITE = "avistaplugindev"
REFUSED = re.compile(r"avistacommerce", re.I)
# Written by any WordPress page load on the bed, test or not.
NOISE = re.compile(r"_actionscheduler_(logs|actions)$|_woocommerce_sessions$")

FINGERPRINT_PHP = r"""<?php
global $wpdb;
$out = ['tables' => [], 'options' => []];
foreach ($wpdb->get_col("SHOW TABLES LIKE '" . esc_sql($wpdb->prefix) . "%'") as $t) {
  $out['tables'][$t] = (int) $wpdb->get_var("SELECT COUNT(*) FROM `$t`");
}
// Transients, cron, locks and update checks churn on every request; compare names, not a count.
unset($out['tables'][$wpdb->options]);
$out['option_names'] = $wpdb->get_col(
  "SELECT option_name FROM {$wpdb->options} WHERE option_name NOT LIKE '%transient%'
   AND option_name NOT LIKE 'action_scheduler_lock_%' AND option_name NOT IN ('cron')
   ORDER BY option_name");
foreach (['active_plugins', 'template', 'stylesheet', 'siteurl', 'home', 'blog_public', 'users_can_register',
          'default_role', 'permalink_structure', 'admin_email', 'woocommerce_currency'] as $o) {
  $out['options'][$o] = md5(maybe_serialize(get_option($o)));
}
$out['active_plugins'] = array_values((array) get_option('active_plugins'));
$as = $wpdb->prefix . 'actionscheduler_actions';
$out['as_recent'] = $wpdb->get_var("SHOW TABLES LIKE '$as'")
  ? array_map(fn($r) => [(int) $r[0], $r[1]], $wpdb->get_results("SELECT action_id, hook FROM `$as` ORDER BY action_id DESC LIMIT 50", ARRAY_N))
  : [];
$out['maintenance'] = file_exists(ABSPATH . '.maintenance');
echo json_encode($out);
"""


def die(msg, code=1):
  print(msg, file=sys.stderr)
  sys.exit(code)


def localwp(site, *args, inp=None, timeout=600, cwd=None):
  try:
    return subprocess.run([sys.executable, "-I", str(LOCALWP), args[0], "--site", site, *args[1:]],
                          input=inp, capture_output=True, text=True, timeout=timeout, cwd=cwd)
  except subprocess.TimeoutExpired as e:
    return subprocess.CompletedProcess(e.cmd, 124, e.stdout or "", f"timed out after {timeout}s")


def info(site):
  if REFUSED.search(site):
    die(f"refused: {site} is a client mirror. Suites run on {DEFAULT_SITE} only.", 7)
  p = localwp(site, "info")
  if p.returncode:
    die(p.stderr.strip() or p.stdout.strip(), p.returncode)
  i = json.loads(p.stdout)
  if REFUSED.search(i.get("domain") or "") or REFUSED.search(i.get("name") or ""):
    die(f"refused: {i.get('domain')} is a client mirror. Suites run on {DEFAULT_SITE} only.", 7)
  if i["status"] != "running":
    die(f"{i['domain']} is {i['status']} in Local. Start it first.", 3)
  return i


def fingerprint(site, pub):
  with tempfile.NamedTemporaryFile("w", suffix=".php", delete=False, dir=DUMPS) as fh:
    fh.write(FINGERPRINT_PHP)
  try:
    p = localwp(site, "wp", "eval-file", fh.name, cwd=pub)
  finally:
    os.unlink(fh.name)
  if p.returncode:
    die(f"fingerprint failed: {p.stderr.strip()[-400:]}", 1)
  fp = json.loads(p.stdout[p.stdout.index("{"):])
  plugins = Path(pub) / "wp-content/plugins"
  fp["git"] = {}
  for d in sorted(plugins.iterdir()):
    if (d / ".git").exists():
      head = subprocess.run(["git", "-C", str(d), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
      dirty = subprocess.run(["git", "-C", str(d), "status", "--porcelain"], capture_output=True, text=True).stdout.splitlines()
      fp["git"][d.name] = {"head": head, "dirty": sorted(dirty)}
  fp["plugin_dirs"] = sorted(x.name for x in plugins.iterdir() if x.is_dir())
  return fp


def diff(a, b):
  out = []
  for t in sorted(set(a["tables"]) | set(b["tables"])):
    if NOISE.search(t):
      continue
    x, y = a["tables"].get(t), b["tables"].get(t)
    if x != y:
      out.append(f"table {t}: {x} → {y} rows")
  gone = sorted(set(a["option_names"]) - set(b["option_names"]))
  added = sorted(set(b["option_names"]) - set(a["option_names"]))
  if gone or added:
    out.append(f"options: -{gone[:8]} +{added[:8]}")
  for o in a["options"]:
    if a["options"][o] != b["options"].get(o):
      out.append(f"option {o} changed")
  if a["active_plugins"] != b["active_plugins"]:
    gone = set(a["active_plugins"]) - set(b["active_plugins"])
    new = set(b["active_plugins"]) - set(a["active_plugins"])
    out.append(f"active plugins: -{sorted(gone)} +{sorted(new)}")
  if b["maintenance"] and not a["maintenance"]:
    out.append("maintenance mode left ON (.maintenance exists)")
  if a["plugin_dirs"] != b["plugin_dirs"]:
    out.append(f"plugin folders: -{sorted(set(a['plugin_dirs']) - set(b['plugin_dirs']))} "
               f"+{sorted(set(b['plugin_dirs']) - set(a['plugin_dirs']))}")
  for k in sorted(set(a["git"]) | set(b["git"])):
    x, y = a["git"].get(k, {}), b["git"].get(k, {})
    if x.get("head") != y.get("head"):
      out.append(f"{k}: checkout moved {x.get('head')} → {y.get('head')}")
    if x.get("dirty") != y.get("dirty"):
      new = sorted(set(y.get("dirty", [])) - set(x.get("dirty", [])))
      out.append(f"{k}: files changed by the run: {new[:8]}")
  return out


def scheduled(a, b):
  """Action Scheduler rows added during the run. WooCommerce adds housekeeping on any load, so
  these are listed for a look, not counted as the run changing the bed."""
  top = max((r[0] for r in a.get("as_recent", [])), default=0)
  return [h for i, h in b.get("as_recent", []) if i > top]


def run_suites(site, pub, plugin_dir, only, keep_going):
  tests = sorted((plugin_dir / "tests").glob("*.php"))
  if only:
    tests = [t for t in tests if fnmatch.fnmatch(t.name, only)]
  if not tests:
    die(f"no tests/*.php in {plugin_dir}" + (f" matching {only}" if only else ""), 1)
  results = []
  for t in tests:
    rel = f"tests/{t.name}"
    p = localwp(site, "php", rel, cwd=plugin_dir, timeout=300)
    mode = "php"
    if p.returncode == 2:
      p = localwp(site, "wp", "eval-file", str(t), cwd=pub, timeout=600)
      mode = "wp eval-file"
    tail = (p.stdout + p.stderr).strip().splitlines()[-6:]
    ok = p.returncode == 0
    results.append({"suite": t.name, "mode": mode, "ok": ok, "rc": p.returncode, "tail": [] if ok else tail})
    print(f"{'PASS' if ok else 'FAIL'}  {t.name}  ({mode})", file=sys.stderr)
    if not ok and not keep_going:
      break
  return results


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="cmd", required=True)
  r = sub.add_parser("run")
  r.add_argument("slug")
  r.add_argument("--only")
  r.add_argument("--site", default=DEFAULT_SITE)
  r.add_argument("--keep-going", action="store_true")
  s = sub.add_parser("state")
  s.add_argument("--site", default=DEFAULT_SITE)
  rs = sub.add_parser("restore")
  rs.add_argument("dump")
  rs.add_argument("--site", default=DEFAULT_SITE)
  rs.add_argument("--yes", action="store_true")
  a = ap.parse_args()
  DUMPS.mkdir(parents=True, exist_ok=True)
  i = info(a.site)
  pub = Path(i["public"])

  if a.cmd == "state":
    print(json.dumps(fingerprint(a.site, pub), indent=2))
    return

  if a.cmd == "restore":
    if not a.yes:
      die("restore overwrites the bed's database: pass --yes once the user has agreed", 1)
    dump = Path(a.dump).expanduser()
    if not dump.exists():
      die(f"{dump} not found", 1)
    with open(dump, "rb") as fh:  # dumps hold binary columns; never decode them
      p = subprocess.run([sys.executable, "-I", str(LOCALWP), "mysql", "--site", a.site],
                         stdin=fh, capture_output=True, timeout=900)
    p.stderr = p.stderr.decode(errors="replace")
    if p.returncode:
      die(f"restore failed: {p.stderr.strip()[-400:]}", 1)
    print(json.dumps({"restored": str(dump), "state": fingerprint(a.site, pub)["tables"]}, indent=2))
    return

  plugin_dir = pub / "wp-content/plugins" / a.slug
  if not plugin_dir.is_dir():
    die(f"{a.slug} is not in {pub}/wp-content/plugins", 1)
  head = subprocess.run(["git", "-C", str(plugin_dir), "log", "-1", "--format=%h %s"], capture_output=True, text=True).stdout.strip()
  branch = subprocess.run(["git", "-C", str(plugin_dir), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()

  stamp = time.strftime("%Y%m%d-%H%M%S")
  dump = DUMPS / f"{a.site}-{stamp}.sql"
  p = localwp(a.site, "dump", str(dump), timeout=900)
  if p.returncode:
    die(f"dump failed, nothing run: {p.stderr.strip()[-300:]}", 1)
  before = fingerprint(a.site, pub)
  t0 = time.time()
  results = run_suites(a.site, pub, plugin_dir, a.only, a.keep_going)
  after = fingerprint(a.site, pub)
  changes = diff(before, after)
  report = {
    "site": i["domain"], "plugin": a.slug, "branch": branch, "commit": head,
    "seconds": round(time.time() - t0, 1),
    "passed": sum(r["ok"] for r in results), "failed": [r for r in results if not r["ok"]],
    "ran": len(results), "bed_changes": changes, "dump": str(dump),
    "scheduled_actions_added": scheduled(before, after),
  }
  if not report["failed"] and not changes:
    dump.unlink()  # nothing changed, so the dump isn't needed
    report["dump"] = None
  print(json.dumps(report, indent=2))
  if report["failed"]:
    sys.exit(5)
  if changes:
    sys.exit(6)


if __name__ == "__main__":
  main()
