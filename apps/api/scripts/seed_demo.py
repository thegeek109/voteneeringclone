"""Fill the local demo database with fake TEST data for a live demo.

Demo database ONLY: refuses to run unless DATABASE_URL points at the local
Docker container's ballot_demo database (127.0.0.1:55432/ballot_demo).

Creates about 60 TEST polling units in three TEST LGAs, made-up agents
(numbers in the +234 700 000 xxxx block, never a real list), check-ins at
mixed times, and results through the real services: photo registered,
stored and confirmed, then the result (version 1); one correction (version 2).
Figures add up except on the few results seeded to be flagged.

Run from apps/api with the demo environment loaded:
    uv run python scripts/seed_demo.py
It then runs the photo and re-check jobs itself, with a fake OCR that reads
back what each agent sent (two photos are misread on purpose). Then:
    uv run python scripts/seed_demo.py --review
which marks some results Checked and two Rejected, standing in for the
review screens that are not built yet (recorded in the audit log).

Running it again changes nothing that already exists.
"""

from __future__ import annotations

import argparse
import hashlib
import random
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.auth import User, UserRole  # noqa: E402
from app.models.results import Result, ResultStatus, ResultVersion  # noqa: E402
from app.services import agents as agent_service  # noqa: E402
from app.services import audit  # noqa: E402
from app.services import checkins as checkin_service  # noqa: E402
from app.services import photos as photo_service  # noqa: E402
from app.services import results as result_service  # noqa: E402
from app.services.checkins import Arrival, StatusTap  # noqa: E402
from app.services.ec8a import OTHERS_CODE  # noqa: E402
from app.services.elections import current_election  # noqa: E402
from app.services.ocr import FakeOcrProvider  # noqa: E402
from app.services.photo_jobs import JobContext  # noqa: E402
from app.services.pu_import import import_polling_units  # noqa: E402
from app.services.storage import get_storage  # noqa: E402
from app.worker import Worker  # noqa: E402

DEMO_DB = "127.0.0.1:55432/ballot_demo"
LAGOS = timezone(timedelta(hours=1))
SAMPLE_JPEG = Path(__file__).resolve().parents[1] / "tests" / "sample-data" / "tiny-sheet.jpg"
# Fixed namespace so ids (and idempotency keys) are the same on every run.
NS = uuid.UUID("5b0d6e3a-3f7e-4d6a-9c51-0d3e3a1f7c11")

LGAS = [
    ("95", "TEST LGA Hilltop", ["TEST Ward Rock", "TEST Ward Market", "TEST Ward Station", "TEST Ward Lake"]),
    ("96", "TEST LGA Riverside", ["TEST Ward Bridge", "TEST Ward Ferry", "TEST Ward Mill"]),
    ("97", "TEST LGA Plains", ["TEST Ward East", "TEST Ward West", "TEST Ward Central", "TEST Ward Farm"]),
]
PLACES = ["Primary School", "Town Hall", "Health Centre", "Market Square", "Community School", "Church Hall"]
FIRST = ["Danjuma", "Grace", "Pam", "Hauwa", "Joseph", "Dalyop", "Aisha", "Umar", "Rahila", "Yusuf", "Nanpon", "Ruth"]
SHARES = {"PDP": 0.44, "APC": 0.33, "ADC": 0.08, "LP": 0.07, "NDC": 0.03, "OTHERS": 0.05}


def key(*parts: object) -> uuid.UUID:
    return uuid.uuid5(NS, "/".join(str(p) for p in parts))


def refuse_unless_demo() -> None:
    if DEMO_DB not in settings.database_url:
        sys.exit("Refusing: this script only runs on the local demo database (ballot_demo).")


def polling_units() -> list[dict]:
    rows = []
    rnd = random.Random(7)
    for li, (lga_code, lga_name, wards) in enumerate(LGAS):
        for wi, ward in enumerate(wards):
            for pi in range(5):
                rows.append({
                    "lga_code": lga_code, "lga_name": lga_name, "ward_code": f"{wi + 1:02d}", "ward_name": ward,
                    "pu_code": f"031-{lga_code}-{wi + 1:02d}-{pi + 1:03d}",
                    "pu_name": f"TEST {PLACES[(wi + pi) % len(PLACES)]}, {ward.removeprefix('TEST Ward ')} {chr(65 + pi)}",
                    "registered": rnd.randrange(350, 950, 5),
                    "lat": round(9.85 + li * 0.08 + wi * 0.01 + pi * 0.002, 5),
                    "lon": round(8.85 + li * 0.06 + wi * 0.01 + pi * 0.002, 5),
                })
    return rows


def csv_bytes(rows: list[dict]) -> bytes:
    lines = ["lga_code,lga_name,ward_code,ward_name,pu_code,pu_name,registered_voters,latitude,longitude"]
    for r in rows:
        lines.append(",".join([r["lga_code"], r["lga_name"], r["ward_code"], r["ward_name"], r["pu_code"],
                               f'"{r["pu_name"]}"', str(r["registered"]), str(r["lat"]), str(r["lon"])]))
    return ("\n".join(lines) + "\n").encode()


