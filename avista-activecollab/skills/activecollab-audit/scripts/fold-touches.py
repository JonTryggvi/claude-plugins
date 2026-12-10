#!/usr/bin/env python3
"""Turn measured attention into record proposals without rounding every small touch up to 0.25h.

  fold-touches.py --from 2026-11-21 --to 2026-12-10 [--floor 0.25] [--map FILE]

Runs attention-split.sh once per day (read-only), takes each project's fair_share_hours per day,
and builds proposals per project per ISO week:

  - A day with at least half the floor (7.5 min at 0.25h) is a sitting of its own.
  - A day below that is a touch. Touches are added to the nearest sitting of the same project in
    the same week, and the sum is rounded once.
  - A week with touches but no sitting becomes one record on the last touch day, if the touches add
    up to half the floor; otherwise they are dropped as noise and listed for a never_propose decision.
  - Rounding is to the nearest 0.25h (half up), with 0.25h the least a record can be. Never up.

Why: on 2026-12-08 an audit found 34 project-days logged at exactly 0.25h, 20 of them with under
6 minutes of measured time. Rounding each touch up on its own added about 4h to one period.

Prints JSON: proposals, folded touches, dropped touches, and totals measured vs proposed.
Headroom against what is already logged is still the audit's Step 6 check; this only shapes them.
"""
import argparse, datetime as dt, json, os, subprocess, sys
from collections import defaultdict
from pathlib import Path

SPLIT = Path(__file__).with_name("attention-split.sh")


def day_split(day, map_file):
  cmd = ["bash", str(SPLIT), "--from", day, "--to", day]
  if map_file:
    cmd += ["--map", map_file]
  p = subprocess.run(cmd, capture_output=True, text=True)
  if p.returncode:
    sys.exit(f"attention-split failed for {day}: {p.stderr.strip()[-300:]}")
  return json.loads(p.stdout)


def round_q(h, floor):
  q = int(h / floor + 0.5) * floor
  return max(floor, round(q, 2))


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--from", dest="frm", required=True)
  ap.add_argument("--to", required=True)
  ap.add_argument("--floor", type=float, default=0.25)
  ap.add_argument("--map")
  a = ap.parse_args()
  half = a.floor / 2

  d0, d1 = dt.date.fromisoformat(a.frm), dt.date.fromisoformat(a.to)
  per = defaultdict(lambda: defaultdict(float))   # (pid,label) -> date -> hours
  unmapped = set()
  day = d0
  while day <= d1:
    s = day_split(day.isoformat(), a.map)
    for p in s.get("projects", []):
      if p.get("private"):
        continue
      if not p.get("mapped"):
        if p.get("fair_share_hours", 0) > 0:
          unmapped.add(p["label"])
        continue
      per[(p["project_id"], p["label"])][day.isoformat()] += p.get("fair_share_hours", 0)
    day += dt.timedelta(days=1)

  proposals, folded, dropped = [], [], []
  measured_total = proposed_total = 0.0
  for (pid, label), days in sorted(per.items(), key=lambda x: str(x[0][1])):
    weeks = defaultdict(dict)
    for d, h in days.items():
      if h <= 0:
        continue
      y, w, _ = dt.date.fromisoformat(d).isocalendar()
      weeks[f"{y}-W{w:02d}"][d] = h
    for wk, dh in sorted(weeks.items()):
      measured_total += sum(dh.values())
      sittings = {d: h for d, h in dh.items() if h >= half}
      touches = {d: h for d, h in dh.items() if h < half}
      if sittings:
        acc = dict(sittings)
        for d, h in touches.items():
          near = min(sittings, key=lambda s: (abs((dt.date.fromisoformat(s) - dt.date.fromisoformat(d)).days), s))
          acc[near] += h
          folded.append({"project_id": pid, "label": label, "date": d, "minutes": round(h * 60), "into": near})
        for d, h in sorted(acc.items()):
          v = round_q(h, a.floor)
          proposals.append({"project_id": pid, "label": label, "week": wk, "record_date": d,
                            "measured_hours": round(h, 2), "value": v,
                            "folded_in": [t["date"] for t in folded if t["into"] == d and t["project_id"] == pid]})
          proposed_total += v
      else:
        tot = sum(touches.values())
        if tot >= half:
          last = max(touches)
          v = round_q(tot, a.floor)
          proposals.append({"project_id": pid, "label": label, "week": wk, "record_date": last,
                            "measured_hours": round(tot, 2), "value": v, "folded_in": sorted(d for d in touches if d != last)})
          proposed_total += v
        else:
          for d, h in sorted(touches.items()):
            dropped.append({"project_id": pid, "label": label, "date": d, "minutes": round(h * 60),
                            "reason": f"{round(tot * 60)} min in {wk} for this project, under half the {a.floor}h floor"})

  print(json.dumps({
    "window": {"from": a.frm, "to": a.to}, "floor": a.floor,
    "totals": {"measured_hours": round(measured_total, 2), "proposed_hours": round(proposed_total, 2),
               "difference": round(proposed_total - measured_total, 2),
               "records": len(proposals), "touches_folded": len(folded), "touches_dropped": len(dropped)},
    "proposals": proposals, "folded": folded, "dropped": dropped,
    "unmapped_with_time": sorted(unmapped),
  }, indent=1, ensure_ascii=False))


if __name__ == "__main__":
  main()
