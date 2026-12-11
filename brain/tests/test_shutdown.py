"""A `docker stop` must let `brain serve` finish: save the reading in hand, then exit by itself."""

import os
import signal
import socket
import subprocess
import sys
import time

import pytest

HANG = """
import asyncio, sys
from brain.api import Hub
from brain.cli import main
from brain.commands import run
run.SHUTDOWN_S = 1.0
async def hang(self, grace_s):  # a goodbye to a broker that is already gone
    await asyncio.sleep(3600)
Hub.stop_live = hang
main()
"""


def stopped(command):
    """Start `brain serve` with `command`, send it SIGTERM once it listens, and say how it ended."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = subprocess.Popen([sys.executable, *command, "serve", "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env={**os.environ, "BRAIN_GRAPH": "memory"})
    try:
        for _ in range(200):
            if socket.socket().connect_ex(("127.0.0.1", port)) == 0:
                break
            time.sleep(0.1)
        else:
            raise AssertionError("the server never listened")
        server.send_signal(signal.SIGTERM)
        return server.wait(timeout=30)
    finally:
        server.kill()


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM")
def test_sigterm_ends_the_server_by_returning_not_by_killing_it():
    assert stopped(["-m", "brain.cli"]) == 0  # -15: the signal killed it before the shutdown code ran


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM")
def test_a_shutdown_that_hangs_is_ended_instead_of_leaving_an_orphan():
    assert stopped(["-c", HANG]) == 1
