"""app.serve: the API and the worker run together; one dying is restarted alone (no database)."""

import socket
import sys
import threading
import time

from app import serve

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


def test_uvicorn_gets_the_listening_socket_and_the_worker_runs_beside_it():
    cmds = serve.commands(7)
    assert cmds["api"][-2:] == ["--fd", "7"]
    assert cmds["worker"][-2:] == ["-m", "app.worker"]


def test_the_socket_on_ipv6_also_takes_ipv4():
    sock = serve.open_socket("::", 0)
    try:
        port = sock.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            conn, _ = sock.accept()
            conn.close()
        with socket.create_connection(("::1", port), timeout=5):
            conn, _ = sock.accept()
            conn.close()
    finally:
        sock.close()


def counting(path, then):
    """A command that adds a line to ``path`` each time it starts, then runs ``then``."""
    return [sys.executable, "-c", f"open({str(path)!r}, 'a').write('x\\n'); {then}"]


def starts(path) -> int:
    return len(path.read_text().splitlines()) if path.exists() else 0


def run_for(seconds, cmds, **kw):
    stop = threading.Event()
    threading.Timer(seconds, stop.set).start()
    return serve.supervise(cmds, poll_seconds=0.05, stop=stop, **kw)


def test_a_dead_worker_is_started_again_and_the_api_keeps_running(tmp_path):
    api, worker = tmp_path / "api", tmp_path / "worker"
    code = run_for(3, {
        "api": counting(api, "import time; time.sleep(60)"),
        "worker": counting(worker, "import os; os._exit(137)"),  # as if killed for memory
    }, first_delay=0.2, max_delay=0.4)
    assert code == 0
    assert starts(api) == 1  # never restarted
    assert starts(worker) >= 3


def test_a_dead_api_is_started_again_and_the_worker_keeps_running(tmp_path):
    api, worker = tmp_path / "api", tmp_path / "worker"
    run_for(2, {
        "api": counting(api, "import sys; sys.exit(1)"),
        "worker": counting(worker, "import time; time.sleep(60)"),
    }, first_delay=0.2, max_delay=0.4)
    assert starts(worker) == 1
    assert starts(api) >= 2


def test_restarts_wait_longer_while_a_process_keeps_dying(tmp_path):
    worker = tmp_path / "worker"
    run_for(2.5, {"worker": counting(worker, "pass")}, first_delay=0.3, max_delay=60)
    # Waits of 0.3, 0.6, 1.2 s: four starts in 2.5 s at most, not dozens.
    assert 2 <= starts(worker) <= 4


def test_a_stop_ends_everything_quickly():
    started = time.monotonic()
    assert run_for(0.5, {"api": SLEEP, "worker": SLEEP}) == 0
    assert time.monotonic() - started < 15  # the sleepers were stopped, not waited for


def test_serve_worker_0_runs_the_api_alone():
    assert list(serve.commands(7, worker=False)) == ["api"]