def figures(registered: int, rnd: random.Random, *, broken: bool) -> tuple[dict, dict]:
    target = int(registered * rnd.uniform(0.38, 0.68))
    rejected, spoiled = rnd.randint(2, 9), rnd.randint(0, 5)
    parties = {code: int(target * share * rnd.uniform(0.8, 1.2)) for code, share in SHARES.items()}
    valid = sum(parties.values())
    # The sheet's rules: used = spoiled + rejected + valid; issued = used + unused; used <= accredited <= register.
    used = spoiled + rejected + valid
    accredited = min(registered, used + rnd.randint(0, 8))
    issued = registered
    fields = {"registered": registered, "accredited": accredited, "issued": issued, "unused": issued - used,
              "spoiled": spoiled, "rejected": rejected, "valid": valid, "used": used}
    if broken:
        fields["valid"] = valid + 15  # party figures no longer add up: flagged for a person
    return fields, parties


def unique_jpeg(label: str, index: int) -> bytes:
    """The sample sheet with a comment segment, so every PU's photo has its own SHA-256."""
    data = SAMPLE_JPEG.read_bytes()
    text = f"TEST demo photo {label}#{index}".encode()
    return data[:2] + b"\xff\xfe" + (len(text) + 2).to_bytes(2, "big") + text + data[2:]


# What each agent sent, so the seed's OCR can read the same figures back.
SENT: dict[str, tuple[dict, dict]] = {}
# Polling units whose photo the seed's OCR misreads (APC +3): flagged for a person, as OCR is meant to do.
MISREAD = {12, 31}


class SeedOcr:
    """Fake OCR for the seed: reads back what the agent sent for the photo's
    polling unit (named in the photo's comment). Untracked parties: the first
    on the ballot carries the "All other parties" figure."""

    model = "fake-seed"
    model_version = "1"

    def read(self, image: bytes, *, ballot):
        m = re.search(rb"TEST demo photo (\S+?)#(\d+)", image)
        if m is None or m.group(1).decode() not in SENT:
            return FakeOcrProvider().read(image, ballot=ballot)
        code, index = m.group(1).decode(), int(m.group(2))
        fields, parties = SENT[code]
        read_parties: dict[str, int] = {}
        first_other = True
        for party in ballot:
            if party in parties and party != OTHERS_CODE:
                read_parties[party] = parties[party]
            else:
                read_parties[party] = parties.get(OTHERS_CODE, 0) if first_other else 0
                first_other = False
        if index in MISREAD:
            read_parties["APC"] = read_parties.get("APC", 0) + 3
        return FakeOcrProvider({"fields": fields, "parties": read_parties}).read(image, ballot=ballot)


