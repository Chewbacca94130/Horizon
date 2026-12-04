from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from horizon import theme as _theme
from horizon import updater
from horizon.preferences import UI_FONT_SIZE_DEFAULT, UI_FONT_SIZE_MAX, UI_FONT_SIZE_MIN, Preferences
from horizon.shortcuts import SHORTCUTS
from horizon.titlebar import TitleBar
from horizon.version import current_version
from horizon.widgets.updates import UpdateCheckWorker


PROJECT_BAR_LABELS = (
    ("left", "À gauche"),
    ("top", "En haut"),
    ("bottom", "En bas"),
)

OUTLOOK_SYNC_LABELS = (
    ("normal", "Entrée avec le nom de la tâche"),
    ("private", "Entrée privée (objet masqué si partagé)"),
    ("off", "Ne rien créer dans Outlook"),
)

THEME_LABELS = (
    ("light", "Clair"),
    ("dark", "Sombre"),
    ("auto", "Automatique (selon Windows)"),
)


def _frame(dialog: QDialog, subtitle: str, content: QWidget) -> None:
    """Habille un dialogue frameless : barre de titre Horizon + contenu."""
    dialog.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(TitleBar(dialog, subtitle=subtitle, show_min_max=False))
    layout.addWidget(content)


class SettingsDialog(QDialog):
    """Paramètres d'affichage. Chaque changement est écrit dans `Preferences` puis
    signalé par `settings_changed` : la fenêtre principale l'applique aussitôt."""

    settings_changed = Signal()

    def __init__(self, prefs: Preferences, parent=None) -> None:
        super().__init__(parent)
        self._prefs = prefs
        self.setWindowTitle("Paramètres")
        self.setMinimumWidth(560)

        # ── Fenêtres ─────────────────────────────────────────────────────────
        windows_box = QGroupBox("Fenêtres affichées")
        windows_layout = QVBoxLayout(windows_box)
        self._show_projects = QCheckBox("Projets")
        self._show_calendar = QCheckBox("Calendrier")
        self._show_workspace = QCheckBox("Notes et tâches (zone centrale)")
        for cb in (self._show_projects, self._show_calendar, self._show_workspace):
            windows_layout.addWidget(cb)
        hint = QLabel("Au moins une fenêtre reste affichée.")
        hint.setStyleSheet("color: gray; font-size: 11px;")
        windows_layout.addWidget(hint)

        # ── Disposition ──────────────────────────────────────────────────────
        layout_box = QGroupBox("Disposition")
        layout_form = QFormLayout(layout_box)
        self._bar_position = QComboBox()
        for value, label in PROJECT_BAR_LABELS:
            self._bar_position.addItem(label, userData=value)
        layout_form.addRow("Barre de projets", self._bar_position)
        layout_hint = QLabel(
            "Les panneaux se redimensionnent en tirant leurs séparateurs ; "
            "la disposition est mémorisée pour chaque position de la barre."
        )
        layout_hint.setWordWrap(True)
        layout_hint.setStyleSheet("color: gray; font-size: 11px;")
        layout_form.addRow(layout_hint)

        # ── Apparence ────────────────────────────────────────────────────────
        look_box = QGroupBox("Apparence")
        look_form = QFormLayout(look_box)
        self._theme = QComboBox()
        for value, label in THEME_LABELS:
            self._theme.addItem(label, userData=value)
        look_form.addRow("Thème", self._theme)
        self._theme_hint = QLabel("Changer de thème redémarre Horizon (après confirmation).")
        self._theme_hint.setWordWrap(True)
        self._theme_hint.setStyleSheet("color: gray; font-size: 11px;")
        look_form.addRow(self._theme_hint)
        self._font_size = QSpinBox()
        self._font_size.setRange(UI_FONT_SIZE_MIN, UI_FONT_SIZE_MAX)
        self._font_size.setSuffix(" pt")
        font_row = QHBoxLayout()
        font_row.addWidget(self._font_size)
        reset_btn = QPushButton("Par défaut")
        reset_btn.clicked.connect(self._reset_font_size)
        font_row.addWidget(reset_btn)
        font_row.addStretch()
        look_form.addRow("Taille du texte", font_row)

        # ── Outlook ──────────────────────────────────────────────────────────
        outlook_box = QGroupBox("Calendrier Outlook")
        outlook_form = QVBoxLayout(outlook_box)
        self._outlook_sync = QComboBox()
        for value, label in OUTLOOK_SYNC_LABELS:
            self._outlook_sync.addItem(label, userData=value)
        outlook_form.addWidget(QLabel("Pour chaque tâche glissée sur le calendrier :"))
        outlook_form.addWidget(self._outlook_sync)
        outlook_hint = QLabel(
            "Le rendez-vous Outlook suit la tâche : déplacement, durée, retrait. "
            "Clic droit sur une tâche > « Entrée Outlook privée » pour la changer seule."
        )
        outlook_hint.setWordWrap(True)
        outlook_hint.setStyleSheet("color: gray; font-size: 11px;")
        outlook_form.addWidget(outlook_hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Fermer")
        buttons.rejected.connect(self.reject)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 12, 16, 16)
        content_layout.setSpacing(12)
        content_layout.addWidget(windows_box)
        content_layout.addWidget(layout_box)
        content_layout.addWidget(look_box)
        content_layout.addWidget(outlook_box)
        content_layout.addWidget(buttons)
        _frame(self, "Paramètres", content)
        self.adjustSize()

        self.reload()
        for cb in (self._show_projects, self._show_calendar, self._show_workspace):
            cb.toggled.connect(self._on_window_toggled)
        self._bar_position.currentIndexChanged.connect(self._on_changed)
        self._theme.currentIndexChanged.connect(self._on_changed)
        self._font_size.valueChanged.connect(self._on_changed)
        self._outlook_sync.currentIndexChanged.connect(self._on_changed)

    def reload(self) -> None:
        """Relit les préférences (elles ont pu changer par le menu ou un raccourci)."""
        widgets = (self._show_projects, self._show_calendar, self._show_workspace,
                   self._bar_position, self._theme, self._font_size, self._outlook_sync)
        for w in widgets:
            w.blockSignals(True)
        p = self._prefs
        self._show_projects.setChecked(p.show_projects)
        self._show_calendar.setChecked(p.show_calendar)
        self._show_workspace.setChecked(p.show_workspace)
        self._bar_position.setCurrentIndex(max(0, self._bar_position.findData(p.project_bar_position)))
        self._theme.setCurrentIndex(max(0, self._theme.findData(p.theme_mode)))
        self._font_size.setValue(p.ui_font_size)
        self._outlook_sync.setCurrentIndex(max(0, self._outlook_sync.findData(p.outlook_sync)))
        self._bar_position.setEnabled(p.show_projects)
        for w in widgets:
            w.blockSignals(False)

    def _on_window_toggled(self, _checked: bool) -> None:
        boxes = (self._show_projects, self._show_calendar, self._show_workspace)
        if not any(cb.isChecked() for cb in boxes):
            # Une fenêtre vide n'a pas de sens : on rétablit la case décochée.
            sender = self.sender()
            sender.blockSignals(True)
            sender.setChecked(True)
            sender.blockSignals(False)
            return
        self._on_changed()

    def _reset_font_size(self) -> None:
        self._font_size.setValue(UI_FONT_SIZE_DEFAULT)

    def _on_changed(self, *_args) -> None:
        p = self._prefs
        p.show_projects = self._show_projects.isChecked()
        p.show_calendar = self._show_calendar.isChecked()
        p.show_workspace = self._show_workspace.isChecked()
        p.project_bar_position = self._bar_position.currentData()
        p.theme_mode = self._theme.currentData()
        p.ui_font_size = self._font_size.value()
        p.outlook_sync = self._outlook_sync.currentData()
        self._bar_position.setEnabled(p.show_projects)
        self.settings_changed.emit()


