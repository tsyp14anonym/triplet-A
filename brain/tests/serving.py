"""A real server on a real socket for the tests that need one (TLS handshakes, the MCP endpoint over HTTP)."""

import socket
import threading
import time

import uvicorn

from brain.adapters.tls import uvicorn_options
from brain.config import TlsConfig


class Running:
    """A uvicorn server in a thread. The socket is bound before the server starts, so two test workers never race for one port."""

    def __init__(self, app, tls: TlsConfig | None = None) -> None:
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="critical", **uvicorn_options(tls)))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                return self
            time.sleep(0.05)
        self.__exit__()
        raise RuntimeError("server did not start")

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(5)
        self.socket.close()
