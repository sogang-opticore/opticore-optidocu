import os
import select
import socket
import subprocess
import sys
import tempfile
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

import pytest

from optidocu.backend import ssh_sessions as ssh


@pytest.fixture
def issue():
    with ExitStack() as stack:
        def create(store, actor):
            ticket, lease = store.issue_connected(actor)
            stack.callback(os.close, lease)
            return ticket
        yield create


def test_tickets_are_one_time_and_sessions_expire_or_can_be_revoked(tmp_path, monkeypatch, issue):
    clock = [1000]
    monkeypatch.setattr(ssh.time, 'time', lambda: clock[0])
    store = ssh.SessionStore(tmp_path / 'db')
    ticket = issue(store, 'alice')
    assert store.verify(ticket) is None
    assert store.redeem('malformed') is None
    assert store.redeem(None) is None
    actor, session = store.redeem(ticket)
    assert actor == 'alice'
    assert store.redeem(ticket) is None
    assert store.redeem(session) is None
    assert store.verify(session) == 'alice'
    assert ticket.encode() not in store.path.read_bytes() and session.encode() not in store.path.read_bytes()
    assert store.path.stat().st_mode & 0o777 == 0o600

    next_ticket = issue(store, 'bob')
    _, revoked = store.redeem(issue(store, 'bob'))
    store.revoke(revoked)
    assert store.verify(revoked) is None
    clock[0] += ssh.TICKET_TTL
    assert store.redeem(next_ticket) is None
    assert store.verify(session) == 'alice'
    clock[0] = 1000 + ssh.SESSION_TTL
    assert store.verify(session) is None


def test_concurrent_redemptions_issue_exactly_one_session(tmp_path, issue):
    store = ssh.SessionStore(tmp_path / 'db')
    ticket = issue(store, 'alice')
    threads = 8
    started = Barrier(threads)

    def claim():
        started.wait(timeout=8)
        return store.redeem(ticket)

    with ThreadPoolExecutor(max_workers=threads) as executor:
        results = [f.result(timeout=10) for f in [executor.submit(claim) for _ in range(threads)]]
    ((actor, token),) = filter(None, results)
    assert actor == store.verify(token) == 'alice'


@pytest.mark.parametrize('uid,expected', [(1002, 'alice'), (1003, None)])
def test_socket_identity_comes_exclusively_from_kernel_not_client_input(tmp_path, monkeypatch, uid, expected):
    store = ssh.SessionStore(tmp_path / 'db')
    # Linux getsockopt supplies the UID; tests can check the same protocol on macOS.
    monkeypatch.setattr(socket, 'SO_PEERCRED', getattr(socket, 'SO_PEERCRED', 17), raising=False)
    conn = Mock(spec=socket.socket)
    conn.getsockopt.return_value = ssh._CREDENTIALS.pack(1234, uid, 100)
    conn.recv.return_value = b'bob\n'  # would select a different actor if the broker trusted user input
    issued = []
    def dup_fds(peer, message, fds):
        assert peer is conn
        issued.append((message[0], os.dup(fds[0])))
        return len(message[0])

    monkeypatch.setattr(socket, 'send_fds', dup_fds)
    ssh._reply(conn, {1002: 'alice', 1004: 'bob'}, store)
    conn.getsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_PEERCRED, ssh._CREDENTIALS.size)
    conn.recv.assert_not_called()
    if expected is None:
        assert not issued
        conn.sendall.assert_called_once_with(b'denied\n')
    else:
        data, fd = issued[0]
        try:
            assert store.redeem(data.decode().strip())[0] == expected
        finally:
            os.close(fd)


@pytest.mark.skipif(not hasattr(socket, 'SO_PEERCRED'), reason='Linux kernel peer credentials')
def test_real_unix_socket_uses_callers_effective_uid(tmp_path):
    store = ssh.SessionStore(tmp_path / 'db')
    left, right = socket.socketpair()
    with left, right:
        ssh._reply(left, {os.geteuid(): 'member'}, store)
        data, fds, _, _ = socket.recv_fds(right, 64, 1)
        try:
            actor, session = store.redeem(data.decode().strip())
            assert actor == store.verify(session) == 'member'
        finally:
            os.close(fds[0])
        assert store.verify(session) is None


