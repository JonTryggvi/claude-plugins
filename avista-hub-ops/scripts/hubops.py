#!/usr/bin/env python3
"""Read the avistaconnect hub and client sites over SSH, for ERP order-sync work.

Every command except `redeliver` is read-only. PHP runs on the remote host from
stdin (`wp eval-file -` on the hub, plain `php` with wp-load on client sites), so
nothing is written to the remote disk.

Hub commands (ssh alias `avistaconnect.com`, override with HUB_SSH):
  clients                         client_key, hub post id and ERP for every client with an ERP switch on
  lookup KEY ORDER                does the ERP already hold this web order? (DK+ invoice by reference
                                  web_ORDER, BC salesOrders/salesInvoices by VEF-ORDER, Uniconta orders
                                  and invoices by OrderNumber)
  get KEY ROUTE [param=value ...] GET an allow-listed read route on the hub as that client, e.g.
                                  get <key> avista-bc-cloud/get-user-ledgers/<key> customer_no=<kennitala>
  errors PATTERN [--lines N]      newest lines of the hub's php_errors.log that match PATTERN

Local:
  reference                       print the path of the private client reference: the knowledge
                                  base clone's features/avistaconnect/hub-ops-reference.md (after a
                                  quiet `git pull --ff-only`), or ~/.claude/avista-hub/reference.md
                                  only when no clone is found

Client-site commands (any ssh alias or user@host):
  order HOST ORDER [--root DIR]   the order's sync meta, its webhooks and their recent deliveries
  redeliver HOST ORDER --webhook ID --yes [--root DIR]
                                  WRITE: deliver webhook ID for ORDER once, synchronously, with
                                  wp_mail blocked for the process. Refuses when the order already
                                  carries an ERP document number.

Secrets never leave the remote process: the client's header pair is read and used
inside PHP, and meta keys that look like credentials are dropped from output.
"""
import base64
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HUB = os.environ.get('HUB_SSH', 'avistaconnect.com')
HUB_ROOT = '~/site/public_html'
SITE_ROOT = '~/site/public_html'
NOISE = re.compile(r'post-quantum|key exchange|store now, decrypt later|upgraded|openssh\.com/pq', re.I)

# GET routes that only read. Anything else is refused: some GETs write
# (register-bc-webhooks, get-bc-meta stores meta), some print secrets
# (get_global, delivery-note-hook-url), some spend money (registry ?force=1).
READ_ROUTES = [
  r'avista-bc-cloud/[^/]+/(capabilities|customers|woo-product)',
  r'avista-bc-cloud/(bc-odata-tables|get-item|get-items|get-stock|get-user-ledgers|user-discounts|get-pdf|markads-catalog|get-client)/[^/]+(/[^/]+)?',
  r'avista-dk-plus/[^/]+/(capabilities|customers|woo-product|woo-products)',
  r'avista-dk-plus/(get-customer-transactions|get-invoice-pdf|get-salesorder-pdf|get-item-search|get-items|get-items-paged|get-users|get-user-discounts|payloads)/[^/]+(/[^/]+)?',
  r'avista-uniconta/[^/]+/(capabilities|customers|customer-transactions|payment-terms|shipment-types|tables|tables/[A-Za-z0-9]+|user-discounts|woo-product|woo-products|woo-inventory|delivery-note-events)',
  r'avista-uniconta/get-invoice-pdf/[^/]+',
  r'avista/client-capabilities/[^/]+',
]


# The client reference lives in the private knowledge base, never in this repo
# (it is mirrored publicly). KB lookup order matches avista-kb's `kb where`.
KB_PAGE = Path('features/avistaconnect/hub-ops-reference.md')
KB_CONFIG = Path.home() / '.claude' / 'avista-kb' / 'config'
KB_FALLBACKS = [Path.home() / 'Dropbox' / 'dev' / 'avista-knowledge-base', Path.home() / 'dev' / 'avista-knowledge-base']
LOCAL_REF = Path.home() / '.claude' / 'avista-hub' / 'reference.md'


def kb_dir():
  candidates = []
  if os.environ.get('AVISTA_KB_DIR'):
    candidates.append(Path(os.environ['AVISTA_KB_DIR']).expanduser())
  if KB_CONFIG.is_file():
    for line in KB_CONFIG.read_text().splitlines():
      k, sep, v = line.partition('=')
      if sep and k.strip() == 'path' and v.strip():
        candidates.append(Path(v.strip()).expanduser())
  candidates += KB_FALLBACKS
  return next((c for c in candidates if (c / 'templates' / 'site.md').is_file() and (c / 'features').is_dir()), None)


