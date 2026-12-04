from dataclasses import dataclass, field, replace as _dc_replace
from datetime import date as _date, datetime as _datetime, timedelta as _timedelta

from PySide6.QtCore import QByteArray, QMimeData, QPoint, Qt, Signal, QThread, QTimer, QTime
from PySide6.QtGui import QColor, QDrag, QPainter, QPainterPath, QPen, QBrush
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget
from PySide6.QtCore import QRect, QRectF

from horizon import theme as _theme
from horizon.task import TASK_MIME
from horizon.outlook_sync import OutlookOp, OutlookSyncThread
from horizon.task_schedule import DEFAULT_SCHEDULE_MINUTES, TaskSchedule, TaskScheduleRepository

# Pas d'aimantation, en minutes, d'une tâche déposée ou redimensionnée sur la timeline.
_SNAP_MINUTES = 15
# Hauteur (px) de la poignée en bas d'une tâche planifiée qui change sa durée.
_RESIZE_GRIP = 6
# Durées proposées par le menu contextuel d'une tâche planifiée.
_DURATION_CHOICES = (15, 30, 45, 60, 90, 120, 180, 240)


def _format_duration(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    if not hours:
        return f"{mins} min"
    return f"{hours} h" if not mins else f"{hours} h {mins:02d}"

try:
    import win32com.client as _win32com
    import pythoncom as _pythoncom
    _OUTLOOK_AVAILABLE = True
except ImportError:
    _OUTLOOK_AVAILABLE = False


def _parse_attendees(raw: str) -> list[str]:
    """Split a semicolon-separated Outlook attendees string into a clean list of names."""
    if not raw:
        return []
    return [name.strip() for name in raw.split(";") if name.strip()]


@dataclass
class CalendarMeeting:
    start: _datetime
    end: _datetime
    subject: str
    required_attendees: list[str] = field(default_factory=list)
    optional_attendees: list[str] = field(default_factory=list)
    entry_id: str = ""  # EntryID Outlook : écarte les rendez-vous créés pour une tâche


class OutlookFetchWorker(QThread):
    meetings_ready = Signal(object, list)   # day, list[CalendarMeeting]
    fetch_failed = Signal(object, str)      # day, message

    def __init__(self, day: _date, parent=None) -> None:
        super().__init__(parent)
        self._day = day

    def run(self) -> None:
        if not _OUTLOOK_AVAILABLE:
            self.fetch_failed.emit(self._day, "pywin32 not installed")
            return
        try:
            self._fetch()
        except Exception as exc:
            self.fetch_failed.emit(self._day, str(exc))

    def _fetch(self) -> None:
        _pythoncom.CoInitialize()
        try:
            outlook = _win32com.Dispatch("Outlook.Application")
            ns = outlook.GetNamespace("MAPI")
            cal = ns.GetDefaultFolder(9)  # olFolderCalendar
            start_str = self._day.strftime("%m/%d/%Y 12:00 AM")
            end_str = self._day.strftime("%m/%d/%Y 11:59 PM")
            items = cal.Items
            items.IncludeRecurrences = True
            items.Sort("[Start]")
            restricted = items.Restrict(
                f"[Start] >= '{start_str}' AND [Start] <= '{end_str}'"
            )
            meetings: list[CalendarMeeting] = []
            for appt in restricted:
                try:
                    meetings.append(CalendarMeeting(
                        start=appt.Start,
                        end=appt.End,
                        subject=appt.Subject or "(No title)",
                        required_attendees=_parse_attendees(appt.RequiredAttendees),
                        optional_attendees=_parse_attendees(appt.OptionalAttendees),
                        entry_id=appt.EntryID or "",
                    ))
                except Exception:
                    continue
            self.meetings_ready.emit(self._day, meetings)
        finally:
            _pythoncom.CoUninitialize()


class CalendarTimelineWidget(QWidget):
    HOUR_HEIGHT = 60
    LABEL_WIDTH = 44
    START_HOUR = 7
    END_HOUR = 21

    create_note_requested = Signal(object)  # emits CalendarMeeting
    task_dropped = Signal(int, object)      # (task_id, start: datetime)
    task_unschedule_requested = Signal(int)
    task_open_requested = Signal(int)
    task_duration_changed = Signal(int, int)  # (task_id, minutes)
    task_private_toggled = Signal(int, bool)  # (task_id, rendez-vous Outlook privé)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._meetings: list[CalendarMeeting] = []
        self._tasks: list[TaskSchedule] = []
        self._day = _date.today()
        self._layout_cache: list[tuple] = []  # list of (CalendarMeeting | TaskSchedule, QRect)
        self._drop_start: _datetime | None = None  # aperçu du créneau pendant un glisser
        self._drop_minutes = DEFAULT_SCHEDULE_MINUTES
        self._press_task: TaskSchedule | None = None
        self._press_pos = QPoint()
        self._resize_task: TaskSchedule | None = None  # tâche dont on tire le bord bas
        self._outlook_enabled = False  # menu « Entrée Outlook privée »
        self.setAcceptDrops(True)
        self.setMouseTracking(True)  # curseur de redimensionnement au survol du bord bas
        self.setFixedHeight((self.END_HOUR - self.START_HOUR) * self.HOUR_HEIGHT)
        self._repaint_timer = QTimer(self)
        self._repaint_timer.setInterval(60 * 1000)
        self._repaint_timer.timeout.connect(self.update)
        self._repaint_timer.start()

    def set_meetings(self, meetings: list[CalendarMeeting], day: _date) -> None:
        self._meetings = meetings
        self._day = day
        self._layout_cache = []
        self.update()

    def set_tasks(self, tasks: list[TaskSchedule]) -> None:
        """Tâches planifiées du jour affiché, dessinées à côté des réunions."""
        self._tasks = tasks
        self._layout_cache = []
        self.update()

    def _time_at(self, y: int, duration: int = DEFAULT_SCHEDULE_MINUTES) -> _datetime:
        """Heure (aimantée au quart d'heure) correspondant à une ordonnée de la timeline,
        bornée pour qu'un créneau de `duration` minutes tienne avant la fin de journée."""
        minutes = int(self.START_HOUR * 60 + y * 60 / self.HOUR_HEIGHT)
        minutes = round(minutes / _SNAP_MINUTES) * _SNAP_MINUTES
        latest = self.END_HOUR * 60 - min(duration, (self.END_HOUR - self.START_HOUR) * 60)
        minutes = max(self.START_HOUR * 60, min(minutes, latest))
        return _datetime.combine(self._day, _datetime.min.time()) + _timedelta(minutes=minutes)

    def _y_for(self, moment: _datetime) -> float:
        return (moment.hour + moment.minute / 60.0 - self.START_HOUR) * self.HOUR_HEIGHT

    # ── Glisser-déposer de tâches ──────────────────────────────────────────

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(TASK_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if not event.mimeData().hasFormat(TASK_MIME):
            event.ignore()
            return
        event.acceptProposedAction()
        # Une tâche déjà planifiée garde sa durée quand on la déplace.
        self._drop_minutes = self._duration_of(self._mime_task_id(event.mimeData()))
        start = self._time_at(event.position().toPoint().y(), self._drop_minutes)
        if start != self._drop_start:
            self._drop_start = start
            self.update()

    def dragLeaveEvent(self, event) -> None:
        self._drop_start = None
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._drop_start = None
        self.update()
        if not event.mimeData().hasFormat(TASK_MIME):
            event.ignore()
            return
        task_id = self._mime_task_id(event.mimeData())
        if task_id is None:
            event.ignore()
            return
        event.acceptProposedAction()
        duration = self._duration_of(task_id)
        self.task_dropped.emit(task_id, self._time_at(event.position().toPoint().y(), duration))

    @staticmethod
    def _mime_task_id(mime) -> int | None:
        try:
            return int(mime.data(TASK_MIME).data().decode())
        except ValueError:
            return None

    def _duration_of(self, task_id: int | None) -> int:
        for task in self._tasks:
            if task.task_id == task_id:
                return task.minutes
        return DEFAULT_SCHEDULE_MINUTES

    def _task_rect(self, task_id: int) -> QRect | None:
        for item, rect in self._layout_cache:
            if isinstance(item, TaskSchedule) and item.task_id == task_id:
                return rect
        return None

    def _resize_handle_at(self, pos: QPoint) -> TaskSchedule | None:
        """Tâche planifiée dont la poignée du bas (changement de durée) est sous `pos`."""
        for item, rect in self._layout_cache:
            if (
                isinstance(item, TaskSchedule)
                and rect.left() <= pos.x() <= rect.right()
                and rect.bottom() - _RESIZE_GRIP <= pos.y() <= rect.bottom() + 2
            ):
                return item
        return None

    def _task_at(self, pos: QPoint) -> TaskSchedule | None:
        for item, rect in self._layout_cache:
            if isinstance(item, TaskSchedule) and rect.contains(pos):
                return item
        return None

    @staticmethod
    def _compute_columns(meetings: list) -> list:
        """Returns [(meeting, col_index, total_cols), ...] for side-by-side layout.

        Les heures sont comparées sans fuseau : les réunions Outlook arrivent avec un
        tzinfo (pywintypes), les tâches planifiées sans, et Python refuse de comparer
        les deux. Seule l'heure murale compte pour la timeline.
        """
        if not meetings:
            return []

        def start(m):
            return m.start.replace(tzinfo=None)

        def end(m):
            return m.end.replace(tzinfo=None)

        sorted_m = sorted(meetings, key=start)
        # Greedily assign each meeting to the first column whose last event ended
        col_ends: list = []
        assignments: list[int] = []
        for m in sorted_m:
            assigned = next(
                (i for i, col_end in enumerate(col_ends) if start(m) >= col_end), None
            )
            if assigned is None:
                assigned = len(col_ends)
                col_ends.append(end(m))
            else:
                col_ends[assigned] = end(m)
            assignments.append(assigned)
        # Group into overlap clusters so each cluster shares the same total_cols
        clusters: list[list[int]] = []
        current: list[int] = [0]
        cluster_end = end(sorted_m[0])
        for i in range(1, len(sorted_m)):
            if start(sorted_m[i]) < cluster_end:
                current.append(i)
                cluster_end = max(cluster_end, end(sorted_m[i]))
            else:
                clusters.append(current)
                current = [i]
                cluster_end = end(sorted_m[i])
        clusters.append(current)
        result = []
        for cluster in clusters:
            total_cols = max(assignments[i] for i in cluster) + 1
            for i in cluster:
                result.append((sorted_m[i], assignments[i], total_cols))
        return result

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        event_left = self.LABEL_WIDTH + 4
        event_right = w - 2

        t = _theme.current()
        painter.fillRect(self.rect(), QColor(t.calendar_bg))

        for hour in range(self.START_HOUR, self.END_HOUR + 1):
            y = (hour - self.START_HOUR) * self.HOUR_HEIGHT
            if hour == 0:
                label = "12 AM"
            elif hour < 12:
                label = f"{hour} AM"
            elif hour == 12:
                label = "12 PM"
            else:
                label = f"{hour - 12} PM"

            painter.setPen(QColor(t.calendar_label))
            painter.drawText(
                QRect(0, y - 7, self.LABEL_WIDTH - 4, 14),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            painter.setPen(QPen(QColor(t.calendar_hour_line), 1))
            painter.drawLine(self.LABEL_WIDTH, y, w, y)

            if hour < self.END_HOUR:
                half_y = y + self.HOUR_HEIGHT // 2
                painter.setPen(QPen(QColor(t.calendar_half_hour_line), 1, Qt.PenStyle.DotLine))
                painter.drawLine(self.LABEL_WIDTH, half_y, w, half_y)

        available_w = event_right - event_left
        self._layout_cache = []
        # Un rendez-vous Outlook créé pour une tâche planifiée n'est dessiné qu'une fois,
        # sous sa forme de tâche.
        task_entries = {t.outlook_entry_id for t in self._tasks if t.outlook_entry_id}
        meetings = [m for m in self._meetings if not (m.entry_id and m.entry_id in task_entries)]
        for meeting, col, total_cols in self._compute_columns(meetings + self._tasks):
            start_frac = meeting.start.hour + meeting.start.minute / 60.0
            end_frac = meeting.end.hour + meeting.end.minute / 60.0
            y_top = max(0.0, (start_frac - self.START_HOUR) * self.HOUR_HEIGHT)
            y_bot = min(
                float((self.END_HOUR - self.START_HOUR) * self.HOUR_HEIGHT),
                (end_frac - self.START_HOUR) * self.HOUR_HEIGHT,
            )
            if y_bot <= y_top + 2:
                continue
            col_w = available_w / total_cols
            rect = QRect(
                int(event_left + col * col_w) + 1, int(y_top) + 1,
                int(col_w) - 2, int(y_bot - y_top) - 2,
            )
            self._layout_cache.append((meeting, rect))
            if isinstance(meeting, TaskSchedule):
                # Tâche planifiée : fond de la surface, liseré d'accent à gauche.
                painter.fillRect(rect, QColor(t.surface_bg))
                painter.setPen(QPen(QColor(t.accent_color), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
                painter.fillRect(QRect(rect.x(), rect.y(), 3, rect.height()), QColor(t.accent_color))
                # Poignée de durée : petit trait centré sur le bord bas.
                grip_w = min(24, rect.width() // 3)
                painter.fillRect(
                    QRect(rect.center().x() - grip_w // 2, rect.bottom() - 3, grip_w, 2),
                    QColor(t.accent_color),
                )
                painter.setPen(QColor(t.text))
                span = f"{meeting.start:%H:%M}–{meeting.end:%H:%M}"
                label = f"☐ {meeting.title}\n{span}" if rect.height() >= 34 else f"☐ {meeting.title}  {span}"
            else:
                painter.fillRect(rect, QColor(t.calendar_event_bg))
                painter.setPen(QColor(t.calendar_event_text))
                label = meeting.subject
            painter.drawText(
                rect.adjusted(6, 3, -3, -3),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                label,
            )

        if self._drop_start is not None:
            y_top = int(self._y_for(self._drop_start))
            height = int(self._drop_minutes * self.HOUR_HEIGHT / 60)
            preview = QRect(event_left + 1, y_top + 1, available_w - 2, height - 2)
            accent = QColor(t.accent_color)
            fill = QColor(accent)
            fill.setAlpha(40)
            painter.fillRect(preview, fill)
            painter.setPen(QPen(accent, 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(preview)
            painter.drawText(
                preview.adjusted(6, 2, -3, -2),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._drop_start.strftime("%H:%M"),
            )

        now = QTime.currentTime()
        current_frac = now.hour() + now.minute() / 60.0
        if self._day == _date.today() and self.START_HOUR <= current_frac <= self.END_HOUR:
            cy = int((current_frac - self.START_HOUR) * self.HOUR_HEIGHT)
            painter.setPen(QPen(QColor(t.calendar_now_line), 1))
            painter.drawLine(self.LABEL_WIDTH, cy, w, cy)
            path = QPainterPath()
            path.moveTo(self.LABEL_WIDTH - 1, cy - 5)
            path.lineTo(self.LABEL_WIDTH + 5, cy)
            path.lineTo(self.LABEL_WIDTH - 1, cy + 5)
            path.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(t.calendar_now_line)))
            painter.drawPath(path)

    def mousePressEvent(self, event) -> None:
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._resize_handle_at(pos)
            if handle is not None:
                # Tirer le bord bas change la durée (copie locale, enregistrée au relâché).
                self._resize_task = _dc_replace(handle)
                self._tasks = [self._resize_task if t.task_id == handle.task_id else t for t in self._tasks]
                return
            # Une tâche planifiée se déplace en la glissant ailleurs sur la timeline.
            self._press_task = self._task_at(pos)
            self._press_pos = pos
        if event.button() == Qt.MouseButton.RightButton and self._layout_cache:
            for meeting, rect in self._layout_cache:
                if rect.contains(pos):
                    menu = QMenu(self)
                    if isinstance(meeting, TaskSchedule):
                        open_action = menu.addAction("Ouvrir la tâche")
                        open_action.triggered.connect(
                            lambda checked=False, tid=meeting.task_id: self.task_open_requested.emit(tid)
                        )
                        duration_menu = menu.addMenu("Durée")
                        for minutes in _DURATION_CHOICES:
                            action = duration_menu.addAction(_format_duration(minutes))
                            action.setCheckable(True)
                            action.setChecked(minutes == meeting.minutes)
                            action.triggered.connect(
                                lambda checked=False, tid=meeting.task_id, m=minutes:
                                    self.task_duration_changed.emit(tid, m)
                            )
                        if self._outlook_enabled:
                            private_action = menu.addAction("Entrée Outlook privée")
                            private_action.setCheckable(True)
                            private_action.setChecked(meeting.outlook_private)
                            private_action.triggered.connect(
                                lambda checked=False, tid=meeting.task_id:
                                    self.task_private_toggled.emit(tid, checked)
                            )
                        remove_action = menu.addAction("Retirer du calendrier")
                        remove_action.triggered.connect(
                            lambda checked=False, tid=meeting.task_id: self.task_unschedule_requested.emit(tid)
                        )
                    else:
                        action = menu.addAction("Create note")
                        action.triggered.connect(
                            lambda checked=False, m=meeting: self.create_note_requested.emit(m)
                        )
                    menu.exec(event.globalPosition().toPoint())
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._resize_task is not None:
            task = self._resize_task
            end_minutes = int(self.START_HOUR * 60 + pos.y() * 60 / self.HOUR_HEIGHT)
            end_minutes = round(end_minutes / _SNAP_MINUTES) * _SNAP_MINUTES
            start_minutes = task.start.hour * 60 + task.start.minute
            end_minutes = min(end_minutes, self.END_HOUR * 60)
            minutes = max(_SNAP_MINUTES, end_minutes - start_minutes)
            if minutes != task.minutes:
                task.minutes = minutes
                self.update()
            return
        if not event.buttons():
            on_handle = self._resize_handle_at(pos) is not None
            if on_handle:
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            else:
                self.unsetCursor()
        task = self._press_task
        if (
            task is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._press_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._press_task = None
            mime = QMimeData()
            mime.setData(TASK_MIME, QByteArray(str(task.task_id).encode()))
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.MoveAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._press_task = None
        if self._resize_task is not None:
            task, self._resize_task = self._resize_task, None
            self.task_duration_changed.emit(task.task_id, task.minutes)
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        if self._resize_task is None:
            self.unsetCursor()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        task = self._task_at(event.position().toPoint())
        if task is not None:
            self.task_open_requested.emit(task.task_id)
            return
        super().mouseDoubleClickEvent(event)


class MeetingsWidget(QWidget):
    _REFRESH_MS = 60 * 1000

    create_note_requested = Signal(object)
    task_open_requested = Signal(int)
    outlook_sync_failed = Signal(str)

    def __init__(
        self,
        schedule_repo: TaskScheduleRepository | None = None,
        prefs=None,
        outlook_sync: OutlookSyncThread | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._schedule_repo = schedule_repo
        self._prefs = prefs
        self._outlook_sync = outlook_sync
        if outlook_sync is not None:
            outlook_sync.entry_saved.connect(self._on_outlook_entry_saved)
            outlook_sync.failed.connect(self.outlook_sync_failed)
        self._worker: OutlookFetchWorker | None = None
        self._pending_refresh = False
        self._day = _date.today()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 8, 0, 0)
        outer.setSpacing(4)

        nav = QHBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(4)

        self._prev_btn = QPushButton("‹")
        self._prev_btn.setToolTip("Previous day")
        self._prev_btn.setFixedWidth(28)
        self._prev_btn.clicked.connect(lambda: self._set_day(self._day - _timedelta(days=1)))
        nav.addWidget(self._prev_btn)

        self._date_label = QLabel()
        font = self._date_label.font()
        font.setBold(True)
        self._date_label.setFont(font)
        self._date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addWidget(self._date_label, stretch=1)

        self._today_btn = QPushButton("Today")
        self._today_btn.setToolTip("Back to today")
        self._today_btn.clicked.connect(lambda: self._set_day(_date.today()))
        nav.addWidget(self._today_btn)

        self._next_btn = QPushButton("›")
        self._next_btn.setToolTip("Next day")
        self._next_btn.setFixedWidth(28)
        self._next_btn.clicked.connect(lambda: self._set_day(self._day + _timedelta(days=1)))
        nav.addWidget(self._next_btn)

        outer.addLayout(nav)
        self._update_nav()

        self._timeline = CalendarTimelineWidget()
        self._timeline.create_note_requested.connect(self.create_note_requested)
        self._timeline.task_dropped.connect(self._on_task_dropped)
        self._timeline.task_unschedule_requested.connect(self._on_task_unschedule)
        self._timeline.task_open_requested.connect(self.task_open_requested)
        self._timeline.task_duration_changed.connect(self._on_task_duration_changed)
        self._timeline.task_private_toggled.connect(self._on_task_private_toggled)
        self._timeline._outlook_enabled = outlook_sync is not None and OutlookSyncThread.available()
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._timeline)
        outer.addWidget(self._scroll, stretch=1)

        self._status_label = QLabel()
        self._status_label.setWordWrap(True)
        self._status_label.hide()
        outer.addWidget(self._status_label)

        self._timer = QTimer(self)
        self._timer.setInterval(self._REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _update_nav(self) -> None:
        is_today = self._day == _date.today()
        label = self._day.strftime("%a %d %b %Y")
        self._date_label.setText(f"Today · {label}" if is_today else label)
        self._today_btn.setVisible(not is_today)

    def _set_day(self, day: _date) -> None:
        self._day = day
        self._update_nav()
        self.refresh()

    def refresh_tasks(self) -> None:
        """Relit les tâches planifiées du jour affiché (Outlook n'est pas sollicité)."""
        if self._schedule_repo is not None:
            self._timeline.set_tasks(self._schedule_repo.list_for_day(self._day))

    def _on_task_dropped(self, task_id: int, start: _datetime) -> None:
        if self._schedule_repo is None:
            return
        existing = self._schedule_repo.get(task_id)
        if existing is None:
            # Nouvelle planification : le mode choisi dans les Paramètres décide si un
            # rendez-vous Outlook est créé, et s'il est privé.
            self._schedule_repo.schedule(
                task_id, start, DEFAULT_SCHEDULE_MINUTES,
                outlook_private=self._outlook_mode() == "private",
            )
            if self._outlook_mode() != "off":
                self._sync_to_outlook(task_id)
        else:
            self._schedule_repo.schedule(task_id, start, existing.minutes)
            self._sync_to_outlook(task_id, only_if_linked=True)
        self.refresh_tasks()

    def _on_task_duration_changed(self, task_id: int, minutes: int) -> None:
        if self._schedule_repo is None:
            return
        self._schedule_repo.set_duration(task_id, minutes)
        self._sync_to_outlook(task_id, only_if_linked=True)
        self.refresh_tasks()

    def _on_task_private_toggled(self, task_id: int, private: bool) -> None:
        if self._schedule_repo is None:
            return
        self._schedule_repo.set_outlook_private(task_id, private)
        # Crée le rendez-vous s'il n'existait pas (synchronisation désactivée au départ).
        self._sync_to_outlook(task_id)
        self.refresh_tasks()

    def _on_task_unschedule(self, task_id: int) -> None:
        if self._schedule_repo is None:
            return
        existing = self._schedule_repo.get(task_id)
        self._schedule_repo.unschedule(task_id)
        if existing is not None and self._outlook_sync is not None:
            # Même sans EntryID en base : une création encore dans la file sera retrouvée
            # par le thread (il garde les EntryID qu'il a créés).
            self._outlook_sync.submit(OutlookOp("delete", task_id, entry_id=existing.outlook_entry_id))
        self.refresh_tasks()

    # ── Outlook ─────────────────────────────────────────────────────────────

    def _outlook_mode(self) -> str:
        if self._outlook_sync is None or not OutlookSyncThread.available() or self._prefs is None:
            return "off"
        return self._prefs.outlook_sync

    def _sync_to_outlook(self, task_id: int, only_if_linked: bool = False) -> None:
        """Reporte le créneau d'une tâche dans Outlook. `only_if_linked` : seulement si
        un rendez-vous existe déjà (déplacement, durée) ; la création suit les Paramètres."""
        if self._outlook_sync is None or not OutlookSyncThread.available():
            return
        schedule = self._schedule_repo.get(task_id)
        if schedule is None:
            return
        if only_if_linked and not schedule.outlook_entry_id and self._outlook_mode() == "off":
            return
        self._outlook_sync.submit(OutlookOp(
            "upsert", task_id,
            entry_id=schedule.outlook_entry_id,
            subject=schedule.title,
            start=schedule.start,
            minutes=schedule.minutes,
            private=schedule.outlook_private,
        ))

    def _on_outlook_entry_saved(self, task_id: int, entry_id: str) -> None:
        if self._schedule_repo is None or self._schedule_repo.get(task_id) is None:
            return  # retirée du calendrier entre-temps : la suppression suit dans la file
        self._schedule_repo.set_outlook_entry(task_id, entry_id)
        self.refresh_tasks()

    def refresh(self) -> None:
        self._update_nav()
        self.refresh_tasks()
        if self._worker is not None and self._worker.isRunning():
            self._pending_refresh = True
            return
        self._worker = OutlookFetchWorker(self._day, self)
        self._worker.meetings_ready.connect(self._on_meetings_ready)
        self._worker.fetch_failed.connect(self._on_fetch_failed)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _on_worker_finished(self) -> None:
        if self._pending_refresh:
            self._pending_refresh = False
            self.refresh()

    def _on_meetings_ready(self, day: _date, meetings: list) -> None:
        if day != self._day:
            return
        self._status_label.hide()
        self._timeline.set_meetings(meetings, day)
        QTimer.singleShot(0, self._scroll_to_relevant_hour)

    def _on_fetch_failed(self, day: _date, message: str) -> None:
        if day != self._day:
            return
        self._timeline.set_meetings([], day)
        self._status_label.setText(f"Outlook unavailable\n{message}")
        self._status_label.show()

    def _scroll_to_relevant_hour(self) -> None:
        if self._day == _date.today():
            now = QTime.currentTime()
            frac = now.hour() + now.minute() / 60.0
        else:
            frac = 8.0
        y = int((frac - CalendarTimelineWidget.START_HOUR) * CalendarTimelineWidget.HOUR_HEIGHT)
        self._scroll.verticalScrollBar().setValue(max(0, y - 30))
