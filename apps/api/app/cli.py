"""Command-line tasks.

    uv run python -m app.cli create-superadmin --email you@example.com --name "Full Name"
    uv run python -m app.cli load-election --file election.json [--dry-run]

The password is asked for interactively (not echoed). Two-step sign-in (MFA)
is set up at the first sign-in.

load-election creates or updates an election from a JSON file; see
tests/sample-data/test-election.json for the format.

    uv run python -m app.cli load-irev --file irev.json [--dry-run]

load-irev loads IReV images (one per polling unit) and, optionally, their
readings, until IReV fetching exists. Everything it loads is marked as test
data. Image paths are relative to the JSON file; see
tests/sample-data/test-irev.json. A unit with no "reading" is queued for the
OCR model (run the worker).
"""

import argparse
import getpass
import json
import sys
from pathlib import Path

from app.db.session import SessionLocal
from app.models.auth import UserRole
from app.services import elections as election_service
from app.services import users as user_service
from app.services import plateau_pu_xlsx


def create_superadmin(email: str, name: str) -> int:
    password = getpass.getpass("Password (12+ characters): ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        try:
            user = user_service.create_staff(
                db,
                role=UserRole.SUPER_ADMIN,
                full_name=name,
                email=email,
                password=password,
                actor_id=None,
            ).user
            db.commit()
        except user_service.UserError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print(
            f"Created super admin {user.email}. "
            "Sign in to set up two-step sign-in."
        )
    return 0


def load_election(path: str, dry_run: bool) -> int:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Could not read {path}: {exc}", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        try:
            result = election_service.load_election(
                db, raw, actor_id=None, dry_run=dry_run
            )
        except election_service.ElectionFileError as exc:
            print("The election file has problems:", file=sys.stderr)
            for problem in exc.problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1
    print(
        f"{'Dry run: would ' if dry_run else ''}"
        f"{'create' if result.created else 'update'} election {result.election_id}"
    )
    print(f"  parties: {result.parties}, tracked: {', '.join(result.tracked)}")
    if result.parties_added:
        print(f"  parties added: {', '.join(result.parties_added)}")
    if result.parties_removed:
        print(f"  parties removed: {', '.join(result.parties_removed)}")
    print(f"  current election: {'yes' if result.is_current else 'no'}")
    return 0


def import_pus(path: str, dry_run: bool) -> int:
    with SessionLocal() as db:
        try:
            counts, problems = plateau_pu_xlsx.import_xlsx(db, path, dry_run=dry_run)
        except (OSError, ValueError, KeyError, StopIteration) as exc:
            print(f"Could not import workbook: {exc}", file=sys.stderr)
            return 1
    print(f"{'Dry run: ' if dry_run else ''}PUs {counts['polling_units']}, wards {counts['wards']}, LGAs {counts['lgas']}, districts {counts['districts']}, constituencies {counts['constituencies']}")
    for name, count in sorted(counts["per_lga"].items()):
        print(f"  {name}: {count}")
    for problem in problems:
        print(f"Problem: {problem}", file=sys.stderr)
    return 1 if problems else 0


def import_national(path: str, dry_run: bool, report_dir: str | None, batch_size: int) -> int:
    """National areas from the INEC-based workbook; see app/services/national_import.py."""
    import time

    from app.core.config import API_ROOT
    from app.services import national_import as ni

    import hashlib

    started = time.monotonic()
    out = Path(report_dir) if report_dir else API_ROOT / "data" / "national-import"
    print(f"Reading {Path(path).name} ...", flush=True)
    try:
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        rows, totals = ni.read_source(path)
    except (OSError, ValueError, KeyError) as exc:
        print(f"Could not read the file: {exc}", file=sys.stderr)
        return 1
    source = f"{Path(path).name} (SHA-256 {digest})"
    print(f"Source: {source}", flush=True)
    print(f"[{time.monotonic() - started:6.1f}s] {len(rows):,} rows read", flush=True)
    plan = ni.plan_rows(rows)
    print(f"[{time.monotonic() - started:6.1f}s] to import {len(plan.rows):,}; held {len(plan.held)}; "
          f"needs confirmation {len(plan.confirm)}; hierarchy problems {len(plan.problems)}", flush=True)
    with SessionLocal() as db:
        try:
            ni.import_national(db, plan, dry_run=dry_run, batch_size=batch_size, source=source,
                               progress=lambda m: print(m, flush=True))
        except ValueError as exc:
            print(f"Not imported: {exc}", file=sys.stderr)
            ni.write_reports(out, plan, None, dry_run=True, seconds=time.monotonic() - started, source=source)
            return 1
        valid = None if dry_run else ni.validation(db, totals)
    files = ni.write_reports(out, plan, valid, dry_run=dry_run, seconds=time.monotonic() - started, source=source)
    # The report in the terminal too: on Railway the files stay in the container.
    print("\n" + (out / "report.md").read_text(encoding="utf-8"), flush=True)
    print(f"{'Dry run: nothing was written. ' if dry_run else ''}Took {time.monotonic() - started:.1f} s. "
          f"Report: {', '.join(f.name for f in files)} in {out}")
    return 0


def _find_elections(db, refs: list[str]):
    """Elections by id or exact name; (list, None) or (None, problem)."""
    import uuid as _uuid

    from sqlalchemy import select

    from app.models.election import Election

    picked = []
    for ref in refs:
        try:
            e = db.get(Election, _uuid.UUID(ref))
        except ValueError:
            found = db.scalars(select(Election).where(Election.name == ref)).all()
            if len(found) > 1:
                return None, f"More than one election is called {ref!r}; give its id."
            e = found[0] if found else None
        if e is None:
            return None, f"No election {ref!r}."
        picked.append(e)
    return picked, None


def archive_elections(elections: list[str], undo: bool, dry_run: bool) -> int:
    """Archive elections (hidden from the room's pickers, no forms for agents;
    everything sent for them stays), or put them back with --undo. Audited."""
    from app.services import elections as election_service

    with SessionLocal() as db:
        picked, problem = _find_elections(db, elections)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        verb = ("Would put back" if undo else "Would archive") if dry_run else ("Put back" if undo else "Archived")
        for e in picked:
            try:
                done = (election_service.unarchive_election(db, e, actor_id=None) if undo
                        else election_service.archive_election(db, e, actor_id=None))
            except election_service.ArchiveError as exc:
                db.rollback()
                print(f"Not done: {e.name}: {exc}", file=sys.stderr)
                return 1
            print(f"{verb}: {e.name} ({e.election_date})" if done
                  else f"Already {'in use' if undo else 'archived'}: {e.name}")
        if dry_run:
            db.rollback()
            print("Dry run: nothing was written.")
        else:
            db.commit()
    return 0


def make_day_current(day: str, dry_run: bool) -> int:
    """Make an election day current (its first election in use becomes the
    current election: the room's default). Audited election_day.made_current."""
    from sqlalchemy import select

    from app.models.election import ElectionDay
    from app.services import election_days
    from app.services.elections import current_election

    with SessionLocal() as db:
        found = db.scalars(select(ElectionDay).where(ElectionDay.name == day)).all()
        if len(found) != 1:
            print(f"{'No' if not found else 'More than one'} election day called {day!r}.", file=sys.stderr)
            return 1
        before = current_election(db)
        election_days.make_current(db, found[0], actor_id=None)
        after = current_election(db)
        head = "Would make" if dry_run else "Made"
        print(f"{head} {election_days.day_label(found[0])} the current day.")
        print(f"Current election: {before.name if before else 'none'} -> {after.name if after else 'none'}")
        if dry_run:
            db.rollback()
            print("Dry run: nothing was written.")
        else:
            db.commit()
    return 0


def give_election_state(elections: list[str], state: str, dry_run: bool) -> int:
    """Give elections with no day a state as their area (audited), so they
    cover only that state's polling units. Elections by id or exact name."""
    import uuid as _uuid

    from sqlalchemy import or_, select

    from app.models.election import Election
    from app.models.geography import State
    from app.services import election_days

    with SessionLocal() as db:
        st = db.scalar(select(State).where(or_(State.code == state, State.name == state.upper())))
        if st is None:
            print(f"No state {state!r} (give its two-digit code or its name).", file=sys.stderr)
            return 1
        picked = []
        for ref in elections:
            try:
                e = db.get(Election, _uuid.UUID(ref))
            except ValueError:
                found = db.scalars(select(Election).where(Election.name == ref)).all()
                e = found[0] if len(found) == 1 else None
                if len(found) > 1:
                    print(f"More than one election is called {ref!r}; give its id.", file=sys.stderr)
                    return 1
            if e is None:
                print(f"No election {ref!r}.", file=sys.stderr)
                return 1
            picked.append(e)
        verb = "Would give" if dry_run else "Gave"
        for e in picked:
            try:
                added = election_days.give_state(db, e, st, actor_id=None)
            except election_days.ElectionDayError as exc:
                db.rollback()
                print(f"Not done: {e.name}: {exc.message}", file=sys.stderr)
                return 1
            print(f"{verb} {e.name} the state {st.name} ({st.code})" if added
                  else f"Already there: {e.name} covers {st.name}")
        if dry_run:
            db.rollback()
            print("Dry run: nothing was written.")
        else:
            db.commit()
    return 0


def create_state_constituency(state: str, name: str, wards: list[str], dry_run: bool) -> int:
    """A new State House of Assembly seat, with named wards moved into it (audited)."""
    from app.services import national_import as ni

    with SessionLocal() as db:
        try:
            plan = ni.move_wards_to_new_constituency(db, state_code=state, name=name, ward_codes=wards, dry_run=dry_run)
        except ValueError as exc:
            print(f"Not done: {exc}", file=sys.stderr)
            return 1
    verb = "Would" if dry_run else "Did"
    print(f"{verb} {'create' if plan.created else 'use the existing'} {plan.name} in {plan.state.name}, "
          f"and move {len(plan.moves)} ward(s):")
    for ward, was in plan.moves:
        print(f"  {plan.state.code}-{ward.lga.code}-{ward.code} {ward.name} (from {was})")
    if dry_run:
        print("Dry run: nothing was written.")
    return 0


def seed_2027(parties_file: str | None, dry_run: bool) -> int:
    """The two 2027 election days and their five elections, from the national
    areas in the database. Local or staging only when asked; dry run first."""
    from app.services import election_days

    source = Path(parties_file) if parties_file else Path(__file__).resolve().parents[1] / "tests" / "sample-data" / "test-election.json"
    try:
        raw = json.loads(source.read_text(encoding="utf-8-sig"))
        parties = [(p["code"], p["name"]) for p in raw["parties"]]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        print(f"Could not read the party list from {source}: {exc}", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        try:
            out = election_days.seed_2027(db, parties, dry_run=dry_run)
        except election_days.ElectionDayError as exc:
            print(f"Not done: {exc.message}", file=sys.stderr)
            return 1
    head = "Dry run: would create" if dry_run else "Created"
    for name in out.days_created:
        print(f"{head} day: {name} ({len(parties)} parties)")
    for day, election, areas in out.elections_created:
        print(f"{head} election: {election} on {day}: {areas} area(s)")
    for name in out.already:
        print(f"Already there: {name}")
    if dry_run:
        print("Dry run: nothing was written.")
    return 0


def fetch_irev_test(election_id: str, irev_election_id: str, lga: str | None, max_wards: int) -> int:
    """Development only: fetch a few wards of a past IReV election, marked as
    test data, and report timings and sizes. Never writes agent results."""
    import uuid as _uuid

    from app.models.election import Election
    from app.services import irev_fetch
    from app.services.storage import get_storage

    with SessionLocal() as db:
        try:
            election = db.get(Election, _uuid.UUID(election_id))
        except ValueError:
            election = None
        if election is None:
            print(f"No election with id {election_id}.", file=sys.stderr)
            return 1
        client = irev_fetch.IrevClient()
        try:
            r = irev_fetch.test_run(db, get_storage(), election, irev_election_id, client=client,
                                    max_wards=max_wards, lga_code=lga)
        except irev_fetch.IrevFetchError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        finally:
            client.close()
    per_doc = (sum(r.fetched_ms) / len(r.fetched_ms)) if r.fetched_ms else 0
    print(f"wards checked {r.wards_checked} | polling units listed {r.pus_listed} | forms stored {r.documents_fetched}"
          f" | unchanged {r.documents_unchanged} | not on our list {r.not_our_pu}")
    print(f"requests {r.requests} | downloaded {r.bytes / 1e6:.1f} MB | {r.seconds:.1f} s | "
          f"{per_doc:.0f} ms per stored form (download + store)")
    if r.blocked:
        print(f"STOPPED: {r.blocked}")
    if r.error:
        print(f"error: {r.error}")
    return 0 if not (r.blocked or r.error) else 1


def load_irev(path: str, dry_run: bool) -> int:
    from app.services import irev
    from app.services.storage import get_storage

    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Could not read {path}: {exc}", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        try:
            summary = irev.load_file(db, get_storage(), raw, base_dir=Path(path).resolve().parent,
                                     dry_run=dry_run)
        except irev.IrevError as exc:
            print(exc.message, file=sys.stderr)
            return 1
    if dry_run:
        print(f"Dry run: {summary.documents_added} IReV image(s) look fine. Nothing was stored.")
        return 0
    print(f"IReV test data: {summary.documents_added} image(s) stored, "
          f"{summary.documents_found} already held, {summary.readings_added} reading(s) added, "
          f"{summary.reads_queued} queued for OCR.")
    print("Marked as test data: the comparison screens say so.")
    return 0


def seed_test_election(when: str | None, actor_email: str) -> int:
    """A test election with synthetic data. Local databases only."""
    from datetime import date

    from app.services import test_election_seed as seed

    try:
        seed.refuse_unless_local()
        day = date.fromisoformat(when) if when else None
    except seed.SeedRefused as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError:
        print("Give the date as YYYY-MM-DD.", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        try:
            report = seed.seed(db, when=day, actor_email=actor_email)
        except seed.SeedRefused as exc:
            print(str(exc), file=sys.stderr)
            return 1
    print(f"Test day: {report.day}")
    print(f"Test election: {report.election} ({report.election_id})")
    print(", ".join(f"{k.replace('_', ' ')}: {v} new" for k, v in report.made.items()))
    print(f"Jobs run: {report.jobs_run}")
    print(f"IReV test data: {report.irev}")
    print(f"Agent file for Setup > Agent lists: {report.agents_file}")
    print("Everything is labelled TEST. No PINs were issued and no SMS was sent.")
    return 0


def test_agents_file(path: str | None) -> int:
    """Only the synthetic agent file (no database)."""
    from app.services import test_election_seed as seed

    out = seed.write_agents_file(Path(path) if path else seed.AGENTS_FILE)
    print(f"Wrote {seed.AGENT_COUNT} TEST agents to {out}")
    return 0


def remove_agents(actor_email: str, confirm: bool, deactivate_skipped: bool, release_phones: bool) -> int:
    """Delete every agent (role 'agent' only, never staff) that has no history,
    with their assignments, sessions and one-time codes, in one transaction,
    with one audit entry under the named super admin. Agents with history are
    skipped and listed (--deactivate-skipped deactivates them with the usual
    service; --release-phones also frees their numbers for new agents). A dry
    run unless --confirm."""
    from app.services import agent_removal as service

    with SessionLocal() as db:
        try:
            if release_phones and not deactivate_skipped:
                raise service.AgentRemovalError("--release-phones needs --deactivate-skipped.")
            actor = service.find_actor(db, actor_email)
            p = service.plan(db)
            print(f"Acting as: {actor.full_name} ({actor.email}, super admin)")
            print(f"Agents (role 'agent'): {p.agents:,}")
            print(f"  without history, to delete: {len(p.removable):,}")
            print(f"    with {p.pu_assignments:,} polling-unit assignments, {p.coalition_assignments:,} ward/LGA "
                  f"assignments, {p.sessions:,} sign-in sessions, {p.codes:,} one-time codes")
            print(f"  with history, kept{' and deactivated' if deactivate_skipped else ''}: {len(p.skipped):,}")
            for s in p.skipped:
                what = ", ".join(f"{k} {v:,}" for k, v in sorted(s.history.items()))
                release = f"; number ...{s.phone_last4} to be released" if release_phones and not s.released else ""
                shown = "number already released" if s.released else f"phone ...{s.phone_last4}"
                print(f"    - {s.full_name} ({shown}, {'active' if s.is_active else 'inactive'}): {what}"
                      f"{release}")
            print("Staff (not touched): " + ", ".join(f"{k} {v:,}" for k, v in sorted(p.staff.items())))
            if not confirm:
                db.rollback()
                print("Dry run: nothing was written. Run again with --confirm to do it.")
                return 0
            done = service.remove(db, actor, deactivate_skipped=deactivate_skipped, release_phones=release_phones)
            db.commit()
        except service.AgentRemovalError as exc:
            db.rollback()
            print(f"Not done: {exc.message}", file=sys.stderr)
            return 1
    print(f"Done: removed {done.deleted_agents:,} agents, {done.deleted_pu_assignments:,} polling-unit assignments, "
          f"{done.deleted_coalition_assignments:,} ward/LGA assignments, {done.deleted_sessions:,} sessions, "
          f"{done.deleted_codes:,} codes; kept {len(done.plan.skipped):,} with history"
          + (f", deactivated {len(done.deactivated):,}" if deactivate_skipped else "")
          + (f", released {len(done.released):,} phone numbers" if release_phones else "") + ". Audited agents.removed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-superadmin")
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True)
    load = sub.add_parser("load-election")
    load.add_argument("--file", required=True)
    load.add_argument("--dry-run", action="store_true")
    imp = sub.add_parser("import-pus")
    imp.add_argument("--file", required=True)
    imp.add_argument("--dry-run", action="store_true")
    national = sub.add_parser("import-national", help="National areas from the INEC-based workbook (.xlsx) or its CSV export")
    national.add_argument("--file", required=True)
    national.add_argument("--dry-run", action="store_true")
    national.add_argument("--report-dir", default=None)
    national.add_argument("--batch-size", type=int, default=5000)
    arch = sub.add_parser("archive-election",
                          help="Archive elections (hidden from pickers, no agent forms; nothing deleted)")
    arch.add_argument("--election", action="append", required=True, help="Election id or exact name (repeatable)")
    arch.add_argument("--undo", action="store_true", help="Put archived elections back")
    arch.add_argument("--dry-run", action="store_true")
    cur = sub.add_parser("make-day-current", help="Make an election day current (its first election is the default)")
    cur.add_argument("--day", required=True, help="The day's name, e.g. 'Presidential & National Assembly'")
    cur.add_argument("--dry-run", action="store_true")
    give = sub.add_parser("give-election-state",
                          help="Give an election with no day (an older rehearsal) a state as its area")
    give.add_argument("--election", action="append", required=True, help="Election id or exact name (repeatable)")
    give.add_argument("--state", required=True, help="Two-digit state code (e.g. 31) or name")
    give.add_argument("--dry-run", action="store_true")
    seat = sub.add_parser("create-state-constituency",
                          help="Create a State House of Assembly seat and move wards (SS-LL-WW) into it")
    seat.add_argument("--state", required=True, help="Two-digit state code, e.g. 07")
    seat.add_argument("--name", required=True)
    seat.add_argument("--ward", action="append", required=True, help="Ward code SS-LL-WW; repeat for each ward")
    seat.add_argument("--dry-run", action="store_true")
    seed = sub.add_parser("seed-2027", help="The two 2027 election days and five elections (dry run first)")
    seed.add_argument("--parties-file", default=None, help="An election JSON whose 'parties' list to use")
    seed.add_argument("--dry-run", action="store_true")
    irev_test = sub.add_parser(
        "fetch-irev-test",
        help="Development only: fetch a few wards of a past IReV election as test data (never on staging)")
    irev_test.add_argument("--election", required=True, help="Our election (id) to attach the test documents to")
    irev_test.add_argument("--irev-election", required=True, help="IReV's election id (24 characters)")
    irev_test.add_argument("--lga", default=None, help="IReV LGA code (default: the first)")
    irev_test.add_argument("--max-wards", type=int, default=3)
    irev_load = sub.add_parser("load-irev")
    irev_load.add_argument("--file", required=True)
    irev_load.add_argument("--dry-run", action="store_true")
    tseed = sub.add_parser("seed-test-election",
                           help="A test election with synthetic agents, results and IReV data (LOCAL database only)")
    tseed.add_argument("--date", default=None, help="The test day's date, YYYY-MM-DD (default: today, Lagos)")
    tseed.add_argument("--actor-email", default="staging.check@example.org",
                       help="The admin account the seed acts as (audited)")
    tagents = sub.add_parser("test-agents-file", help="Write the synthetic TEST agent file (80 agents) only")
    tagents.add_argument("--out", default=None, help="Where to write it (default: apps/api/data/)")
    rm = sub.add_parser("remove-agents",
                        help="Delete every agent with no history (dry run unless --confirm); staff are never touched")
    rm.add_argument("--actor-email", required=True, help="The super admin this is done as (audited)")
    rm.add_argument("--confirm", action="store_true", help="Really delete (otherwise only the plan is printed)")
    rm.add_argument("--deactivate-skipped", action="store_true",
                    help="Also deactivate the agents kept for their history (ends their assignments)")
    rm.add_argument("--release-phones", action="store_true",
                    help="Also free the kept agents' phone numbers for new agents (needs --deactivate-skipped)")
    args = parser.parse_args(argv)
    if args.command == "remove-agents":
        return remove_agents(args.actor_email, args.confirm, args.deactivate_skipped, args.release_phones)
    if args.command == "create-superadmin":
        return create_superadmin(args.email, args.name)
    if args.command == "load-election":
        return load_election(args.file, args.dry_run)
    if args.command == "load-irev":
        return load_irev(args.file, args.dry_run)
    if args.command == "fetch-irev-test":
        return fetch_irev_test(args.election, args.irev_election, args.lga, args.max_wards)
    if args.command == "import-pus":
        return import_pus(args.file, args.dry_run)
    if args.command == "seed-2027":
        return seed_2027(args.parties_file, args.dry_run)
    if args.command == "archive-election":
        return archive_elections(args.election, args.undo, args.dry_run)
    if args.command == "make-day-current":
        return make_day_current(args.day, args.dry_run)
    if args.command == "give-election-state":
        return give_election_state(args.election, args.state, args.dry_run)
    if args.command == "import-national":
        return import_national(args.file, args.dry_run, args.report_dir, args.batch_size)
    if args.command == "seed-test-election":
        return seed_test_election(args.date, args.actor_email)
    if args.command == "test-agents-file":
        return test_agents_file(args.out)
    if args.command == "create-state-constituency":
        return create_state_constituency(args.state, args.name, args.ward, args.dry_run)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
