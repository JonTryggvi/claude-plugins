---
name: plugin-bed-test
description: Run an Avista plugin's tests/*.php suites on the local test bed (avistaplugindev), plain PHP first and `wp eval-file` for the suites that need WordPress, with a database dump before and a report of anything the run changed on the bed afterwards. Never runs on avistacommerce. Use when the user says "run the tests", "run the suites", "test it on the bed", "does Core still pass", "run ACMA's tests locally", "check the bed is clean", or before a release when CI can't run the WordPress suites. Not for production sites.
---

# Run a plugin's suites on the bed

The Avista plugins keep their tests in `tests/*.php`. CI runs the plain-PHP ones. A suite that needs
WordPress exits **2** under plain PHP and has to run on a real site with `wp eval-file`. That site is
the local bed, **avistaplugindev**. Sessions ran these by hand, 129 of them with `eval-file`, and now
and then on the wrong site. `scripts/bedtest.py` does it in one command and checks the bed afterwards.

```bash
T=<this skill's directory>/scripts/bedtest.py
python3 -I $T run avista-core                       # every suite, stops at the first failure
python3 -I $T run avista-core --keep-going          # every suite, all failures
python3 -I $T run avista-commerce-myaccount --only 'checkout-*'
python3 -I $T state                                 # the bed fingerprint
python3 -I $T restore <dump> --yes                  # put the database back
```

It finds the bed's PHP, socket and wp-cli through `local-wp`. The bed must be running in Local.

## Never avistacommerce

avistacommerce is a client mirror, not a test bed. `bedtest.py` refuses it by name and by domain
(exit 7). That refusal came from a session that ran suites there. If the bed is stopped, start it in
Local. Don't point the run at another site.

## What a run does

1. Takes a database dump to `~/.cache/avista-bedtest/<site>-<stamp>.sql`.
2. Fingerprints the bed: row counts per table, option names (transients, cron and locks left out), key
   options, active plugins, theme, maintenance mode, and the branch and dirty files of every plugin
   checkout under `wp-content/plugins`.
3. Runs each suite with the bed's PHP. Exit 0 passes. Exit 2 means it needs WordPress, so it runs again
   with `wp eval-file`. Anything else fails, and the report keeps the last lines of output.
4. Fingerprints again and lists what changed. Rows that any page load writes (Action Scheduler logs,
   WooCommerce sessions) don't count. New scheduled actions are listed by hook for a look.

Exit 0: all passed and the bed is unchanged, and the dump is deleted. Exit 5: a suite failed.
Exit 6: the suites passed but the bed changed.

## Reporting

Say which **branch and commit** the plugin checkout was on: the bed runs whatever is checked out, which
may not be `main`. Then give passed/ran, each failure with its tail, and the bed changes.

If the bed changed, don't restore without asking. Tell the user what changed and offer `restore` with
the dump path. A suite that leaves data behind is itself worth a fix in the suite.

## Before a release

`release-plugin` Step 1 checks CI on the commit, but CI skips the WordPress suites (exit 2 is a notice
there). For a release that touches WordPress-facing code, run the plugin here on the commit being
released, with the checkout on that commit, and include the result in the Step 2 summary.
