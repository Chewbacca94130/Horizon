import ctypes
import ctypes.wintypes
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QFont, QFontDatabase, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QSplitter, QStackedWidget, QVBoxLayout, QWidget

from horizon import theme as _theme
from horizon import updater
from horizon.attachment import AttachmentRepository
from horizon.database import Database
from horizon.diagram import DiagramRepository
from horizon.dialogs import AlertDialog, ConfirmDialog, NoteFormatDialog
from horizon.document import DocumentRepository
from horizon.folder import FolderRepository
from horizon.image import ImageRepository
from horizon.note import NoteFormat, NoteRepository, NoteVersionRepository
from horizon.note_task import NoteTaskRepository
from horizon.preferences import UI_FONT_SIZE_DEFAULT, Preferences
from horizon.project import ProjectRepository
from horizon.outlook_sync import OutlookSyncThread
from horizon.restart import schedule_relaunch
from horizon.search import SearchRepository
from horizon.shortcuts import SHORTCUTS, SHORTCUTS_BY_ID
from horizon.tag import TagRepository
from horizon.task import SubtaskRepository, TaskRepository
from horizon.task_filter import TaskFilterRepository
from horizon.task_schedule import TaskScheduleRepository
from horizon.widgets.task_filters import TaskFilterModel
from horizon.titlebar import TitleBar, native_hit_test
from horizon.widgets import CalendarMeeting, CommandBar, HomeWidget, NoteDetailWidget, NotesListWidget, ProjectDetailWidget, ProjectListWidget, RightPanelWidget, SearchResultsWidget
from horizon.widgets.tags import TagsWidget
from horizon.deliverable import DeliverableRepository
from horizon.deliverable_template import DeliverableTemplateRepository
from horizon.widgets.deliverables import (
    DeliverablesWidget,
    DeliverableDetailWidget,
    DeliverableTemplatesListWidget,
    DeliverableTemplateDetailWidget,
)
from horizon.widgets.markdown import markdown_to_storage_html
from horizon.widgets.media import MediaWidget
from horizon.archimate import ArchimateModelRepository
from horizon.widgets.archimate import ArchimateWidget
from horizon.widgets.debug_drop import DebugDropWidget
from horizon.widgets.diagrams import DiagramEditorWidget, DiagramsListWidget
from horizon.widgets.settings import PROJECT_BAR_LABELS, THEME_LABELS, SettingsDialog, ShortcutsDialog, VersionDialog
from horizon.widgets.updates import UpdateCheckWorker, UpdateDialog
from horizon.toast import ToastNotification
from horizon.pin_border import PinBorderOverlay
from horizon.note_window import NoteWindow

# ── Pin-window hotkey Win32 constants ─────────────────────────────────────────
_WM_HOTKEY      = 0x0312
_MOD_ALT        = 0x0001
_MOD_CONTROL    = 0x0002
_MOD_SHIFT      = 0x0004
_MOD_WIN        = 0x0008
_GWL_EXSTYLE    = -20
_WS_EX_TOPMOST  = 0x00000008
_HWND_TOPMOST   = ctypes.c_void_p(-1)
_HWND_NOTOPMOST = ctypes.c_void_p(-2)
_SWP_NOSIZE     = 0x0001
_SWP_NOMOVE     = 0x0002
_SWP_NOACTIVATE = 0x0010
_PIN_HOTKEY_ID  = 1
_SW_RESTORE     = 9

# Taille rendue à une fenêtre qui était masquée lors de l'enregistrement de la disposition.
_DEFAULT_PANEL_SIZE = 240

_MOD_MAP = {"alt": _MOD_ALT, "ctrl": _MOD_CONTROL, "shift": _MOD_SHIFT, "win": _MOD_WIN}


def _modifiers_to_flags(modifiers: list[str]) -> int:
    result = 0
    for m in modifiers:
        result |= _MOD_MAP.get(m.lower(), 0)
    return result


def _build_meeting_note_body(meeting: CalendarMeeting) -> str:
    sections: list[str] = []
    if meeting.required_attendees:
        lines = ["**Required**"] + [f"- {name}" for name in meeting.required_attendees]
        sections.append("\n".join(lines))
    if meeting.optional_attendees:
        lines = ["**Optional**"] + [f"- {name}" for name in meeting.optional_attendees]
        sections.append("\n".join(lines))
    if not sections:
        return ""
    return "## Participants\n\n" + "\n\n".join(sections)


