import os
import subprocess
import sys
from pathlib import Path


def _ps_quote(value: str) -> str:
    """Littéral PowerShell entre apostrophes."""
    return "'" + value.replace("'", "''") + "'"


def relaunch_command() -> list[str]:
    """Commande qui relance Horizon comme il a été lancé : exécutable gelé, ou
    `python -m horizon` en mode source (avec pythonw pour éviter une console)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *sys.argv[1:]]
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        exe = pythonw
    args = sys.orig_argv[1:] if sys.orig_argv else ["-m", "horizon"]
    return [str(exe), *args]


def schedule_relaunch() -> None:
    """Relance Horizon dès la fin de ce processus.

    Un PowerShell détaché attend la sortie du processus courant : l'instance unique
    (mutex de single_instance.py) refuserait une relance pendant qu'il vit encore.
    """
    exe, *args = relaunch_command()
    script = (
        f"$p = Get-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
        "if ($p) { $p.WaitForExit() }; "
        "Start-Sleep -Milliseconds 300; "
        f"Start-Process -FilePath {_ps_quote(exe)} -WorkingDirectory {_ps_quote(os.getcwd())}"
    )
    if args:
        quoted = ",".join(_ps_quote(f'"{a}"' if " " in a else a) for a in args)
        script += f" -ArgumentList @({quoted})"
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )
