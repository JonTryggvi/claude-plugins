#!/usr/bin/env python3
"""Run wp-cli, PHP and MySQL against a Local (by Flywheel) site without
rebuilding Local's environment by hand.

Everything is read from Local's own files, never guessed:
  ~/Library/Application Support/Local/sites.json         site id, name, domain, path, services
  ~/Library/Application Support/Local/site-statuses.json running / halted
  <run>/conf/php/php.ini                                 the exact PHP build, socket, Mailpit port

Each command runs in a child process with the site's environment, so PHPRC and
MYSQL_HOME never leak into the caller's shell (a leaked PHPRC makes Homebrew's
php load Local's extensions and fail in confusing ways).

Commands:
  sites                          list Local sites: id, status, domain, PHP, path
  info    [--site S]             resolved paths, ports and a health check for one site
  env     [--site S]             print `export` lines; use only inside a subshell
  wp      [--site S] ARGS...     wp-cli with Local's own php, from the site's app/public
  php     [--site S] ARGS...     Local's php for that site, with its php.ini
  mysql   [--site S] ARGS...     mysql client on the site's socket and database
  dump    [--site S] FILE        mysqldump of the site's database to FILE
  reload-php [--site S]          graceful php-fpm reload (USR2), e.g. after a php.ini change

--site matches a site id, name or domain. Without it, the site is the one whose
folder contains the current directory.

Exit codes: 0 ok, 2 site not found or ambiguous, 3 site halted, 4 a Local
binary is missing, otherwise the wrapped command's own exit code.
"""
import json
import os
import platform
import re
import signal
import socket
import subprocess
import sys
from pathlib import Path

LOCAL = Path.home() / 'Library' / 'Application Support' / 'Local'
SERVICES = LOCAL / 'lightning-services'
APP_BIN = Path('/Applications/Local.app/Contents/Resources/extraResources/bin')
WP_PHAR = APP_BIN / 'wp-cli' / 'wp-cli.phar'
WP_CONFIG = APP_BIN / 'wp-cli' / 'config.yaml'


def fail(msg: str, code: int) -> None:
  print(f'local-wp: {msg}', file=sys.stderr)
  sys.exit(code)


def load_json(path: Path) -> dict:
  try:
    return json.loads(path.read_text())
  except FileNotFoundError:
    fail(f'{path} not found. Is Local installed?', 4)


def all_sites() -> list:
  sites = load_json(LOCAL / 'sites.json')
  status_path = LOCAL / 'site-statuses.json'
  statuses = json.loads(status_path.read_text()) if status_path.exists() else {}
  out = []
  for sid, s in sites.items():
    s = dict(s)
    s['id'] = sid
    s['status'] = statuses.get(sid, 'unknown')
    s['path'] = os.path.expanduser(s.get('path', ''))
    out.append(s)
  return out


def resolve_site(selector: str = None) -> dict:
  sites = all_sites()
  if selector:
    sel = selector.lower()
    hits = [s for s in sites if sel in (s['id'].lower(), s.get('name', '').lower(), s.get('domain', '').lower())]
    if not hits:
      hits = [s for s in sites if sel in s.get('domain', '').lower() or sel in s.get('name', '').lower()]
    if len(hits) != 1:
      names = ', '.join(f"{s.get('name')} ({s.get('domain')})" for s in hits) or 'none'
      fail(f'--site {selector!r} matched {len(hits)} sites: {names}. Run `sites` to list them.', 2)
    return hits[0]
  cwd = os.path.realpath(os.getcwd())
  best = None
  for s in sites:
    root = os.path.realpath(s['path']) if s['path'] else ''
    if root and (cwd == root or cwd.startswith(root + os.sep)):
      if best is None or len(root) > len(os.path.realpath(best['path'])):
        best = s
  if not best:
    fail(f'no Local site contains {cwd}. Pass --site <name|domain|id>, or run `sites`.', 2)
  return best


def arch_dirs() -> list:
  # Prefer the native build; some service versions only ship one of the two.
  return ['darwin-arm64', 'darwin'] if platform.machine() == 'arm64' else ['darwin', 'darwin-arm64']


def service_bin(service_dir: str) -> Path:
  base = SERVICES / service_dir / 'bin'
  for arch in arch_dirs():
    if (base / arch / 'bin').is_dir():
      return base / arch / 'bin'
  return None


def php_service(site: dict) -> str:
  """The PHP build the site's php.ini actually points at (e.g. php-8.2.30+1).
  Derived from the ini, never globbed: `ls php-8.2*` picks 8.2.10 over 8.2.30."""
  ini = run_dir(site) / 'conf' / 'php' / 'php.ini'
  if ini.exists():
    m = re.search(r'lightning-services/(php-[0-9.]+\+[0-9]+)/', ini.read_text(errors='replace'))
    if m:
      return m.group(1)
  return pick_service('php', site.get('services', {}).get('php', {}).get('version', ''))


