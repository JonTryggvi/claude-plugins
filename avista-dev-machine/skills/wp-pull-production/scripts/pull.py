#!/usr/bin/env python3
"""Refresh a Local (by Flywheel) site from production, made safe to use.

  pull.py plan --host H --local L [--root ~/site/public_html] [--code]
  pull.py run  --host H --local L [--root …] [--code] [--keep-dump] [--blank OPTION …] --yes

plan (read-only): production's home URL, table prefix, database size, which tables would be skipped
  as bulk (schema only), the Local site's state, and which local plugin/theme folders are git
  checkouts that --code would leave alone.

run:
  1. dumps the Local database first (~/.cache/avista-pull, owner-only)
  2. takes a lean production dump over ssh: full data except bulk tables (Action Scheduler, logs,
     events, sessions, form entries, analytics, search indexes), which come over as schema only.
     The database password is read on the server and never leaves it.
  3. imports it, then search-replaces production's URLs with the Local site's
  4. makes the copy safe: deactivates importers, caches, security and outbound-mail plugins; turns
     off online payment gateways; pauses WooCommerce webhooks; cancels pending scheduled actions;
     discourages search engines; blanks any --blank options; points media at production
  5. with --code, rsyncs production's plugins and themes, skipping caches and every local folder
     that is a git checkout
  6. deletes the production dump (customer data) unless --keep-dump

Refuses Local sites that are test beds (avistacommerce, avistaplugindev) and any Local domain that
doesn't end in .test or .local.
"""
import argparse, gzip, json, os, re, shlex, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve()
LOCALWP = HERE.parents[2] / "local-wp/scripts/localwp.py"
CACHE = Path.home() / ".cache/avista-pull"
REFUSED = {"avistacommerce", "avistaplugindev"}
BULK = r"(actionscheduler_|gf_entry|_logs?$|_events$|defender_|searchwp|swpext_|woocommerce_sessions$|analytics|wc_admin_|wfhits|wflogins|redirection_404)"
DEACTIVATE = r"^(wp-all-import-pro|wpai-[a-z-]+|wp-hummingbird|wp-defender|gravitysmtp|wp-mail-smtp(-pro)?|post-smtp|sendgrid[a-z-]*|easy-wp-smtp|fluent-smtp|wordfence|wp-rocket|litespeed-cache|redis-cache|object-cache-pro)$"
OFFLINE_GATEWAYS = {"bacs", "cheque", "cod"}

PROBE = r'''
ROOT="${ROOT/#\~/$HOME}"; cd "$ROOT" || { echo '{"error":"wp root not found"}'; exit 0; }
php -r '
require "wp-load.php"; global $wpdb;
$rows = $wpdb->get_results($wpdb->prepare("SELECT table_name n, ROUND((data_length+index_length)/1048576,1) mb FROM information_schema.tables WHERE table_schema=%s", DB_NAME), ARRAY_A);
echo json_encode(["home"=>get_option("home"), "siteurl"=>get_option("siteurl"), "prefix"=>$wpdb->prefix,
  "upload_url"=>wp_upload_dir()["baseurl"], "tables"=>$rows]);'
'''

DUMP = r'''
ROOT="${ROOT/#\~/$HOME}"; cd "$ROOT" || exit 9
val(){ grep -E "define\([[:space:]]*['\"]$1['\"]" wp-config.php | sed -E "s/.*define\([[:space:]]*['\"]$1['\"][[:space:]]*,[[:space:]]*['\"]([^'\"]*)['\"].*/\1/" | head -1; }
U=$(val DB_USER); P=$(val DB_PASSWORD); DB=$(val DB_NAME); H=$(val DB_HOST)
HOST=${H%%:*}; PORT=3306; [ "$H" != "$HOST" ] && PORT=${H##*:}
export MYSQL_PWD="$P"
D=$(command -v mysqldump || echo /usr/bin/mysqldump)
IGN=""; for t in $SKIP; do IGN="$IGN --ignore-table=$DB.$t"; done
{
  "$D" --single-transaction --quick --no-tablespaces --default-character-set=utf8mb4 -h"$HOST" -P"$PORT" -u"$U" $IGN "$DB"
  [ -n "$SKIP" ] && "$D" --single-transaction --no-tablespaces --no-data --default-character-set=utf8mb4 -h"$HOST" -P"$PORT" -u"$U" "$DB" $SKIP
} | gzip
'''

MEDIA_MU = """<?php
/* Local copy of production: media comes from production, so uploads don't need copying.
 * Written by avista-dev-machine wp-pull-production. Delete this file to use local uploads. */
add_filter('upload_dir', function (array $d): array {
  $d['baseurl'] = '%s';
  $d['url'] = $d['baseurl'] . $d['subdir'];
  return $d;
});
"""