def seed() -> None:
    rnd = random.Random(2027)
    storage = get_storage()
    with SessionLocal() as db:
        election = current_election(db)
        if election is None:
            sys.exit("No current election. Load one first (app.cli load-election).")
        admin = db.scalar(select(User).where(User.role == UserRole.SUPER_ADMIN).order_by(User.created_at))
        if admin is None:
            sys.exit("Create a super admin first.")
        rows = polling_units()
        res = import_polling_units(db, csv_bytes(rows), actor_id=admin.id, dry_run=False, filename="seed-demo.csv")
        db.commit()
        print(f"polling units: {res.created} created, {res.unchanged + res.updated} already there")

        day = datetime.fromisoformat(f"{election.election_date.isoformat()}T00:00:00").replace(tzinfo=LAGOS)
        made = {"agents": 0, "checkins": 0, "results": 0, "corrections": 0}
        for i, r in enumerate(rows):
            if i % 11 == 10:
                continue  # about one PU in eleven has no agent
            pu = agent_service.find_pu(db, r["pu_code"])
            phone = f"+234700000{i + 1:04d}"
            agent = db.scalar(select(User).where(User.phone == phone))
            if agent is None:
                agent = agent_service.create_agent(
                    db, full_name=f"TEST {FIRST[i % len(FIRST)]} {chr(65 + i % 26)}.", phone=phone, actor_id=admin.id)
                agent_service.assign(db, agent, pu, actor_id=admin.id)
                db.commit()
                made["agents"] += 1

            # Check-in: most on time, some late, some not yet.
            if i % 7 != 3:
                minutes = rnd.randint(390, 520) if i % 9 else rnd.randint(560, 640)  # 06:30–08:40, or late 09:20–10:40
                at = day + timedelta(minutes=minutes)
                near = i % 13 != 5
                _, created = checkin_service.check_in(
                    db, agent, election,
                    Arrival(idempotency_key=key("checkin", r["pu_code"]), pu_code=r["pu_code"], client_at=at,
                            latitude=r["lat"] + (0.0002 if near else 0.02), longitude=r["lon"],
                            gps_accuracy_m=12.0),
                    ip=None, now=at + timedelta(seconds=20))
                made["checkins"] += created
                for n, kind in enumerate(checkin_service.StatusKind):
                    tap_at = at + timedelta(minutes=25 + 10 * n)
                    checkin_service.status_tap(
                        db, agent, election,
                        StatusTap(idempotency_key=key("tap", r["pu_code"], kind.value), pu_code=r["pu_code"],
                                  kind=kind, client_at=tap_at),
                        ip=None, now=tap_at + timedelta(seconds=20))

            # Result: about four in five PUs with an agent.
            if i % 5 == 4:
                continue
            existing = db.scalar(select(Result).where(Result.election_id == election.id,
                                                      Result.polling_unit_id == pu.id))
            if existing is not None:
                continue
            now = datetime.now(timezone.utc)
            data = unique_jpeg(r["pu_code"], i)
            reg = photo_service.register_photo(
                db, agent, election,
                photo_service.PhotoRegistration(
                    client_id=key("photo", r["pu_code"]), pu_code=r["pu_code"],
                    sha256=hashlib.sha256(data).hexdigest(), size=len(data), content_type="image/jpeg",
                    captured_at=now - timedelta(seconds=40), latitude=r["lat"], longitude=r["lon"],
                    gps_accuracy_m=10.0),
                storage, ip=None)
            db.commit()
            if reg.upload is not None:
                token = parse_qs(urlparse(reg.upload.url).query)["token"][0]
                storage.accept_upload(storage.verify(token, "put"), "image/jpeg", data)
                photo_service.confirm_uploaded(db, agent, reg.photo.id, storage, ip=None)
                db.commit()
            fields, parties = figures(r["registered"], rnd, broken=(i % 9 == 2))
            sub = result_service.Submission(
                idempotency_key=key("result", r["pu_code"]), fields=fields, parties=parties,
                submitted_at=now - timedelta(seconds=10), pu_code=r["pu_code"], sn=f"{4100000 + i:07d}",
                photo_id=reg.photo.id)
            done = result_service.submit(db, agent, election, sub, ip=None)
            SENT[r["pu_code"]] = (fields, parties)
            made["results"] += 1
            if i == 6:  # one correction: the agent misread APC
                parties2 = dict(parties)
                parties2["APC"] += 6
                fields2 = dict(fields, valid=fields["valid"] + 6, used=fields["used"] + 6,
                               accredited=min(fields["registered"], max(fields["accredited"], fields["used"] + 6)),
                               unused=fields["unused"] - 6)
                result_service.correct(
                    db, agent, election, done.version.result_id,
                    result_service.Submission(
                        idempotency_key=key("correction", r["pu_code"]), fields=fields2, parties=parties2,
                        submitted_at=now, sn=sub.sn, photo_id=reg.photo.id,
                        reason="TEST: APC figure misread, corrected from the sheet."),
                    ip=None)
                SENT[r["pu_code"]] = (fields2, parties2)
                made["corrections"] += 1
        print(", ".join(f"{k}: {v} new" for k, v in made.items()))
    # Verify the photos, read them, re-check the results: the real job handlers.
    ran = Worker(context=JobContext(storage=storage, ocr=SeedOcr())).drain()
    print(f"jobs run: {ran}")


def review() -> None:
    """Stand in for reviewers: some results Checked, two Rejected (audited)."""
    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.role == UserRole.SUPER_ADMIN).order_by(User.created_at))
        latest = db.scalars(
            select(ResultVersion).join(Result, Result.current_version_id == ResultVersion.id)
            .where(ResultVersion.reviewed_at.is_(None), ResultVersion.status == ResultStatus.AWAITING_CHECK)
            .order_by(ResultVersion.received_at)
        ).all()
        if not latest:
            print("nothing awaiting check to review")
            return
        now = datetime.now(timezone.utc)
        changed = {"checked": 0, "rejected": 0}
        for n, v in enumerate(latest):
            if n % 2:
                continue  # leave about half awaiting check
            status = ResultStatus.REJECTED if changed["rejected"] < 2 and n % 10 == 4 else ResultStatus.CHECKED
            v.status, v.reviewed_by_id, v.reviewed_at = status, admin.id, now
            audit.record(db, "result.review.seed", actor_id=admin.id, entity_type="result_version",
                         entity_id=v.id, details={"status": status.value, "note": "TEST demo seed review"})
            changed[status.value] += 1
        db.commit()
        print(f"reviewed: {changed['checked']} checked, {changed['rejected']} rejected")


def main() -> None:
    refuse_unless_demo()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--review", action="store_true", help="mark some results Checked or Rejected")
    args = parser.parse_args()
    review() if args.review else seed()


if __name__ == "__main__":
    main()
