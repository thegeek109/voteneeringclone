"""The public live results site (spec 8.20; app/services/live_site.py).

Public, read-only, no sign-in and no cookies: ``GET /live/index`` and
``GET /live/pages/{date}/{type}[/{rest}]``. They read only the snapshot the
``live.build`` job writes, never the results or IReV tables, with a short
public ``no-cache`` (checked with an ETag every time) and a simple rate
limit per address. Answered from memory (see live_site), so a crowd of
visitors never takes the room's threads or database connections.

The room's switch: ``PUT /elections/{id}/live`` (super admins only, audited).
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_db, require_super_admin
from app.models.auth import User
from app.models.election import Election
from app.services import live_site

router = APIRouter(tags=["Live site"])

# Public, but asked again every time: a browser or proxy may keep a copy and
# check it with the ETag (a 304 is cheap), so an election switched off
# disappears the moment a page is loaded or reloaded.
PUBLIC_CACHE = "public, no-cache"
TOO_MANY = b'{"detail":"Too many requests. Wait a minute and try again."}'


def _public(request: Request, answer: tuple[int, bytes, str]) -> Response:
    status_code, body, tag = answer
    etag = f'"{tag}"'
    headers = {"Cache-Control": PUBLIC_CACHE, "ETag": etag, "X-Robots-Tag": "noindex"}
    if status_code == 200 and etag in [t.strip() for t in request.headers.get("if-none-match", "").split(",")]:
        return Response(status_code=304, headers=headers)
    return Response(content=body, status_code=status_code, media_type="application/json", headers=headers)


def _limited(request: Request) -> Response | None:
    if live_site.rate_limit.allow(client_ip(request)):
        return None
    return Response(content=TOO_MANY, status_code=429, media_type="application/json",
                    headers={"Retry-After": "60", "Cache-Control": "no-store"})


# Async on purpose: answered from memory on the event loop, never from the
# thread pool and database connections the room's requests use.


@router.get("/live/index")
async def live_index(request: Request) -> Response:
    """The days on the site and their elections (published or not), and the
    link the site opens on (None: nothing is published)."""
    return _limited(request) or _public(request, await live_site.index_answer())


@router.get("/live/pages/{day}/{type_slug}")
async def live_election(day: str, type_slug: str, request: Request) -> Response:
    """The election's page for the whole country."""
    return _limited(request) or _public(request, await live_site.page_answer(day, type_slug, "nigeria"))


@router.get("/live/pages/{day}/{type_slug}/{rest:path}")
async def live_area(day: str, type_slug: str, rest: str, request: Request) -> Response:
    """An area ("state/31", "lga/31-12", "ward/31-12-02", ...) or a polling
    unit ("pu/31-12-02-006")."""
    return _limited(request) or _public(request, await live_site.page_answer(day, type_slug, rest))


class PublishIn(BaseModel):
    published: bool


class LiveStateOut(BaseModel):
    election_id: uuid.UUID
    published: bool
    published_at: datetime | None
    link: str | None
    status: str
    changed: bool


@router.put("/elections/{election_id}/live", response_model=LiveStateOut)
def set_live(election_id: uuid.UUID, body: PublishIn, request: Request,
             user: User = Depends(require_super_admin), db: Session = Depends(get_db)) -> LiveStateOut:
    """Publish the election on the live site, or take it off (super admins
    only, audited). A TEST election is refused."""
    election = db.get(Election, election_id)
    if election is None:
        raise HTTPException(404, "Election not found.")
    try:
        changed = live_site.set_published(db, user, election, body.published, ip=client_ip(request))
    except live_site.LiveError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message) from exc
    db.commit()
    live_site.clear_cache()
    db.refresh(election)
    published = election.live_published_at is not None
    return LiveStateOut(election_id=election.id, published=published, published_at=election.live_published_at,
                        link=live_site.election_slug(election) if published else None,
                        status=live_site.live_status(election, election.id in live_site.is_prepared(db, [election.id])),
                        changed=changed)