SAFE_PHP = r"""<?php
// Make a fresh copy of production safe on Local. Prints JSON of what it changed.
global $wpdb;
$p = $wpdb->prefix; $out = ['gateways_off' => [], 'webhooks_paused' => 0, 'actions_canceled' => 0, 'blanked' => []];
if (function_exists('WC')) {
  foreach (WC()->payment_gateways()->payment_gateways() as $id => $gw) {
    if ($gw->enabled === 'yes' && !in_array($id, %s, true)) {
      $opt = get_option("woocommerce_{$id}_settings", []);
      $opt['enabled'] = 'no'; update_option("woocommerce_{$id}_settings", $opt);
      $out['gateways_off'][] = $id;
    }
  }
}
if ($wpdb->get_var("SHOW TABLES LIKE '{$p}wc_webhooks'"))
  $out['webhooks_paused'] = (int)$wpdb->query("UPDATE {$p}wc_webhooks SET status='paused' WHERE status='active'");
if ($wpdb->get_var("SHOW TABLES LIKE '{$p}actionscheduler_actions'"))
  $out['actions_canceled'] = (int)$wpdb->query("UPDATE {$p}actionscheduler_actions SET status='canceled' WHERE status='pending'");
update_option('blog_public', '0');
foreach (%s as $name) { if (get_option($name, null) !== null) { update_option($name, ''); $out['blanked'][] = $name; } }
$cands = $wpdb->get_col("SELECT option_name FROM {$p}options WHERE option_name REGEXP '(token|api_?key|secret|client_id|webhook_url|hub_url)' AND option_name NOT LIKE '\\_%%' AND option_value <> '' LIMIT 60");
$out['credential_like_options_left'] = $cands;
echo json_encode($out, JSON_PRETTY_PRINT), "\n";
"""


def die(msg, code=1):
  print(msg, file=sys.stderr); sys.exit(code)


def lwp(site, *args, capture=True, stdin=None):
  p = subprocess.run([sys.executable, "-I", str(LOCALWP), args[0], "--site", site, *args[1:]],
                     capture_output=capture, text=stdin is None, stdin=stdin)
  if p.returncode:
    die(f"localwp {' '.join(args[:2])} failed: {(p.stderr or '')[-400:] if capture else ''}", 3)
  return p.stdout if capture else ""


def ssh(host, script, env, out=None):
  exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
  cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", host, f"{exports} bash -s"]
  if out:
    with open(out, "wb") as fh:
      return subprocess.run(cmd, input=script.encode(), stdout=fh, stderr=subprocess.PIPE).returncode
  p = subprocess.run(cmd, input=script, capture_output=True, text=True)
  return p.stdout


def local_info(name):
  info = json.loads(lwp(name, "info"))
  slug = (info.get("name") or "").lower()
  dom = info.get("domain") or ""
  if slug in REFUSED or dom.split(".")[0] in REFUSED:
    die(f"{dom} is a test bed. Pulling production into it would wipe the bed. Use another Local site.", 7)
  if not re.search(r"\.(test|local)$", dom):
    die(f"Local domain {dom} doesn't end in .test or .local; refusing.", 7)
  if info["status"] != "running":
    die(f"{dom} is halted. Start it in Local first.", 3)
  return info


def probe(host, root):
  raw = ssh(host, PROBE, {"ROOT": root})
  try:
    return json.loads(raw[raw.index("{"):])
  except Exception:
    die(f"could not read production at {host}:{root}: {raw[:300]}", 4)


def git_dirs(public):
  out = []
  for sub in ("plugins", "themes"):
    base = Path(public) / "wp-content" / sub
    if base.is_dir():
      out += [f"{sub}/{d.name}" for d in base.iterdir() if (d / ".git").exists()]
  return sorted(out)


def plan(a):
  info = local_info(a.local)
  prod = probe(a.host, a.root)
  pre = re.escape(prod["prefix"])
  skip = [t for t in prod["tables"] if re.match(pre, t["n"]) and re.search(BULK, t["n"][len(prod["prefix"]):])]
  total = sum(float(t["mb"] or 0) for t in prod["tables"])
  skipped = sum(float(t["mb"] or 0) for t in skip)
  return info, prod, skip, {
    "production": {"host": a.host, "home": prod["home"], "prefix": prod["prefix"], "db_mb": round(total, 1),
                   "pulled_mb": round(total - skipped, 1)},
    "schema_only": [f"{t['n']} ({t['mb']} MB)" for t in sorted(skip, key=lambda t: -float(t["mb"] or 0))],
    "local": {"domain": info["domain"], "path": info["path"], "will_be_replaced": "its whole database"},
    "code": ("rsync plugins and themes, leaving these git checkouts alone: " + ", ".join(git_dirs(info["public"])))
            if a.code else "not touched (add --code to sync plugins and themes)",
  }


