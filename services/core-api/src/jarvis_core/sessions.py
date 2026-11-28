"""Browser sessions: opaque HttpOnly cookie + per-session CSRF token.

The dashboard exchanges a bearer token for a session once; the token is never kept in
page-accessible storage afterwards. Sessions live in process memory by design: a restart
logs everyone out, and nothing sensitive is written to disk. Session ids are stored only as
SHA-256 digests so a memory dump does not reveal usable cookies.
"""
import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass

SESSION_COOKIE = "jarvis_session"
CSRF_HEADER = "x-csrf-token"
MAX_SESSIONS = 50


@dataclass
class Session:
    principal: str
    is_admin: bool
    csrf_token: str
    created: float
    last_seen: float


class SessionStore:
    def __init__(self, idle_seconds: int, absolute_seconds: int) -> None:
        self.idle_seconds = idle_seconds
        self.absolute_seconds = absolute_seconds
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(session_id: str) -> str:
        return hashlib.sha256(session_id.encode()).hexdigest()

    def create(self, principal: str, is_admin: bool) -> tuple[str, Session]:
        now = time.monotonic()
        session_id = secrets.token_urlsafe(32)
        session = Session(principal, is_admin, secrets.token_urlsafe(32), now, now)
        with self._lock:
            self._expire(now)
            while len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions, key=lambda k: self._sessions[k].last_seen)
                del self._sessions[oldest]
            self._sessions[self._key(session_id)] = session
        return session_id, session

    def _expire(self, now: float) -> None:
        for key in [
            k for k, s in self._sessions.items()
            if now - s.last_seen > self.idle_seconds or now - s.created > self.absolute_seconds
        ]:
            del self._sessions[key]

    def lookup(self, session_id: str) -> Session | None:
        now = time.monotonic()
        with self._lock:
            self._expire(now)
            session = self._sessions.get(self._key(session_id))
            if session is not None:
                session.last_seen = now
            return session

    def destroy(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(self._key(session_id), None) is not None

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()

    @staticmethod
    def csrf_valid(session: Session, supplied: str | None) -> bool:
        if not supplied:
            return False
        return hmac.compare_digest(supplied.encode(), session.csrf_token.encode())
