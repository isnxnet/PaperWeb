import json
import math
import re
from dataclasses import asdict
from datetime import date
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, FloatObject,
                           NameObject, RectangleObject, TextStringObject)

from paperweb.database import encode, index_text
from paperweb.library import Library
from paperweb.models import Annotation, utc_now


ANNOTATION_TYPES = ("Highlight", "Underline", "Strikethrough", "Region", "Sticky note", "Bookmark", "Comment")


def _annotation(row) -> Annotation:
    return Annotation(row["id"], row["file_id"], row["page"], row["kind"],
                      tuple(tuple(points) for points in json.loads(row["rects"])), row["text"],
                      row["color"], row["comment"], row["created"], row["updated"])


def annotations(library: Library, file_id: int, page: int | None = None) -> list[Annotation]:
    where = "file_id=?" if page is None else "file_id=? AND page=?"
    with library.database.connect() as db:
        return [_annotation(row) for row in db.execute(
            f"SELECT * FROM annotations WHERE {where} ORDER BY page,id",
            (file_id,) if page is None else (file_id, page))]


def get_annotation(library: Library, annotation_id: int) -> Annotation | None:
    with library.database.connect() as db:
        row = db.execute("SELECT * FROM annotations WHERE id=?", (annotation_id,)).fetchone()
    return _annotation(row) if row else None


def save_annotation(library: Library, file_id: int, page: int, kind: str,
                    rects: tuple[tuple[float, float, float, float], ...], text: str,
                    color: str, comment: str = "", annotation_id: int | None = None) -> int:
    if (kind not in ANNOTATION_TYPES or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)
            or any(len(rect) != 4 or not all(math.isfinite(v) for v in rect) or rect[0] > rect[2] or rect[1] > rect[3]
                   for rect in rects)):
        raise ValueError("The annotation has invalid coordinates, color or type.")
    with library.database.connect(write=True) as db:
        file = db.execute("SELECT paper_id,page_count FROM files WHERE id=?", (file_id,)).fetchone()
        if not file or not 0 <= page < file["page_count"]:
            raise ValueError("The annotation refers to a page that does not exist.")
        values = (file_id, page, kind, encode(rects), text, color, comment)
        now = utc_now()
        if annotation_id is None:
            annotation_id = db.execute("""INSERT INTO annotations(file_id,page,kind,rects,text,color,comment,created,updated)
                                          VALUES (?,?,?,?,?,?,?,?,?)""", (*values, now, now)).lastrowid
        else:
            if not db.execute("""UPDATE annotations SET file_id=?,page=?,kind=?,rects=?,text=?,color=?,comment=?,updated=?
                                 WHERE id=?""", (*values, now, annotation_id)).rowcount:
                raise ValueError("This annotation was removed.")
            db.execute("DELETE FROM search_docs WHERE kind='annotation' AND object_id=?", (annotation_id,))
        index_text(db, "annotation", file["paper_id"], annotation_id, page=page, body=f"{text}\n{comment}")
        return annotation_id


def delete_annotation(library: Library, annotation_id: int) -> None:
    with library.database.connect(write=True) as db:
        db.execute("DELETE FROM search_docs WHERE kind='annotation' AND object_id=?", (annotation_id,))
        db.execute("DELETE FROM annotations WHERE id=?", (annotation_id,))


def reading_progress(library: Library, file_id: int) -> dict:
    with library.database.connect() as db:
        row = db.execute("SELECT * FROM progress WHERE file_id=?", (file_id,)).fetchone()
    return dict(row) if row else {"page": 0, "scroll": 0.0, "zoom": 1.0, "mode": "Continuous", "pages_seen": "[]"}


