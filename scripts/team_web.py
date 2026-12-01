#!/usr/bin/env python3
"""Open your team's OptiDocu web app through a personal SSH connection."""
import argparse
import re
import socket
import subprocess
import sys
import webbrowser

SERVER = "43.201.251.51"
ACCOUNTS = ("hyunuk", "yusang", "jiwoo", "sangwon", "chanyoung")


def local_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def run(account, identity=None, port=None, opener=None):
    if account not in ACCOUNTS:
        raise ValueError("팀의 개인 SSH 계정을 지정하세요.")
    port = local_port() if port is None else port
    if not 1 <= port <= 65535:
        raise ValueError("로컬 포트는 1에서 65535 사이여야 합니다.")
    forward = f"127.0.0.1:{port}:127.0.0.1:8000"
    command = ["ssh", "-T", "-S", "none", "-o", "ControlMaster=no",
               "-o", "ExitOnForwardFailure=yes", "-o", "PreferredAuthentications=publickey",
               "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ServerAliveInterval=20",
               "-o", "ServerAliveCountMax=3", "-o", "ConnectTimeout=12", "-L", forward]
    if identity:
        command.extend(["-o", "IdentitiesOnly=yes", "-i", identity])
    command.extend([f"{account}@{SERVER}", "optidocu-web"])
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as tunnel:
        try:
            raw = tunnel.stdout.readline(45)
            if not re.fullmatch(rb"[A-Za-z0-9_-]{43}\n", raw):
                print("로그인 링크를 받지 못했습니다. 위 SSH 메시지와 개인 계정을 확인하세요.", file=sys.stderr)
                return 1
            link = f"http://127.0.0.1:{port}/#ssh-ticket={raw.strip().decode('ascii')}"
            if not (opener or webbrowser.open)(link):
                print("기본 브라우저를 열 수 없습니다. 브라우저를 설정하고 다시 실행하세요.", file=sys.stderr)
                return 1
            print(f"{account} 계정으로 웹을 열었습니다. 종료하려면 이 터미널에서 Ctrl+C를 누르세요.", flush=True)
            return tunnel.wait()
        except KeyboardInterrupt:
            return 0
        finally:
            # EOF ends the remote lease. Never reuse this tunnel through an SSH control master.
            tunnel.stdin.close()
            try:
                tunnel.wait(timeout=2)
            except subprocess.TimeoutExpired:
                tunnel.terminate()
                try:
                    tunnel.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    tunnel.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", choices=ACCOUNTS)
    parser.add_argument("-i", "--identity", metavar="KEY", help="기존 서버 접속용 SSH 개인키 경로")
    args = parser.parse_args()
    try:
        return run(args.account, args.identity)
    except (OSError, ValueError) as exc:
        print(f"접속할 수 없습니다. {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
