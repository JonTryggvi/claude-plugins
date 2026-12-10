# Stitcher refresh-then-run pattern

Reference code for `wpai-feed-import`. Replace `{PREFIX}`, `{DEFAULT_FEED}`, `{CRON_KEY}`, `{IMPORT_ID}` and `{SITE}`. Verify the WP All Import calls against the installed version before relying on them.

## The fix (invert: stitch first, then hand off to WPAI's runner)
Add two "refresh-then-run" entry points to the stitcher class. Both: (1) stitch synchronously, (2) set a short **skip transient** so the old hook doesn't redundantly re-fetch mid-run, (3) hand off to a WPAI native runner. Keep the old `pmxi_before_xml_import` hook as a fallback that now honours the skip transient.

```php
private const SKIP_HOOK_TRANSIENT_PREFIX = '{prefix}_skip_stitch_';

public static function init(): void {
  add_action('pmxi_before_xml_import', [self::class, 'on_pmxi_before_import'], 10, 1);
  // Manual/interactive (admin only):
  add_action('admin_post_{PREFIX}_refresh_import',  [self::class, 'on_admin_post_refresh_import']);
  // Headless for external cron — nopriv REQUIRED so anonymous cron can reach it:
  add_action('admin_post_{PREFIX}_refresh_trigger',        [self::class, 'on_admin_post_refresh_trigger']);
  add_action('admin_post_nopriv_{PREFIX}_refresh_trigger', [self::class, 'on_admin_post_refresh_trigger']);
}

// Fallback hook: skip if we already stitched synchronously for this run.
public static function on_pmxi_before_import(int $import_id): void {
  $k = self::SKIP_HOOK_TRANSIENT_PREFIX . $import_id;
  if (get_transient($k)) { delete_transient($k); return; }
  $map = self::import_map();
  if (isset($map[$import_id])) self::run($map[$import_id]);
}

// MANUAL: stitch, then redirect into WPAI's own "Run Import" UI (chunked AJAX, timeout-safe).
public static function on_admin_post_refresh_import(): void {
  if (!current_user_can('manage_options')) wp_die('Forbidden', 403);
  $feed = sanitize_key($_GET['feed'] ?? '{DEFAULT_FEED}');
  $import_id = self::import_id_for_feed($feed);
  if ($import_id === null) wp_die("No import mapped to '{$feed}'.");
  if (!self::run($feed)) wp_die("Refresh failed — import not started.");
  set_transient(self::SKIP_HOOK_TRANSIENT_PREFIX . $import_id, 1, 15 * MINUTE_IN_SECONDS);
  wp_safe_redirect(add_query_arg(
    ['page'=>'pmxi-admin-manage','action'=>'update','id'=>$import_id], admin_url('admin.php')));
  exit;
}

// HEADLESS (EasyCron): admin OR ?key=<WPAI cron_job_key>; stitch, then cron-trigger in-process.
public static function on_admin_post_refresh_trigger(): void {
  if (!self::cron_request_authorized()) self::send_text('Forbidden: invalid or missing key.', 403);
  @ignore_user_abort(true); @set_time_limit(0); // survive the cron client's HTTP timeout
  $feed = sanitize_key($_GET['feed'] ?? '{DEFAULT_FEED}');
  $import_id = self::import_id_for_feed($feed);
  if ($import_id === null) self::send_text("No import mapped to '{$feed}'.", 400);
  if (!self::run($feed)) self::send_text("Refresh failed — import NOT triggered.", 500);
  if (!class_exists('PMXI_Import_Record') || !class_exists('Wpai\\Scheduling\\Import'))
    self::send_text('Refreshed, but WP All Import (Pro) inactive.', 500);
  $import = new PMXI_Import_Record(); $import->getById($import_id);
  if ($import->isEmpty()) self::send_text("Import #{$import_id} not found.", 500);
  if ((int)$import->executing) self::send_text("Import running in UI — trigger skipped.", 409);
  if ((int)$import->triggered || (int)$import->processing) {
    $stale = (strtotime((string)$import->last_activity) ?: 0) < time() - 30*MINUTE_IN_SECONDS;
    if ($stale) $import->set(['triggered'=>0,'processing'=>0,'executing'=>0])->update();
    else self::send_text("Import #{$import_id} already triggered/processing.", 409);
  }
  set_transient(self::SKIP_HOOK_TRANSIENT_PREFIX . $import_id, 1, 30 * MINUTE_IN_SECONDS);
  (new \Wpai\Scheduling\Import())->trigger($import); // sets triggered=1; processing is driven separately
  self::send_text("OK: refreshed '{$feed}', triggered import #{$import_id}.", 200);
}

private static function cron_request_authorized(): bool {
  if (current_user_can('manage_options')) return true;
  $provided = isset($_GET['key']) ? (string) wp_unslash($_GET['key']) : '';
  if ($provided === '' || !class_exists('PMXI_Plugin')) return false;
  $stored = (string) PMXI_Plugin::getInstance()->getOption('cron_job_key');
  return $stored !== '' && hash_equals($stored, $provided); // constant-time compare
}

private static function send_text(string $m, int $code = 200): void {
  status_header($code);
  if (!headers_sent()) { nocache_headers(); header('Content-Type: text/plain; charset=utf-8'); }
  echo $m . "\n"; exit;
}
```

Key WPAI facts used (verify against the installed version):
- `(new \Wpai\Scheduling\Import())->trigger($import)` sets `triggered=1` and resets counters.
- Processing is driven by WPAI's **native** URL: `{SITE}/wp-load.php?import_key={CRON_KEY}&import_id={IMPORT_ID}&action=processing` (hit repeatedly).
- Completion signal: the import's `triggered` flag returns to `0` (execute() also fires `pmxi_after_xml_import`).
- `cron_job_key` lives in WPAI → All Import → Settings, also `PMXI_Plugin::getInstance()->getOption('cron_job_key')`.

## EasyCron automation (the 2-job pattern)
Two cron jobs are required because the import is chunked:
- **Job A** (e.g. daily): GET the headless `…/wp-admin/admin-post.php?action={PREFIX}_refresh_trigger&feed={FEED}&key={CRON_KEY}` → stitch + trigger.
- **Job B** (e.g. every 2 min): GET WPAI's native processing URL above → drains the queue chunk by chunk. When idle it harmlessly returns "not triggered".
- Enable **both** together (A alone triggers an import that never processes).

EasyCron API notes (the classic `https://www.easycron.com/rest/*` API is **deprecated** and has no group support — use **v1**):
- Auth: header `X-API-Key: {EASYCRON_API_KEY}`, base `https://api.easycron.com/v1`.
- Create group: `POST /cron-job-groups` body `{"cron_job_group_name":"{TAG}"}` → returns `{"cron_job_group_id":N}`.
- Create job: `POST /cron-jobs` body `{"url":…, "cron_expression":"0 0 3 * * *", "cron_job_name":…, "status":0, "cron_job_group_id":N, "http_method":"GET"}` → `status:0` = **disabled**.
- Detail/list field for the group is `group_id` (not `cron_job_group_id`); filter list via `?cron_job_group_id=N`.
