"""Read-only: compare the OCR prompts ec8a-vision-2 and ec8a-vision-1 on staging.

How to run (from the repo root, with the API's Python, e.g. via uv):

    cd apps/api
    uv run python ../../scripts/ocr_compare.py "<TEST day name>" [--detail]

Needs STAGING_DATABASE_URL in C:/Projects/ballot-insight/apps/api/.env. It
only reads (the connection refuses writes) and only TEST days.

For each prompt version found on the chosen TEST day(s), counts the photos
whose reading gives
  - a readable election type (from the separate election-type field, or
    from the title), and how many of those match the election it was sent as;
  - a readable polling-unit code (from the header boxes, three-digit boxes
    included, or the stored code), and how many match the agent's PU;
plus the average and median OCR time and the average cost per photo.

Uses the same header rules as the checks (app.services.sheet_header), so old
readings are judged by today's parser, as a re-check would judge them.

  python ocr_compare.py "<new TEST day name>" [--baseline "<TEST day name>"] [--detail]

--baseline defaults to the TEST 12th December day (all ec8a-vision-1).
--detail lists each photo: PU code, election sent, type read, code read,
time and cost (no names, phone numbers or photo links).

Connects read-only (default_transaction_read_only=on) with STAGING_DATABASE_URL
from C:/Projects/ballot-insight/apps/api/.env; prints no address or secret.
API_DIR (default: this repo's apps/api) must hold app/services/sheet_header.py.
"""
import argparse
import os
import re
import statistics
import sys
from pathlib import Path

API_DIR = os.environ.get("API_DIR", str(Path(__file__).resolve().parent.parent / "apps" / "api"))
sys.path.insert(0, API_DIR)
os.environ.setdefault("DATABASE_URL", "postgresql://unused@127.0.0.1:1/unused")  # app config needs one; never used

import psycopg  # noqa: E402

from app.services.sheet_header import TYPE_LABELS, election_types_named, header_from_raw  # noqa: E402

BASELINE = "TEST 12th December Presidential and National Assembly"
ENV = Path("C:/Projects/ballot-insight/apps/api/.env")

p = argparse.ArgumentParser()
p.add_argument("day", help="name of the TEST election day to measure")
p.add_argument("--baseline", default=BASELINE, help="TEST day to compare with (default: TEST 12th December)")
p.add_argument("--detail", action="store_true", help="list each photo")
args = p.parse_args()

url = next(m.group(1).strip().strip('"').strip("'") for line in ENV.read_text(encoding="utf-8").splitlines()
           if (m := re.match(r"\s*STAGING_DATABASE_URL\s*=\s*(.*)$", line)))
url = url.replace("postgresql+psycopg://", "postgresql://")

Q = """
select er.model_version, er.raw, er.title, er.pu_code, er.unsure, er.duration_ms,
       e.election_type::text, pu.full_code
from extracted_results er
join elections e on e.id = er.election_id
join election_days d on d.id = e.election_day_id
join polling_units pu on pu.id = er.polling_unit_id
where d.id = %s and er.model <> 'fake'
order by er.created_at"""


def day_id(c, name):
    rows = c.execute("select id, is_test from election_days where name = %s", (name,)).fetchall()
    if len(rows) != 1:
        sys.exit(f"Expected exactly one election day named {name!r}, found {len(rows)}.")
    if not rows[0][1]:
        sys.exit(f"{name!r} is not a TEST day; this script only reads TEST days.")
    return rows[0][0]


def judge(row):
    version, raw, title, stored_code, unsure, ms, sent, pu = row
    h = header_from_raw(raw)
    named = [t for t in TYPE_LABELS if t in election_types_named(h.election_type) or t in election_types_named(title)]
    code = h.pu_code if h.has_boxes else stored_code
    usage = (raw or {}).get("usage") or {}
    return dict(version=version, sent=sent, pu=pu, title=title, type_field=h.election_type,
                named=named, type_ok=sent in named, code=code,
                code_unsure=("pu_code" in (unsure or [])) or (h.has_boxes and h.pu_code_unsure),
                code_ok=code == pu, ms=ms, cost=usage.get("cost_usd"),
                tokens=(usage.get("input_tokens"), usage.get("output_tokens")))


def pct(n, d):
    return f"{n}/{d} ({round(100 * n / d)}%)" if d else "0/0"


def report(label, rows):
    by_version = {}
    for r in rows:
        by_version.setdefault(r["version"], []).append(r)
    if not by_version:
        print(f"\n{label}: no vision OCR readings.")
        return
    for version, rs in sorted(by_version.items(), reverse=True):
        n = len(rs)
        ms = [r["ms"] for r in rs if r["ms"] is not None]
        costs = [r["cost"] for r in rs if isinstance(r["cost"], (int, float))]
        print(f"\n{label} | prompt {version} | {n} photos")
        print(f"  election type readable: {pct(sum(bool(r['named']) for r in rs), n)}"
              f"; matches the election sent: {pct(sum(r['type_ok'] for r in rs), n)}"
              f"; from its own field: {pct(sum(bool(r['type_field']) for r in rs), n)}")
        print(f"  PU code readable:       {pct(sum(bool(r['code']) for r in rs), n)}"
              f"; matches the agent's PU: {pct(sum(r['code_ok'] for r in rs), n)}"
              f"; read but unsure: {sum(bool(r['code']) and r['code_unsure'] for r in rs)}")
        if ms:
            print(f"  OCR time: average {statistics.mean(ms) / 1000:.1f} s, median {statistics.median(ms) / 1000:.1f} s,"
                  f" slowest {max(ms) / 1000:.1f} s")
        if costs:
            print(f"  cost: average ${statistics.mean(costs):.4f} per photo, total ${sum(costs):.4f}"
                  f" ({len(costs)} of {n} with a cost)")
        if args.detail:
            for i, r in enumerate(rs, 1):
                print(f"   {i:>3}. {r['pu']} sent {TYPE_LABELS.get(r['sent'], r['sent'])}"
                      f" | type read {', '.join(TYPE_LABELS[t] for t in r['named']) or 'none'}"
                      f" | code {r['code'] or 'not read'}{' (unsure)' if r['code'] and r['code_unsure'] else ''}"
                      f"{'' if not r['code'] or r['code_ok'] else ' (differs)'}"
                      f" | {r['ms']} ms | ${r['cost']} | title {r['title']!r}")


try:
    with psycopg.connect(url, options="-c default_transaction_read_only=on") as c:
        days = [(args.day, day_id(c, args.day))]
        if args.baseline and args.baseline != args.day:
            days.append((args.baseline, day_id(c, args.baseline)))
        results = [(name, [judge(r) for r in c.execute(Q, (did,)).fetchall()]) for name, did in days]
except psycopg.Error as e:
    sys.exit(f"Database error ({type(e).__name__}); nothing was changed.")

for name, rows in results:
    report(name, rows)