def run(a):
  if not a.yes:
    die("run replaces the Local site's database: pass --yes once the user has approved the plan", 1)
  info, prod, skip, summary = plan(a)
  CACHE.mkdir(parents=True, exist_ok=True); os.chmod(CACHE, 0o700)
  stamp = time.strftime("%Y%m%d-%H%M%S")
  local_bak = CACHE / f"{info['domain']}-before-{stamp}.sql"
  lwp(a.local, "dump", str(local_bak)); os.chmod(local_bak, 0o600)
  dump = CACHE / f"{a.host}-{stamp}.sql.gz"
  rc = ssh(a.host, DUMP, {"ROOT": a.root, "SKIP": " ".join(t["n"] for t in skip)}, out=dump)
  os.chmod(dump, 0o600)
  if rc or dump.stat().st_size < 1000:
    die(f"production dump failed (rc {rc}). Local is untouched; backup at {local_bak}", 5)
  local_home = lwp(a.local, "wp", "option", "get", "home").strip()
  with gzip.open(dump, "rb") as src:
    p = subprocess.run([sys.executable, "-I", str(LOCALWP), "mysql", "--site", a.local], stdin=src,
                       capture_output=True)
  if p.returncode:
    die(f"import failed: {p.stderr.decode()[-400:]}\nRestore with: localwp.py mysql --site {a.local} < {local_bak}", 5)
  prod_host = re.sub(r"^https?://", "", prod["home"]).rstrip("/")
  loc_host = re.sub(r"^https?://", "", local_home).rstrip("/")
  for old, new in ((prod["home"].rstrip("/"), local_home.rstrip("/")), (f"//{prod_host}", f"//{loc_host}")):
    lwp(a.local, "wp", "search-replace", old, new, "--all-tables-with-prefix", "--skip-columns=guid",
        "--skip-plugins", "--skip-themes", "--quiet")
  active = json.loads(lwp(a.local, "wp", "plugin", "list", "--status=active", "--field=name", "--format=json",
                          "--skip-plugins", "--skip-themes") or "[]")
  off = [x for x in active if re.match(DEACTIVATE, x)]
  if off:
    lwp(a.local, "wp", "plugin", "deactivate", *off, "--skip-plugins", "--skip-themes")
  php = CACHE / f"safe-{stamp}.php"
  php_list = lambda xs: "[" + ", ".join("'" + re.sub(r"[^A-Za-z0-9_-]", "", x) + "'" for x in xs) + "]"
  php.write_text(SAFE_PHP % (php_list(sorted(OFFLINE_GATEWAYS)), php_list(a.blank or [])))
  safe = json.loads(lwp(a.local, "wp", "eval-file", str(php)))
  php.unlink()
  mu = Path(info["public"]) / "wp-content/mu-plugins/avista-prod-media.php"
  mu.parent.mkdir(exist_ok=True)
  mu.write_text(MEDIA_MU % prod["upload_url"].replace("'", ""))
  synced = None
  if a.code:
    keep = git_dirs(info["public"])
    exc = ["--exclude", "*/cache/", "--exclude", "*/caches/", "--exclude", "*.log", "--exclude", "node_modules/",
           "--exclude", ".git/"] + sum((["--exclude", f"/{d.split('/', 1)[1]}/"] for d in keep), [])
    root = a.root.replace("~/", "")
    for sub in ("plugins", "themes"):
      subprocess.run(["rsync", "-az", *exc, f"{a.host}:{root}/wp-content/{sub}/",
                      f"{info['public']}/wp-content/{sub}/"], check=False)
    synced = {"left_alone": keep}
  lwp(a.local, "wp", "cache", "flush", "--skip-plugins", "--skip-themes")
  if not a.keep_dump:
    dump.unlink()
  print(json.dumps({**summary, "done": {
    "local_backup": str(local_bak), "production_dump": str(dump) if a.keep_dump else "deleted",
    "deactivated": off, **safe, "media_from": prod["upload_url"], "code": synced}}, indent=2))


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="cmd", required=True)
  for name in ("plan", "run"):
    p = sub.add_parser(name)
    p.add_argument("--host", required=True)
    p.add_argument("--local", required=True)
    p.add_argument("--root", default="~/site/public_html")
    p.add_argument("--code", action="store_true")
    if name == "run":
      p.add_argument("--keep-dump", action="store_true")
      p.add_argument("--blank", action="append")
      p.add_argument("--yes", action="store_true")
  a = ap.parse_args()
  if a.cmd == "plan":
    print(json.dumps(plan(a)[3], indent=2))
  else:
    run(a)


if __name__ == "__main__":
  main()
