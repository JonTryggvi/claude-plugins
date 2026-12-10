---
name: local-wp
description: Run wp-cli, PHP, mysql or a database dump against a Local (by Flywheel) WordPress site with the bundled script, instead of rebuilding Local's PATH, PHPRC, MYSQL_HOME and socket by hand. Use for any wp command, wp eval or eval-file, plugin test, DB query or dump on a *.test site or in a folder under ~/dev/flywheel-new, even when the user only says "run wp plugin list", "check the option on the bed", "query the local database", "run the tests on avistaplugindev", or "why does wp say error establishing a database connection". Also use when `wp` is not found, `curl` to a .test site returns 000, or wp_mail sends nothing to Mailpit. Not for production sites over SSH: avista-wp-prod-ops covers those.
---

# Local WordPress sites from the command line

There is no `wp` on PATH. Local ships wp-cli as a phar and runs every site on its own PHP and MySQL builds under a random run-dir id. Before this skill existed, sessions worked the setup out again in about 85 local site sessions and 136 of 181 plugin sessions, and 15 project memories each kept their own copy of the recipe. Several picked the wrong PHP build. The script reads all of it from Local's own files.

```bash
L="<this skill's base directory>/scripts/localwp.py"
```

## Use

```bash
python3 -I "$L" sites                                   # every site: id, running/halted, domain, PHP, folder
python3 -I "$L" wp plugin list                          # site = the one whose folder holds the cwd
python3 -I "$L" wp --site avistaplugindev option get siteurl
python3 -I "$L" wp --site avistaplugindev eval-file /path/to/script.php
python3 -I "$L" wp --site avistaplugindev db query "SELECT COUNT(*) FROM wp_posts"
python3 -I "$L" mysql --site avistaplugindev -e "SHOW TABLES LIKE 'wp_wc_%'"
python3 -I "$L" dump --site avistaplugindev "$SCRATCH/avistaplugindev.sql"
python3 -I "$L" php --site avistaplugindev tests/some-test.php
python3 -I "$L" info --site avistaplugindev            # paths, ports, Mailpit, health
python3 -I "$L" reload-php --site avistaplugindev      # php-fpm USR2 after a php.ini or opcache change
```

- `--site` takes a site id, name or domain, and must come straight after the command. Without it, the site is the one whose folder contains the current directory, so from inside a plugin folder of a Local site no flag is needed.
- `wp` runs from the site's `app/public`. `php` runs from the current directory with the site's `php.ini`.
- Each command runs in a child process. Nothing is exported into the calling shell, so a later bare `php` (Homebrew's) is unaffected.

## What the script handles

- **The PHP build** comes from the site's own `php.ini`, never from a glob. `ls php-8.2*` picks 8.2.10 over 8.2.30, and a version switch in Local's UI changes the path. The arm64 build is used when it exists.
- **The database socket.** It sets `MYSQL_UNIX_PORT` as well as `MYSQL_HOME`, so `wp db query`, `wp db export` and `mysql` find the site's socket instead of `/tmp/mysql.sock`.
- **Mail.** `PHPRC` is always set, so `sendmail_path` from the site's ini applies and `wp_mail()` reaches the site's Mailpit. `info` gives the Mailpit web and SMTP ports, which are different ports.
- **The DB password** goes through `MYSQL_PWD`, not argv.
- **`eval-file -`** is refused. Local's phar echoes a script piped on stdin instead of running it. Write the script to the scratchpad and pass the path.

## When it stops

| Exit | Meaning | What to do |
|---|---|---|
| 2 | No site, or more than one, matched | Run `sites`, then pass `--site` |
| 3 | The site is halted in Local | Ask the user to start it in Local. There is no CLI to start a site |
| 4 | A Local binary is missing | Open the site in Local once so it installs the PHP or MySQL service |

- `curl http://<site>.test` returning 000 does not mean the site is down: Local's port-80 router is separate. Use `info` and look at `nginxListening`.
- Local.app need not be running. Sites keep serving after the app quits, and `site-statuses.json` still says `running`.

## Rules that stay with the project

The script knows where a site is, not which site to use. Project rules still apply. For example, Avista plugin tests run on `avistaplugindev`, never on `avistacommerce`. When a project's CLAUDE.md or memory names a site, pass that as `--site`.

When a project memory carries its own copy of the Local recipe (`RUN=…; PHPBIN=…`), point it at this skill instead of updating it.
