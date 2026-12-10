#!/usr/bin/env python3
"""Read-only security pass over one production WordPress site.

  wp_audit.py --host <ssh-host> --url https://site.is [--root ~/site/public_html] [--days 45] [--json]

Three parts, nothing written anywhere:

  outside  about 14 GET requests, plus one HEAD per group of risky upload files to the live site: user enumeration (/wp-json/wp/v2/users,
           ?author=1), xmlrpc.php, readme.html, debug.log, wp-config backups, .env, an uploads directory
           listing, the REST index, and the security headers on the home page
  server   one ssh call: WordPress, plugin and theme versions with pending updates, administrators,
           REST routes outside core whose permission check is missing or __return_true, risky files
           in uploads (.php, .sql, .zip, .bak, .env, .log), PHP files in wp-content changed in --days,
           wp-config flags (WP_DEBUG, WP_DEBUG_DISPLAY, DISALLOW_FILE_EDIT) and permissions,
           Defender and lockouts in the last 7 days
  dns      SPF and DMARC records for the site's domain (dig)

Prints findings with a severity (high, medium, low, info) and the evidence for each.
"""
import argparse, json, re, shlex, subprocess, sys, urllib.request, urllib.error
from urllib.parse import urlparse

UA = "Mozilla/5.0 (Macintosh) AvistaAudit/1.0"
PATHS = [
  ("/wp-json/wp/v2/users", "user list over REST"),
  ("/?author=1", "author enumeration"),
  ("/xmlrpc.php", "XML-RPC"),
  ("/readme.html", "WordPress readme"),
  ("/wp-content/debug.log", "debug log"),
  ("/wp-config.php.bak", "wp-config backup"),
  ("/wp-config.php~", "wp-config editor backup"),
  ("/.env", ".env file"),
  ("/.git/HEAD", "git metadata"),
  ("/wp-content/uploads/", "uploads listing"),
  ("/wp-json/", "REST index"),
]
# Public REST routes are by design in these (Store API, Jetpack handshakes, vendor dashboards).
VENDOR_NS = re.compile(r"^(wc|wc-[a-z-]+|woocommerce|wccom-site|jetpack|hummingbird|redirection|wp-all-import|"
                       r"wpmudev-dashboard|wp-smush|wp-defender|wp-abilities|gf|gravityforms|yoast|contact-form-7|"
                       r"breakdance|elementor|wordfence|litespeed|akismet)$")
HEADERS = ["strict-transport-security", "x-frame-options", "x-content-type-options", "referrer-policy",
           "content-security-policy", "permissions-policy"]