def reference() -> None:
  kb = kb_dir()
  if kb:
    try:
      ok = subprocess.run(['git', '-C', str(kb), 'pull', '--ff-only', '--quiet'], capture_output=True, timeout=30,
                          env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'}).returncode == 0
    except subprocess.TimeoutExpired:
      ok = False
    page = kb / KB_PAGE
    if page.is_file():
      print(page)
      if not ok:
        print('NOTE: git pull in the knowledge base failed, so this copy may be stale.')
      return
    if not LOCAL_REF.is_file():
      sys.exit(f'hubops: the knowledge base at {kb} has no {KB_PAGE}. Pull it (git -C {shlex.quote(str(kb))} pull) and try again.')
  if LOCAL_REF.is_file():
    print(LOCAL_REF)
    print('NOTE: read from the local fallback, not the knowledge base. It may be older than the KB page.')
    return
  sys.exit('hubops: no client reference found. Run the avista-kb kb-setup skill to clone the knowledge base, then try again.')


def ssh(host: str, remote_cmd: str, script: str, timeout: int = 180) -> str:
  try:
    proc = subprocess.run(['ssh', '-o', 'BatchMode=yes', host, remote_cmd], input=script,
                          capture_output=True, text=True, timeout=timeout)
  except subprocess.TimeoutExpired:
    sys.exit(f'hubops: ssh {host} timed out after {timeout}s')
  err = '\n'.join(l for l in proc.stderr.splitlines() if l.strip() and not NOISE.search(l))
  if proc.returncode != 0:
    sys.exit(f'hubops: ssh {host} exited {proc.returncode}\n{err}')
  if err:
    print(err, file=sys.stderr)
  return proc.stdout


def php_args(data: dict) -> str:
  """Pass arguments into PHP without string-building PHP source from them."""
  blob = base64.b64encode(json.dumps(data).encode()).decode()
  return f"$A = json_decode(base64_decode('{blob}'), true);\n"


def run_hub(body: str, args: dict, timeout: int = 180) -> str:
  script = '<?php\n' + php_args(args) + HUB_PRELUDE + body
  return ssh(HUB, f'cd {HUB_ROOT} && wp eval-file - 2>/dev/null', script, timeout)


def run_site(host: str, root: str, body: str, args: dict, timeout: int = 180) -> str:
  # Plain php + wp-load works on sites without WP-CLI as well as with it.
  script = ('<?php\n' + php_args(args) +
            "if (!defined('WP_USE_THEMES')) define('WP_USE_THEMES', false);\n"
            "$_SERVER['HTTP_HOST'] = $_SERVER['HTTP_HOST'] ?? 'localhost';\n"
            "error_reporting(E_ERROR);\nrequire getcwd() . '/wp-load.php';\n" + body)
  return ssh(host, f'cd {root} && php', script, timeout)


HUB_PRELUDE = r'''
function hubops_client(string $key): int {
  $id = (int) get_client_id_from_key($key);
  if (!$id) { echo json_encode(['error' => "no hub client with client_key '$key'"]); exit; }
  return $id;
}
function hubops_erp(int $id): string {
  $map = ['use__bc_cloud_service' => 'bc_cloud', 'use_dk_plus' => 'dk_plus', 'use_uniconta_api' => 'uniconta',
          'use_bc_sh' => 'bc_sh', 'use_axapta' => 'axapta'];
  foreach ($map as $field => $erp) if (get_post_meta($id, $field, true)) return $erp;
  return 'none';
}
function hubops_get(string $key, string $route, array $params = []) {
  $id = hubops_client($key);
  $req = new WP_REST_Request('GET', '/' . ltrim($route, '/'));
  $req->set_query_params($params);
  $name = get_post_meta($id, 'avista_connect_header_key', true);
  if ($name) $req->set_header($name, get_post_meta($id, 'avista_connect_header_value', true));
  $res = rest_do_request($req);
  // Hub routes return stdClass trees; normalise to arrays so callers can index them.
  return ['status' => $res->get_status(), 'data' => json_decode(wp_json_encode($res->get_data()), true)];
}
'''

CLIENTS_PHP = r'''
$q = new WP_Query(['post_type' => 'avista_clients', 'posts_per_page' => -1, 'post_status' => 'any', 'fields' => 'ids']);
$out = [];
foreach ($q->posts as $id) {
  $erp = hubops_erp($id);
  if ($erp === 'none') continue;
  $out[] = ['post' => $id, 'client_key' => get_post_meta($id, 'client_key', true), 'erp' => $erp,
            'title' => get_the_title($id), 'woo_site_url' => get_post_meta($id, 'woo_site_url', true)];
}
echo json_encode($out, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
'''

GET_PHP = r'''
echo json_encode(hubops_get($A['key'], $A['route'], $A['params']), JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
'''

LOOKUP_PHP = r'''
$key = $A['key']; $order = (string) $A['order'];
$id = hubops_client($key); $erp = hubops_erp($id);
$out = ['client_key' => $key, 'post' => $id, 'erp' => $erp, 'order' => $order, 'found' => [], 'notes' => []];
if ($erp === 'dk_plus') {
  $res = (new DkPlusApi($id))->get_dk("sales/invoice/reference/web_{$order}/1/10");
  $rows = is_string($res) ? json_decode($res, true) : json_decode(wp_json_encode($res), true);
  if (is_array($rows)) {
    foreach ($rows as $r) {
      if (!is_array($r)) continue;
      $out['found'][] = ['type' => 'invoice', 'Number' => $r['Number'] ?? null, 'Reference' => $r['Reference'] ?? null,
                         'Customer' => $r['CNumber'] ?? ($r['Customer'] ?? null), 'Date' => $r['Date'] ?? ($r['InvoiceDate'] ?? null),
                         'Amount' => $r['TotalAmountWithTax'] ?? ($r['Amount'] ?? null)];
    }
  } else {
    $out['error'] = 'unexpected DK+ response: ' . substr(json_encode($res), 0, 300);
  }
  $out['notes'][] = 'DK+ reference lookup returns invoices and credit notes with Reference web_<order>. A posted invoice removes its sales order, so no separate order lookup.';
} elseif ($erp === 'bc_cloud') {
  $want = strtoupper("VEF-$order");
  foreach (['salesOrders', 'salesInvoices'] as $entity) {
    $done = false;
    foreach (['externalDocumentNumber', 'externalDocumentNo'] as $field) {
      $r = hubops_get($key, "avista-bc-cloud/bc-odata-tables/$key/$entity", ['$filter' => "startswith($field,'$want')", '$top' => '20']);
      $d = is_array($r['data']) ? $r['data'] : [];
      if (isset($d['value']) && is_array($d['value'])) {
        foreach ($d['value'] as $row) {
          $ext = strtoupper((string) ($row[$field] ?? ''));
          if ($ext === $want || str_starts_with($ext, $want . '-')) {
            $out['found'][] = ['type' => $entity, 'number' => $row['number'] ?? ($row['no'] ?? ($row['id'] ?? null)), $field => $row[$field],
                               'orderDate' => $row['orderDate'] ?? ($row['invoiceDate'] ?? null), 'status' => $row['status'] ?? null];
          }
        }
        $out['notes'][] = "$entity: filtered on $field";
        $done = true; break;
      }
      $msg = json_encode($d);
      if (($d['code'] ?? null) == 404) {
        $out['notes'][] = "$entity: not exposed on this client's BC API (404). A posted or shipped order will not show here; check the order's status and notes on the site.";
        $done = true; break;
      }
      if (stripos($msg, 'Could not find a property') === false) {
        $out['notes'][] = "$entity: " . substr($msg, 0, 300);
        $done = true; break;
      }
    }
    if (!$done) $out['notes'][] = "$entity: neither externalDocumentNumber nor externalDocumentNo exists on this API";
  }
} elseif ($erp === 'uniconta') {
  $o = new UnicontaOData($id);
  foreach (['DebtorOrderClient' => 'order', 'DebtorInvoiceClient' => 'invoice'] as $entity => $type) {
    $rows = $o->get($entity, ['filter' => "OrderNumber eq $order", 'top' => '20'],
                    fn($r) => (string) ($r['OrderNumber'] ?? '') === $order);
    if (is_wp_error($rows)) { $out['notes'][] = "$entity: " . $rows->get_error_message(); continue; }
    foreach ($rows as $r) {
      $out['found'][] = ['type' => $type, 'OrderNumber' => $r['OrderNumber'] ?? null, 'InvoiceNumber' => $r['InvoiceNumber'] ?? null,
                         'Account' => $r['Account'] ?? null, 'Employee' => $r['Employee'] ?? null,
                         'Created' => $r['CreatedTime'] ?? ($r['Date'] ?? null)];
    }
  }
  $out['notes'][] = 'Uniconta read-back lags: an order inserted in the last ~10 minutes may not show yet. Match also on Employee = WEB.';
} else {
  $out['error'] = "lookup does not cover ERP '$erp'";
}
echo json_encode($out, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
'''

SITE_ORDER_PHP = r'''
$oid = (int) $A['order'];
$order = function_exists('wc_get_order') ? wc_get_order($oid) : null;
if (!$order) { echo json_encode(['error' => "order $oid not found (or WooCommerce not loaded)"]); exit; }
$secret = '/(secret|token|password|passwd|api_?key|auth|credential|signature)/i';
$sync = '/^_(order_bc_data|order_exported|dk_|avista_dk_|uniconta|avista_uniconta|vha_|avista_delivery|shipping_method_pos_code|order_erp)/';
$meta = [];
foreach ($order->get_meta_data() as $m) {
  $d = $m->get_data(); $k = $d['key'];
  if (preg_match($secret, $k) || !preg_match($sync, $k)) continue;
  $v = $d['value']; $v = is_scalar($v) ? (string) $v : json_encode($v, JSON_UNESCAPED_UNICODE);
  $meta[$k] = strlen($v) > 1500 ? substr($v, 0, 1500) . '…' : $v;
}
$hooks = [];
if (class_exists('WC_Data_Store')) {
  foreach (WC_Data_Store::load('webhook')->get_webhooks_ids() as $wid) {
    $w = wc_get_webhook($wid); if (!$w) continue;
    $u = wp_parse_url($w->get_delivery_url());
    $hooks[] = ['id' => $wid, 'name' => $w->get_name(), 'topic' => $w->get_topic(), 'status' => $w->get_status(),
                'target' => ($u['host'] ?? '') . ($u['path'] ?? ''), 'failure_count' => $w->get_failure_count()];
  }
}
$actions = [];
if (function_exists('as_get_scheduled_actions')) {
  foreach ([1, 2, 3, 4, 5] as $wid) {
    $ids = as_get_scheduled_actions(['hook' => 'woocommerce_deliver_webhook_async', 'args' => ['webhook_id' => $wid, 'arg' => $oid],
                                     'status' => '', 'per_page' => 10], 'ids');
    foreach ($ids as $aid) {
      $a = ActionScheduler::store()->fetch_action($aid);
      $logs = ActionScheduler::logger()->get_logs($aid);
      $last = $logs ? end($logs) : null;
      $actions[] = ['action' => $aid, 'webhook' => $wid, 'status' => ActionScheduler::store()->get_status($aid),
                    'scheduled' => $a->get_schedule() && $a->get_schedule()->get_date() ? $a->get_schedule()->get_date()->format('c') : null,
                    'last_log' => $last ? $last->get_message() : null];
    }
  }
}
$hpos = class_exists('Automattic\WooCommerce\Utilities\OrderUtil') && Automattic\WooCommerce\Utilities\OrderUtil::custom_orders_table_usage_is_enabled();
echo json_encode(['order' => $oid, 'number' => $order->get_order_number(), 'status' => $order->get_status(),
                  'created' => $order->get_date_created() ? $order->get_date_created()->format('c') : null,
                  'total' => $order->get_total(), 'payment' => $order->get_payment_method(), 'hpos' => $hpos,
                  'sync_meta' => $meta, 'webhooks' => $hooks, 'deliveries' => $actions],
                 JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT);
'''

REDELIVER_PHP = r'''
$oid = (int) $A['order']; $wid = (int) $A['webhook'];
$order = wc_get_order($oid);
if (!$order) { echo json_encode(['error' => "order $oid not found"]); exit; }
foreach (['_order_exported', '_order_exported_uniconta', '_dk_invoice_id', '_dk_order_id', '_uniconta_order_number', '_uniconta_order_id'] as $k) {
  $v = $order->get_meta($k);
  if ($v !== '' && $v !== null && $v !== false) {
    echo json_encode(['refused' => "order already carries $k = $v; the ERP has it. Backfill or correct, do not re-push."]); exit;
  }
}
$w = wc_get_webhook($wid);
if (!$w) { echo json_encode(['error' => "webhook $wid not found"]); exit; }
if ($w->get_status() !== 'active') { echo json_encode(['refused' => "webhook $wid is " . $w->get_status()]); exit; }
$blocked = [];
add_filter('pre_wp_mail', function ($null, $atts) use (&$blocked) {
  $blocked[] = ['to' => is_array($atts['to']) ? implode(',', $atts['to']) : $atts['to'], 'subject' => $atts['subject']];
  return false;
}, 1, 2);
$result = null;
add_action('woocommerce_webhook_delivery', function ($http_args, $response, $duration, $arg, $id) use (&$result) {
  $result = ['webhook' => $id, 'arg' => $arg, 'duration' => round($duration, 2),
             'code' => is_wp_error($response) ? $response->get_error_message() : wp_remote_retrieve_response_code($response),
             'body' => is_wp_error($response) ? null : substr(wp_remote_retrieve_body($response), 0, 800)];
}, 10, 5);
$w->deliver($oid);
$order = wc_get_order($oid);
$after = [];
foreach ($order->get_meta_data() as $m) {
  $d = $m->get_data();
  if (preg_match('/^_(order_bc_data|order_exported|dk_|uniconta)/', $d['key'])) {
    $v = is_scalar($d['value']) ? (string) $d['value'] : json_encode($d['value']);
    $after[$d['key']] = substr($v, 0, 600);
  }
}
echo json_encode(['order' => $oid, 'delivery' => $result, 'emails_blocked' => $blocked, 'sync_meta_after' => $after,
                  'note' => 'The hub writes meta back over the Woo REST API; if sync_meta_after is empty, run `order` again in a minute.'],
                 JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT);
'''


def pretty(raw: str) -> str:
  raw = raw.strip()
  start = min([i for i in (raw.find('{'), raw.find('[')) if i >= 0], default=-1)
  if start < 0:
    return raw
  try:
    return json.dumps(json.loads(raw[start:]), indent=2, ensure_ascii=False)
  except json.JSONDecodeError:
    return raw


def opt(rest: list, name: str, default=None):
  if name in rest:
    i = rest.index(name)
    if i + 1 >= len(rest):
      sys.exit(f'hubops: {name} needs a value')
    val = rest[i + 1]
    del rest[i:i + 2]
    return val
  return default


def main() -> None:
  argv = sys.argv[1:]
  if not argv or argv[0] in ('-h', '--help', 'help'):
    print(__doc__)
    return
  cmd, rest = argv[0], argv[1:]

  if cmd == 'reference':
    reference()
  elif cmd == 'clients':
    print(pretty(run_hub(CLIENTS_PHP, {})))
  elif cmd == 'lookup' and len(rest) == 2:
    if not rest[1].isdigit():
      sys.exit('hubops: ORDER must be the numeric Woo order number')
    print(pretty(run_hub(LOOKUP_PHP, {'key': rest[0], 'order': rest[1]}, timeout=240)))
  elif cmd == 'get' and len(rest) >= 2:
    route = rest[1].strip('/')
    if not any(re.fullmatch(p, route) for p in READ_ROUTES):
      sys.exit(f'hubops: {route} is not on the read-only allow-list. Writes, secret-printing and paid routes are refused here.')
    params = {}
    for pair in rest[2:]:
      k, sep, v = pair.partition('=')
      if not sep:
        sys.exit(f'hubops: parameter {pair!r} is not name=value')
      params[k] = v
    out = pretty(run_hub(GET_PHP, {'key': rest[0], 'route': route, 'params': params}, timeout=240))
    limit = int(os.environ.get('HUBOPS_MAX', '20000'))
    print(out if len(out) <= limit else out[:limit] + f'\n… truncated at {limit} chars (HUBOPS_MAX to raise)')
  elif cmd == 'errors' and rest:
    lines = int(opt(rest, '--lines', '40'))
    pattern = rest[0]
    print(ssh(HUB, f'grep -a -F -- {shlex.quote(pattern)} ~/site/logs/php_errors.log | tail -n {lines}', '', 60))
  elif cmd == 'order' and len(rest) >= 2:
    root = opt(rest, '--root', SITE_ROOT)
    print(pretty(run_site(rest[0], root, SITE_ORDER_PHP, {'order': rest[1]})))
  elif cmd == 'redeliver' and len(rest) >= 2:
    root = opt(rest, '--root', SITE_ROOT)
    webhook = opt(rest, '--webhook')
    if '--yes' not in rest:
      sys.exit('hubops: redeliver writes to the ERP. Re-run with --yes once the user has approved this order.')
    rest.remove('--yes')
    if not webhook:
      sys.exit('hubops: redeliver needs --webhook ID (see `order` output)')
    print(pretty(run_site(rest[0], root, REDELIVER_PHP, {'order': rest[1], 'webhook': webhook}, timeout=300)))
  else:
    print(__doc__)
    sys.exit(2)


if __name__ == '__main__':
  main()