def test_non_private_database_or_parent_rejected(tmp_path):
    folder = tmp_path / 'open'
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    with pytest.raises(PermissionError):
        ssh.SessionStore(folder / 'db')
    folder.chmod(0o700)
    database = folder / 'db'
    database.touch(mode=0o600)
    database.chmod(0o644)
    with pytest.raises(PermissionError):
        ssh.SessionStore(database)


def test_old_grants_pruned_and_fast_issuer_cannot_evict_another_actor(tmp_path, monkeypatch, issue):
    clock = [1000]
    monkeypatch.setattr(ssh.time, 'time', lambda: clock[0])
    store = ssh.SessionStore(tmp_path / 'db')
    other_ticket = issue(store, 'other')
    old = issue(store, 'busy')
    for _ in range(32):
        last = issue(store, 'busy')
    assert store.redeem(old) is None
    assert store.redeem(last)[0] == 'busy'
    assert store.redeem(other_ticket)[0] == 'other'
    clock[0] += ssh.SESSION_TTL
    issue(store, 'cleanup')
    with sqlite3.connect(store.path) as db:
        assert db.execute('SELECT COUNT(*) FROM ssh_grants').fetchone()[0] == 1


def test_closing_ssh_transport_invalidates_ticket_and_redeemed_session_immediately(tmp_path):
    store = ssh.SessionStore(tmp_path / 'db')
    ticket, fd = store.issue_connected('alice')
    os.close(fd)
    assert store.redeem(ticket) is None

    ticket, fd = store.issue_connected('alice')
    try:
        actor, session = store.redeem(ticket)
        assert actor == store.verify(session) == 'alice'
    finally:
        os.close(fd)
    with ThreadPoolExecutor(max_workers=8) as executor:
        assert list(executor.map(store.verify, [session] * 32)) == [None] * 32


def test_broker_file_descriptor_is_held_by_client_after_server_end_closes(tmp_path, monkeypatch):
    store = ssh.SessionStore(tmp_path / 'db')
    monkeypatch.setattr(ssh, 'peer_uid', lambda _: 1002)
    left, right = socket.socketpair()
    with right:
        with left:
            ssh._reply(left, {1002: 'member'}, store)
        data, fds, flags, _ = socket.recv_fds(right, 64, 1)
    assert not flags & socket.MSG_CTRUNC and len(fds) == 1
    try:
        actor, token = store.redeem(data.decode().strip())
        assert actor == store.verify(token) == 'member'
    finally:
        os.close(fds[0])
    assert store.verify(token) is None


def test_command_flushes_ticket_and_closes_lease_at_ssh_stdin_eof(tmp_path, monkeypatch):
    store = ssh.SessionStore(tmp_path / 'db')
    monkeypatch.setattr(ssh, 'peer_uid', lambda _: 1002)
    # macOS limits a Unix socket pathname to 104 bytes; use a short private directory.
    with tempfile.TemporaryDirectory(dir='/tmp') as sockdir, socket.socket(socket.AF_UNIX) as listener:
        address = str(Path(sockdir) / 'broker.sock')
        try:
            listener.bind(address)
        except PermissionError:
            pytest.skip('sandbox prevents binding local Unix sockets')
        listener.listen(1)
        listener.settimeout(5)
        command = [sys.executable, ssh.__file__, 'ticket', '--socket', address, '--hold']
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as cmd:
            try:
                with listener.accept()[0] as conn:
                    ssh._reply(conn, {1002: 'member'}, store)
                assert select.select([cmd.stdout], [], [], 5)[0], 'ticket was not flushed to SSH'
                ticket = os.read(cmd.stdout.fileno(), 64)
                assert ticket.endswith(b'\n') and len(ticket) == 44
                actor, session = store.redeem(ticket.decode('ascii').strip())
                assert actor == store.verify(session) == 'member'
                cmd.stdin.close()
                assert cmd.wait(timeout=5) == 0
                assert store.verify(session) is None
            finally:
                cmd.kill()
