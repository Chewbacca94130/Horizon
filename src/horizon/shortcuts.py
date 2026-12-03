from dataclasses import dataclass


@dataclass(frozen=True)
class Shortcut:
    """Raccourci clavier de la fenêtre principale.

    `sequence` suit la syntaxe de QKeySequence ; `label` est affiché dans le menu et
    dans l'aide des raccourcis. MainWindow associe chaque `id` à son action.
    """

    id: str
    sequence: str
    label: str
    group: str


# Les combinaisons Ctrl+B/I/U/K, Ctrl+S et Ctrl+=/-/0 appartiennent aux éditeurs de
# notes (CodeMirror, CKEditor) : les raccourcis globaux passent par Ctrl+Maj ou Ctrl+Alt.
SHORTCUTS: tuple[Shortcut, ...] = (
    Shortcut("nav_board",        "Ctrl+1",       "Board",                          "Navigation"),
    Shortcut("nav_notes",        "Ctrl+2",       "Notes",                          "Navigation"),
    Shortcut("nav_tags",         "Ctrl+3",       "Tags",                           "Navigation"),
    Shortcut("nav_deliverables", "Ctrl+4",       "Deliverables",                   "Navigation"),
    Shortcut("nav_media",        "Ctrl+5",       "Media",                          "Navigation"),
    Shortcut("nav_archimate",    "Ctrl+6",       "ArchiMate",                      "Navigation"),
    Shortcut("nav_diagrams",     "Ctrl+7",       "Diagrams",                       "Navigation"),
    Shortcut("search",           "Ctrl+Shift+F", "Recherche globale",              "Navigation"),
    Shortcut("new_note",         "Ctrl+Shift+N", "Nouvelle note",                  "Création"),
    Shortcut("new_task",         "Ctrl+Shift+T", "Nouvelle tâche",                 "Création"),
    Shortcut("toggle_projects",  "Ctrl+Shift+P", "Afficher / masquer les projets", "Fenêtres"),
    Shortcut("toggle_calendar",  "Ctrl+Shift+A", "Afficher / masquer le calendrier", "Fenêtres"),
    Shortcut("toggle_workspace", "Ctrl+Shift+W", "Afficher / masquer notes et tâches", "Fenêtres"),
    Shortcut("zoom_in",          "Ctrl+Alt+=",   "Agrandir le texte",              "Affichage"),
    Shortcut("zoom_out",         "Ctrl+Alt+-",   "Réduire le texte",               "Affichage"),
    Shortcut("zoom_reset",       "Ctrl+Alt+0",   "Taille de texte par défaut",     "Affichage"),
    Shortcut("settings",         "Ctrl+,",       "Paramètres",                     "Menu"),
    Shortcut("shortcuts_help",   "F1",           "Raccourcis clavier",             "Menu"),
)

SHORTCUTS_BY_ID = {s.id: s for s in SHORTCUTS}
