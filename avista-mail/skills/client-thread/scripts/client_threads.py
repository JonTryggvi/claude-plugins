#!/usr/bin/env python3
"""Find a client's email threads, read them whole, and work out who owes whom a reply.

  client_threads.py client KEY                                   show what is stored for KEY
  client_threads.py client KEY --domain client.is --person "name@client.is|Name" \\
                               --cc-always colleague@avista.is --cc-never someone@client.is \\
                               --system site@client.is --note "…"
  client_threads.py sweep KEY [--days 60] [--max 40] [--nudge-days 7] [--query "extra gmail terms"]
  client_threads.py read THREAD_ID [--all-quoted]                every message in full, oldest first
  client_threads.py recipients THREAD_ID [KEY]                   reply-all To/Cc with KEY's cc rules

Read-only towards Gmail: it lists and reads, it never drafts or sends. Drafting stays with
gmail-draft, which this reuses for sign-in (GMAIL_REFRESH_TOKEN in ~/.claude/.env).

Per-client facts live in ~/.claude/avista-mail/clients.json, owner-only, never in the repo:
domains, people, who is always copied, who never is. "Remove <name> from cc from now on" is a
--cc-never, and every later `recipients` call honours it.

Requests: `sweep` sends one list call per 100 threads plus one metadata call per thread, capped by
--max (default 40). `read` and `recipients` send one call each.
"""
import argparse, base64, html, importlib.util, json, os, re, sys, time, urllib.parse
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path

GD = Path(__file__).resolve().parents[2] / "gmail-draft/scripts/gmail_draft.py"
spec = importlib.util.spec_from_file_location("gmail_draft", GD)
gd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gd)

STORE = Path.home() / ".claude/avista-mail/clients.json"
AUTOMATED_LOCAL = re.compile(r"^(wordpress|no-?reply|do-?not-?reply|notifications?|mailer-daemon|postmaster|bounce)", re.I)
QUOTE_START = re.compile(
  r"^(On .{5,200} wrote:|Þann .{5,200}(skrifaði|reit).*:|Den .{5,200} skrev.*:|-----Original Message-----|"
  r"From: .+|Frá: .+|________________________________)\s*$", re.M)


# ---------- store ----------

def load():
  return json.loads(STORE.read_text()) if STORE.exists() else {}