def pick_service(name: str, version: str) -> str:
  if not version:
    return None
  builds = [p.name for p in SERVICES.glob(f'{name}-{version}+*') if p.is_dir()]
  if not builds:
    return None
  return max(builds, key=lambda b: int(b.rsplit('+', 1)[1]) if b.rsplit('+', 1)[1].isdigit() else -1)


def db_service(site: dict) -> str:
  svc = site.get('services', {}).get('mysql') or site.get('services', {}).get('mariadb') or {}
  return pick_service(svc.get('name', 'mysql'), svc.get('version', ''))


def run_dir(site: dict) -> Path:
  return LOCAL / 'run' / site['id']


def socket_path(site: dict) -> Path:
  return run_dir(site) / 'mysql' / 'mysqld.sock'


def ini_value(site: dict, pattern: str) -> str:
  ini = run_dir(site) / 'conf' / 'php' / 'php.ini'
  if not ini.exists():
    return None
  m = re.search(pattern, ini.read_text(errors='replace'))
  return m.group(1) if m else None


def port(site: dict, service: str, key: str) -> int:
  try:
    return site['services'][service]['ports'][key][0]
  except (KeyError, IndexError, TypeError):
    return None


def site_env(site: dict) -> dict:
  php_dir = php_service(site)
  php_bin = service_bin(php_dir) if php_dir else None
  if not php_bin or not (php_bin / 'php').exists():
    fail(f"Local's PHP for {site.get('name')} is missing ({php_dir or 'no version found'}). "
         'Open the site in Local once so it installs the service.', 4)
  db_dir = db_service(site)
  db_bin = service_bin(db_dir) if db_dir else None
  env = dict(os.environ)
  env.update({
    'PHPRC': str(run_dir(site) / 'conf' / 'php'),
    'MYSQL_HOME': str(run_dir(site) / 'conf' / 'mysql'),
    # mysql clients spawned by `wp db …` look for /tmp/mysql.sock without this.
    'MYSQL_UNIX_PORT': str(socket_path(site)),
    'WP_CLI_CONFIG_PATH': str(WP_CONFIG),
    'WP_CLI_DISABLE_AUTO_CHECK_UPDATE': '1',
  })
  path = [str(php_bin)]
  if db_bin:
    path.append(str(db_bin))
  path += [str(APP_BIN / 'wp-cli' / 'posix'), str(APP_BIN / 'composer' / 'posix')]
  env['PATH'] = os.pathsep.join(path + [os.environ.get('PATH', '')])
  magick = php_bin.parent / 'ImageMagick' / 'modules-Q16' / 'coders'
  if magick.is_dir():
    env['MAGICK_CODER_MODULE_PATH'] = str(magick)
  return env


def public_dir(site: dict) -> Path:
  return Path(site['path']) / 'app' / 'public'


def require_running(site: dict) -> None:
  if site['status'] != 'running':
    fail(f"{site.get('name')} ({site.get('domain')}) is {site['status']} in Local. "
         'Start it in the Local app, then run this again.', 3)


def run(site: dict, argv: list, cwd: Path = None) -> None:
  env = site_env(site)
  try:
    proc = subprocess.run(argv, env=env, cwd=str(cwd or public_dir(site)))
  except FileNotFoundError as err:
    fail(str(err), 4)
  sys.exit(proc.returncode)


def php_path(site: dict) -> str:
  return str(service_bin(php_service(site)) / 'php')


def db_creds(site: dict) -> dict:
  return site.get('mysql') or {'database': 'local', 'user': 'root', 'password': 'root'}


def listening(port_no: int) -> bool:
  if not port_no:
    return False
  with socket.socket() as s:
    s.settimeout(0.5)
    return s.connect_ex(('127.0.0.1', port_no)) == 0


# ---------- commands ----------

def cmd_sites(_args, _rest) -> None:
  rows = sorted(all_sites(), key=lambda s: (s['status'] != 'running', s.get('domain', '')))
  for s in rows:
    php = php_service(s) or '?'
    print(f"{s['id']:<12} {s['status']:<8} {s.get('domain', ''):<32} {php:<16} {s['path']}")


def cmd_info(args, _rest) -> None:
  site = resolve_site(args.site)
  php_dir = php_service(site)
  info = {
    'id': site['id'],
    'name': site.get('name'),
    'domain': site.get('domain'),
    'status': site['status'],
    'path': site['path'],
    'public': str(public_dir(site)),
    'runDir': str(run_dir(site)),
    'php': php_dir,
    'phpBin': str(service_bin(php_dir) / 'php') if php_dir and service_bin(php_dir) else None,
    'db': db_service(site),
    'socket': str(socket_path(site)),
    'socketExists': socket_path(site).exists(),
    'nginxPort': port(site, 'nginx', 'HTTP'),
    'nginxListening': listening(port(site, 'nginx', 'HTTP')),
    'mysqlPort': port(site, 'mysql', 'MYSQL'),
    'mailpitWeb': port(site, 'mailpit', 'WEB'),
    'mailpitSmtp': ini_value(site, r'--smtp-addr=[0-9.]+:([0-9]+)') or port(site, 'mailpit', 'SMTP'),
    'wpCli': str(WP_PHAR) if WP_PHAR.exists() else None,
  }
  print(json.dumps(info, indent=2))


