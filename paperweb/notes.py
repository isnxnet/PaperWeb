import re
from pathlib import Path

from paperweb.database import index_text
from paperweb.files import atomic_copy, portable_name, sha256
from paperweb.library import Library
from paperweb.models import Note, utc_now


NOTE_KINDS = ("General", "Paper note", "Literature review", "Research question", "Experimental idea",
              "Meeting", "Observation", "Project note")
WIKI_LINK = re.compile(r"\[\[([^\[\]\n]{1,250})\]\]")
MARKDOWN_CODE = re.compile(r"(?ms)(^[ \t]*(?:\x60{3,}|~{3,})[^\n]*\n.*?"
                           r"(?:^[ \t]*(?:\x60{3,}|~{3,})[ \t]*(?:\n|$)|\Z)|\x60+[^\x60\n]+\x60+)")
TYPED_LINK = re.compile(r"(paper|note|collection|page|annotation|author|topic):([^|]+)(?:\|(.+))?")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def note_list(library: Library, *, paper_id: int | None = None, project_id: int | None = None) -> list[Note]:
    filters, values = [], []
    for name, value in (("paper_id", paper_id), ("project_id", project_id)):
        if value is not None:
            filters.append(name + "=?")
            values.append(value)
    with library.database.connect() as db:
        query = "SELECT id,title,body,kind,paper_id,project_id,updated FROM notes"
        if filters:
            query += " WHERE " + " AND ".join(filters)
        return [Note(*row) for row in db.execute(query + " ORDER BY updated DESC,id DESC", values)]


def get_note(library: Library, note_id: int) -> Note | None:
    with library.database.connect() as db:
        row = db.execute("SELECT id,title,body,kind,paper_id,project_id,updated FROM notes WHERE id=?",
                         (note_id,)).fetchone()
    return Note(*row) if row else None


def resolve_link(db, raw: str) -> tuple[str, str, str]:
    raw = raw.strip()
    if typed := TYPED_LINK.fullmatch(raw):
        kind, target, label = typed.groups()
        target = target.strip()
        if kind in {"author", "topic"}:
            return kind, target.casefold(), label or target
        if kind == "page" and re.fullmatch(r"[1-9]\d*/[1-9]\d*", target):
            return kind, target, label or target
        if kind != "page" and target.isascii() and target.isdigit() and len(target) <= 18:
            return kind, str(int(target)), label or target
    matched = db.execute("""SELECT 'paper',id FROM papers WHERE fold(coalesce(nullif(title,''),label))=?
        UNION ALL SELECT 'note',id FROM notes WHERE fold(title)=?
        UNION ALL SELECT 'collection',id FROM collections WHERE fold(title)=? LIMIT 2""",
                         (raw.casefold(),) * 3).fetchall()
    return (matched[0][0], str(matched[0][1]), raw) if len(matched) == 1 else ("unresolved", raw.casefold(), raw)


def save_note(library: Library, title: str, body: str, kind: str = "General", *,
              note_id: int | None = None, paper_id: int | None = None,
              project_id: int | None = None) -> int:
    title = title.strip() or "Untitled note"
    with library.database.connect(write=True) as db:
        values = (title, body, kind, paper_id, project_id, utc_now())
        if note_id is None:
            note_id = db.execute("""INSERT INTO notes(title,body,kind,paper_id,project_id,updated)
                                 VALUES (?,?,?,?,?,?)""", values).lastrowid
        elif not db.execute("""UPDATE notes SET title=?,body=?,kind=?,paper_id=?,project_id=?,updated=?
                              WHERE id=?""", (*values, note_id)).rowcount:
            raise ValueError("This note was removed.")
        old_links = {row["label"]: (row["kind"], row["target"], row["label"])
                     for row in db.execute("SELECT * FROM note_links WHERE note_id=? AND kind!='unresolved'", (note_id,))}
        db.execute("DELETE FROM note_links WHERE note_id=?", (note_id,))
        for segment in MARKDOWN_CODE.split(body)[::2]:
            for match in WIKI_LINK.finditer(segment):
                raw = match.group(1).strip()
                resolved = old_links.get(raw) or resolve_link(db, raw)
                db.execute("INSERT OR IGNORE INTO note_links VALUES (?,?,?,?)", (note_id, *resolved))
        index_text(db, "note", paper_id, note_id, title=title, body=body)
        return note_id


def remove_note(library: Library, note_id: int) -> None:
    with library.database.connect(write=True) as db:
        db.execute("DELETE FROM search_docs WHERE kind='note' AND object_id=?", (note_id,))
        db.execute("DELETE FROM notes WHERE id=?", (note_id,))


def resolve(library: Library, raw: str, note_id: int | None = None) -> tuple[str, str, str]:
    with library.database.connect() as db:
        if note_id is not None:
            row = db.execute("SELECT kind,target,label FROM note_links WHERE note_id=? AND label=? AND kind!='unresolved'",
                             (note_id, raw.strip())).fetchone()
            if row:
                return tuple(row)
        return resolve_link(db, raw)


def backlinks(library: Library, kind: str, target: int | str) -> list[Note]:
    with library.database.connect() as db:
        targets = [str(target)]
        if kind == "paper":
            canonical = db.execute("SELECT coalesce((SELECT paper_id FROM paper_aliases WHERE old_id=?),?)",
                                   (target, target)).fetchone()[0]
            targets = [str(canonical), *(str(row[0]) for row in db.execute(
                "SELECT old_id FROM paper_aliases WHERE paper_id=?", (canonical,)))]
        names = ("id,title,body,kind,paper_id,project_id,updated")
        placeholders = ",".join("?" for _ in targets)
        ids = {row[0] for row in db.execute(f"SELECT note_id FROM note_links WHERE kind=? AND target IN ({placeholders})",
                                           (kind, *targets))}
        if kind == "paper":
            ids.update(row[0] for row in db.execute("SELECT id FROM notes WHERE paper_id=?", (canonical,)))
        for row in db.execute("SELECT note_id,label FROM note_links WHERE kind='unresolved'"):
            found, key, _ = resolve_link(db, row["label"])
            if found == kind and key in targets:
                ids.add(row["note_id"])
        if not ids:
            return []
        params = ",".join("?" for _ in ids)
        return [Note(*row) for row in db.execute(
            f"SELECT {names} FROM notes WHERE id IN ({params}) ORDER BY updated DESC", tuple(ids))]


def attach_image(library: Library, path: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix not in IMAGE_SUFFIXES or path.stat().st_size > 25 * 1024 * 1024:
        raise ValueError("Choose a PNG, JPEG, WebP or GIF image under 25 MB.")
    digest = sha256(path)
    filename = digest + suffix
    target = library.workspace.images / filename
    if not target.exists():
        atomic_copy(path, target, expected_hash=digest)
    return "images/" + filename


def export_notes(library: Library, folder: Path, notes: list[Note] | None = None) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    notes = note_list(library) if notes is None else notes
    filenames = {note.id: f"{portable_name(note.title)}-{note.id}.md" for note in notes}
    for note in notes:
        def convert(match):
            kind, target, label = resolve(library, match.group(1), note.id)
            if kind == "note" and int(target) in filenames:
                return f"[{label}]({filenames[int(target)].replace(' ', '%20')})"
            return match.group(0)
        body = "".join(WIKI_LINK.sub(convert, segment) if i % 2 == 0 else segment
                       for i, segment in enumerate(MARKDOWN_CODE.split(note.body)))
        for filename in re.findall(r"images/([a-f0-9]{64}\.(?:png|jpe?g|webp|gif))", body):
            source = library.workspace.images / filename
            if source.is_file():
                (folder / "images").mkdir(exist_ok=True)
                atomic_copy(source, folder / "images" / filename)
        with (folder / filenames[note.id]).open("w", encoding="utf-8") as stream:
            stream.write(f"# {note.title}\n\n{body}\n")
    return len(notes)
