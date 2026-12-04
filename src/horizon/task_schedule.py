from dataclasses import dataclass
from datetime import date as _date, datetime as _datetime, timedelta as _timedelta

from horizon.database import Database


# Durée d'un créneau posé par glisser-déposer d'une tâche sur le calendrier.
DEFAULT_SCHEDULE_MINUTES = 30
MIN_SCHEDULE_MINUTES = 15


@dataclass
class TaskSchedule:
    """Créneau du calendrier réservé à une tâche (au plus un par tâche)."""

    task_id: int
    start:   _datetime
    minutes: int = DEFAULT_SCHEDULE_MINUTES
    title:   str = ""   # titre de la tâche, lu par jointure ; non stocké ici
    outlook_entry_id: str | None = None  # rendez-vous Outlook associé (outlook_sync.py)
    outlook_private: bool = False        # rendez-vous Outlook marqué privé

    @property
    def end(self) -> _datetime:
        return self.start + _timedelta(minutes=self.minutes)


class TaskScheduleRepository:
    """Planification des tâches dans le calendrier de la fenêtre principale.

    Stockée à part de `tasks` : une tâche non planifiée n'a pas de ligne, et
    replanifier une tâche remplace son créneau précédent.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    def schedule(
        self,
        task_id: int,
        start: _datetime,
        minutes: int = DEFAULT_SCHEDULE_MINUTES,
        outlook_private: bool | None = None,
    ) -> TaskSchedule:
        """Planifie ou déplace une tâche. `outlook_private` None garde la valeur
        existante (False pour une nouvelle planification) ; l'EntryID Outlook est gardé."""
        start = start.replace(second=0, microsecond=0)
        self._db.conn.execute(
            "INSERT INTO task_schedules (task_id, start, minutes, outlook_private) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(task_id) DO UPDATE SET start = excluded.start, minutes = excluded.minutes"
            + (", outlook_private = excluded.outlook_private" if outlook_private is not None else ""),
            (task_id, start.isoformat(timespec="minutes"), minutes, int(bool(outlook_private))),
        )
        self._db.conn.commit()
        return self.get(task_id) or TaskSchedule(task_id, start, minutes)

    def set_outlook_entry(self, task_id: int, entry_id: str | None) -> None:
        self._db.conn.execute(
            "UPDATE task_schedules SET outlook_entry_id = ? WHERE task_id = ?", (entry_id, task_id)
        )
        self._db.conn.commit()

    def set_outlook_private(self, task_id: int, private: bool) -> None:
        self._db.conn.execute(
            "UPDATE task_schedules SET outlook_private = ? WHERE task_id = ?", (int(private), task_id)
        )
        self._db.conn.commit()

    def set_duration(self, task_id: int, minutes: int) -> None:
        """Change la durée du créneau d'une tâche déjà planifiée (au moins un quart d'heure)."""
        self._db.conn.execute(
            "UPDATE task_schedules SET minutes = ? WHERE task_id = ?",
            (max(MIN_SCHEDULE_MINUTES, int(minutes)), task_id),
        )
        self._db.conn.commit()

    def unschedule(self, task_id: int) -> None:
        self._db.conn.execute("DELETE FROM task_schedules WHERE task_id = ?", (task_id,))
        self._db.conn.commit()

    def get(self, task_id: int) -> "TaskSchedule | None":
        row = self._db.conn.execute(
            "SELECT s.task_id, s.start, s.minutes, s.outlook_entry_id, s.outlook_private, t.title FROM task_schedules s"
            " JOIN tasks t ON t.id = s.task_id WHERE s.task_id = ?",
            (task_id,),
        ).fetchone()
        return self._from_row(row) if row is not None else None

    def list_for_day(self, day: _date) -> list[TaskSchedule]:
        """Créneaux qui commencent `day`, tâches archivées exclues."""
        start = _datetime.combine(day, _datetime.min.time())
        end = start + _timedelta(days=1)
        rows = self._db.conn.execute(
            "SELECT s.task_id, s.start, s.minutes, s.outlook_entry_id, s.outlook_private, t.title FROM task_schedules s"
            " JOIN tasks t ON t.id = s.task_id"
            " WHERE s.start >= ? AND s.start < ? AND t.archived = 0"
            " ORDER BY s.start",
            (start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes")),
        ).fetchall()
        return [self._from_row(r) for r in rows]

    @staticmethod
    def _from_row(row) -> TaskSchedule:
        return TaskSchedule(
            task_id=row["task_id"],
            start=_datetime.fromisoformat(row["start"]),
            minutes=row["minutes"],
            title=row["title"],
            outlook_entry_id=row["outlook_entry_id"],
            outlook_private=bool(row["outlook_private"]),
        )
