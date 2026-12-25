"""The Windows side of ``service``: a Task Scheduler task, and the program that task runs.

Task Scheduler starts programs but does not reliably restart one that ends with an error, and the
app counts on being restarted. So the task's triggers fire every minute for ever, and Windows ignores
them while the app runs: a crashed or killed app is back within a minute. There are two: one repeats
from the last start-up or logon. The other repeats from a fixed date, which covers the time until the
first restart but, by Microsoft's design, may not go on after one.

Installed from an administrator prompt, the task runs whether or not anyone is logged on (``S4U``:
as this user, without a stored password). Otherwise it can only run while the user is logged on.

``schtasks`` prints in the language of Windows, so nothing here reads its words: exit codes say
whether it worked, and PowerShell names the task's state in English.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from xml.sax.saxutils import escape

from .config import PROJECT_ROOT
from .service_state import LAST_EXIT, LOGS, State

TASK = "Solar Monitor"
WAIT_SECONDS = 30
PID_FILE = LOGS / "service.pid"
ERROR_LOG = LOGS / "service.err.log"
ADMINISTRATOR = "an administrator prompt (right-click Terminal or Command Prompt > Run as administrator)"
TASK_XML = """\
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Logs the PVS and serves the Solar Monitor dashboard.</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <StartBoundary>2020-01-01T00:00:00Z</StartBoundary>
      {repeat}
    </TimeTrigger>
    {trigger}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>{logon}</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{python}</Command>
      <Arguments>-m solar_monitor.service_windows</Arguments>
      <WorkingDirectory>{root}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
REPEAT = "<Repetition><Interval>PT1M</Interval></Repetition>"
BOOT_TRIGGER = f"<BootTrigger>{REPEAT}</BootTrigger>"
LOGON_TRIGGER = f"<LogonTrigger>{REPEAT}<UserId>{{user}}</UserId></LogonTrigger>"
TASK_QUERY = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$task = Get-ScheduledTask -TaskPath '\\' -TaskName '{TASK}' -ErrorAction SilentlyContinue
if ($task) {{
  $info = $task | Get-ScheduledTaskInfo
  @{{state = "$($task.State)"; result = $info.LastTaskResult; python = $task.Actions[0].Execute}} |
    ConvertTo-Json -Compress
}}
"""


def task_xml(python: str, root: str, user: str, always: bool) -> str:
    """The task's definition for ``user`` (a SID); ``always`` means also while nobody is logged on.

    Only an administrator may use a trigger for the start-up; anyone may use one for their own logon.
    Without the limits set here, Windows would stop the task after 3 days and on battery power, and
    run it at low priority.
    """
    return TASK_XML.format(
        repeat=REPEAT,
        trigger=BOOT_TRIGGER if always else LOGON_TRIGGER.format(user=user),
        user=user,
        logon="S4U" if always else "InteractiveToken",
        python=escape(python),
        root=escape(root),
    )


def _run(*command: str, encoding: str = "oem", **options) -> subprocess.CompletedProcess:
    """Run a Windows command that can't wait for an answer.

    It gets a hidden console of its own, so its output has the default encoding and changing that
    (``TASK_QUERY``) leaves the user's console alone.
    """
    return subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding=encoding,
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        **options,
    )


def _schtasks(action: str, *options: str) -> subprocess.CompletedProcess:
    return _run("schtasks", action, "/TN", TASK, *options)


def _firewall_rule(action: str, *options: str) -> subprocess.CompletedProcess:
    return _run("netsh", "advfirewall", "firewall", action, "rule", f"name={TASK}", *options)


def _is_administrator() -> bool:
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _user_sid() -> str:
    """This user's SID: plain ASCII, and right for local, Microsoft and work accounts alike."""
    return re.findall(r"S-1-[\d-]+", _run("whoami", "/user", "/fo", "csv", "/nh").stdout)[-1]


def _task() -> dict | None:
    """The task's ``state``, last ``result`` and ``python``, or None when there is no such task.

    ``PSModulePath`` is left out because PowerShell 7 fills it with modules that Windows' own
    PowerShell cannot load.
    """
    env = {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}
    command = ("powershell", "-NoProfile", "-NonInteractive", "-Command", TASK_QUERY)
    result = _run(*command, encoding="utf-8-sig", env=env)
    if result.returncode != 0:
        raise SystemExit(f"Could not ask Task Scheduler about the service: {result.stderr.strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def _wait_until(done: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + WAIT_SECONDS
    while not done():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.5)
    return True


def _is_stopped() -> bool:
    task = _task()
    return task is None or task["state"] not in ("Queued", "Running")


