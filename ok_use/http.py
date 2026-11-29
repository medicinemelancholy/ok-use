"""HTTP transport helpers: bearer-token check and a loopback socket."""
from __future__ import annotations

import errno
import os
import secrets
import socket


class BearerAuth:
    """ASGI middleware that rejects HTTP requests without the expected bearer token."""

    def __init__(self, app, token: str):
        self.app = app
        self.expected = f'Bearer {token}'.encode()

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            values = [v for k, v in scope['headers'] if k.lower() == b'authorization']
            if len(values) != 1 or not secrets.compare_digest(values[0], self.expected):
                from starlette.responses import PlainTextResponse
                await PlainTextResponse('Unauthorized', status_code=401,
                                        headers={'WWW-Authenticate': 'Bearer'})(scope, receive, send)
                return
        await self.app(scope, receive, send)


def bind(port: int) -> socket.socket:
    """Bind 127.0.0.1:port, trying the next ports when it is taken (port 0 = any)."""
    while True:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == 'nt':
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(('127.0.0.1', port))
            sock.listen(64)
            sock.setblocking(False)
            return sock
        except OSError as e:
            sock.close()
            if port and port < 65535 and e.errno in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
                port += 1
                continue
            raise
