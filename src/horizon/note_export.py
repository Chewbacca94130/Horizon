import re
import tempfile
from pathlib import Path

from horizon.note import Note, NoteFormat


# Dossier des .md produits pour un glisser-déposer en fichier ; vidé à chaque export
# d'une même note (même nom de fichier), jamais lu par Horizon.
_EXPORT_DIR = Path(tempfile.gettempdir()) / "horizon-notes"


def note_to_markdown(note: Note) -> str:
    """Contenu Markdown d'une note, titre en tête.

    Une note WYSIWYG (HTML) est convertie par QTextDocument : tableaux, listes et
    emphase passent, les blocs propres à CKEditor (diagrammes, pièces jointes)
    deviennent du texte ou disparaissent.
    """
    if note.format is NoteFormat.Html:
        from PySide6.QtGui import QTextDocument

        doc = QTextDocument()
        doc.setHtml(note.body)
        body = doc.toMarkdown(QTextDocument.MarkdownFeature.MarkdownDialectGitHub).strip()
    else:
        body = note.body.strip()
    title = note.title.strip()
    if not title or body.startswith("# "):
        return body + "\n"
    return f"# {title}\n\n{body}\n" if body else f"# {title}\n"


def _safe_filename(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .") or "note"
    return name[:120]


def write_markdown_file(note: Note) -> Path:
    """Écrit la note dans un .md temporaire (glisser-déposer en fichier) et le renvoie."""
    folder = _EXPORT_DIR / str(note.id)
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.md"):
        old.unlink(missing_ok=True)
    path = folder / f"{_safe_filename(note.title)}.md"
    path.write_text(note_to_markdown(note), encoding="utf-8")
    return path


def fill_note_mime(mime, note: Note, as_file: bool = False) -> None:
    """Ajoute la note à un QMimeData pour qu'une autre application la reçoive.

    Par défaut, du texte Markdown seul : une zone de prompt, OneNote ou Outlook
    l'insèrent tel quel. `as_file` (Maj enfoncée au début du glisser) dépose plutôt
    un fichier .md, comme une pièce jointe.
    """
    from PySide6.QtCore import QUrl

    if as_file:
        mime.setUrls([QUrl.fromLocalFile(str(write_markdown_file(note)))])
    else:
        mime.setText(note_to_markdown(note))
