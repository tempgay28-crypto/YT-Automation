"""Daily runs through Windows Task Scheduler (free, built in, uses this PC and the Claude login already on it)."""
from .core import *

FILE = DATA / "schedules.json"
PREFIX = "ShortsStudio_"


def _ps(script, **env):
    return run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "$ErrorActionPreference='Stop';" + script],
               env={**os.environ, **{k: str(v) for k, v in env.items()}})


def add(time_, args):
    """args: the options for `make`. No text means 'pick a trending topic'."""
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time_ or ""):
        raise StudioError("Time must look like 09:30")
    rows = load(FILE, {})
    sid = str(max([int(k) for k in rows] or [0]) + 1)
    _ps("$a=New-ScheduledTaskAction -Execute $env:ST_PY -Argument ('-m studio scheduled '+$env:ST_ID) -WorkingDirectory $env:ST_DIR;"
        "$t=New-ScheduledTaskTrigger -Daily -At $env:ST_TIME;"
        "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -WakeToRun -Priority 5 -ExecutionTimeLimit (New-TimeSpan -Hours 3);"
        "Register-ScheduledTask -TaskName $env:ST_NAME -Action $a -Trigger $t -Settings $s | Out-Null",
        ST_PY=ROOT / ".venv/Scripts/pythonw.exe", ST_ID=sid, ST_DIR=ROOT, ST_TIME=time_, ST_NAME=PREFIX + sid)
    rows[sid] = {"time": time_, **args}
    save(FILE, rows)
    return sid


def remove(sid):
    rows = load(FILE, {})
    if sid not in rows:
        raise StudioError("No such schedule")
    _ps("Unregister-ScheduledTask -TaskName $env:ST_NAME -Confirm:$false", ST_NAME=PREFIX + sid)
    rows.pop(sid)
    save(FILE, rows)
