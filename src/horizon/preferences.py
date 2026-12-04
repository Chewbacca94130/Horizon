import json
from pathlib import Path


# Hors du dossier de l'application : une mise à jour remplace ce dossier en entier.
_PREFS_PATH = Path.home() / ".horizon" / "preferences.json"
# Ancien emplacement, dans le package : seulement relu, tant que le nouveau n'existe pas.
_LEGACY_PREFS_PATH = Path(__file__).parent / "preferences.json"

PROJECT_BAR_POSITIONS = ("left", "top", "bottom")
THEME_MODES = ("light", "dark", "auto")
UI_FONT_SIZE_DEFAULT = 9
UI_FONT_SIZE_MIN = 7
UI_FONT_SIZE_MAX = 16


class Preferences:
    def __init__(self) -> None:
        self._data = self._load()

    def _load(self) -> dict:
        path = _PREFS_PATH if _PREFS_PATH.exists() else _LEGACY_PREFS_PATH
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save(self) -> None:
        _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _PREFS_PATH.write_text(json.dumps(self._data, indent=2), encoding="utf-8")

    @property
    def window_size(self) -> tuple[int, int]:
        w = self._data.get("window", {})
        return w.get("width", 800), w.get("height", 600)

    @window_size.setter
    def window_size(self, value: tuple[int, int]) -> None:
        self._data.setdefault("window", {})
        self._data["window"]["width"] = value[0]
        self._data["window"]["height"] = value[1]

    @property
    def window_maximized(self) -> bool:
        return self._data.get("window", {}).get("maximized", False)

    @window_maximized.setter
    def window_maximized(self, value: bool) -> None:
        self._data.setdefault("window", {})
        self._data["window"]["maximized"] = value

    def get_project_view(self, project_id: int) -> int:
        return self._data.get("project_views", {}).get(str(project_id), 0)

    def set_project_view(self, project_id: int, index: int) -> None:
        self._data.setdefault("project_views", {})
        self._data["project_views"][str(project_id)] = index

    def get_folder_expanded(self, project_id: int, folder_id: int) -> bool:
        return (
            self._data
            .get("folder_states", {})
            .get(str(project_id), {})
            .get(str(folder_id), True)
        )

    def set_folder_expanded(self, project_id: int, folder_id: int, expanded: bool) -> None:
        self._data.setdefault("folder_states", {}).setdefault(str(project_id), {})[str(folder_id)] = expanded
        self.save()

    @property
    def splitter_sizes(self) -> list[int] | None:
        return self._data.get("splitter_sizes")

    @splitter_sizes.setter
    def splitter_sizes(self, value: list[int]) -> None:
        self._data["splitter_sizes"] = value

    @property
    def note_splitter_sizes(self) -> list[int] | None:
        return self._data.get("note_splitter_sizes")

    @note_splitter_sizes.setter
    def note_splitter_sizes(self, value: list[int]) -> None:
        self._data["note_splitter_sizes"] = value

    @property
    def editor_font_size(self) -> int:
        return self._data.get("editor_font_size", 13)

    @editor_font_size.setter
    def editor_font_size(self, value: int) -> None:
        self._data["editor_font_size"] = value

    @property
    def api_port(self) -> int:
        return self._data.get("api", {}).get("port", 5555)

    @api_port.setter
    def api_port(self, value: int) -> None:
        self._data.setdefault("api", {})
        self._data["api"]["port"] = value

    @property
    def note_window_size(self) -> tuple[int, int]:
        w = self._data.get("note_window", {})
        return w.get("width", 900), w.get("height", 700)

    @note_window_size.setter
    def note_window_size(self, value: tuple[int, int]) -> None:
        self._data.setdefault("note_window", {})
        self._data["note_window"]["width"] = value[0]
        self._data["note_window"]["height"] = value[1]

    @property
    def sticky_note_window_size(self) -> tuple[int, int]:
        # La TitleBar impose un plancher d'environ 452 px de large (libellés + 3 boutons
        # de 46 px), donc un défaut plus étroit serait élargi d'office à l'affichage.
        w = self._data.get("sticky_note_window", {})
        return w.get("width", 460), w.get("height", 560)

    @sticky_note_window_size.setter
    def sticky_note_window_size(self, value: tuple[int, int]) -> None:
        self._data.setdefault("sticky_note_window", {})
        self._data["sticky_note_window"]["width"] = value[0]
        self._data["sticky_note_window"]["height"] = value[1]

    @property
    def last_archimate_dir(self) -> str:
        return self._data.get("last_archimate_dir", "")

    @last_archimate_dir.setter
    def last_archimate_dir(self, value: str) -> None:
        self._data["last_archimate_dir"] = value

    @property
    def pin_hotkey(self) -> dict:
        default = {"modifiers": ["win", "ctrl"], "vk": 84}  # Win+Ctrl+T
        return self._data.get("pin_hotkey", default)

    @pin_hotkey.setter
    def pin_hotkey(self, value: dict) -> None:
        self._data["pin_hotkey"] = value

    # ── Disposition de la fenêtre principale ──────────────────────────────────

    @property
    def project_bar_position(self) -> str:
        """`left`, `top` ou `bottom` ; conservée quand la barre est masquée."""
        value = self._data.get("layout", {}).get("project_bar", "left")
        return value if value in PROJECT_BAR_POSITIONS else "left"

    @project_bar_position.setter
    def project_bar_position(self, value: str) -> None:
        if value in PROJECT_BAR_POSITIONS:
            self._data.setdefault("layout", {})["project_bar"] = value

    @property
    def show_projects(self) -> bool:
        return self._data.get("layout", {}).get("show_projects", True)

    @show_projects.setter
    def show_projects(self, value: bool) -> None:
        self._data.setdefault("layout", {})["show_projects"] = bool(value)

    @property
    def show_calendar(self) -> bool:
        return self._data.get("layout", {}).get("show_calendar", True)

    @show_calendar.setter
    def show_calendar(self, value: bool) -> None:
        self._data.setdefault("layout", {})["show_calendar"] = bool(value)

    @property
    def show_workspace(self) -> bool:
        """Zone centrale : board des tâches, notes et autres vues."""
        return self._data.get("layout", {}).get("show_workspace", True)

    @show_workspace.setter
    def show_workspace(self, value: bool) -> None:
        self._data.setdefault("layout", {})["show_workspace"] = bool(value)

    def get_layout_sizes(self, position: str) -> dict:
        """Tailles des séparateurs mémorisées pour une position de la barre de projets :
        `{"h": [...], "v": [...]}`. La position `left` reprend l'ancien `splitter_sizes`."""
        sizes = dict(self._data.get("layout", {}).get("sizes", {}).get(position, {}))
        if position == "left" and "h" not in sizes and self.splitter_sizes:
            sizes["h"] = self.splitter_sizes
        return sizes

    def set_layout_sizes(self, position: str, h: list[int], v: list[int]) -> None:
        layout = self._data.setdefault("layout", {})
        layout.setdefault("sizes", {})[position] = {"h": list(h), "v": list(v)}

    # ── Apparence ─────────────────────────────────────────────────────────────

    @property
    def theme_mode(self) -> str:
        """`light`, `dark` ou `auto` (suit le réglage d'applications de Windows)."""
        value = self._data.get("appearance", {}).get("theme", "light")
        return value if value in THEME_MODES else "light"

    @theme_mode.setter
    def theme_mode(self, value: str) -> None:
        if value in THEME_MODES:
            self._data.setdefault("appearance", {})["theme"] = value

    @property
    def ui_font_size(self) -> int:
        """Taille (points) de la police de l'interface, hors éditeurs de notes."""
        value = self._data.get("appearance", {}).get("ui_font_size", UI_FONT_SIZE_DEFAULT)
        return max(UI_FONT_SIZE_MIN, min(UI_FONT_SIZE_MAX, int(value)))

    @ui_font_size.setter
    def ui_font_size(self, value: int) -> None:
        value = max(UI_FONT_SIZE_MIN, min(UI_FONT_SIZE_MAX, int(value)))
        self._data.setdefault("appearance", {})["ui_font_size"] = value

    # ── Outlook ───────────────────────────────────────────────────────────────

    @property
    def outlook_sync(self) -> str:
        """Rendez-vous Outlook créé pour une tâche planifiée : `off`, `normal` (titre de
        la tâche) ou `private` (marqué privé : objet masqué dans les calendriers partagés)."""
        value = self._data.get("outlook", {}).get("sync", "normal")
        return value if value in ("off", "normal", "private") else "normal"

    @outlook_sync.setter
    def outlook_sync(self, value: str) -> None:
        if value in ("off", "normal", "private"):
            self._data.setdefault("outlook", {})["sync"] = value
