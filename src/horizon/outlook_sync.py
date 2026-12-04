"""Reflet des tâches planifiées dans le calendrier Outlook (COM, via pywin32).

Chaque tâche posée sur la timeline peut avoir un rendez-vous Outlook associé, dont
l'EntryID est gardé dans `task_schedules.outlook_entry_id`. Les appels COM sont
lents (Outlook peut mettre plusieurs secondes à répondre) : ils passent par un
thread unique, dans l'ordre où ils sont demandés, pour qu'un déplacement juste
après une création s'applique bien au rendez-vous créé.
"""

import queue
from dataclasses import dataclass
from datetime import datetime as _datetime, timezone as _timezone

from PySide6.QtCore import QThread, Signal

try:
    import pythoncom as _pythoncom
    import win32com.client as _win32com
    _OUTLOOK_AVAILABLE = True
except ImportError:
    _OUTLOOK_AVAILABLE = False


# Préférence `outlook_sync` : ce qui est créé dans Outlook pour une tâche planifiée.
OUTLOOK_SYNC_MODES = ("off", "normal", "private")

_OL_APPOINTMENT_ITEM = 1
_OL_NORMAL = 0
_OL_PRIVATE = 2      # objet et détails masqués pour qui voit le calendrier partagé
_OL_BUSY = 2
_CATEGORY = "Horizon"


@dataclass
class OutlookOp:
    """Une opération à rejouer dans Outlook pour la tâche `task_id`."""

    kind: str                     # "upsert" ou "delete"
    task_id: int
    entry_id: str | None = None   # rendez-vous existant, s'il est connu
    subject: str = ""
    start: _datetime | None = None
    minutes: int = 30
    private: bool = False


def _to_utc(local: _datetime) -> _datetime:
    """Heure murale locale (naïve) -> UTC aware. On renseigne StartUTC plutôt que
    Start : la conversion des dates naïves par pywin32 dépend de sa version."""
    return local.astimezone(_timezone.utc)


class OutlookSyncThread(QThread):
    """File d'opérations Outlook, exécutées une à une hors du thread de l'interface."""

    entry_saved = Signal(int, str)    # (task_id, EntryID) après création ou mise à jour
    entry_deleted = Signal(int)
    failed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._queue: "queue.Queue[OutlookOp | None]" = queue.Queue()
        # EntryID créés dans ce thread mais pas encore relus en base par l'appelant.
        self._known: dict[int, str] = {}

    @staticmethod
    def available() -> bool:
        return _OUTLOOK_AVAILABLE

    def submit(self, op: OutlookOp) -> None:
        if not _OUTLOOK_AVAILABLE:
            return
        if not self.isRunning():
            self.start()
        self._queue.put(op)

    def stop(self) -> None:
        """Termine les opérations en attente puis arrête le thread (fermeture d'Horizon)."""
        if self.isRunning():
            self._queue.put(None)
            self.wait(10_000)

    def run(self) -> None:
        _pythoncom.CoInitialize()
        try:
            outlook = None
            while True:
                op = self._queue.get()
                if op is None:
                    return
                try:
                    if outlook is None:
                        outlook = _win32com.Dispatch("Outlook.Application")
                    self._apply(outlook, op)
                except Exception as exc:  # Outlook fermé, profil absent, item supprimé…
                    outlook = None
                    self.failed.emit(str(exc))
        finally:
            _pythoncom.CoUninitialize()

    def _find(self, outlook, op: OutlookOp):
        entry_id = op.entry_id or self._known.get(op.task_id)
        if not entry_id:
            return None
        try:
            return outlook.GetNamespace("MAPI").GetItemFromID(entry_id)
        except Exception:
            return None  # supprimé à la main dans Outlook : on en recrée un

    def _apply(self, outlook, op: OutlookOp) -> None:
        item = self._find(outlook, op)
        if op.kind == "delete":
            if item is not None:
                item.Delete()
            self._known.pop(op.task_id, None)
            self.entry_deleted.emit(op.task_id)
            return

        if item is None:
            item = outlook.CreateItem(_OL_APPOINTMENT_ITEM)
            item.Categories = _CATEGORY
            item.BusyStatus = _OL_BUSY
            item.ReminderSet = False
        item.Subject = op.subject
        item.StartUTC = _to_utc(op.start)
        item.Duration = op.minutes
        item.Sensitivity = _OL_PRIVATE if op.private else _OL_NORMAL
        item.Save()
        self._known[op.task_id] = item.EntryID
        self.entry_saved.emit(op.task_id, item.EntryID)
