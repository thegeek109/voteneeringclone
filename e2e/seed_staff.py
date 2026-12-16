"""Staff accounts for the walk's room phase: admin, coordinator (Mikang LGA)
and legal, each with a password and no MFA yet (the walk sets MFA up on the
sign-in screen). Adding accounts on the Staff screen itself is not part of
the walk; this stands in for it.

Refuses to run unless DATABASE_URL is the walk's own local database.
Adds the sign-ins to <work>/accounts.json (local only).
Run: python seed_staff.py <work dir>   (from apps/api, DATABASE_URL = owner)
"""
import json
import secrets
import sys
from pathlib import Path

sys.path.insert(0, ".")

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402

if "127.0.0.1:55436/e2e" not in settings.database_url:
    sys.exit("Refusing: the walk's local database only (127.0.0.1:55436/e2e).")

from app.db.session import SessionLocal  # noqa: E402
from app.models.auth import User, UserRole  # noqa: E402
from app.models.geography import LGA  # noqa: E402
from app.services import users  # noqa: E402

WORK = Path(sys.argv[1])

STAFF = (
    ("admin", UserRole.ADMIN, "TEST Walk Admin", "walk.admin@example.org", None),
    ("coord", UserRole.COORDINATOR, "TEST Walk Coordinator Mikang", "walk.coord@example.org", "MIKANG"),
    ("legal", UserRole.LEGAL, "TEST Walk Legal", "walk.legal@example.org", None),
)


def main() -> None:
    acc_file = WORK / "accounts.json"
    acc = json.loads(acc_file.read_text()) if acc_file.exists() else {}
    with SessionLocal() as db:
        for key, role, name, email, lga_name in STAFF:
            if db.scalar(select(User.id).where(User.email == email)):
                continue
            lga = db.scalar(select(LGA).where(LGA.name.ilike(lga_name))) if lga_name else None
            password = "Walk-" + secrets.token_urlsafe(18)
            users.create_staff(db, role=role, full_name=name, email=email, password=password,
                               scope_lga_id=lga.id if lga else None, actor_id=None)
            acc[key] = {"email": email, "password": password}
        db.commit()
    acc_file.write_text(json.dumps(acc, indent=2))
    print("staff accounts ready (admin, coordinator Mikang, legal)")


main()