def save(data):
  STORE.parent.mkdir(parents=True, exist_ok=True)
  fd = os.open(STORE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
  with os.fdopen(fd, "w") as fh:
    json.dump(data, fh, indent=2, ensure_ascii=False)
  os.chmod(STORE, 0o600)


def cmd_client(a):
  data = load()
  c = data.setdefault(a.key, {"domains": [], "people": [], "cc_always": [], "cc_never": [], "system": [], "notes": []})
  c.setdefault("system", [])
  changed = False
  for d in a.domain or []:
    d = d.lower().lstrip("@")
    if d not in c["domains"]:
      c["domains"].append(d); changed = True
  for p in a.person or []:
    email, _, name = p.partition("|")
    email = email.strip().lower()
    if email not in [x["email"] for x in c["people"]]:
      c["people"].append({"email": email, "name": name.strip()}); changed = True
  for field, vals in (("cc_always", a.cc_always), ("cc_never", a.cc_never)):
    for v in vals or []:
      v = v.strip().lower()
      other = "cc_never" if field == "cc_always" else "cc_always"
      if v in c[other]:
        c[other].remove(v)
      if v not in c[field]:
        c[field].append(v); changed = True
  for v in a.system or []:
    v = v.strip().lower()
    if v not in c["system"]:
      c["system"].append(v); changed = True
  for v in a.drop or []:
    v = v.strip().lower()
    for field in ("cc_always", "cc_never"):
      if v in c[field]:
        c[field].remove(v); changed = True
  if a.note:
    c["notes"].append({"date": time.strftime("%Y-%m-%d"), "note": a.note}); changed = True
  if changed:
    save(data)
  elif a.key not in load():
    data.pop(a.key)
    sys.exit(f"no client '{a.key}' stored. Add one with --domain and --person.")
  print(json.dumps({a.key: c}, indent=2, ensure_ascii=False))


# ---------- gmail ----------

def get(path, token):
  return gd.api("GET", path, token)


def me(token):
  prof = get("/profile", token)
  addrs = {prof["emailAddress"].lower()}
  for s in get("/settings/sendAs", token).get("sendAs", []):
    addrs.add(s["sendAsEmail"].lower())
  return addrs


def hdrs(msg):
  return {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}


def addr_list(*values):
  return [(n, e.lower()) for n, e in getaddresses([v for v in values if v]) if e]


def when(msg):
  return int(msg.get("internalDate", 0)) / 1000


def cmd_sweep(a):
  c = load().get(a.key)
  if not c or not (c["domains"] or c["people"]):
    sys.exit(f"no domains or people stored for '{a.key}'. Run: client {a.key} --domain <domain> [--person 'email|Name']")
  terms = [f"from:{d} OR to:{d} OR cc:{d}" for d in c["domains"]]
  terms += [f"from:{p['email']} OR to:{p['email']} OR cc:{p['email']}" for p in c["people"]
            if p["email"].split("@")[-1] not in c["domains"]]
  q = f"({' OR '.join(terms)}) newer_than:{a.days}d -in:chats" + (f" {a.query}" if a.query else "")
  system = set(c.get("system", []))
  token = gd.access_token()
  ours = me(token)
  ids, page, calls = [], None, 0
  while len(ids) < a.max:
    r = get("/threads?" + urllib.parse.urlencode({"q": q, "maxResults": 100, **({"pageToken": page} if page else {})}), token)
    calls += 1
    ids += [t["id"] for t in r.get("threads", [])]
    page = r.get("nextPageToken")
    if not page:
      break
  more = bool(page) or len(ids) > a.max
  ids = ids[: a.max]
  now = time.time()
  rows = []
  for tid in ids:
    t = get(f"/threads/{tid}?format=metadata&metadataHeaders=From&metadataHeaders=To&metadataHeaders=Cc"
            "&metadataHeaders=Subject&metadataHeaders=Date", token)
    calls += 1
    msgs = sorted(t.get("messages", []), key=when)
    real = [m for m in msgs if "DRAFT" not in m.get("labelIds", [])]
    drafts = [m["id"] for m in msgs if "DRAFT" in m.get("labelIds", [])]
    if not real:
      continue
    last = real[-1]
    lh = hdrs(last)
    last_from = addr_list(lh.get("from"))[0][1] if addr_list(lh.get("from")) else ""
    # A colleague's reply (same domain as ours) puts the ball in the client's court too.
    last_ours = ("SENT" in last.get("labelIds", []) or last_from in ours
                 or last_from.split("@")[-1] in {e.split("@")[-1] for e in ours})
    age = round((now - when(last)) / 86400, 1)
    people = {}
    for m in real:
      h = hdrs(m)
      for n, e in addr_list(h.get("from"), h.get("to"), h.get("cc")):
        if e not in ours:
          people.setdefault(e, n)
    state = ("their move" if last_ours else "our move")
    if last_ours and age >= a.nudge_days:
      state = "nudge?"
    humans = [e for e in people if e not in system and not AUTOMATED_LOCAL.match(e.split("@")[0])]
    subj = hdrs(real[0]).get("subject", "")
    if not last_ours and (last_from in system or AUTOMATED_LOCAL.match(last_from.split("@")[0])
                          or (re.match(r"^\[[^\]]+\]", subj) and len(humans) <= 1)):
      state = "automated"
    rows.append({
      "threadId": tid, "subject": hdrs(real[0]).get("subject", ""), "messages": len(real),
      "state": state, "last_from": last_from, "last_date": lh.get("date", ""), "days_since_last": age,
      "unread": "UNREAD" in last.get("labelIds", []), "drafts": drafts,
      "last_message_id": last["id"], "people": sorted(people),
    })
  order = {"our move": 0, "nudge?": 1, "their move": 2, "automated": 3}
  rows.sort(key=lambda r: (order[r["state"]], -r["days_since_last"]))
  print(json.dumps({
    "client": a.key, "query": q, "threads": len(rows), "more_not_listed": more, "requests": calls,
    "note": "a thread with a draft may already be answered: run gmail-draft status before calling it open",
    "rows": rows}, indent=1, ensure_ascii=False))


def body_text(part):
  mt = part.get("mimeType", "")
  if mt == "text/plain" and part.get("body", {}).get("data"):
    return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", "replace")
  if mt.startswith("multipart/"):
    parts = part.get("parts", [])
    for p in parts:
      if p.get("mimeType") == "text/plain":
        t = body_text(p)
        if t:
          return t
    for p in parts:
      t = body_text(p)
      if t:
        return t
  if mt == "text/html" and part.get("body", {}).get("data"):
    raw = base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", "", raw))
  return ""


def strip_quoted(text):
  m = QUOTE_START.search(text)
  if m:
    text = text[: m.start()]
  return "\n".join(l for l in text.splitlines() if not l.startswith(">")).strip()


def cmd_read(a):
  token = gd.access_token()
  t = get(f"/threads/{a.thread_id}?format=full", token)
  out = []
  for m in sorted(t.get("messages", []), key=when):
    h = hdrs(m)
    txt = body_text(m.get("payload", {}))
    out.append({
      "id": m["id"], "date": h.get("date", ""), "from": h.get("from", ""), "to": h.get("to", ""),
      "cc": h.get("cc", ""), "subject": h.get("subject", ""),
      "draft": "DRAFT" in m.get("labelIds", []), "sent_by_us": "SENT" in m.get("labelIds", []),
      "attachments": [p.get("filename") for p in m.get("payload", {}).get("parts", []) if p.get("filename")],
      "text": txt.strip() if a.all_quoted else strip_quoted(txt),
    })
  print(json.dumps({"threadId": a.thread_id, "messages": len(out), "items": out}, indent=1, ensure_ascii=False))


def cmd_recipients(a):
  token = gd.access_token()
  ours = me(token)
  t = get(f"/threads/{a.thread_id}?format=metadata&metadataHeaders=From&metadataHeaders=To"
          "&metadataHeaders=Cc&metadataHeaders=Reply-To", token)
  real = sorted((m for m in t.get("messages", []) if "DRAFT" not in m.get("labelIds", [])), key=when)
  if not real:
    sys.exit("thread has no sent or received messages")
  last = real[-1]
  h = hdrs(last)
  last_ours = "SENT" in last.get("labelIds", [])
  if last_ours:
    to = addr_list(h.get("to"))
    cc = addr_list(h.get("cc"))
  else:
    to = addr_list(h.get("reply-to") or h.get("from"))
    cc = addr_list(h.get("to"), h.get("cc"))
  c = load().get(a.key, {}) if a.key else {}
  never = set(c.get("cc_never", []))
  seen, to_out, cc_out, removed = set(ours), [], [], []
  for n, e in to:
    if e in seen: continue
    seen.add(e)
    (removed if e in never else to_out).append(f"{n} <{e}>" if n else e)
  for n, e in cc:
    if e in seen: continue
    seen.add(e)
    (removed if e in never else cc_out).append(f"{n} <{e}>" if n else e)
  added = []
  for e in c.get("cc_always", []):
    if e not in seen:
      seen.add(e); cc_out.append(e); added.append(e)
  print(json.dumps({"threadId": a.thread_id, "reply_to_message": last["id"], "to": to_out, "cc": cc_out,
                    "removed_by_cc_never": removed, "added_by_cc_always": added,
                    "gmail_draft_args": " ".join([f"--to {json.dumps(x)}" for x in to_out] +
                                                 [f"--cc {json.dumps(x)}" for x in cc_out] +
                                                 [f"--reply-to {last['id']}"])}, indent=1, ensure_ascii=False))


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="cmd", required=True)
  c = sub.add_parser("client"); c.add_argument("key")
  for f in ("domain", "person", "cc_always", "cc_never", "system", "drop"):
    c.add_argument("--" + f.replace("_", "-"), dest=f, action="append")
  c.add_argument("--note")
  s = sub.add_parser("sweep"); s.add_argument("key")
  s.add_argument("--days", type=int, default=60); s.add_argument("--max", type=int, default=40)
  s.add_argument("--nudge-days", type=float, default=7); s.add_argument("--query")
  r = sub.add_parser("read"); r.add_argument("thread_id"); r.add_argument("--all-quoted", action="store_true")
  p = sub.add_parser("recipients"); p.add_argument("thread_id"); p.add_argument("key", nargs="?")
  a = ap.parse_args()
  {"client": cmd_client, "sweep": cmd_sweep, "read": cmd_read, "recipients": cmd_recipients}[a.cmd](a)


if __name__ == "__main__":
  main()