SERVER = r'''
ROOT="${ROOT/#\~/$HOME}"; cd "$ROOT" || { echo '{"error":"wp root not found"}'; exit 0; }
cat > /tmp/.wp_audit_$$.php <<'PHP'
<?php
require getcwd() . '/wp-load.php';
require_once ABSPATH . 'wp-admin/includes/plugin.php';
require_once ABSPATH . 'wp-admin/includes/update.php';
global $wpdb, $wp_version;
$o = ['wp' => $wp_version, 'php' => PHP_VERSION];
$up = get_site_transient('update_plugins');
$o['plugins'] = [];
foreach (get_plugins() as $file => $d) {
  $o['plugins'][] = ['file' => $file, 'version' => $d['Version'], 'active' => is_plugin_active($file),
    'update' => $up->response[$file]->new_version ?? null];
}
$ut = get_site_transient('update_themes');
$o['themes'] = [];
foreach (wp_get_themes() as $slug => $t) $o['themes'][] = ['slug' => $slug, 'version' => $t->get('Version'), 'update' => $ut->response[$slug]['new_version'] ?? null, 'active' => get_stylesheet() === $slug];
$uc = get_site_transient('update_core');
$o['core_update'] = isset($uc->updates[0]) && $uc->updates[0]->response === 'upgrade' ? $uc->updates[0]->current : null;
$o['admins'] = array_map(fn($u) => ['login' => $u->user_login, 'email_domain' => substr(strrchr($u->user_email, '@'), 1), 'registered' => $u->user_registered], get_users(['role' => 'administrator']));
$open = [];
foreach (rest_get_server()->get_routes() as $route => $handlers) {
  if (preg_match('#^/(wp/v2|oembed|wp-site-health|wp-block-editor|batch)#', $route) || $route === '/') continue;
  foreach ($handlers as $h) {
    $pc = $h['permission_callback'] ?? null;
    $methods = implode(',', array_keys(array_filter($h['methods'] ?? [])));
    if ($pc === null || $pc === '__return_true') $open[] = ['route' => $route, 'methods' => $methods, 'check' => $pc === null ? 'missing' : '__return_true'];
  }
}
$o['open_rest_routes'] = $open;
$o['debug'] = ['WP_DEBUG' => defined('WP_DEBUG') && WP_DEBUG, 'WP_DEBUG_DISPLAY' => defined('WP_DEBUG_DISPLAY') ? WP_DEBUG_DISPLAY : true, 'WP_DEBUG_LOG' => defined('WP_DEBUG_LOG') && WP_DEBUG_LOG, 'DISALLOW_FILE_EDIT' => defined('DISALLOW_FILE_EDIT') && DISALLOW_FILE_EDIT];
$o['wp_config_mode'] = substr(sprintf('%o', fileperms(ABSPATH . 'wp-config.php')), -4);
$o['defender_active'] = is_plugin_active('wp-defender/wp-defender.php') || is_plugin_active('defender-security/wp-defender.php');
$p = $wpdb->prefix;
if ($wpdb->get_var("SHOW TABLES LIKE '{$p}defender_lockout_log'"))
  $o['lockouts_7d'] = (int)$wpdb->get_var("SELECT COUNT(*) FROM {$p}defender_lockout_log WHERE date > UNIX_TIMESTAMP() - 604800");
echo json_encode($o, JSON_UNESCAPED_SLASHES), "\n";
PHP
php /tmp/.wp_audit_$$.php 2>/dev/null | sed -n '/^{/,$p'
rm -f /tmp/.wp_audit_$$.php
echo "--- uploads"
find wp-content/uploads -type f \( -iname '*.php' -o -iname '*.phtml' -o -iname '*.sql' -o -iname '*.sql.gz' -o -iname '*.zip' -o -iname '*.tar*' -o -iname '*.bak' -o -iname '.env' -o -iname '*.log' \) \
  -not -path '*/wpallimport/*' -not -name 'index.php' -printf '%s %TY-%Tm-%Td %p\n' 2>/dev/null | head -60
echo "--- recent php"
find wp-content -name '*.php' -mtime -"$DAYS" -not -path '*/cache/*' -not -path '*/uploads/wpallimport/*' -printf '%TY-%Tm-%Td %p\n' 2>/dev/null | sort -r | head -80
'''


def outside(url):
  res = []
  for path, label in PATHS:
    req = urllib.request.Request(url.rstrip("/") + path, headers={"User-Agent": UA})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
      def redirect_request(self, *a, **k):
        return None
    opener = urllib.request.build_opener(NoRedirect)
    try:
      with opener.open(req, timeout=20) as r:
        body = r.read(4000).decode("utf-8", "replace")
        res.append({"path": path, "what": label, "status": r.status, "sample": body[:200]})
    except urllib.error.HTTPError as e:
      res.append({"path": path, "what": label, "status": e.code, "location": e.headers.get("Location")})
    except Exception as e:
      res.append({"path": path, "what": label, "status": None, "error": str(e)[:120]})
  try:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20) as r:
      hdr = {h: r.headers.get(h) for h in HEADERS}
  except Exception as e:
    hdr = {"error": str(e)[:120]}
  return res, hdr


