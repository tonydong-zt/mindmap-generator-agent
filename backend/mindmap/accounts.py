from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from sqlite3 import connect
from threading import BoundedSemaphore
from time import time

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException
from pydantic import BaseModel, Field, SecretStr

SESSION_COOKIE = "mindmap_session"
SESSION_AGE = 7 * 24 * 60 * 60
PLAYBACK_AGE = 2 * 60 * 60


@dataclass(frozen=True)
class Playback:
    account_id: str
    deck_id: str
    session_hash: str
    created_at: int


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[A-Za-z0-9_]{3,32}$")
    password: SecretStr = Field(min_length=12, max_length=128)


def token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


class Accounts:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "accounts.db"
        self.hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
        self.hash_slots = BoundedSemaphore(2)
        self.dummy_hash = self.hasher.hash(token_urlsafe(32))
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    password_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires_at);
                CREATE TABLE IF NOT EXISTS ppt_playbacks (
                    ticket TEXT PRIMARY KEY,
                    session_hash TEXT NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
                    deck_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ppt_playback_created ON ppt_playbacks(created_at);
            """)

    @contextmanager
    def connection(self):
        with closing(connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    @contextmanager
    def password_slot(self):
        if not self.hash_slots.acquire(blocking=False):
            raise HTTPException(429, "请求过多，请稍后重试")
        try:
            yield
        finally:
            self.hash_slots.release()

    def authenticate(self, credentials: Credentials, *, register: bool, previous: str) -> tuple[str, str]:
        username = credentials.username
        password = credentials.password.get_secret_value()
        with self.password_slot():
            if register:
                account_id = token_urlsafe(18)
                encoded = self.hasher.hash(password)
            else:
                with self.connection() as db:
                    row = db.execute("SELECT id, username, password_hash FROM accounts WHERE username = ?",
                                     (username,)).fetchone()
                try:
                    self.hasher.verify(row[2] if row else self.dummy_hash, password)
                except VerifyMismatchError:
                    raise HTTPException(401, "账号名或密码错误") from None
                if not row:
                    raise HTTPException(401, "账号名或密码错误")
                account_id, username, _ = row

        token = token_urlsafe(32)
        issued = int(time())
        with self.connection() as db:
            if register:
                inserted = db.execute(
                    "INSERT INTO accounts VALUES (?, ?, ?) ON CONFLICT(username) DO NOTHING",
                    (account_id, username, encoded),
                )
                if inserted.rowcount == 0:
                    raise HTTPException(409, "账号名已存在")
            db.execute("DELETE FROM sessions WHERE expires_at <= ? OR token_hash = ?", (issued, token_hash(previous)))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), account_id, issued + SESSION_AGE))
        return username, token

    def current(self, token: str) -> tuple[str, str] | None:
        if len(token) != 43:
            return None
        with self.connection() as db:
            return db.execute("""
                SELECT accounts.id, accounts.username
                FROM sessions JOIN accounts ON sessions.account_id = accounts.id
                WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """, (token_hash(token), int(time()))).fetchone()

    def logout(self, token: str) -> None:
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def start_playback(self, session: str, deck_id: str) -> str | None:
        ticket = token_urlsafe(24)
        issued = int(time())
        with self.connection() as db:
            db.execute("DELETE FROM ppt_playbacks WHERE created_at <= ?", (issued - PLAYBACK_AGE,))
            result = db.execute("""
                INSERT INTO ppt_playbacks (ticket, session_hash, deck_id, created_at)
                SELECT ?, token_hash, ?, ? FROM sessions WHERE token_hash = ? AND expires_at > ?
            """, (ticket, deck_id, issued, token_hash(session), issued))
            return ticket if result.rowcount else None

    def playback(self, ticket: str) -> Playback | None:
        if len(ticket) != 32:
            return None
        now = int(time())
        with self.connection() as db:
            row = db.execute("""
                SELECT sessions.account_id, ppt_playbacks.deck_id, sessions.token_hash, ppt_playbacks.created_at
                FROM ppt_playbacks JOIN sessions ON ppt_playbacks.session_hash = sessions.token_hash
                WHERE ticket = ? AND created_at > ? AND sessions.expires_at > ?
            """, (ticket, now - PLAYBACK_AGE, now)).fetchone()
            return Playback(*row) if row else None
