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

    def schedule(self, task_id: int, start: _datetime, minutes: int = DEFAULT_SCHEDULE_MINUTES) -> TaskSchedule:
        start = start.replace(second=0, microsecond=0)
        self._db.conn.execute(
            "INSERT INTO task_schedules (task_id, start, minutes) VALUES (?, ?, ?)"
            " ON CONFLICT(task_id) DO UPDATE SET start = excluded.start, minutes = excluded.minutes",
            (task_id, start.isoformat(timespec="minutes"), minutes),
        )
        self._db.conn.commit()
        return TaskSchedule(task_id, start, minutes)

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
            "SELECT s.task_id, s.start, s.minutes, t.title FROM task_schedules s"
            " JOIN tasks t ON t.id = s.task_id WHERE s.task_id = ?",
            (task_id,),
        ).fetchone()
        return self._from_row(row) if row is not None else None

    def list_for_day(self, day: _date) -> list[TaskSchedule]:
        """Créneaux qui commencent `day`, tâches archivées exclues."""
        start = _datetime.combine(day, _datetime.min.time())
        end = start + _timedelta(days=1)
        rows = self._db.conn.execute(
            "SELECT s.task_id, s.start, s.minutes, t.title FROM task_schedules s"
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
        )