def server(host, root, days):
  cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", host,
         f"ROOT={shlex.quote(root)} DAYS={int(days)} bash -s"]
  out = subprocess.run(cmd, input=SERVER, capture_output=True, text=True).stdout
  head, _, rest = out.partition("--- uploads")
  uploads, _, recent = rest.partition("--- recent php")
  try:
    data = json.loads(head[head.index("{"):])
  except Exception:
    data = {"error": "could not read WordPress over ssh", "raw": head[:300]}
  data["uploads_risky"] = [l for l in uploads.strip().splitlines() if l]
  data["recent_php"] = [l for l in recent.strip().splitlines() if l]
  return data


def dns(domain):
  dig = lambda name: subprocess.run(["dig", "+short", "TXT", name], capture_output=True, text=True).stdout
  spf = [l for l in dig(domain).splitlines() if "v=spf1" in l]
  dmarc = [l for l in dig(f"_dmarc.{domain}").splitlines() if "v=DMARC1" in l]
  return {"spf": spf, "dmarc": dmarc}


def probe_uploads(url, lines):
    """Group risky upload files by folder and type, and fetch one of each from outside."""
    groups = {}
    for l in lines:
      m = re.match(r"^\d+ \S+ (wp-content/uploads/([^/]+)/.*?(\.[A-Za-z0-9.]+))$", l)
      if not m:
        continue
      key = (m.group(2), m.group(3).lower())
      g = groups.setdefault(key, {"dir": m.group(2), "type": m.group(3).lower(), "count": 0, "sample": m.group(1)})
      g["count"] += 1
    for g in groups.values():
      req = urllib.request.Request(url.rstrip("/") + "/" + g["sample"], method="HEAD", headers={"User-Agent": UA})
      try:
        with urllib.request.urlopen(req, timeout=20) as r:
          g["status"] = r.status
      except urllib.error.HTTPError as e:
        g["status"] = e.code
      except Exception:
        g["status"] = None
      g["public"] = g["status"] == 200
    return list(groups.values())


