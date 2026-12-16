"""OCR accuracy test: run every configured vision provider on the sample EC8As.

    uv run python scripts/ocr_eval.py [--samples DIR] [--only anthropic,qwen,deepseek]
                                      [--anthropic-models claude-haiku-5-5,claude-sonnet-5-5]
                                      [--ballot A,AA,...] [--parallel 4] [--list]

Reads every image or PDF in the samples folder (default apps/api/data/ocr-samples,
git-ignored) and the right answers from answers.csv there:

    file,registered,accredited,issued,unused,spoiled,rejected,valid,used,
    PDP,APC,ADC,LP,NDC,OTHERS,table_total,sn

An empty cell means "not on the form or not readable" and is not scored. Every
provider whose key is set (apps/api/.env or the environment) reads the same
samples; one without a key is skipped with a note. For each provider and field
it prints:

    correct     the reading matches the answer
    flagged     wrong, but marked unsure (the agent is told to check it)
    DANGER      wrong and confident: the one that matters
    missing     not read (null): the agent types it

plus time and cost per form. Full per-form results go to
ocr-eval-results-<time>.json in the samples folder. Network calls cost money;
--list shows what would run without calling anything.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))
# Settings insist on a database address; this script never opens a database.
os.environ.setdefault("DATABASE_URL", "postgresql://unused@127.0.0.1:1/unused")

from app.services.checks import TABLE_TOTAL, party_key  # noqa: E402
from app.services.ec8a import OTHERS_CODE  # noqa: E402
from app.services.ocr import FIELD_KEYS, OcrError, to_screen  # noqa: E402
from app.services import ocr_vision  # noqa: E402

DEFAULT_SAMPLES = API_ROOT / "data" / "ocr-samples"
TRACKED = ("PDP", "APC", "ADC", "LP", "NDC")
PARTY_COLUMNS = (*TRACKED, OTHERS_CODE)
ANSWER_COLUMNS = ("file", *FIELD_KEYS, *PARTY_COLUMNS, "table_total", "sn")
SCORED = (*FIELD_KEYS, *PARTY_COLUMNS, "table_total", "sn")
# Every party on the 2023 ballot (all 2023 elections used the same 18).
BALLOT_2023 = ("A", "AA", "AAC", "ADC", "ADP", "APC", "APGA", "APM", "APP", "BP", "LP",
               "NNPP", "NRM", "PDP", "PRP", "SDP", "YPP", "ZLP")
DEFAULT_ANTHROPIC_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5")
SAMPLE_SUFFIXES = {".jpg", ".jpeg", ".png", ".pdf", ".webp", ".heic"}
OUTCOMES = ("correct", "flagged", "danger", "missing")


# --- Answers ---------------------------------------------------------------------------


def load_answers(samples: Path) -> tuple[dict[str, dict[str, str]], bool]:
    """{file name: {column: answer}} and whether answers.csv was just created."""
    path = samples / "answers.csv"
    if not path.exists():
        with path.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(ANSWER_COLUMNS)
        return {}, True
    answers: dict[str, dict[str, str]] = {}
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            name = (row.get("file") or "").strip()
            if name:
                answers[name] = {k: (row.get(k) or "").strip() for k in SCORED}
    return answers, False


def sample_files(samples: Path) -> list[Path]:
    return sorted(p for p in samples.iterdir()
                  if p.is_file() and p.suffix.lower() in SAMPLE_SUFFIXES)


# --- Scoring ------------------------------------------------------------------------------


def _digits(value: Any) -> str | None:
    if value is None:
        return None
    text = "".join(ch for ch in str(value) if ch.isdigit())
    return text.lstrip("0") or ("0" if text else None)


def screen_values(screen) -> tuple[dict[str, Any], set[str]]:
    """Scored key -> value read, and the scored keys OCR was unsure of."""
    r = screen.reading
    values: dict[str, Any] = dict(r.figures.fields)
    for code in PARTY_COLUMNS:
        values[code] = r.figures.parties.get(code)
    values["table_total"] = r.table_total
    values["sn"] = screen.sn
    unsure = {k for k in FIELD_KEYS if k in r.unsure}
    unsure |= {code for code in PARTY_COLUMNS if party_key(code) in r.unsure}
    if TABLE_TOTAL in r.unsure:
        unsure.add("table_total")
    if ocr_vision.SN_KEY in r.unsure:
        unsure.add("sn")
    return values, unsure


def score(values: dict[str, Any], unsure: set[str], answer: dict[str, str]) -> dict[str, str]:
    """Scored key -> outcome, for every key with an answer."""
    out = {}
    for key in SCORED:
        expected = answer.get(key, "")
        if expected == "":
            continue
        got = values.get(key)
        if got is None:
            out[key] = "missing"
        elif _digits(got) == _digits(expected):
            out[key] = "correct"
        else:
            out[key] = "flagged" if key in unsure else "danger"
    return out


# --- Running -------------------------------------------------------------------------------


@dataclass
class Runner:
    label: str
    # Makes a provider; each form gets its own (a provider keeps its last
    # usage on itself, and forms are read in parallel).
    factory: Any
    forms: list[dict[str, Any]] = field(default_factory=list)


def make_runners(only: set[str] | None, anthropic_models: list[str]) -> tuple[list[Runner], list[str]]:
    runners, notes = [], []
    for name in ocr_vision.PROVIDER_NAMES:
        if only and name not in only:
            continue
        missing = ocr_vision.missing_settings(name)
        if missing:
            notes.append(f"{name}: skipped, {', '.join(missing)} not set.")
            continue
        models = anthropic_models if name == "anthropic" else [None]
        for model in models:
            factory = lambda name=name, model=model: ocr_vision.build_provider(name, model=model)  # noqa: E731
            runners.append(Runner(factory().model, factory))
    return runners, notes


def read_one(runner: Runner, path: Path, ballot: list[str]) -> dict[str, Any]:
    provider = runner.factory()
    started = time.monotonic()
    form: dict[str, Any] = {"file": path.name}
    try:
        out = provider.read(path.read_bytes(), ballot=ballot)
        screen = to_screen(out, ballot=ballot, tracked=[c for c in TRACKED if c in ballot])
        values, unsure = screen_values(screen)
        form.update(values=values, unsure=sorted(unsure),
                    all_unsure=sorted(screen.reading.unsure),
                    pu_code=screen.reading.pu_code, title=screen.reading.title, raw=out.raw)
    except OcrError as exc:
        form.update(error=str(exc), retryable=exc.retryable)
    form["seconds"] = round(time.monotonic() - started, 2)
    usage = provider.last_usage
    form["usage"] = usage.as_dict() if usage else None
    return form


def run(runners: list[Runner], files: list[Path], ballot: list[str],
        answers: dict[str, dict[str, str]], parallel: int) -> None:
    for runner in runners:
        print(f"Reading {len(files)} form(s) with {runner.label} ...", flush=True)
        with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
            runner.forms = list(pool.map(lambda p: read_one(runner, p, ballot), files))
        for form in runner.forms:
            answer = answers.get(form["file"])
            if answer is None:
                form["scores"] = None
            elif "error" in form:
                form["scores"] = {k: "missing" for k in SCORED if answer.get(k, "") != ""}
            else:
                form["scores"] = score(form["values"], set(form["unsure"]), answer)
            if answer is not None:
                form["answer"] = answer


# --- Report ----------------------------------------------------------------------------------


def tally(forms: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    counts = {key: dict.fromkeys(OUTCOMES, 0) for key in SCORED}
    for form in forms:
        for key, outcome in (form.get("scores") or {}).items():
            counts[key][outcome] += 1
    return counts


def report(runners: list[Runner]) -> str:
    lines = []
    cell_width = 17
    head = f"{'field':<13}" + "".join(f"{r.label[:cell_width - 1]:>{cell_width}}" for r in runners)
    lines += ["Per field: correct / flagged (wrong, unsure) / DANGER (wrong, confident) / missing",
              head, "-" * len(head)]
    tallies = [tally(r.forms) for r in runners]
    for key in SCORED:
        row = f"{key:<13}"
        for t in tallies:
            c = t[key]
            row += f"{c['correct']:>4}/{c['flagged']:>3}/{c['danger']:>3}/{c['missing']:>3}".rjust(cell_width)
        lines.append(row)
    lines.append("-" * len(head))
    total_row = f"{'ALL':<13}"
    for t in tallies:
        s = {o: sum(t[k][o] for k in SCORED) for o in OUTCOMES}
        total_row += f"{s['correct']:>4}/{s['flagged']:>3}/{s['danger']:>3}/{s['missing']:>3}".rjust(cell_width)
    lines.append(total_row)
    lines.append("")
    lines.append("Per provider:")
    for runner, t in zip(runners, tallies):
        forms = runner.forms
        scored = sum(t[k][o] for k in SCORED for o in OUTCOMES)
        s = {o: sum(t[k][o] for k in SCORED) for o in OUTCOMES}
        secs = [f["seconds"] for f in forms if "error" not in f]
        usages = [f["usage"] for f in forms if f.get("usage")]
        costs = [u["cost_usd"] for u in usages if u["cost_usd"] is not None]
        errors = [f for f in forms if "error" in f]
        pct = (lambda n: f"{100 * n / scored:.1f}%") if scored else (lambda n: "-")
        lines.append(f"  {runner.label}")
        lines.append(f"    values scored {scored}: correct {s['correct']} ({pct(s['correct'])}), "
                     f"flagged {s['flagged']}, DANGER {s['danger']} ({pct(s['danger'])}), "
                     f"missing {s['missing']}")
        lines.append(f"    forms {len(forms)}, failed {len(errors)}"
                     + (f" ({'; '.join(sorted({e['error'] for e in errors}))})" if errors else ""))
        if secs:
            lines.append(f"    time per form: mean {sum(secs) / len(secs):.1f} s, "
                         f"max {max(secs):.1f} s")
        if usages:
            tin = sum(u["input_tokens"] for u in usages) / len(usages)
            tout = sum(u["output_tokens"] for u in usages) / len(usages)
            if len(costs) == len(usages):
                lines.append(f"    cost per form: ${sum(costs) / len(costs):.5f} "
                             f"(mean {tin:.0f} tokens in, {tout:.0f} out)")
            else:
                lines.append(f"    cost per form: prices not set (mean {tin:.0f} tokens in, "
                             f"{tout:.0f} out)")
        dangers = [(f["file"], k, f["values"].get(k), f["answer"][k])
                   for f in forms if f.get("scores") for k, o in f["scores"].items() if o == "danger"]
        for file, key, got, expected in dangers[:20]:
            lines.append(f"    DANGER {file} {key}: read {got}, answer {expected}")
    return "\n".join(lines)


# --- Main ----------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--samples", type=Path, default=DEFAULT_SAMPLES)
    parser.add_argument("--only", help="comma-separated: " + ",".join(ocr_vision.PROVIDER_NAMES))
    parser.add_argument("--anthropic-models", default=",".join(DEFAULT_ANTHROPIC_MODELS))
    parser.add_argument("--ballot", default=",".join(BALLOT_2023),
                        help="every party on the samples' ballot, in order (default: 2023)")
    parser.add_argument("--parallel", type=int, default=4, help="forms read at once per provider")
    parser.add_argument("--list", action="store_true", help="show what would run; call nothing")
    args = parser.parse_args(argv)

    samples: Path = args.samples
    if not samples.is_dir():
        print(f"No samples folder at {samples}.")
        return 2
    answers, created = load_answers(samples)
    if created:
        print(f"Created {samples / 'answers.csv'} with the header row only: add one row per "
              "sample (file name as in the folder) to score the readings.")
    files = sample_files(samples)
    print(f"Samples: {len(files)} in {samples}")
    for path in files:
        if path.name not in answers:
            print(f"  {path.name}: no row in answers.csv, read but not scored")
    only = {x.strip() for x in args.only.split(",")} if args.only else None
    models = [m.strip() for m in args.anthropic_models.split(",") if m.strip()]
    runners, notes = make_runners(only, models)
    for note in notes:
        print(f"  {note}")
    if not runners:
        print("No provider has its key set; nothing to run.")
        return 1
    print("Providers: " + ", ".join(r.label for r in runners))
    if args.list or not files:
        return 0

    ballot = [c.strip().upper() for c in args.ballot.split(",") if c.strip()]
    run(runners, files, ballot, answers, args.parallel)
    text = report(runners)
    print()
    print(text)

    out = samples / f"ocr-eval-results-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps({
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "prompt_version": ocr_vision.PROMPT_VERSION,
        "ballot": ballot,
        "notes": notes,
        "providers": {r.label: r.forms for r in runners},
        "summary": text,
    }, indent=2, default=str), encoding="utf-8")
    print(f"\nFull per-form results: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
