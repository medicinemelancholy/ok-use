"""The scheduled task that starts the elevated HTTP server on demand, without a UAC prompt.

Creating a task with the highest run level needs administrator rights once (setup asks for UAC).
After that the user who owns it can start it with `schtasks /Run`, and it starts elevated in their
interactive session, so it can see and control the desktop.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

TASK_NAME = 'OK Use MCP'
NO_WINDOW = 0x08000000


def current_user() -> str:
    domain, user = os.environ.get('USERDOMAIN'), os.environ.get('USERNAME')
    return f'{domain}\\{user}' if domain else (user or '')


def server_command(port: int, idle_timeout: int) -> tuple[str, list[str]]:
    """The windowless interpreter of this install, and the arguments that start the HTTP server."""
    exe = Path(sys.executable)
    pythonw = exe.with_name('pythonw.exe')
    return (str(pythonw if pythonw.exists() else exe),
            ['-m', 'ok_use', '--http', '--port', str(port), '--idle-timeout', str(idle_timeout)])


def _xml(command: str, arguments: str, workdir: str, user: str, at_logon: bool) -> str:
    trigger = (f'<Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId>'
               f'</LogonTrigger></Triggers>') if at_logon else ''
    return f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Starts the ok-use MCP server as administrator when a coding agent needs it.</Description></RegistrationInfo>
  {trigger}
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(command)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
'''


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(['schtasks', *args], capture_output=True, text=True, errors='replace',
                          creationflags=NO_WINDOW)


def create(port: int, idle_timeout: int, user: str | None = None, at_logon: bool = False):
    """Register (or replace) the task. Needs administrator rights."""
    command, args = server_command(port, idle_timeout)
    xml = _xml(command, subprocess.list2cmdline(args), str(Path.home()), user or current_user(), at_logon)
    fd, path = tempfile.mkstemp(suffix='.xml')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(xml.encode('utf-16'))
        end()
        r = _schtasks('/Create', '/F', '/TN', TASK_NAME, '/XML', path)
    finally:
        os.unlink(path)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip() or f'schtasks failed ({r.returncode})')


def exists() -> bool:
    return _schtasks('/Query', '/TN', TASK_NAME).returncode == 0


def run():
    r = _schtasks('/Run', '/TN', TASK_NAME)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip() or f'schtasks /Run failed ({r.returncode})')


def end():
    _schtasks('/End', '/TN', TASK_NAME)


def delete() -> bool:
    end()
    return _schtasks('/Delete', '/F', '/TN', TASK_NAME).returncode == 0
