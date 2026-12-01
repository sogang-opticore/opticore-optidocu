"""Single-use web login tickets issued to the Linux user on a Unix-domain socket.

This module is also the host-side broker. Keep it runnable with the system Python
and the standard library; the API opens the same private SQLite directory.
"""
import argparse
from contextlib import closing
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import sqlite3
import stat
import struct
import sys
import time

TICKET_TTL = 60
SESSION_TTL = 4 * 60 * 60
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
_CREDENTIALS = struct.Struct('iII')  # Linux struct ucred: pid, euid, egid


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode('ascii')).digest()


def _owned_directory(path: Path, forbidden_mode: int) -> None:
    props = path.lstat()
    if (not stat.S_ISDIR(props.st_mode) or props.st_uid != os.geteuid()
            or props.st_mode & forbidden_mode):
        raise PermissionError(f'Insecure directory permissions or owner: {path}')


class SessionStore:
    """The database holds digests; neither tickets nor sessions are recoverable from it."""

    def __init__(self, database: str | Path):
        self.path = Path(database)
        _owned_directory(self.path.parent, 0o077)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            props = os.fstat(fd)
            if (not stat.S_ISREG(props.st_mode) or props.st_uid != os.geteuid()
                    or props.st_mode & 0o077):
                raise PermissionError(f'Insecure database permissions or owner: {self.path}')
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ssh_grants (
                    digest BLOB PRIMARY KEY NOT NULL, kind TEXT NOT NULL,
                    actor TEXT NOT NULL, expires INTEGER NOT NULL, lease TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ssh_grants_expiry ON ssh_grants(expires);
                CREATE INDEX IF NOT EXISTS ssh_grants_actor ON ssh_grants(actor, kind, expires);
            """)

    def _lease_path(self, lease: str) -> Path:
        return self.path.parent / ('ssh-lease-' + lease)

    def _alive(self, lease: str) -> bool:
        try:
            with self._lease_path(lease).open('rb') as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True  # the SSH command still owns the lease
        except FileNotFoundError:
            pass
        return False

    def _remove(self, db, selection: str, params: tuple) -> None:
        # Callers hold a transaction write lock. Only one grant can refer to a
        # given lease: redeem moves ownership from the ticket to its session.
        for rowid, lease in db.execute(selection, params).fetchall():
            db.execute('DELETE FROM ssh_grants WHERE rowid=?', (rowid,))
            self._lease_path(lease).unlink(missing_ok=True)

    def _new(self, db, kind: str, actor: str, ttl: int, now: int, lease: str) -> str:
        # Work per insert stays bounded, including after a long idle period.
        self._remove(db, """SELECT rowid, lease FROM ssh_grants WHERE expires <= ?
            ORDER BY expires LIMIT 64""", (now,))
        # Issuers can displace only their own old grants.
        self._remove(db, """SELECT rowid, lease FROM ssh_grants WHERE actor = ? AND kind = ?
            ORDER BY expires DESC, rowid DESC LIMIT -1 OFFSET 31""", (actor, kind))
        token = secrets.token_urlsafe(32)
        db.execute('INSERT INTO ssh_grants VALUES (?, ?, ?, ?, ?)', (_digest(token), kind, actor, now + ttl, lease))
        return token

    def issue_connected(self, actor: str) -> tuple[str, int]:
        # Pass the open file description to the SSH child. flock remains held until
        # every duplicate is closed, including on SIGKILL or transport teardown.
        lease = secrets.token_hex(24)
        path = self._lease_path(lease)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                ticket = self._new(db, 'ticket', actor, TICKET_TTL, int(time.time()), lease)
            return ticket, fd
        except BaseException:
            os.close(fd)
            path.unlink(missing_ok=True)
            raise

    def redeem(self, ticket: str) -> tuple[str, str] | None:
        if not isinstance(ticket, str) or not _TOKEN.fullmatch(ticket):
            return None
        with closing(sqlite3.connect(self.path)) as db, db:
            # The claim and replacement session commit together even across API processes.
            db.execute('BEGIN IMMEDIATE')
            now = int(time.time())
            key = _digest(ticket)
            match = db.execute("""SELECT actor, lease FROM ssh_grants
                WHERE digest=? AND kind='ticket' AND expires>?""", (key, now)).fetchone()
            if not match or not self._alive(match[1]):
                return None
            actor, lease = match
            db.execute('DELETE FROM ssh_grants WHERE digest=?', (key,))
            return actor, self._new(db, 'session', actor, SESSION_TTL, now, lease)

    def verify(self, token: str) -> str | None:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return None
        with closing(sqlite3.connect(self.path)) as db:
            match = db.execute("""SELECT actor, lease FROM ssh_grants
                WHERE digest=? AND kind='session' AND expires>?""", (_digest(token), int(time.time()))).fetchone()
            return match[0] if match and self._alive(match[1]) else None

    def revoke(self, token: str) -> None:
        if isinstance(token, str) and _TOKEN.fullmatch(token):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                self._remove(db, "SELECT rowid, lease FROM ssh_grants WHERE digest=? AND kind='session'",
                             (_digest(token),))


def peer_uid(conn: socket.socket) -> int:
    raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _CREDENTIALS.size)
    return _CREDENTIALS.unpack(raw)[1]


def _reply(conn: socket.socket, allowed: dict[int, str], store: SessionStore) -> None:
    # There is deliberately no request payload. The kernel identifies the connecting UID.
    # No read is required, so an idle unprivileged client cannot block the broker.
    conn.settimeout(1)
    actor = allowed.get(peer_uid(conn))
    if actor is None:
        conn.sendall(b'denied\n')
        return
    ticket, lease_fd = store.issue_connected(actor)
    try:
        line = (ticket + '\n').encode('ascii')
        sent = socket.send_fds(conn, [line], [lease_fd])
        if sent < len(line):
            conn.sendall(line[sent:])
    finally:
        os.close(lease_fd)


def _broker(address: Path, database: Path, actors: list[str]) -> None:
    if not hasattr(socket, 'SO_PEERCRED'):
        raise RuntimeError('The SSH login broker requires Linux SO_PEERCRED')
    allowed = {pwd.getpwnam(actor).pw_uid: actor for actor in actors}
    if 0 in allowed or len(allowed) != len(actors) or 'ubuntu' in actors:
        raise ValueError('Supply distinct personal Linux accounts')
    store = SessionStore(database)
    _owned_directory(address.parent, 0o022)  # clients can traverse the directory but cannot replace the socket
    with address.with_name(address.name + '.lock').open('a') as lock, socket.socket(socket.AF_UNIX) as listener:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            previous = address.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(previous.st_mode) or previous.st_uid != os.geteuid():
                raise ValueError(f'Refusing to replace {address}')
            address.unlink()  # stale socket left by the previous broker
        listener.bind(str(address))
        try:
            address.chmod(0o666)
            listener.listen(64)
            while True:
                conn, _ = listener.accept()
                with conn:
                    try:
                        _reply(conn, allowed, store)
                    except (OSError, sqlite3.Error):
                        # A disconnected client or temporary DB failure must not stop other logins.
                        continue
        finally:
            address.unlink(missing_ok=True)


def _ticket(address: Path) -> tuple[str, int]:
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(5)
        conn.connect(str(address))
        data, fds, flags, _ = socket.recv_fds(conn, 64, 1)
        try:
            # The broker writes one short line; handle a partial first read.
            if b'\n' not in data and len(data) < 64:
                with conn.makefile('rb') as stream:
                    data += stream.readline(64 - len(data))
            ticket = data.decode('ascii').rstrip('\n')
            if flags & socket.MSG_CTRUNC or len(fds) != 1 or not _TOKEN.fullmatch(ticket):
                raise SystemExit('SSH web login unavailable for this Linux account')
            os.set_inheritable(fds[0], False)
            return ticket, fds[0]
        except BaseException:
            for fd in fds:
                os.close(fd)
            raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    broker = sub.add_parser('broker')
    broker.add_argument('--socket', type=Path, required=True)
    broker.add_argument('--database', type=Path, required=True)
    broker.add_argument('--actors', nargs='+', required=True)
    ticket = sub.add_parser('ticket')
    ticket.add_argument('--socket', type=Path, required=True)
    ticket.add_argument('--hold', action='store_true', required=True, help='Hold the login until SSH stdin closes')
    args = parser.parse_args()
    if args.action == 'broker':
        _broker(args.socket, args.database, args.actors)
    else:
        login, lease_fd = _ticket(args.socket)
        try:
            print(login, flush=True)
            while sys.stdin.buffer.read(4096):
                pass
        finally:
            os.close(lease_fd)


if __name__ == '__main__':
    main()
