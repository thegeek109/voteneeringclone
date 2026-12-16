import ipaddress
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import token_digest
from app.db.session import SessionLocal
from app.models.auth import AuthSession, User, UserRole


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _trusted_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    return [
        ipaddress.ip_network(part.strip(), strict=False)
        for part in settings.trusted_proxies.split(",")
        if part.strip()
    ]


def _ip(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address, with an IPv4-mapped IPv6 one ("::ffff:10.0.0.5", what a
    dual-stack socket reports for IPv4 callers) turned back into IPv4."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_trusted(address: str, networks) -> bool:
    ip = _ip(address)
    return ip is not None and any(ip in network for network in networks)


def client_ip(request: Request) -> str | None:
    """The caller's address for the audit log.

    Headers are only believed when the request comes from one of our own
    proxies (TRUSTED_PROXIES). Then CLIENT_IP_HEADER (e.g. X-Real-IP, which
    Railway's edge sets) wins if it holds one address; otherwise the
    right-most X-Forwarded-For address that is not one of ours is the
    client. Anyone else could write anything there.
    """
    peer = request.client.host if request.client else None
    if peer is None:
        return None
    peer_ip = _ip(peer)
    peer = str(peer_ip) if peer_ip is not None else peer
    networks = _trusted_networks()
    if not _is_trusted(peer, networks):
        return peer
    if settings.client_ip_header:
        # Set by our edge, which replaces whatever the caller wrote there.
        values = request.headers.getlist(settings.client_ip_header)
        if len(values) == 1:
            ip = _ip(values[0])
            if ip is not None:
                return str(ip)
    forwarded = [
        part.strip()
        for header in request.headers.getlist("x-forwarded-for")
        for part in header.split(",")
        if part.strip()
    ]
    for address in reversed(forwarded):
        if not _is_trusted(address, networks):
            ip = _ip(address)
            return str(ip) if ip is not None else peer
    return peer


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def load_session(request: Request, db: Session) -> AuthSession | None:
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    auth = db.scalar(
        select(AuthSession).where(AuthSession.token_hash == token_digest(token))
    )
    now = utcnow()
    if (
        auth is None
        or auth.revoked_at is not None
        or auth.expires_at <= now
        or not auth.user.is_active
    ):
        return None
    if not auth.is_mfa_pending and auth.user.role == UserRole.AGENT:
        _slide(db, auth, now)
    return auth


def _slide(db: Session, auth: AuthSession, now: datetime) -> None:
    """An agent who keeps using the app stays signed in: once less than half
    the session is left, it is extended to agent_session_days from now, but
    never past agent_session_max_days after sign-in."""
    full = timedelta(days=settings.agent_session_days)
    if auth.expires_at - now >= full / 2:
        return
    new_expiry = min(now + full, auth.created_at + timedelta(days=settings.agent_session_max_days))
    if new_expiry > auth.expires_at:
        auth.expires_at = new_expiry
        db.commit()


def pending_mfa_session(
    request: Request, db: Session = Depends(get_db)
) -> AuthSession:
    """A staff session that has passed the password step but not MFA yet."""
    auth = load_session(request, db)
    if auth is None or not auth.is_mfa_pending:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Your sign-in has expired. Enter your email and password again.",
        )
    return auth


def current_session(
    request: Request, db: Session = Depends(get_db)
) -> AuthSession:
    auth = load_session(request, db)
    if auth is None or auth.is_mfa_pending:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in.")
    return auth


def current_user(auth: AuthSession = Depends(current_session)) -> User:
    return auth.user


def require_agent(user: User = Depends(current_user)) -> User:
    if user.role != UserRole.AGENT:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Agents only.")
    return user


PU_AGENTS_ONLY = ("This is for polling-unit agents. You are a coalition agent: send the collation sheet "
                  "from your home screen.")
COALITION_ONLY = "This is for ward and local government coalition agents."


def require_pu_agent(user: User = Depends(require_agent)) -> User:
    """A polling-unit agent (EC8A). Coalition agents never use these routes."""
    if (user.agent_type or "polling_unit") != "polling_unit":
        raise HTTPException(status.HTTP_403_FORBIDDEN, PU_AGENTS_ONLY)
    return user


def require_coalition_agent(user: User = Depends(require_agent)) -> User:
    """A ward or local government coalition agent (EC8B / EC8C)."""
    if user.agent_type not in ("ward", "lga"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, COALITION_ONLY)
    return user


def require_staff(user: User = Depends(current_user)) -> User:
    if not user.is_staff:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed.")
    return user


def require_room(user: User = Depends(current_user)) -> User:
    """Staff or the legal team. Only for what the legal team may see: the
    election list, the INEC comparison, escalations and evidence."""
    if not (user.is_staff or user.is_legal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed.")
    return user


def require_executive(user: User = Depends(current_user)) -> User:
    """Party leaders: the executive dashboard only (spec 8.24)."""
    if user.role != UserRole.EXECUTIVE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed.")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only.")
    return user


def require_super_admin(user: User = Depends(current_user)) -> User:
    if user.role != UserRole.SUPER_ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Super admins only.")
    return user


def not_found(what: str = "Not found.") -> HTTPException:
    # Out-of-scope objects are reported as missing, never as forbidden, so a
    # coordinator cannot learn what exists outside their area.
    return HTTPException(status.HTTP_404_NOT_FOUND, what)
