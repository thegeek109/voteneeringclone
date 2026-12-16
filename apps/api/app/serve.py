"""Run the API and the background worker together: python -m app.serve

For hosts that give one service one process (Railway). Starts uvicorn on
$PORT (default 8000) and ``python -m app.worker``. If one of them stops
(a crash, or the kernel killing it for memory), only that one is started
again, after 1 s, doubling to 30 s while it keeps stopping (back to 1 s once
it has run a minute): a worker crash never takes the API down, and the
other way round. SIGTERM/SIGINT (a redeploy) stop both cleanly and exit 0.

SERVE_WORKER=0 runs the API alone (the worker runs as its own service).
The worker reads WORKER_ONLY / WORKER_SKIP (job kinds) from the environment,
e.g. WORKER_SKIP=live.build when the live site is built by its own service.

The API listens on "::" for IPv6 (Railway's private network) and IPv4 (the
public edge) at once: serve opens one dual-stack socket and hands it to
uvicorn (--fd), because asyncio would bind "::" as IPv6 only. SERVE_HOST
overrides the address. Serve keeps the socket, so a restarted API takes
connections on the same port at once.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence

STOP_GRACE_SECONDS = 25


def open_socket(host: str, port: int) -> socket.socket:
    """A listening socket; for an IPv6 address, dual-stack (IPv4 too)."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if family == socket.AF_INET6:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind((host, port))
    sock.listen(2048)
    sock.set_inheritable(True)
    return sock


def commands(fd: int, *, worker: bool = True) -> dict[str, list[str]]:
    cmds = {"api": [sys.executable, "-m", "uvicorn", "app.main:app", "--fd", str(fd)]}
    if worker:
        cmds["worker"] = [sys.executable, "-m", "app.worker"]
    return cmds


def _log(message: str) -> None:
    print(f"[serve] {message}", flush=True)


def _stop(procs: Mapping[str, subprocess.Popen]) -> None:
    for proc in procs.values():
        if proc.poll() is None:
            proc.terminate()
    deadline = time.monotonic() + STOP_GRACE_SECONDS
    for name, proc in procs.items():
        try:
            proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _log(f"{name} did not stop in time; killing it")
            proc.kill()
            proc.wait()


def supervise(cmds: Mapping[str, Sequence[str]], *, poll_seconds: float = 0.5,
              pass_fds: Sequence[int] = (), first_delay: float = 1.0, max_delay: float = 30.0,
              healthy_after: float = 60.0, stop: threading.Event | None = None) -> int:
    """Run every command; when one exits, start that one again (after a
    delay that doubles while it keeps exiting soon after starting), leaving
    the rest running. Returns 0 after a requested stop (a signal, or
    ``stop`` set)."""
    stop = stop or threading.Event()

    def request_stop(signum, _frame):
        _log(f"signal {signum}: stopping")
        stop.set()

    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGINT"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), request_stop)

    def start(name: str) -> subprocess.Popen:
        proc = subprocess.Popen(list(cmds[name]), pass_fds=tuple(pass_fds))
        started_at[name] = time.monotonic()
        return proc

    started_at: dict[str, float] = {}
    delay = {name: first_delay for name in cmds}
    restart_at: dict[str, float] = {}  # name -> when to start it again
    procs: dict[str, subprocess.Popen] = {name: start(name) for name in cmds}
    _log("started " + ", ".join(f"{n} (pid {p.pid})" for n, p in procs.items()))
    try:
        while not stop.is_set():
            now = time.monotonic()
            for name in list(procs):
                code = procs[name].poll()
                if code is None:
                    continue
                del procs[name]
                if now - started_at[name] >= healthy_after:
                    delay[name] = first_delay
                restart_at[name] = now + delay[name]
                _log(f"{name} exited with code {code}; starting it again in {delay[name]:g} s "
                     "(the rest keep running)")
                delay[name] = min(max_delay, delay[name] * 2)
            for name, when in list(restart_at.items()):
                if now >= when:
                    del restart_at[name]
                    procs[name] = start(name)
                    _log(f"started {name} again (pid {procs[name].pid})")
            stop.wait(poll_seconds)
        _stop(procs)
        return 0
    finally:
        _stop(procs)


def main() -> int:
    port = int(os.environ.get("PORT") or 8000)
    host = os.environ.get("SERVE_HOST") or "::"
    sock = open_socket(host, port)
    _log(f"listening on [{host}]:{port}" if ":" in host else f"listening on {host}:{port}")
    worker = os.environ.get("SERVE_WORKER", "1").strip().lower() not in ("0", "false", "no", "off")
    if not worker:
        _log("SERVE_WORKER=0: the API only")
    return supervise(commands(sock.fileno(), worker=worker), pass_fds=[sock.fileno()])


if __name__ == "__main__":
    sys.exit(main())