def cmd_env(args, _rest) -> None:
  site = resolve_site(args.site)
  env = site_env(site)
  for key in ('PHPRC', 'MYSQL_HOME', 'MYSQL_UNIX_PORT', 'WP_CLI_CONFIG_PATH',
              'WP_CLI_DISABLE_AUTO_CHECK_UPDATE', 'MAGICK_CODER_MODULE_PATH', 'PATH'):
    if key in env:
      val = env[key].replace('"', '\\"')
      print(f'export {key}="{val}"')
  print(f'cd "{public_dir(site)}"')


def cmd_wp(args, rest) -> None:
  site = resolve_site(args.site)
  require_running(site)
  if not WP_PHAR.exists():
    fail(f'{WP_PHAR} not found. Is Local.app in /Applications?', 4)
  if rest[:1] == ['eval-file'] and rest[1:2] == ['-']:
    fail("Local's wp-cli phar echoes `eval-file -` instead of running it. Write the script to a file and pass its path.", 2)
  run(site, [php_path(site), str(WP_PHAR)] + rest)


def cmd_php(args, rest) -> None:
  site = resolve_site(args.site)
  run(site, [php_path(site)] + rest, cwd=Path(os.getcwd()))


def cmd_mysql(args, rest) -> None:
  site = resolve_site(args.site)
  require_running(site)
  c = db_creds(site)
  os.environ['MYSQL_PWD'] = c['password']  # keeps the password out of argv and the warning out of output
  run(site, ['mysql', f'--socket={socket_path(site)}', '-u', c['user'], c['database']] + rest)


def cmd_dump(args, rest) -> None:
  site = resolve_site(args.site)
  require_running(site)
  if not rest:
    fail('dump needs an output file.', 2)
  c = db_creds(site)
  out = Path(rest[0]).expanduser().resolve()
  env = site_env(site)
  env['MYSQL_PWD'] = c['password']
  with open(out, 'w') as fh:
    proc = subprocess.run(['mysqldump', f'--socket={socket_path(site)}', '-u', c['user'],
                           '--add-drop-table', '--single-transaction', '--quick', c['database']],
                          env=env, stdout=fh)
  if proc.returncode == 0:
    print(f'Wrote {out} ({out.stat().st_size} bytes)', file=sys.stderr)
  sys.exit(proc.returncode)


def cmd_reload_php(args, _rest) -> None:
  site = resolve_site(args.site)
  require_running(site)
  marker = str(run_dir(site) / 'conf' / 'php')
  ps = subprocess.run(['ps', '-axo', 'pid=,ppid=,command='], capture_output=True, text=True).stdout
  masters = []
  for line in ps.splitlines():
    pid, ppid, cmd = line.strip().split(None, 2)
    if 'php-fpm' in cmd and marker in cmd and 'master' in cmd:
      masters.append(int(pid))
  if not masters:
    for line in ps.splitlines():
      pid, ppid, cmd = line.strip().split(None, 2)
      if 'php-fpm' in cmd and site['id'] in cmd:
        masters.append(int(pid))
  if not masters:
    fail(f"no php-fpm master found for {site.get('name')}. Restart the site in Local instead.", 3)
  for pid in masters:
    os.kill(pid, signal.SIGUSR2)
  print(f"Sent USR2 to php-fpm {', '.join(map(str, masters))} for {site.get('name')}.")


COMMANDS = {
  'sites': cmd_sites, 'info': cmd_info, 'env': cmd_env, 'wp': cmd_wp, 'php': cmd_php,
  'mysql': cmd_mysql, 'dump': cmd_dump, 'reload-php': cmd_reload_php,
}


class Args:
  site = None


def main() -> None:
  argv = sys.argv[1:]
  if not argv or argv[0] in ('-h', '--help', 'help') or argv[0] not in COMMANDS:
    print(__doc__)
    sys.exit(0 if argv[:1] in (['-h'], ['--help'], ['help']) else 2)
  cmd, rest = argv[0], argv[1:]
  args = Args()
  # --site is ours only when it comes first, so `wp … --site=…` style args pass through untouched.
  if rest[:1] == ['--site'] and len(rest) > 1:
    args.site, rest = rest[1], rest[2:]
  elif rest[:1] and rest[0].startswith('--site='):
    args.site, rest = rest[0].split('=', 1)[1], rest[1:]
  if rest[:1] == ['--']:
    rest = rest[1:]
  COMMANDS[cmd](args, rest)


if __name__ == '__main__':
  main()