def _stop() -> bool:
    """End the app. The task is disabled first, or its next minute would start the app again."""
    result = _schtasks("/Change", "/DISABLE")
    if result.returncode != 0:
        _explain_refusal(result)
        return False
    _schtasks("/End")
    if _wait_until(_is_stopped):
        return True
    print("The running service did not stop. Restart the PC, then run this again.")
    return False


def _explain_refusal(result: subprocess.CompletedProcess) -> None:
    print(f"Task Scheduler refused: {(result.stderr or result.stdout).strip()}")
    if not _is_administrator():
        print(f"If the service was installed from an administrator prompt, use one again:\n{ADMINISTRATOR}.")


def install(port: int) -> int:
    if "windowsapps" in sys.base_prefix.lower():
        print(
            "This Python comes from the Microsoft Store, and Windows does not let Store apps run as a\n"
            "background service reliably. Install Python from https://www.python.org/downloads/windows/\n"
            "and run this command again with it."
        )
        return 1
    LOGS.mkdir(exist_ok=True)
    always = _is_administrator()
    if _task() is not None and not _stop():
        return 1
    PID_FILE.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        definition = Path(folder) / "task.xml"
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        text = task_xml(str(pythonw), str(PROJECT_ROOT), _user_sid(), always)
        definition.write_text(text, encoding="utf-16")
        result = _schtasks("/Create", "/XML", str(definition), "/F")
    if result.returncode != 0:
        _explain_refusal(result)
        return 1
    _schtasks("/Run")
    if not _wait_until(PID_FILE.exists):
        print(
            "The service is installed, but Solar Monitor did not start. Look for the reason with\n"
            f"python -m solar_monitor.service status  and in {LOGS}."
        )
        if always:
            print(
                "Some work accounts may not run anything while they are logged off. In that case run\n"
                "service uninstall  here, then  service install  from a normal prompt."
            )
        return 1
    print(f"Installed and started {TASK}. Logs: {LOGS}")
    if not always:
        print(
            "It runs only while you are logged on. To start it with the PC, even when Windows Update\n"
            "restarts it at night, and to open the dashboard on other devices, run this command again from\n"
            f"{ADMINISTRATOR}."
        )
        return 0
    print("It starts with the PC, whether or not anyone is logged on.")
    _firewall_rule("delete")
    allow = ("dir=in", "action=allow", "protocol=TCP", f"localport={port}", "profile=private")
    result = _firewall_rule("add", *allow)
    if result.returncode != 0:
        print(f"Windows Firewall refused to open port {port}: {(result.stdout or result.stderr).strip()}")
        return 1
    print(
        "Windows Firewall never asks about a background service, so there is now a rule for it, named\n"
        f'"{TASK}": devices on private networks can open the dashboard (TCP port {port}; run install\n'
        "again if you change the port). If they can't, set your home network to Private under\n"
        "Settings > Network & internet."
    )
    return 0


def uninstall() -> int:
    if _task() is None:
        print("The service is not installed.")
        return 0
    if not _stop():
        return 1
    result = _schtasks("/Delete", "/F")
    if result.returncode != 0:
        _explain_refusal(result)
        return 1
    PID_FILE.unlink(missing_ok=True)
    print(f"Stopped and removed {TASK}.")
    if _firewall_rule("show").returncode == 0 and _firewall_rule("delete").returncode != 0:
        print(f'Its Windows Firewall rule "{TASK}" is still there: only an administrator can remove it.')
    return 0


def state() -> State | None:
    """What Task Scheduler says about the service, or None when it is not installed."""
    task = _task()
    if task is None:
        return None
    running = task["state"] == "Running"
    facts = [f"state = {task['state']}"]
    if running and PID_FILE.exists():
        facts.append(f"pid = {PID_FILE.read_text()}")
    if not running:
        facts.append(f"Task Scheduler's last result = 0x{task['result']:08X}")
    return State(running, facts, task["python"])


def run_app() -> int:
    """Run the app for the task, keeping what Task Scheduler would lose.

    ``pythonw.exe`` has no console, so Python would drop the reason for a crash: ``ERROR_LOG`` gets it.
    Task Scheduler overwrites the last result at every minute it ignores, so the process id and the
    exit code are kept in files. A process id still there at the start means the last run was cut off.
    """
    LOGS.mkdir(exist_ok=True)
    sys.stderr = ERROR_LOG.open("a", encoding="utf-8", buffering=1)
    if PID_FILE.exists():
        LAST_EXIT.write_text("cut off (killed, logged off or the PC was turned off)")
    PID_FILE.write_text(str(os.getpid()))
    code = 1
    try:
        from . import run

        code = run.main(["--log-file", str(LOGS / "solar.log")])
    finally:
        LAST_EXIT.write_text(f"exited {code}")
        PID_FILE.unlink()
    return code


if __name__ == "__main__":
    raise SystemExit(run_app())