class VersionDialog(QDialog):
    """Version en cours et disponibilité d'une nouvelle version (GitHub Releases)."""

    update_requested = Signal(object)  # ReleaseInfo à installer

    def __init__(self, known_release: "updater.ReleaseInfo | None" = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Version")
        self.setMinimumWidth(380)
        self._release: updater.ReleaseInfo | None = None
        self._worker: UpdateCheckWorker | None = None

        t = _theme.current()
        title = QLabel(f"Horizon {current_version()}")
        title.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {t.accent_color};")
        subtitle = QLabel("Version installée")
        subtitle.setStyleSheet("color: gray; font-size: 11px;")

        self._status = QLabel()
        self._status.setWordWrap(True)

        self._check_btn = QPushButton("Vérifier maintenant")
        self._check_btn.clicked.connect(self.check)
        self._install_btn = QPushButton("Installer la mise à jour…")
        self._install_btn.setDefault(True)
        self._install_btn.clicked.connect(self._on_install)
        self._install_btn.hide()
        close_btn = QPushButton("Fermer")
        close_btn.clicked.connect(self.reject)

        buttons = QHBoxLayout()
        buttons.addWidget(self._check_btn)
        buttons.addStretch()
        buttons.addWidget(self._install_btn)
        buttons.addWidget(close_btn)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 12, 16, 16)
        content_layout.setSpacing(10)
        content_layout.addWidget(title)
        content_layout.addWidget(subtitle)
        content_layout.addWidget(self._status)
        content_layout.addLayout(buttons)
        _frame(self, "Version", content)

        if known_release is not None:
            self._on_checked(known_release)
        else:
            self.check()

    def check(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._status.setText("Recherche d'une nouvelle version…")
        self._check_btn.setEnabled(False)
        self._worker = UpdateCheckWorker(self)
        self._worker.checked.connect(self._on_checked)
        self._worker.check_failed.connect(self._on_failed)
        self._worker.finished.connect(lambda: self._check_btn.setEnabled(True))
        self._worker.start()

    def _on_checked(self, release: "updater.ReleaseInfo | None") -> None:
        if release is not None and updater.is_newer(release.version, current_version()):
            self._release = release
            self._status.setText(f"✦ Une nouvelle version est disponible : Horizon {release.version}.")
            self._install_btn.show()
        else:
            self._release = None
            self._status.setText("Horizon est à jour.")
            self._install_btn.hide()

    def _on_failed(self, message: str) -> None:
        self._status.setText(f"Impossible de vérifier les mises à jour : {message}")

    def _on_install(self) -> None:
        if self._release is not None:
            release = self._release
            self.accept()
            self.update_requested.emit(release)

    def done(self, result: int) -> None:
        # Un QThread détruit en cours d'exécution fait planter Qt : le worker encore
        # actif est détaché du dialogue et gardé en vie jusqu'à sa fin.
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.checked.disconnect()
            worker.check_failed.disconnect()
            worker.setParent(None)
            _orphan_workers.add(worker)
            worker.finished.connect(lambda w=worker: _orphan_workers.discard(w))
        super().done(result)


_orphan_workers: set = set()


class ShortcutsDialog(QDialog):
    """Aide : liste des raccourcis clavier de la fenêtre principale."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Raccourcis clavier")
        self.setMinimumSize(440, 480)

        table = QTableWidget(len(SHORTCUTS), 3)
        table.setHorizontalHeaderLabels(["Raccourci", "Action", "Groupe"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for row, shortcut in enumerate(SHORTCUTS):
            seq = QKeySequence(shortcut.sequence).toString(QKeySequence.SequenceFormat.NativeText)
            table.setItem(row, 0, QTableWidgetItem(seq))
            table.setItem(row, 1, QTableWidgetItem(shortcut.label))
            table.setItem(row, 2, QTableWidgetItem(shortcut.group))

        pin = QLabel("Win+Ctrl+T : épingler la fenêtre active au premier plan (raccourci global).")
        pin.setWordWrap(True)
        pin.setStyleSheet("color: gray; font-size: 11px;")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Fermer")
        buttons.rejected.connect(self.reject)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 12, 16, 16)
        content_layout.setSpacing(10)
        content_layout.addWidget(table, stretch=1)
        content_layout.addWidget(pin)
        content_layout.addWidget(buttons)
        _frame(self, "Raccourcis", content)
