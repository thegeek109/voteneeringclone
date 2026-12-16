"""Base data for the end-to-end walk: only what exists before a super admin
opens the room on election week. Everything else (the TEST day, its election
and areas, the agent list, PINs, staff accounts) the walk does through the
room's own screens.

- A small map: Plateau (Mikang: 3 wards x 3 polling units; Jos North: 2 wards
  x 2 polling units) and one Kogi polling unit, so "limited to Plateau" can be
  checked. Loaded through the national import, as for the real map.
- The two 2027 election days (seed-2027), as on staging.
- One super admin with a password (no MFA yet: the walk sets it up on the
  sign-in screen, as a new super admin would).

Refuses to run unless DATABASE_URL is the walk's own local database.
Writes the super admin's sign-in to <work>/accounts.json (local only).
Run: python seed_base.py <work dir>   (from apps/api, DATABASE_URL = owner)
"""
import json
import secrets
import sys
from pathlib import Path

sys.path.insert(0, ".")

from openpyxl import Workbook  # noqa: E402

from app.core.config import settings  # noqa: E402

if "127.0.0.1:55436/e2e" not in settings.database_url:
    sys.exit("Refusing: the walk's local database only (127.0.0.1:55436/e2e).")

from app.db.session import SessionLocal  # noqa: E402
from app.models.auth import UserRole  # noqa: E402
from app.services import election_days as days, national_import as ni, users  # noqa: E402

WORK = Path(sys.argv[1])
SAMPLE = json.loads(Path("tests/sample-data/test-election.json").read_text("utf-8"))
PARTIES = [(p["code"], p["name"]) for p in SAMPLE["parties"]]

ROWS = []
for ward_code, ward in (("01", "GARKAWA NORTH"), ("02", "GARKAWA CENTRAL"), ("03", "BWAI")):
    for n in range(1, 4):
        ROWS.append(["PLATEAU", "PLATEAU SOUTH", "MIKANG/QUA'AN PAN/SHENDAM", "MIKANG", "MIKANG", ward,
                     f"{ward} PRI. SCH. {n}", f"31-12-{ward_code}-00{n}", "NORTH CENTRAL"])
for ward_code, ward in (("01", "JENTA ADAMU"), ("02", "ALI KAZAURE")):
    for n in range(1, 3):
        ROWS.append(["PLATEAU", "PLATEAU NORTH", "JOS NORTH/BASSA", "JOS NORTH NORTH-CENTRAL", "JOS NORTH", ward,
                     f"{ward} HALL {n}", f"31-05-{ward_code}-00{n}", "NORTH CENTRAL"])
ROWS.append(["KOGI", "KOGI EAST", "IDAH/IGALAMELA-ODOLU/IBAJI/OFU", "IDAH", "IDAH", "ICHALA", "ICHALA HALL",
             "22-10-01-001", "NORTH CENTRAL"])


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = ni.SHEET
    ws.append(list(ni.COLUMNS))
    for r in ROWS:
        ws.append(r)
    geo = WORK / "geo.xlsx"
    wb.save(geo)
    password = "Walk-" + secrets.token_urlsafe(18)
    with SessionLocal() as db:
        rows, _ = ni.read_workbook(geo)
        ni.import_national(db, ni.plan_rows(rows), dry_run=False, progress=lambda m: None)
        days.seed_2027(db, PARTIES, dry_run=False)
        db.commit()
        users.create_staff(db, role=UserRole.SUPER_ADMIN, full_name="TEST Walk Super Admin",
                           email="walk.super@example.org", password=password, actor_id=None)
        db.commit()
    # A camera-sized JPEG standing in for the EC8A photo (the fake OCR reads the sample sheet).
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (3000, 4000), "white")
    draw = ImageDraw.Draw(img)
    for y in range(200, 3800, 120):
        draw.line([(150, y), (2850, y)], fill=(40, 40, 40), width=4)
    draw.text((200, 100), "FORM EC8A (walk test sheet)", fill="black")
    img.save(WORK / "sheet.jpg", "JPEG", quality=88)
    (WORK / "accounts.json").write_text(json.dumps({"super": {"email": "walk.super@example.org",
                                                              "password": password}}))
    print("base data ready (map, 2027 days, one super admin)")


main()