def save_progress(library: Library, file_id: int, page: int, scroll: float, zoom: float, mode: str) -> None:
    with library.database.connect(write=True) as db:
        file = db.execute("SELECT page_count FROM files WHERE id=?", (file_id,)).fetchone()
        if file is None or not 0 <= page < file[0]:
            return
        current = db.execute("SELECT pages_seen FROM progress WHERE file_id=?", (file_id,)).fetchone()
        seen = set(json.loads(current[0])) if current else set()
        seen.add(page)
        db.execute("""INSERT INTO progress(file_id,page,scroll,zoom,mode,pages_seen,updated) VALUES (?,?,?,?,?,?,?)
                      ON CONFLICT(file_id) DO UPDATE SET page=excluded.page,scroll=excluded.scroll,zoom=excluded.zoom,
                      mode=excluded.mode,pages_seen=excluded.pages_seen,updated=excluded.updated""",
                   (file_id, page, scroll, zoom, mode, encode(sorted(seen)), utc_now()))


def add_reading_time(library: Library, file_id: int, seconds: int) -> None:
    if seconds > 0:
        with library.database.connect(write=True) as db:
            db.execute("""INSERT INTO reading_sessions(file_id,day,seconds) VALUES (?,?,?)
                          ON CONFLICT(file_id,day) DO UPDATE SET seconds=seconds+excluded.seconds""",
                       (file_id, date.today().isoformat(), seconds))


def export_annotations(library: Library, file_id: int, destination: Path) -> None:
    items = annotations(library, file_id)
    suffix = destination.suffix.casefold()
    attachment = library.attachment(file_id)
    if attachment is None:
        raise ValueError("The document was removed.")
    if suffix == ".json":
        destination.write_text(json.dumps([asdict(item) for item in items], ensure_ascii=False, indent=2), encoding="utf-8")
    elif suffix in {".md", ".txt"}:
        paper = library.get(attachment.paper_id)
        lines = [f"# {paper.title} — annotations" if suffix == ".md" else f"{paper.title} — annotations"]
        for item in items:
            prefix = "## " if suffix == ".md" else ""
            lines.extend(("", f"{prefix}Page {item.page + 1} · {item.kind}", "", item.text, item.comment))
        destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif suffix == ".pdf":
        if destination.resolve() == attachment.path.resolve() or (
            destination.exists() and attachment.path.is_file() and destination.samefile(attachment.path)
        ):
            raise ValueError("Choose a separate filename for the annotated copy.")
        with attachment.path.open("rb") as stream:
            writer = PdfWriter()
            writer.append(PdfReader(stream), import_outline=False, excluded_fields=("/Annots", "/AA", "/AF"))
            for item in items:
                _append_pdf_annotation(writer, item)
            with destination.open("wb") as output:
                writer.write(output)
    else:
        raise ValueError("Choose Markdown, text, JSON or PDF.")


def _append_pdf_annotation(writer: PdfWriter, item: Annotation) -> None:
    page = writer.pages[item.page]
    left, top = float(page.cropbox.left) + 12, float(page.cropbox.top) - 12
    rects = item.rects or ((left, top - 16, left + 16, top),)
    rect = RectangleObject((min(r[0] for r in rects), min(r[1] for r in rects),
                            max(r[2] for r in rects), max(r[3] for r in rects)))
    names = {"Highlight": "/Highlight", "Underline": "/Underline", "Strikethrough": "/StrikeOut", "Region": "/Square"}
    subtype = names.get(item.kind, "/Text")
    color = ArrayObject([FloatObject(int(item.color[i:i + 2], 16) / 255) for i in (1, 3, 5)])
    annotation = DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject(subtype),
        NameObject("/Rect"): rect, NameObject("/C"): color,
        NameObject("/Contents"): TextStringObject(item.comment or item.text),
    })
    if subtype == "/Text":
        annotation[NameObject("/Open")] = BooleanObject(False)
    elif subtype == "/Square":
        annotation[NameObject("/IC")] = color
        annotation[NameObject("/CA")] = FloatObject(0.25)
    else:
        coords = [v for x1, y1, x2, y2 in rects for v in (x1, y2, x2, y2, x1, y1, x2, y1)]
        annotation[NameObject("/QuadPoints")] = ArrayObject([FloatObject(v) for v in coords])
    writer.add_annotation(item.page, annotation)
