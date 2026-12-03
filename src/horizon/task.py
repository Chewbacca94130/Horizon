from dataclasses import dataclass, field
from enum import Enum

from horizon.database import Database
from horizon.tag import extract_tag_names as _extract_tag_names


class TaskState(Enum):
    New         = "New"
    In_Progress = "In-Progress"
    On_Hold     = "On hold"
    Completed   = "Completed"
    Cancelled   = "Cancelled"


# Status glyphs shared by the note renderer and the kanban cards
TASK_STATE_GLYPHS = {
    TaskState.New.value:         "○",
    TaskState.In_Progress.value: "◐",
    TaskState.On_Hold.value:     "⏸",
    TaskState.Completed.value:   "●",
    TaskState.Cancelled.value:   "✕",
}


# Type MIME d'une tâche glissée depuis un board (vers une autre colonne ou le calendrier).
TASK_MIME = "application/x-horizon-task-id"


class TaskPriority(Enum):
    Low    = "Low"
    Medium = "Medium"
    High   = "High"


class TaskBucket(Enum):
    Inbox     = "Inbox"
    Today     = "Today"
    On_Hold   = "On hold"
    Completed = "Completed"


@dataclass
class Task:
    id:          int | None
    project_id:  int
    title:       str
    description: str
    state:       TaskState
    priority:    TaskPriority
    bucket:      TaskBucket = field(default=TaskBucket.Inbox)
    order:       int = 0
    archived:    bool = False


class TaskRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        project_id: int,
        title: str,
        description: str = "",
        state: TaskState = TaskState.New,
        priority: TaskPriority = TaskPriority.Medium,
        bucket: TaskBucket = TaskBucket.Inbox,
        archived: bool = False,
    ) -> Task:
        row = self._db.conn.execute(
            'SELECT COALESCE(MAX("order"), 0) + 1000 AS next_order FROM tasks'
        ).fetchone()
        next_order: int = row["next_order"]
        cur = self._db.conn.execute(
            'INSERT INTO tasks (project_id, title, description, state, priority, bucket, "order", archived)'
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (project_id, title, description, state.value, priority.value, bucket.value, next_order, int(archived)),
        )
        task_id = cur.lastrowid
        self._db.conn.execute(
            "INSERT INTO search_index(type, entity_id, title, body) VALUES ('task', ?, ?, ?)",
            (task_id, title, description),
        )
        from horizon.tag import TagRepository
        TagRepository(self._db).set_for_task(task_id, _extract_tag_names(description))
        self._db.conn.commit()
        return Task(task_id, project_id, title, description, state, priority, bucket, next_order, archived)

    def get(self, task_id: int) -> "Task | None":
        row = self._db.conn.execute(
            'SELECT id, project_id, title, description, state, priority, bucket, "order", archived'
            " FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            return None
        return Task(
            id=row["id"],
            project_id=row["project_id"],
            title=row["title"],
            description=row["description"],
            state=TaskState(row["state"]),
            priority=TaskPriority(row["priority"]),
            bucket=TaskBucket(row["bucket"]),
            order=row["order"],
            archived=bool(row["archived"]),
        )

    def update(self, task: Task) -> None:
        self._db.conn.execute(
            "UPDATE tasks SET project_id=?, title=?, description=?, state=?, priority=?, bucket=?, archived=?"
            " WHERE id=?",
            (task.project_id, task.title, task.description, task.state.value, task.priority.value, task.bucket.value, int(task.archived), task.id),
        )
        self._db.conn.execute(
            "DELETE FROM search_index WHERE type = 'task' AND entity_id = ?", (task.id,)
        )
        self._db.conn.execute(
            "INSERT INTO search_index(type, entity_id, title, body) VALUES ('task', ?, ?, ?)",
            (task.id, task.title, task.description),
        )
        from horizon.tag import TagRepository
        TagRepository(self._db).set_for_task(task.id, _extract_tag_names(task.description))
        self._db.conn.commit()

    def duplicate(self, task: Task, project_id: int) -> Task:
        """Copy `task` (with its sub-tasks) into `project_id`, at the end of the order.

        The copy takes the field values of `task` as given, so unsaved edits are kept.
        It is never archived, even when the original is.
        """
        title = f"{task.title} (copy)"
        row = self._db.conn.execute(
            'SELECT COALESCE(MAX("order"), 0) + 1000 AS next_order FROM tasks'
        ).fetchone()
        next_order: int = row["next_order"]
        cur = self._db.conn.execute(
            'INSERT INTO tasks (project_id, title, description, state, priority, bucket, "order", archived)'
            " VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            (project_id, title, task.description, task.state.value, task.priority.value, task.bucket.value, next_order),
        )
        copy_id = cur.lastrowid
        self._db.conn.execute(
            "INSERT INTO search_index(type, entity_id, title, body) VALUES ('task', ?, ?, ?)",
            (copy_id, title, task.description),
        )
        from horizon.tag import TagRepository
        TagRepository(self._db).set_for_task(copy_id, _extract_tag_names(task.description))
        self._db.conn.execute(
            'INSERT INTO subtasks (task_id, title, completed, "order")'
            ' SELECT ?, title, completed, "order" FROM subtasks WHERE task_id = ?',
            (copy_id, task.id),
        )
        self._db.conn.commit()
        return Task(copy_id, project_id, title, task.description, task.state, task.priority, task.bucket, next_order, False)

    def delete(self, task_id: int) -> None:
        self._db.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        self._db.conn.execute(
            "DELETE FROM search_index WHERE type = 'task' AND entity_id = ?", (task_id,)
        )
        self._db.conn.commit()

    def list_for_project(self, project_id: int, archived_only: bool | None = None) -> list[Task]:
        # archived_only=None : toutes les tâches ; True : les archivées ; False : les actives.
        sql = ('SELECT id, project_id, title, description, state, priority, bucket, "order", archived'
               ' FROM tasks WHERE project_id = ?')
        params: tuple = (project_id,)
        if archived_only is not None:
            sql += " AND archived = ?"
            params = (project_id, int(archived_only))
        sql += ' ORDER BY "order"'
        rows = self._db.conn.execute(sql, params).fetchall()
        return [
            Task(
                id=r["id"],
                project_id=r["project_id"],
                title=r["title"],
                description=r["description"],
                state=TaskState(r["state"]),
                priority=TaskPriority(r["priority"]),
                bucket=TaskBucket(r["bucket"]),
                order=r["order"],
                archived=bool(r["archived"]),
            )
            for r in rows
        ]

    def list_all(self, archived_only: bool = False) -> list[Task]:
        rows = self._db.conn.execute(
            'SELECT tasks.id, tasks.project_id, tasks.title, tasks.description, tasks.state,'
            ' tasks.priority, tasks.bucket, tasks."order", tasks.archived'
            ' FROM tasks JOIN projects ON tasks.project_id = projects.id'
            ' WHERE tasks.archived = ? AND projects.archived = 0 ORDER BY tasks."order"',
            (int(archived_only),),
        ).fetchall()
        return [
            Task(
                id=r["id"],
                project_id=r["project_id"],
                title=r["title"],
                description=r["description"],
                state=TaskState(r["state"]),
                priority=TaskPriority(r["priority"]),
                bucket=TaskBucket(r["bucket"]),
                order=r["order"],
                archived=bool(r["archived"]),
            )
            for r in rows
        ]

    def set_order_for_bucket(self, bucket: TaskBucket, task_ids: list[int]) -> None:
        for i, tid in enumerate(task_ids):
            self._db.conn.execute(
                'UPDATE tasks SET "order" = ? WHERE id = ?',
                (i * 1000, tid),
            )
        self._db.conn.commit()

    def swap_order(self, task_id_a: int, task_id_b: int) -> None:
        row_a = self._db.conn.execute(
            'SELECT "order" FROM tasks WHERE id = ?', (task_id_a,)
        ).fetchone()
        row_b = self._db.conn.execute(
            'SELECT "order" FROM tasks WHERE id = ?', (task_id_b,)
        ).fetchone()
        if row_a is None or row_b is None:
            return
        self._db.conn.execute(
            'UPDATE tasks SET "order" = ? WHERE id = ?', (row_b["order"], task_id_a)
        )
        self._db.conn.execute(
            'UPDATE tasks SET "order" = ? WHERE id = ?', (row_a["order"], task_id_b)
        )
        self._db.conn.commit()


@dataclass
class Subtask:
    id:        int | None
    task_id:   int
    title:     str
    completed: bool


class SubtaskRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, task_id: int, title: str) -> "Subtask":
        row = self._db.conn.execute(
            'SELECT COALESCE(MAX("order"), 0) + 10 AS next_order FROM subtasks WHERE task_id = ?',
            (task_id,),
        ).fetchone()
        next_order: int = row["next_order"]
        cur = self._db.conn.execute(
            'INSERT INTO subtasks (task_id, title, completed, "order") VALUES (?, ?, 0, ?)',
            (task_id, title, next_order),
        )
        self._db.conn.commit()
        return Subtask(id=cur.lastrowid, task_id=task_id, title=title, completed=False)

    def list_for_task(self, task_id: int) -> "list[Subtask]":
        rows = self._db.conn.execute(
            'SELECT id, task_id, title, completed FROM subtasks WHERE task_id = ? ORDER BY "order"',
            (task_id,),
        ).fetchall()
        return [
            Subtask(id=r["id"], task_id=r["task_id"], title=r["title"], completed=bool(r["completed"]))
            for r in rows
        ]

    def set_order_for_task(self, task_id: int, subtask_ids: list) -> None:
        for i, sid in enumerate(subtask_ids):
            self._db.conn.execute(
                'UPDATE subtasks SET "order" = ? WHERE id = ? AND task_id = ?',
                (i * 10, sid, task_id),
            )
        self._db.conn.commit()

    def set_completed(self, subtask_id: int, completed: bool) -> None:
        self._db.conn.execute(
            "UPDATE subtasks SET completed = ? WHERE id = ?",
            (1 if completed else 0, subtask_id),
        )
        self._db.conn.commit()

    def update_title(self, subtask_id: int, title: str) -> None:
        self._db.conn.execute(
            "UPDATE subtasks SET title = ? WHERE id = ?",
            (title, subtask_id),
        )
        self._db.conn.commit()

    def delete(self, subtask_id: int) -> None:
        self._db.conn.execute("DELETE FROM subtasks WHERE id = ?", (subtask_id,))
        self._db.conn.commit()
