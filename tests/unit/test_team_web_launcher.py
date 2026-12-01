import importlib.util
import io
from pathlib import Path
from unittest.mock import Mock

import pytest


spec = importlib.util.spec_from_file_location("team_web", Path(__file__).resolve().parents[2] / "scripts/team_web.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


def fake_ssh(monkeypatch, output):
    class Tunnel:
        stdout = io.BytesIO(output)
        stdin = io.BytesIO()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def wait(self, timeout=None):
            return 0

    connect = Mock(return_value=Tunnel())
    monkeypatch.setattr(launcher.subprocess, "Popen", connect)
    return connect


def test_launch_with_personal_key_and_close_ssh(monkeypatch, capsys):
    ticket = "a" * 43
    connect = fake_ssh(monkeypatch, (ticket + "\n").encode())
    open_browser = Mock(return_value=True)
    assert launcher.run("jiwoo", "a key", 55555, open_browser) == 0
    args = connect.call_args.args[0]
    assert args[-2:] == ["jiwoo@43.201.251.51", "optidocu-web"]
    assert args[args.index("-L") + 1] == "127.0.0.1:55555:127.0.0.1:8000"
    assert args[args.index("-i") + 1] == "a key"
    open_browser.assert_called_once_with("http://127.0.0.1:55555/#ssh-ticket=" + ticket)
    assert ticket not in capsys.readouterr().out
    assert connect.return_value.stdin.closed


@pytest.mark.parametrize("output", [b"", b"denied\n", b"x" * 80])
def test_failed_ssh_never_opens_browser(monkeypatch, output):
    connect = fake_ssh(monkeypatch, output)
    open_browser = Mock()
    assert launcher.run("hyunuk", port=55555, opener=open_browser) == 1
    open_browser.assert_not_called()
    assert connect.return_value.stdin.closed


def test_shared_ssh_login_refused_before_connect(monkeypatch):
    connect = fake_ssh(monkeypatch, b"")
    with pytest.raises(ValueError):
        launcher.run("ubuntu")
    connect.assert_not_called()