def findings(out_res, hdr, srv, d):
  f = []
  add = lambda sev, what, ev: f.append({"severity": sev, "finding": what, "evidence": ev})
  by = {r["path"]: r for r in out_res}
  if by["/wp-json/wp/v2/users"]["status"] == 200 and '"slug"' in by["/wp-json/wp/v2/users"].get("sample", ""):
    add("medium", "REST user list is public: usernames can be harvested", "/wp-json/wp/v2/users → 200")
  if by["/?author=1"]["status"] in (301, 302) and "/author/" in (by["/?author=1"].get("location") or ""):
    add("low", "Author archives reveal usernames", by["/?author=1"]["location"])
  if by["/xmlrpc.php"]["status"] in (200, 405):
    add("medium", "XML-RPC answers: a brute-force and pingback surface", f"status {by['/xmlrpc.php']['status']}")
  for p, sev in (("/wp-content/debug.log", "high"), ("/wp-config.php.bak", "high"), ("/wp-config.php~", "high"),
                 ("/.env", "high"), ("/.git/HEAD", "high")):
    if by[p]["status"] == 200 and by[p].get("sample", "").strip():
      add(sev, f"{p} is downloadable", by[p]["sample"][:80])
  if by["/wp-content/uploads/"]["status"] == 200 and "Index of" in by["/wp-content/uploads/"].get("sample", ""):
    add("medium", "Uploads directory listing is on", "/wp-content/uploads/ → Index of")
  if by["/readme.html"]["status"] == 200:
    add("info", "readme.html is public (version hint)", "/readme.html → 200")
  missing = [h for h in HEADERS if isinstance(hdr, dict) and not hdr.get(h)]
  if missing:
    add("low", "Security headers missing", ", ".join(missing))
  vendor = {}
  for r in srv.get("open_rest_routes", []):
    ns = r["route"].split("/")[1]
    if re.fullmatch(r"/[^/]+/v\d+", r["route"]):
      continue  # a namespace's index route lists its routes; public by design
    if VENDOR_NS.match(ns):
      vendor[ns] = vendor.get(ns, 0) + 1
      continue
    w = any(m in r["methods"] for m in ("POST", "PUT", "PATCH", "DELETE"))
    add("high" if w else "medium", f"Custom REST route with {r['check']} permission check: check the callback validates the caller",
        f"{r['methods']} {r['route']}")
  if vendor:
    add("info", "Vendor REST routes that are public by design", ", ".join(f"{k} {v}" for k, v in sorted(vendor.items(), key=lambda x: -x[1])))
  for g in srv.get("uploads_groups", []):
    if g["public"]:
      sev = "high" if re.search(r"\.(php|phtml|sql|sql\.gz|env)$", g["type"]) else "medium"
      add(sev, f"{g['count']} {g['type']} file(s) in uploads/{g['dir']} are downloadable", f"{g['sample']} → 200")
    elif re.search(r"\.(php|phtml)$", g["type"]):
      add("high", f"{g['count']} PHP file(s) in uploads/{g['dir']}: uploads should hold no code", g["sample"])
    else:
      add("info", f"{g['count']} {g['type']} file(s) in uploads/{g['dir']}, not reachable from outside", f"{g['sample']} → {g['status']}")
  dbg = srv.get("debug", {})
  if dbg.get("WP_DEBUG") and dbg.get("WP_DEBUG_DISPLAY"):
    add("high", "WP_DEBUG with display on: errors print to visitors", json.dumps(dbg))
  if not dbg.get("DISALLOW_FILE_EDIT", True):
    add("low", "Theme/plugin editor enabled in wp-admin", "DISALLOW_FILE_EDIT not set")
  if srv.get("wp_config_mode") and srv["wp_config_mode"][-1] in "4567":
    add("medium", "wp-config.php is world-readable", srv["wp_config_mode"])
  if srv.get("core_update"):
    add("medium", "WordPress core update pending", f"{srv.get('wp')} → {srv['core_update']}")
  for p in srv.get("plugins", []):
    if p.get("update"):
      add("medium" if p["active"] else "low", f"Plugin update pending{' (inactive)' if not p['active'] else ''}", f"{p['file']} {p['version']} → {p['update']}")
  inactive = [p["file"] for p in srv.get("plugins", []) if not p["active"]]
  if inactive:
    add("info", f"{len(inactive)} inactive plugins still installed (code on disk)", ", ".join(inactive[:8]))
  if srv.get("admins") is not None:
    add("info", f"{len(srv['admins'])} administrators", ", ".join(f"{a['login']}@{a['email_domain']}" for a in srv["admins"]))
  if srv.get("recent_php"):
    add("info", f"{len(srv['recent_php'])} PHP files in wp-content changed recently; check any you can't tie to an update",
        "; ".join(srv["recent_php"][:5]))
  if "defender_active" in srv and not srv["defender_active"]:
    add("medium", "Defender is not active", "")
  if not d["spf"]:
    add("medium", "No SPF record", "")
  if not d["dmarc"]:
    add("medium", "No DMARC record", "")
  elif "p=none" in " ".join(d["dmarc"]):
    add("low", "DMARC policy is p=none (monitor only)", d["dmarc"][0])
  order = {"high": 0, "medium": 1, "low": 2, "info": 3}
  return sorted(f, key=lambda x: order[x["severity"]])


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--host", required=True)
  ap.add_argument("--url", required=True)
  ap.add_argument("--root", default="~/site/public_html")
  ap.add_argument("--days", type=int, default=45)
  ap.add_argument("--json", action="store_true")
  a = ap.parse_args()
  domain = re.sub(r"^www\.", "", urlparse(a.url).hostname or "")
  res, hdr = outside(a.url)
  srv = server(a.host, a.root, a.days)
  srv["uploads_groups"] = probe_uploads(a.url, srv.get("uploads_risky", []))
  d = dns(domain)
  f = findings(res, hdr, srv, d)
  if a.json:
    print(json.dumps({"findings": f, "outside": res, "headers": hdr, "server": srv, "dns": d}, indent=1))
    return
  for i, x in enumerate(f, 1):
    print(f"{i}. [{x['severity']}] {x['finding']}" + (f" | {x['evidence']}" if x["evidence"] else ""))


if __name__ == "__main__":
  main()
