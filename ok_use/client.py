"""Call ok-use's tools from a Python script instead of one MCP call at a time.

    from ok_use.client import connect

    ok = connect()                                   # the elevated server if installed, else in-process
    print(ok.inspect_window(window="Notepad")["kind"])
    for line in ok.find_elements(window="Notepad", role="button")["elements"]:
        print(line)
    ok.screenshot(window="Notepad", path="shot.png")  # images are saved to files; open them to look

Every MCP tool is a method with the same name and arguments (keyword arguments). A tool's JSON result comes
back as a dict; a tool error raises ToolError. Screenshots and zooms return their info dict, with the image
written to `path` (a PNG/JPEG file) or, without a path, the raw bytes under "image".

A script can run a whole sequence (find, act, check, act again) in one process: fewer model round trips,
and checks happen right before the action that depends on them.

connect() uses the elevated server started by `ok-use setup` (scripts then reach admin apps and run admin
commands, like the MCP tools). Without it, or with connect(local=True), the tools run in this process with
the script's own privileges.
"""
from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


class ToolError(RuntimeError):
    """A tool reported an error (bad arguments, element gone, window not found, ...)."""


class Client:
    def __init__(self, local: bool | None = None, timeout: float = 300.0):
        self.timeout = timeout
        self._server = None
        self._info = None
        self._local = None
        if local is not True:
            self._info = self._elevated_server(required=local is False)
        if self._info is None:
            from .server import build_server
            self._local = build_server()

    @property
    def mode(self) -> str:
        return 'elevated server' if self._info else 'in-process'

    # -- transport ----------------------------------------------------------------------
    @staticmethod
    def _elevated_server(required: bool):
        from . import task, win32
        from .bridge import live_server, start_server
        if win32.is_admin():
            return None  # already elevated: in-process is equivalent and faster
        info = live_server()
        if info and info.get('elevated'):
            return info
        if task.exists():
            try:
                return start_server()
            except Exception:  # noqa: BLE001
                if required:
                    raise
                return None
        if required:
            raise RuntimeError('no elevated ok-use server: run `ok-use setup`, or use connect(local=True)')
        return None

    def _remote(self, name: str, args: dict) -> dict:
        from .bridge import start_server
        body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                           'params': {'name': name, 'arguments': args}}).encode()
        for attempt in (0, 1):
            req = urllib.request.Request(self._info['url'], data=body, method='POST', headers={
                'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
                'Authorization': f'Bearer {self._info["token"]}'})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    reply = json.loads(r.read())
                break
            except urllib.error.URLError as e:
                # The server exits after being idle; a refused connection was never delivered: restart, resend.
                if attempt or isinstance(e, urllib.error.HTTPError) or not isinstance(e.reason, ConnectionRefusedError):
                    raise
                self._info = start_server()
        if 'error' in reply:
            raise ToolError(reply['error'].get('message', str(reply['error'])))
        return reply['result']

    def _in_process(self, name: str, args: dict) -> dict:
        import asyncio

        from mcp.server.mcpserver.exceptions import ToolError as McpToolError
        try:
            result = asyncio.run(self._local.call_tool(name, args))
        except McpToolError as e:
            message = str(e)
            prefix = f'Error executing tool {name}: '
            raise ToolError(message[len(prefix):] if message.startswith(prefix) else message) from None
        return result.model_dump(mode='json', by_alias=True, exclude_none=True)

    # -- calls --------------------------------------------------------------------------
    def call(self, tool: str, path: str | Path | None = None, **args) -> Any:
        """Call a tool by name. `path` saves an image result to that file."""
        args = {k: v for k, v in args.items() if v is not None}
        result = self._remote(tool, args) if self._info else self._in_process(tool, args)
        texts, images = [], []
        for item in result.get('content', []):
            if item.get('type') == 'text':
                texts.append(item.get('text', ''))
            elif item.get('type') == 'image':
                images.append(base64.b64decode(item['data']))
        if result.get('isError'):
            message = '\n'.join(texts) or f'{tool} failed'
            prefix = f'Error executing tool {tool}: '
            raise ToolError(message[len(prefix):] if message.startswith(prefix) else message)
        value: Any = None
        if texts:
            try:
                value = json.loads(texts[-1])
            except ValueError:
                value = texts[-1]
        if isinstance(value, dict) and isinstance(value.get('truncated'), str):
            # Scripts index result['elements'] and never look at this key: a helper that searched an
            # unfiltered, capped list missed Calculator's "Eight" button and failed twice. Say it where the
            # agent reads the script's output.
            print(f'ok-use: {tool}: {value["truncated"]}', file=sys.stderr)
        if images:
            value = value if isinstance(value, dict) else {'info': value}
            if path:
                Path(path).write_bytes(images[0])
                value['path'] = str(Path(path).resolve())
            else:
                value['image'] = images[0]
        return value

    def __getattr__(self, tool: str):
        if tool.startswith('_'):
            raise AttributeError(tool)

        def method(path: str | Path | None = None, **args):
            return self.call(tool, path=path, **args)
        method.__name__ = tool
        return method

    def tools(self) -> list[str]:
        """Names of the available tools."""
        if self._local is not None:
            import asyncio
            return [t.name for t in asyncio.run(self._local.list_tools())]
        body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode()
        req = urllib.request.Request(self._info['url'], data=body, method='POST', headers={
            'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
            'Authorization': f'Bearer {self._info["token"]}'})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return [t['name'] for t in json.loads(r.read())['result']['tools']]


def connect(local: bool | None = None, timeout: float = 300.0) -> Client:
    """A client for ok-use's tools. local=None: the elevated server when installed, else in-process;
    local=True: always in-process (this script's privileges); local=False: require the elevated server."""
    return Client(local, timeout)