class MainWindow(QMainWindow):
    def __init__(self, db: Database) -> None:
        self._db = db
        self._prefs = Preferences()
        _theme.init(self._prefs.theme_mode)
        self._loaded_theme_variant = _theme.resolve_variant(self._prefs.theme_mode)
        self._restart_offered_for: str | None = None
        QApplication.instance().setStyleSheet(_theme.make_stylesheet(_theme.current()))
        QFontDatabase.addApplicationFont(":/fonts/JetBrainsMono-Regular.ttf")
        self._apply_font_size()
        super().__init__()
        # Keep WS_OVERLAPPEDWINDOW (includes WS_THICKFRAME + WS_CAPTION) so that
        # Windows Aero snap and Win+arrow shortcuts work. The native title bar and
        # borders are hidden by returning 0 in WM_NCCALCSIZE (see nativeEvent).
        self.setWindowIcon(QIcon(":/icons/Horizon_Icon.png"))
        w, h = self._prefs.window_size
        self.resize(w, h)
        if self._prefs.window_maximized:
            self.showMaximized()

        self._proj_repo = ProjectRepository(db)
        task_repo = TaskRepository(db)
        self._task_repo = task_repo
        subtask_repo = SubtaskRepository(db)
        # Sélection de filtres « Default » partagée par le board ALL TASKS et celui des projets.
        self._task_filter_model = TaskFilterModel(TaskFilterRepository(db), self)
        self._subtask_repo = subtask_repo
        self._note_repo = NoteRepository(db)
        self._note_version_repo = NoteVersionRepository(db)
        self._note_task_repo = NoteTaskRepository(db)
        self._folder_repo = FolderRepository(db)
        self._tag_repo = TagRepository(db)
        image_repo = ImageRepository(db)
        self._image_repo = image_repo
        self._search_repo = SearchRepository(db)
        self._schedule_repo = TaskScheduleRepository(db)
        # Une note a au plus une fenêtre détachée, pense-bête ou non : deux éditeurs
        # concurrents sur la même note divergeraient l'un de l'autre.
        self._note_windows: dict[int, NoteWindow] = {}
        self._tmpl_repo = DeliverableTemplateRepository(db)
        self._deliverable_repo = DeliverableRepository(db)
        self._archimate_repo = ArchimateModelRepository(db)
        self._document_repo = DocumentRepository(db)
        self._diagram_repo = DiagramRepository(db)
        self._attachment_repo = AttachmentRepository(db)
        self._note_source: str = "notes"
        # Vue à retrouver au retour de l'éditeur de diagrammes ouvert depuis une note ;
        # None : retour à la liste des diagrammes.
        self._diagram_return_index: int | None = None
        self._current_project = None

        # Disposition : _h_splitter porte [projets si à gauche] centre | calendrier ;
        # _v_splitter l'empile avec la barre de projets quand elle est en haut ou en bas.
        self._v_splitter = QSplitter(Qt.Orientation.Vertical)
        self._v_splitter.setChildrenCollapsible(False)
        self._h_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._h_splitter.setChildrenCollapsible(False)
        self._v_splitter.addWidget(self._h_splitter)
        self._layout_position: str | None = None  # position dont les tailles sont affichées

        self._project_list = ProjectListWidget(self._proj_repo)
        self._h_splitter.addWidget(self._project_list)

        self._right_stack = QStackedWidget()

        self._home_widget = HomeWidget(task_repo, subtask_repo, self._proj_repo, self._task_filter_model)
        self._right_stack.addWidget(self._home_widget)     # index 0

        self._project_detail = ProjectDetailWidget(task_repo, self._proj_repo, subtask_repo, self._note_repo, self._folder_repo, self._deliverable_repo, self._tmpl_repo, self._document_repo, self._task_filter_model, self._prefs)
        self._right_stack.addWidget(self._project_detail)  # index 1

        self._notes_list = NotesListWidget(self._note_repo, self._proj_repo)
        self._right_stack.addWidget(self._notes_list)      # index 2

        self._note_detail = NoteDetailWidget(
            self._note_repo, self._proj_repo, self._folder_repo,
            prefs=self._prefs, image_repo=image_repo,
            version_repo=self._note_version_repo,
            task_repo=task_repo, subtask_repo=subtask_repo,
            note_task_repo=self._note_task_repo,
            diagram_repo=self._diagram_repo,
            attachment_repo=self._attachment_repo,
        )
        self._right_stack.addWidget(self._note_detail)     # index 3

        self._search_results = SearchResultsWidget()
        self._right_stack.addWidget(self._search_results)  # index 4

        self._tags_widget = TagsWidget(self._tag_repo, self._note_repo, self._proj_repo, self._folder_repo)
        self._right_stack.addWidget(self._tags_widget)     # index 5

        self._deliverables_widget = DeliverablesWidget(self._deliverable_repo, self._proj_repo)
        self._right_stack.addWidget(self._deliverables_widget)   # index 6

        self._templates_list = DeliverableTemplatesListWidget(self._tmpl_repo)
        self._right_stack.addWidget(self._templates_list)         # index 7

        self._template_detail = DeliverableTemplateDetailWidget(self._tmpl_repo, image_repo, prefs=self._prefs)
        self._right_stack.addWidget(self._template_detail)        # index 8

        self._deliverable_detail = DeliverableDetailWidget(self._deliverable_repo, image_repo, prefs=self._prefs)
        self._right_stack.addWidget(self._deliverable_detail)     # index 9

        self._media_widget = MediaWidget(image_repo, self._search_repo, self._note_repo, self._proj_repo)
        self._right_stack.addWidget(self._media_widget)           # index 10

        self._archimate_widget = ArchimateWidget(self._archimate_repo, self._prefs)
        self._right_stack.addWidget(self._archimate_widget)       # index 11

        self._debug_widget = DebugDropWidget()
        self._right_stack.addWidget(self._debug_widget)           # index 12

        self._diagrams_list = DiagramsListWidget(self._diagram_repo, self._proj_repo)
        self._right_stack.addWidget(self._diagrams_list)          # index 13

        self._diagram_editor = DiagramEditorWidget(self._diagram_repo, self._proj_repo)
        self._right_stack.addWidget(self._diagram_editor)         # index 14

        self._h_splitter.addWidget(self._right_stack)

        # Rendez-vous Outlook des tâches planifiées : un seul thread COM pour l'application.
        self._outlook_sync = OutlookSyncThread(self)
        self._right_panel = RightPanelWidget(self._schedule_repo, self._prefs, self._outlook_sync)
        self._right_panel.outlook_sync_failed.connect(self._on_outlook_sync_failed)
        self._h_splitter.addWidget(self._right_panel)

        self._command_bar = CommandBar()

        self._right_panel.create_note_requested.connect(self._on_create_note_from_meeting)
        self._right_panel.task_open_requested.connect(self._on_task_from_search)
        self._search_results.note_requested.connect(self._open_note_from_notes)
        self._search_results.task_requested.connect(self._on_task_from_search)
        self._search_results.project_requested.connect(self._on_project_from_search)

        self._command_bar.home_requested.connect(self._show_home)
        self._project_list.project_selected.connect(self._show_project)
        self._command_bar.notes_requested.connect(self._show_notes)
        self._command_bar.tags_requested.connect(self._show_tags)
        self._command_bar.deliverables_requested.connect(self._show_deliverables)
        self._command_bar.media_requested.connect(self._show_media)
        self._command_bar.archimate_requested.connect(self._show_archimate)
        self._command_bar.diagrams_requested.connect(self._show_diagrams)
        self._command_bar.debug_requested.connect(self._show_debug)
        self._command_bar.search_requested.connect(self._on_search)
        self._media_widget.note_open_requested.connect(self._open_note_from_media)
        self._notes_list.note_edit_requested.connect(self._open_note_from_notes)
        self._notes_list.note_open_in_window_requested.connect(self._open_note_in_window)
        self._tags_widget.note_edit_requested.connect(self._open_note_from_tags)
        self._project_detail.note_edit_requested.connect(self._open_note_from_project)
        self._project_detail.deliverable_edit_requested.connect(self._open_deliverable_from_project)
        self._project_detail.document_open_requested.connect(self._open_document_url)
        self._project_detail.project_renamed.connect(self._project_list._load_projects)
        self._note_detail.back_requested.connect(self._go_back_from_note)
        self._note_detail.note_link_clicked.connect(self._show_note_detail)
        self._note_detail.open_in_window_requested.connect(self._open_note_in_window)
        self._note_detail.open_as_sticky_requested.connect(self._open_note_as_sticky)
        self._note_detail.diagram_open_requested.connect(self._open_diagram_from_note)
        self._deliverable_detail.back_requested.connect(self._go_back_from_deliverable)
        self._deliverables_widget.show_templates_requested.connect(self._show_templates_list)
        self._deliverables_widget.deliverable_edit_requested.connect(self._open_deliverable_from_list)
        self._templates_list.back_requested.connect(self._show_deliverables)
        self._templates_list.template_edit_requested.connect(self._open_template)
        self._template_detail.back_requested.connect(self._show_templates_list)
        self._diagrams_list.diagram_edit_requested.connect(self._open_diagram_from_list)
        self._diagram_editor.back_requested.connect(self._go_back_from_diagram)
        self._diagram_editor.diagram_changed.connect(self._on_diagram_changed)

        self._show_home()  # default view on startup

        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        self._settings_dialog: SettingsDialog | None = None
        self._available_release: updater.ReleaseInfo | None = None
        self._main_menu = self._build_main_menu()
        self._title_bar = TitleBar(self, subtitle="workspace", menu=self._main_menu)
        container_layout.addWidget(self._title_bar)
        container_layout.addWidget(self._command_bar)
        container_layout.addWidget(self._v_splitter, stretch=1)

        self.setCentralWidget(container)
        self._apply_layout()
        self._install_shortcuts()

        self._pin_toast: ToastNotification | None = None
        self._pin_borders: dict[int, PinBorderOverlay] = {}
        self._register_pin_hotkey()

        updater.cleanup_previous_update()
        self._update_check_worker: UpdateCheckWorker | None = None
        # Différé : laisse l'interface et QtWebEngine démarrer avant d'aller sur le réseau.
        QTimer.singleShot(5000, self._check_for_updates)

    # ── Disposition des fenêtres ────────────────────────────────────────────

    def _apply_layout(self) -> None:
        """Place la barre de projets et affiche / masque les fenêtres selon les préférences.

        Les tailles des séparateurs sont mémorisées par position de la barre : passer de
        « à gauche » à « en haut » puis revenir retrouve la disposition d'avant.
        """
        prefs = self._prefs
        position = prefs.project_bar_position
        if self._layout_position is not None and self._layout_position != position:
            self._remember_layout_sizes()

        if position == "left":
            self._h_splitter.insertWidget(0, self._project_list)
            self._project_list.set_horizontal(False)
        elif position == "top":
            self._v_splitter.insertWidget(0, self._project_list)
            self._project_list.set_horizontal(True)
        else:  # bottom
            self._v_splitter.addWidget(self._project_list)
            self._project_list.set_horizontal(True)

        # Au moins une fenêtre visible : sinon la zone centrale revient d'office.
        if not (prefs.show_projects or prefs.show_calendar or prefs.show_workspace):
            prefs.show_workspace = True
        self._project_list.setVisible(prefs.show_projects)
        self._right_stack.setVisible(prefs.show_workspace)
        self._right_panel.setVisible(prefs.show_calendar)
        # Sans zone centrale, le calendrier (ou les projets) prend la place libérée.
        for i in range(self._h_splitter.count()):
            widget = self._h_splitter.widget(i)
            stretch = 1 if widget is self._right_stack or (
                not prefs.show_workspace and widget is self._right_panel) else 0
            self._h_splitter.setStretchFactor(i, stretch)
        self._v_splitter.setStretchFactor(self._v_splitter.indexOf(self._h_splitter), 1)
        if self._v_splitter.indexOf(self._project_list) >= 0:
            self._v_splitter.setStretchFactor(self._v_splitter.indexOf(self._project_list), 0)

        if self._layout_position != position:
            self._restore_layout_sizes(position)
            self._layout_position = position
        self._sync_menu_state()

    def _remember_layout_sizes(self) -> None:
        if self._layout_position is None:
            return
        self._prefs.set_layout_sizes(
            self._layout_position, self._h_splitter.sizes(), self._v_splitter.sizes()
        )
        if self._layout_position == "left":
            self._prefs.splitter_sizes = self._h_splitter.sizes()

    def _restore_layout_sizes(self, position: str) -> None:
        saved = self._prefs.get_layout_sizes(position)

        def usable(sizes) -> list[int] | None:
            # Une fenêtre masquée au moment de l'enregistrement a une taille 0 : on lui
            # rend une taille raisonnable pour qu'elle réapparaisse à l'affichage.
            if not sizes or not any(size > 0 for size in sizes):
                return None
            return [size if size > 0 else _DEFAULT_PANEL_SIZE for size in sizes]

        h = usable(saved.get("h"))
        if h and len(h) == self._h_splitter.count():
            self._h_splitter.setSizes(h)
        else:
            # Première ouverture dans cette position : calendrier assez large pour sa
            # navigation de date, zone centrale avec tout le reste.
            total = max(self._h_splitter.width(), self.width(), 1000)
            calendar = 280
            if self._h_splitter.count() == 3:
                bar = 220
                self._h_splitter.setSizes([bar, total - bar - calendar, calendar])
            else:
                self._h_splitter.setSizes([total - calendar, calendar])
        v = usable(saved.get("v"))
        if v and len(v) == self._v_splitter.count():
            self._v_splitter.setSizes(v)
        elif self._v_splitter.count() == 2:
            # Barre horizontale : hauteur juste suffisante pour une rangée de cartes.
            total = max(self._v_splitter.height(), 600)
            bar = 64
            sizes = [bar, total - bar] if position == "top" else [total - bar, bar]
            self._v_splitter.setSizes(sizes)

    def _set_layout_pref(self, **changes) -> None:
        for name, value in changes.items():
            setattr(self._prefs, name, value)
        self._apply_layout()
        self._prefs.save()
        if self._settings_dialog is not None:
            self._settings_dialog.reload()

    def _toggle_window(self, pref_name: str) -> None:
        self._set_layout_pref(**{pref_name: not getattr(self._prefs, pref_name)})

    # ── Apparence ────────────────────────────────────────────────────────────

    def _apply_font_size(self) -> None:
        app_font = QFont(_theme.current().font_family)
        app_font.setPointSize(self._prefs.ui_font_size)
        QApplication.instance().setFont(app_font)

    def _step_font_size(self, delta: int | None) -> None:
        """Ctrl+Alt+= / Ctrl+Alt+- ; None revient à la taille par défaut."""
        size = UI_FONT_SIZE_DEFAULT if delta is None else self._prefs.ui_font_size + delta
        self._prefs.ui_font_size = size
        self._apply_font_size()
        self._prefs.save()
        if self._settings_dialog is not None:
            self._settings_dialog.reload()

    def _set_theme_mode(self, mode: str) -> None:
        if mode == self._prefs.theme_mode:
            return
        self._prefs.theme_mode = mode
        self._prefs.save()
        if self._settings_dialog is not None:
            self._settings_dialog.reload()
        self._offer_theme_restart()

    def _offer_theme_restart(self) -> None:
        """Les widgets lisent les couleurs à leur construction : un autre thème demande
        de relancer Horizon. On le propose, une fois par thème choisi."""
        wanted = _theme.resolve_variant(self._prefs.theme_mode)
        if wanted == self._loaded_theme_variant or wanted == self._restart_offered_for:
            return
        self._restart_offered_for = wanted
        if ConfirmDialog.ask(
            "Thème",
            "Le nouveau thème s'applique au redémarrage d'Horizon.\n\nRedémarrer maintenant ?",
            self,
        ):
            self.restart()

    def restart(self) -> None:
        """Ferme Horizon proprement (notes enregistrées) puis le relance."""
        try:
            schedule_relaunch()
        except OSError as exc:
            AlertDialog.warn("Redémarrage", f"Impossible de relancer Horizon : {exc}", self)
            return
        for win in list(self._note_windows.values()):
            win.close()
        if self._settings_dialog is not None:
            self._settings_dialog.close()
        self.close()
        QApplication.quit()

    def _on_settings_changed(self) -> None:
        self._apply_layout()
        self._apply_font_size()
        self._prefs.save()
        self._offer_theme_restart()

    # ── Menu principal (☰ de la barre de titre) ──────────────────────────────

    def _build_main_menu(self) -> QMenu:
        menu = QMenu(self)

        settings_action = menu.addAction("Paramètres…")
        settings_action.setShortcut(QKeySequence(SHORTCUTS_BY_ID["settings"].sequence))
        settings_action.triggered.connect(self._show_settings)

        windows_menu = menu.addMenu("Fenêtres")
        self._window_actions: dict[str, QAction] = {}
        for pref_name, label, shortcut_id in (
            ("show_projects", "Projets", "toggle_projects"),
            ("show_calendar", "Calendrier", "toggle_calendar"),
            ("show_workspace", "Notes et tâches", "toggle_workspace"),
        ):
            action = windows_menu.addAction(label)
            action.setCheckable(True)
            action.setShortcut(QKeySequence(SHORTCUTS_BY_ID[shortcut_id].sequence))
            action.triggered.connect(lambda _checked=False, n=pref_name: self._toggle_window(n))
            self._window_actions[pref_name] = action

        bar_menu = menu.addMenu("Barre de projets")
        bar_group = QActionGroup(bar_menu)
        self._bar_actions: dict[str, QAction] = {}
        for value, label in PROJECT_BAR_LABELS:
            action = bar_menu.addAction(label)
            action.setCheckable(True)
            bar_group.addAction(action)
            action.triggered.connect(
                lambda _checked=False, v=value: self._set_layout_pref(project_bar_position=v, show_projects=True)
            )
            self._bar_actions[value] = action
        bar_menu.addSeparator()
        hide_action = bar_menu.addAction("Masquée")
        hide_action.setCheckable(True)
        bar_group.addAction(hide_action)
        hide_action.triggered.connect(lambda: self._set_layout_pref(show_projects=False))
        self._bar_actions["hidden"] = hide_action

        theme_menu = menu.addMenu("Thème")
        theme_group = QActionGroup(theme_menu)
        self._theme_actions: dict[str, QAction] = {}
        for value, label in THEME_LABELS:
            action = theme_menu.addAction(label)
            action.setCheckable(True)
            theme_group.addAction(action)
            action.triggered.connect(lambda _checked=False, v=value: self._set_theme_mode(v))
            self._theme_actions[value] = action

        menu.addSeparator()
        shortcuts_action = menu.addAction("Raccourcis clavier…")
        shortcuts_action.setShortcut(QKeySequence(SHORTCUTS_BY_ID["shortcuts_help"].sequence))
        shortcuts_action.triggered.connect(self._show_shortcuts)
        self._version_action = menu.addAction("Version…")
        self._version_action.triggered.connect(self._show_version)
        menu.aboutToShow.connect(self._sync_menu_state)
        return menu

    def _sync_menu_state(self) -> None:
        if not hasattr(self, "_window_actions"):
            return
        prefs = self._prefs
        for pref_name, action in self._window_actions.items():
            action.setChecked(getattr(prefs, pref_name))
        key = prefs.project_bar_position if prefs.show_projects else "hidden"
        self._bar_actions[key].setChecked(True)
        self._theme_actions[prefs.theme_mode].setChecked(True)
        if self._available_release is not None:
            self._version_action.setText(f"Version…  ✦ {self._available_release.version} disponible")
        else:
            self._version_action.setText("Version…")

    def _show_settings(self) -> None:
        if self._settings_dialog is None:
            self._settings_dialog = SettingsDialog(self._prefs, self)
            self._settings_dialog.settings_changed.connect(self._on_settings_changed)
        self._settings_dialog.reload()
        self._settings_dialog.show()
        self._settings_dialog.raise_()
        self._settings_dialog.activateWindow()

    def _show_shortcuts(self) -> None:
        ShortcutsDialog(self).exec()

    def _show_version(self) -> None:
        dialog = VersionDialog(self._available_release, self)
        dialog.update_requested.connect(self._on_update_available)
        dialog.exec()

    # ── Raccourcis clavier ───────────────────────────────────────────────────

    def _install_shortcuts(self) -> None:
        handlers = {
            "nav_board": self._show_home,
            "nav_notes": self._show_notes,
            "nav_tags": self._show_tags,
            "nav_deliverables": self._show_deliverables,
            "nav_media": self._show_media,
            "nav_archimate": self._show_archimate,
            "nav_diagrams": self._show_diagrams,
            "search": self._focus_search,
            "new_note": self._quick_new_note,
            "new_task": self._quick_new_task,
            "zoom_in": lambda: self._step_font_size(1),
            "zoom_out": lambda: self._step_font_size(-1),
            "zoom_reset": lambda: self._step_font_size(None),
        }
        # Les autres raccourcis (fenêtres, paramètres, aide) sont portés par les actions
        # du menu ; ajoutées à la fenêtre, elles restent actives menu fermé.
        for action in (*self._window_actions.values(), *self._main_menu.actions()):
            if not action.shortcut().isEmpty():
                self.addAction(action)
        self._shortcuts: list[QShortcut] = []
        for shortcut in SHORTCUTS:
            handler = handlers.get(shortcut.id)
            if handler is None:
                continue
            sc = QShortcut(QKeySequence(shortcut.sequence), self)
            sc.activated.connect(handler)
            self._shortcuts.append(sc)

    def _ensure_workspace_visible(self) -> None:
        if not self._prefs.show_workspace:
            self._set_layout_pref(show_workspace=True)

    def _focus_search(self) -> None:
        self._command_bar.focus_search()

    def _quick_new_note(self) -> None:
        self._ensure_workspace_visible()
        project_id = None
        if self._right_stack.currentIndex() == 1 and self._current_project is not None:
            project_id = self._current_project.id
        self._notes_list.create_note(project_id)

    def _quick_new_task(self) -> None:
        self._ensure_workspace_visible()
        in_project = self._right_stack.currentIndex() == 1 and self._current_project is not None
        self._home_widget.create_task(self._current_project.id if in_project else None)
        if in_project:
            self._project_detail.load_project(self._current_project)

    def _on_outlook_sync_failed(self, message: str) -> None:
        # Notification discrète : la tâche reste planifiée dans Horizon.
        self._outlook_toast = ToastNotification(f"Outlook : {message[:120]}")

    # ── Mises à jour ─────────────────────────────────────────────────────────

    def _check_for_updates(self) -> None:
        self._update_check_worker = UpdateCheckWorker(self)
        self._update_check_worker.update_available.connect(self._on_update_available)
        self._update_check_worker.start()

    def _on_update_available(self, release: updater.ReleaseInfo) -> None:
        self._available_release = release
        self._sync_menu_state()
        dialog = UpdateDialog(release, self)
        dialog.install_ready.connect(self._install_update)
        dialog.exec()

    def _install_update(self, staged: str) -> None:
        """Confie le remplacement au script d'installation, puis quitte pour le laisser faire."""
        try:
            updater.launch_installer(Path(staged))
        except OSError as exc:
            updater.log(f"Impossible de lancer l'installation : {exc}")
            AlertDialog.warn("Mise à jour", f"Impossible de lancer l'installation : {exc}", self)
            return
        # Fermées une à une pour qu'elles sauvegardent leur note ; quit() ne le ferait pas.
        for win in list(self._note_windows.values()):
            win.close()
        self.close()
        QApplication.quit()

    def _register_pin_hotkey(self) -> None:
        hk = self._prefs.pin_hotkey
        mods = _modifiers_to_flags(hk["modifiers"])
        vk = hk["vk"]
        hwnd = int(self.winId())
        ctypes.windll.user32.UnregisterHotKey(hwnd, _PIN_HOTKEY_ID)
        ok = ctypes.windll.user32.RegisterHotKey(hwnd, _PIN_HOTKEY_ID, mods, vk)
        if not ok:
            import sys
            print(
                f"[Horizon] Avertissement : impossible d'enregistrer le raccourci "
                f"(modifiers={mods:#x}, vk={vk}). Un autre programme utilise peut-être cette combinaison.",
                file=sys.stderr,
            )

    def _close_pin_border(self, hwnd: int) -> None:
        overlay = self._pin_borders.pop(hwnd, None)
        if overlay is not None:
            try:
                overlay.close()
            except RuntimeError:
                pass

    def _pin_hwnd(self, hwnd: int) -> None:
        """Passe la fenêtre au-dessus des autres et dessine la bordure d'accent."""
        ctypes.windll.user32.SetWindowPos(
            hwnd, _HWND_TOPMOST, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)
        self._close_pin_border(hwnd)  # remplace un overlay resté d'un épinglage précédent
        self._pin_borders[hwnd] = PinBorderOverlay(hwnd)

    def _unpin_hwnd(self, hwnd: int) -> None:
        ctypes.windll.user32.SetWindowPos(
            hwnd, _HWND_NOTOPMOST, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)
        self._close_pin_border(hwnd)

    def _on_pin_hotkey(self) -> None:
        user32 = ctypes.windll.user32
        target = user32.GetForegroundWindow()
        if not target:
            return
        if user32.GetWindowLongW(target, _GWL_EXSTYLE) & _WS_EX_TOPMOST:
            self._unpin_hwnd(target)
            label = "Désépinglé"
        else:
            self._pin_hwnd(target)
            label = "Épinglé"
        if self._pin_toast is not None:
            try:
                self._pin_toast.close()
            except RuntimeError:
                pass
        self._pin_toast = ToastNotification(label)

    def _on_search(self, query: str, mode: str = "all") -> None:
        results = self._search_repo.search(query, mode)
        self._search_results.load_results(query, results)
        self._right_stack.setCurrentIndex(4)

    def _on_project_from_search(self, project_id: int) -> None:
        self._show_project(self._proj_repo.get(project_id))

    def _on_task_from_search(self, task_id: int) -> None:
        task = self._task_repo.get(task_id)
        if task is None:
            return
        project = self._proj_repo.get(task.project_id)
        if project is None:
            return
        self._show_project(project)
        self._project_detail.open_task(task_id)

    def _on_create_note_from_meeting(self, meeting: CalendarMeeting) -> None:
        subject = meeting.subject[:220]
        title = f"{meeting.start.strftime('%Y-%m-%d')} {subject}"
        fmt = NoteFormatDialog.ask(self)
        if fmt is None:
            return
        body = _build_meeting_note_body(meeting)
        if fmt is NoteFormat.Html:
            body = markdown_to_storage_html(body)
        note = self._note_repo.create(project_id=None, title=title, body=body, dt=meeting.start, format=fmt)
        self._load_note_into_detail(note)
        self._right_stack.setCurrentIndex(3)

    def _show_home(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("board")
        self._home_widget.load()
        self._right_stack.setCurrentIndex(0)
        self._right_panel.refresh_tasks()

    def _show_project(self, project) -> None:
        if project is None:
            self._show_home()
            return
        self._current_project = project
        self._command_bar.clear_active()
        self._project_detail.load_project(project)
        self._right_stack.setCurrentIndex(1)
        self._right_panel.refresh_tasks()

    def _show_notes(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("notes")
        self._notes_list.load()
        self._right_stack.setCurrentIndex(2)

    def _show_tags(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("tags")
        self._tags_widget.load()
        self._right_stack.setCurrentIndex(5)

    def _show_deliverables(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("deliverables")
        self._deliverables_widget.load()
        self._right_stack.setCurrentIndex(6)

    def _show_media(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("media")
        self._media_widget.load()
        self._right_stack.setCurrentIndex(10)

    def _show_archimate(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("archimate")
        self._archimate_widget.load()
        self._right_stack.setCurrentIndex(11)

    def _show_diagrams(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("diagrams")
        self._diagrams_list.load()
        self._right_stack.setCurrentIndex(13)

    def _open_diagram(self, diagram_id: int) -> bool:
        diagram = self._diagram_repo.get(diagram_id)
        if diagram is None:
            return False
        if self._right_stack.currentWidget() is self._diagram_editor:
            # Double-clic dans une note détachée pendant l'édition d'un autre diagramme.
            self._diagram_editor.flush_and_save()
        self._diagram_editor.load_diagram(diagram, self._proj_repo.list_all())
        self._right_stack.setCurrentIndex(14)
        return True

    def _open_diagram_from_list(self, diagram_id: int) -> None:
        self._diagram_return_index = None
        self._open_diagram(diagram_id)

    def _open_diagram_from_note(self, diagram_id: int) -> None:
        """Double-clic sur un diagramme d'une note : l'éditeur s'ouvre dans la fenêtre
        principale, et ← Back ramène à la vue quittée (la note reste chargée, rien n'est
        relu)."""
        index = self._right_stack.currentIndex()
        if self._open_diagram(diagram_id) and index != 14:
            self._diagram_return_index = index

    def _open_diagram_from_note_window(self, diagram_id: int) -> None:
        self._open_diagram_from_note(diagram_id)
        self.bring_to_front()

    def _go_back_from_diagram(self) -> None:
        index, self._diagram_return_index = self._diagram_return_index, None
        if index is None:
            self._show_diagrams()
        else:
            self._right_stack.setCurrentIndex(index)

    def _on_diagram_changed(self, diagram_id: int) -> None:
        """Le rendu d'un diagramme a changé : les notes ouvertes qui l'affichent le relisent."""
        self._note_detail.refresh_diagram(diagram_id)
        for win in self._note_windows.values():
            win.refresh_diagram(diagram_id)

    def _show_debug(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("debug")
        self._debug_widget.load()
        self._right_stack.setCurrentIndex(12)

    def _open_note_from_media(self, note_id: int) -> None:
        self._note_source = "media"
        self._show_note_detail(note_id)

    def _show_templates_list(self) -> None:
        self._project_list.clear_selection()
        self._command_bar.set_active("deliverables")
        self._templates_list.load()
        self._right_stack.setCurrentIndex(7)

    def _open_template(self, template_id: int) -> None:
        tmpl = self._tmpl_repo.get(template_id)
        if tmpl is None:
            return
        self._template_detail.load_template(tmpl)
        self._right_stack.setCurrentIndex(8)

    def _open_note_from_notes(self, note_id: int) -> None:
        self._note_source = "notes"
        self._show_note_detail(note_id)

    def _open_document_url(self, url: str) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))

    def _open_note_from_project(self, note_id: int) -> None:
        self._note_source = "project"
        self._show_note_detail(note_id)

    def _open_note_from_tags(self, note_id: int) -> None:
        self._note_source = "tags"
        self._show_note_detail(note_id)

    def _go_back_from_note(self) -> None:
        if self._note_source == "project" and self._current_project is not None:
            self._show_project(self._current_project)
        elif self._note_source == "tags":
            self._show_tags()
        elif self._note_source == "media":
            self._show_media()
        else:
            self._show_notes()

    def _load_note_into_detail(self, note) -> None:
        """Charge une note dans le panneau principal en recalculant son verrou.

        Le déverrouillage précède load_note : _apply_readonly lit _locked, donc un verrou
        laissé par la note précédente s'afficherait sur la nouvelle.
        """
        self._note_detail.set_locked(False)
        self._note_detail.load_note(note, self._proj_repo.list_all())
        self._note_detail.set_locked(note.id in self._note_windows)

    def _show_note_detail(self, note_id: int) -> None:
        note = self._note_repo.get(note_id)
        if note is None:
            return
        self._load_note_into_detail(note)
        self._right_stack.setCurrentIndex(3)

    def _refresh_note_lock(self, note_id: int) -> None:
        """Aligne le verrou du panneau principal sur la présence d'une fenêtre détachée."""
        if self._note_detail.current_note_id == note_id:
            self._note_detail.set_locked(note_id in self._note_windows)

    def _open_note_window(self, note_id: int, sticky: bool) -> NoteWindow | None:
        """Ouvre la fenêtre détachée de `note_id`, ou ramène l'existante au premier plan.

        Retourne None dans ce second cas, pour que l'appelant n'ait pas à refaire son
        travail d'installation. Une fenêtre déjà ouverte l'emporte sur le mode demandé :
        un second éditeur sur la même note rouvrirait la divergence que le verrou ferme.
        """
        existing = self._note_windows.get(note_id)
        if existing is not None:
            existing.raise_()
            existing.activateWindow()
            return None
        win = NoteWindow(
            self._note_repo, self._proj_repo, self._folder_repo,
            self._image_repo, self._note_version_repo, self._prefs,
            task_repo=self._task_repo, subtask_repo=self._subtask_repo,
            note_task_repo=self._note_task_repo,
            diagram_repo=self._diagram_repo,
            attachment_repo=self._attachment_repo,
            sticky=sticky,
        )
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.closed.connect(self._on_note_window_closed)
        win.note_changed.connect(self._on_note_window_note_changed)
        win.diagram_open_requested.connect(self._open_diagram_from_note_window)
        # Filet pour une destruction sans closeEvent. Par identité et non par id de note :
        # après un [[lien]] la fenêtre a changé de clé, et une clé périmée retirerait du
        # registre une autre fenêtre légitimement rouverte entre-temps.
        win.destroyed.connect(lambda _=None, w=win: self._forget_note_window(w))
        self._note_windows[note_id] = win
        # Avant load_note : le verrou déclenche un flush du panneau principal, sans quoi la
        # fenêtre relirait un corps périmé depuis la base.
        self._refresh_note_lock(note_id)
        win.load_note(note_id)
        win.show()
        return win

    def _forget_note_window(self, win) -> None:
        """Retire `win` du registre. Comparaison d'identité seule : l'objet C++ est mort."""
        for note_id, existing in list(self._note_windows.items()):
            if existing is win:
                del self._note_windows[note_id]

    def _on_note_window_closed(self, note_id: int) -> None:
        self._note_windows.pop(note_id, None)
        if self._note_detail.current_note_id == note_id:
            self._note_detail.set_locked(False)
            note = self._note_repo.get(note_id)
            if note is not None:
                self._note_detail.load_note(note, self._proj_repo.list_all())
        # Le titre a pu changer dans la fenêtre : rafraîchir la liste affichée.
        index = self._right_stack.currentIndex()
        if index == 2:
            self._notes_list.load()
        elif index == 1 and self._current_project is not None:
            self._project_detail.load_project(self._current_project)

    def _on_note_window_note_changed(self, old_id: int, new_id: int) -> None:
        win = self._note_windows.pop(old_id, None)
        if win is not None:
            self._note_windows[new_id] = win
        self._refresh_note_lock(old_id)  # l'ancienne note se libère
        self._refresh_note_lock(new_id)  # la nouvelle se verrouille

    def _open_note_in_window(self, note_id: int) -> None:
        self._open_note_window(note_id, sticky=False)

    def _open_note_as_sticky(self, note_id: int) -> None:
        win = self._open_note_window(note_id, sticky=True)
        if win is None:
            return
        hwnd = int(win.winId())
        # L'épinglage attend un tour de boucle : PinBorderOverlay lit la géométrie native
        # de la fenêtre, qui n'est pas encore posée au retour de show().
        QTimer.singleShot(0, lambda: self._pin_hwnd(hwnd))
        # Sans ça, fermer un pense-bête encore épinglé laisse la bordure à l'écran et une
        # entrée morte dans _pin_borders.
        win.destroyed.connect(lambda _=None, h=hwnd: self._unpin_hwnd(h))

    def _open_deliverable_from_project(self, deliverable_id: int) -> None:
        self._deliverable_source = "project"
        deliverable = self._deliverable_repo.get(deliverable_id)
        if deliverable is None:
            return
        self._deliverable_detail.load_deliverable(deliverable)
        self._right_stack.setCurrentIndex(9)

    def _open_deliverable_from_list(self, deliverable_id: int) -> None:
        self._deliverable_source = "list"
        deliverable = self._deliverable_repo.get(deliverable_id)
        if deliverable is None:
            return
        self._deliverable_detail.load_deliverable(deliverable)
        self._right_stack.setCurrentIndex(9)

    def _go_back_from_deliverable(self) -> None:
        if getattr(self, "_deliverable_source", "project") == "list":
            self._show_deliverables()
        elif self._current_project is not None:
            self._show_project(self._current_project)

    def bring_to_front(self) -> None:
        """Réaffiche la fenêtre au premier plan (relance de l'exécutable)."""
        hwnd = int(self.winId())
        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd):
            # SW_RESTORE rend l'état d'avant la minimisation (maximisé ou normal).
            user32.ShowWindow(hwnd, _SW_RESTORE)
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        user32.SetForegroundWindow(hwnd)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_title_bar"):
            maximized = bool(self.windowState() & Qt.WindowState.WindowMaximized)
            self._title_bar.update_max_button(maximized)
        super().changeEvent(event)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and msg.wParam == _PIN_HOTKEY_ID:
                self._on_pin_hotkey()
                return True, 0
            if msg.message == 0x0083 and msg.wParam:  # WM_NCCALCSIZE — hide native frame
                if self.isMaximized():
                    # When maximized with WS_THICKFRAME, Windows offsets the window by the
                    # frame border width to hide the resize handles off-screen. Compensate
                    # so the client area fills the monitor work area exactly.
                    b = (ctypes.windll.user32.GetSystemMetrics(32) +
                         ctypes.windll.user32.GetSystemMetrics(92))  # SM_CXSIZEFRAME + SM_CXPADDEDBORDER
                    rect = ctypes.wintypes.RECT.from_address(msg.lParam)
                    rect.left += b
                    rect.top += b
                    rect.right -= b
                    rect.bottom -= b
                return True, 0
            if msg.message == 0x0084:  # WM_NCHITTEST
                hit_test = native_hit_test(self, msg.lParam)
                if hit_test is not None:
                    return True, hit_test
        return super().nativeEvent(event_type, message)

    def closeEvent(self, event) -> None:
        for detail in (self._note_detail, self._deliverable_detail, self._template_detail, self._diagram_editor):
            detail.flush_and_save()
        self._task_filter_model.flush_and_save()
        self._outlook_sync.stop()  # termine les rendez-vous Outlook en attente
        ctypes.windll.user32.UnregisterHotKey(int(self.winId()), _PIN_HOTKEY_ID)
        for hwnd in list(self._pin_borders):
            self._close_pin_border(hwnd)
        self._prefs.window_maximized = self.isMaximized()
        if not self.isMaximized():
            self._prefs.window_size = (self.width(), self.height())
        self._remember_layout_sizes()
        self._prefs.save()
        super().closeEvent(event)
