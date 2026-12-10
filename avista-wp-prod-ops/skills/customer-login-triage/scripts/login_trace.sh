#!/usr/bin/env bash
# Read-only trace of one customer's sign-in attempts on a production site.
#
#   login_trace.sh <ssh-host> <email-or-login> [hours=48] [wp-root=~/site/public_html]
#
# One ssh call. Prints:
#   account   the user (id, login, email, roles, registered), any blocking or suppression,
#   mail      every Gravity SMTP event to that address in the window: time, status, service, subject,
#             plus the event log lines for failed ones; and whether the address is suppressed
#   requests  access-log lines for the sign-in paths in the window (my-account, avista-login,
#             avista-code, wp-login.php, admin-post login actions), with status codes
# Changes nothing. Codes, tokens and passwords are never printed: query strings are cut.
set -euo pipefail
HOST="${1:?usage: login_trace.sh <ssh-host> <email-or-login> [hours] [wp-root]}"
WHO="${2:?email or login}"
HOURS="${3:-48}"
ROOT="${4:-~/site/public_html}"

ssh -o BatchMode=yes -o ConnectTimeout=20 "$HOST" \
  "ROOT=$(printf %q "$ROOT") WHO=$(printf %q "$WHO") HOURS=$(printf %q "$HOURS") bash -s" 2>/dev/null <<'REMOTE'
ROOT="${ROOT/#\~/$HOME}"
cd "$ROOT" || { echo '{"error":"wp root not found"}'; exit 0; }
cat > /tmp/.login_trace_$$.php <<'PHP'
<?php
require getcwd() . '/wp-load.php';
global $wpdb;
$p = $wpdb->prefix;
$who = getenv('WHO');
$since = gmdate('Y-m-d H:i:s', time() - (int)getenv('HOURS') * 3600);
$u = is_email($who) ? get_user_by('email', $who) : get_user_by('login', $who);
$out = ['home' => get_option('home'), 'since_utc' => $since, 'account' => null, 'mail' => [], 'suppressed' => null];
$email = $u ? $u->user_email : (is_email($who) ? $who : null);
if ($u) {
  $meta = get_user_meta($u->ID);
  $flags = [];
  foreach ($meta as $k => $v) if (preg_match('/block|lock|disabled|banned|suspend/i', $k)) $flags[$k] = $v[0];
  $out['account'] = ['id' => $u->ID, 'login' => $u->user_login, 'email' => $u->user_email, 'roles' => $u->roles,
    'registered' => $u->user_registered, 'has_password' => $u->user_pass !== '', 'flags' => $flags,
    'parent' => $meta['_parent_user_id'][0] ?? ($meta['parent_user_id'][0] ?? null)];
  $twins = $wpdb->get_col($wpdb->prepare("SELECT ID FROM {$wpdb->users} WHERE user_email = %s AND ID <> %d", $u->user_email, $u->ID));
  if ($twins) $out['account']['same_email_other_ids'] = $twins;
} else {
  $out['account'] = ['found' => false, 'note' => 'no user with that email or login'];
}
if ($email && $wpdb->get_var("SHOW TABLES LIKE '{$p}gravitysmtp_events'")) {
  $rows = $wpdb->get_results($wpdb->prepare(
    "SELECT id, date_created, status, service, subject FROM {$p}gravitysmtp_events WHERE date_created >= %s AND extra LIKE %s ORDER BY id",
    $since, '%' . $wpdb->esc_like($email) . '%'), ARRAY_A);
  foreach ($rows as &$r) {
    if ($r['status'] !== 'sent') {
      $r['log'] = $wpdb->get_col($wpdb->prepare("SELECT CONCAT(action_name, ': ', LEFT(log_value, 300)) FROM {$p}gravitysmtp_event_logs WHERE event_id = %d", $r['id']));
    }
  }
  $out['mail'] = $rows;
  $out['suppressed'] = $wpdb->get_row($wpdb->prepare("SELECT reason, notes, date_created FROM {$p}gravitysmtp_suppressed_emails WHERE email = %s", $email), ARRAY_A);
} elseif ($email) {
  $out['mail_note'] = 'no Gravity SMTP tables: check the mail plugin in use or the provider (SendGrid) activity';
}
echo json_encode($out, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), "\n";
PHP
php /tmp/.login_trace_$$.php 2>&1 | sed -n '/^{/,$p'
rm -f /tmp/.login_trace_$$.php
LOG=""; for l in ~/site/logs/access.log ~/logs/access.log; do [ -f "$l" ] && LOG="$l" && break; done
if [ -n "$LOG" ]; then
  echo "--- sign-in requests, last ${HOURS}h ($LOG; query strings cut)"
  # Access logs rotate daily on these hosts; read today's and yesterday's.
  { [ -f "$LOG.1" ] && cat "$LOG.1"; cat "$LOG"; } 2>/dev/null \
    | grep -E '"(GET|POST) [^"]*(my-account|minar-sidur|avista-login|avista-code|wp-login\.php|admin-post\.php|admin-ajax\.php\?action=[a-z_]*login)' \
    | sed -E 's/\?[^ "]*/?…/' | tail -n 200
fi
REMOTE
