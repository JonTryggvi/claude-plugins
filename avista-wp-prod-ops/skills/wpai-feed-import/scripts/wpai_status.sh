#!/usr/bin/env bash
# Read-only state of WP All Import feeds on a production site, without WP-CLI.
#
#   wpai_status.sh <ssh-host> [wp-root]        (wp-root defaults to ~/site/public_html)
#
# Prints JSON: every WPAI import (id, name, type, path, file size and age, triggered/processing/
# executing, last_activity, imported/count, last run counts), the feed files in
# uploads/wpallimport/files, WP Code Box snippets that hook pmxi_before_xml_import or define a
# refresh trigger, whether a cron key is set (never the key), and new import-related PHP fatals.
# One ssh call. Changes nothing.
set -euo pipefail
HOST="${1:?usage: wpai_status.sh <ssh-host> [wp-root]}"
ROOT="${2:-~/site/public_html}"

ssh -o BatchMode=yes -o ConnectTimeout=20 "$HOST" "ROOT=$(printf %q "$ROOT") bash -s" 2>/dev/null <<'REMOTE'
ROOT="${ROOT/#\~/$HOME}"
cd "$ROOT" || { echo '{"error":"wp root not found"}'; exit 0; }
cat > /tmp/.wpai_status_$$.php <<'PHP'
<?php
require getcwd() . '/wp-load.php';
global $wpdb;
$p = $wpdb->prefix;
$out = ['home' => get_option('home'), 'imports' => [], 'files' => [], 'snippets' => [], 'cron_key_set' => false];
if ($wpdb->get_var("SHOW TABLES LIKE '{$p}pmxi_imports'")) {
  foreach ($wpdb->get_results("SELECT id,name,friendly_name,type,path,triggered,processing,executing,last_activity,imported,count,created,updated,skipped,registered_on FROM {$p}pmxi_imports ORDER BY id", ARRAY_A) as $r) {
    $file = null;
    if ($r['type'] === 'file' || $r['type'] === 'upload') {
      $base = wp_upload_dir()['basedir'];
      // Stored relative to uploads ("/wpallimport/files/.<hash>/x.json"); a repeated segment is harmless.
      $rel = preg_replace('#^/?(wpallimport/files/)+#', 'wpallimport/files/', (string)$r['path']);
      $abs = str_starts_with($rel, 'wpallimport/') ? "$base/$rel" : $rel;
      // Between runs the stitched file is often gone; WPAI works from its own snapshot (see "snapshots").
      $file = is_file($abs) ? ['size' => filesize($abs), 'age_min' => round((time() - filemtime($abs)) / 60)] : ['missing' => true];
    }
    $r['path_mangled'] = substr_count((string)$r['path'], 'wpallimport/files/') > 1;
    $r['source_file'] = $file;
    $out['imports'][] = $r;
  }
}
$wpai = wp_upload_dir()['basedir'] . '/wpallimport';
$newest = function (string $d, int $n) {
  $rows = [];
  if (!is_dir($d)) return $rows;
  foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($d, FilesystemIterator::SKIP_DOTS)) as $f)
    if ($f->isFile() && $f->getFilename() !== 'index.php')
      $rows[] = ['name' => substr($f->getPathname(), strlen($d) + 1), 'size' => $f->getSize(), 'age_min' => round((time() - $f->getMTime()) / 60)];
  usort($rows, fn($a, $b) => $a['age_min'] <=> $b['age_min']);
  return array_slice($rows, 0, $n);
};
$out['snapshots'] = $newest("$wpai/uploads", 10);   // what the last runs actually read
$out['logs'] = $newest("$wpai/logs", 10);           // newest run logs; read one with cat over ssh
$dir = "$wpai/files";
if (is_dir($dir)) {
  foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($dir, FilesystemIterator::SKIP_DOTS)) as $f) {
    if ($f->isFile() && $f->getFilename() !== 'index.php')
      $out['files'][] = ['name' => substr($f->getPathname(), strlen($dir) + 1), 'size' => $f->getSize(), 'age_min' => round((time() - $f->getMTime()) / 60)];
  }
}
if ($wpdb->get_var("SHOW TABLES LIKE '{$p}wpcb_snippets'")) {
  foreach ($wpdb->get_results("SELECT id,title,enabled,code FROM {$p}wpcb_snippets", ARRAY_A) as $s) {
    $hooks = [];
    foreach (['pmxi_before_xml_import', 'pmxi_after_xml_import', 'admin_post_nopriv_', 'refresh_trigger', 'refresh_import'] as $needle)
      if (str_contains($s['code'], $needle)) $hooks[] = $needle;
    if ($hooks) $out['snippets'][] = ['id' => (int)$s['id'], 'title' => $s['title'], 'enabled' => (int)$s['enabled'], 'mentions' => $hooks];
  }
}
if (class_exists('PMXI_Plugin')) $out['cron_key_set'] = (string)PMXI_Plugin::getInstance()->getOption('cron_job_key') !== '';
$out['wpai_version'] = defined('PMXI_VERSION') ? PMXI_VERSION : null;
echo json_encode($out, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES), "\n";
PHP
php /tmp/.wpai_status_$$.php 2>&1 | sed -n '/^{/,$p'
rm -f /tmp/.wpai_status_$$.php
LOG=""; for l in ~/site/logs/php_errors.log ~/logs/php_errors.log; do [ -f "$l" ] && LOG="$l" && break; done
if [ -n "$LOG" ]; then
  echo "--- recent import-related PHP errors ($LOG, last 2000 lines)"
  tail -n 2000 "$LOG" | grep -i -E 'pmxi|wpallimport|stitch|wpcodebox' | tail -n 15 || true
fi
REMOTE
