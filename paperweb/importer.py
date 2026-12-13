import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from zipfile import BadZipFile

from paperweb.database import index_text
from paperweb.files import atomic_copy, extracted_pdfs, scan_folder, sha256
from paperweb.library import Library
from paperweb.metadata import pdf_metadata, read_bibliography
from paperweb.pdf import inspect_pdf, page_texts


log = logging.getLogger(__name__)
INDEX_BATCH = 12
_IMPORT_LOCKS = defaultdict(Lock)


@dataclass
class ImportSummary:
    added: int = 0
    matched: int = 0
    papers: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cancelled: bool = False


def index_pdf(library: Library, file_id: int, cancelled: Callable[[], bool] = lambda: False,
              *, verify_bytes: bool = True) -> str:
    attachment = library.attachment(file_id)
    if attachment is None:
        raise ValueError("This PDF is no longer in the library.")
    if verify_bytes and sha256(attachment.path) != attachment.sha256:
        raise ValueError("The PDF contents changed. Attach it as another version to preserve existing source locations.")
    database = library.database
    with database.connect(write=True) as db:
        db.execute("UPDATE files SET index_state='Indexing' WHERE id=?", (file_id,))
    extracted = False
    try:
        for start in range(0, attachment.page_count, INDEX_BATCH):
            if cancelled():
                status = "Partial"
                break
            pages = list(page_texts(attachment.path, start, start + INDEX_BATCH))
            with database.connect(write=True) as db:
                row = db.execute("SELECT paper_id FROM files WHERE id=?", (file_id,)).fetchone()
                if row is None:
                    return "Removed"
                for number, text in pages:
                    if text.strip():
                        db.execute("DELETE FROM search_docs WHERE kind='ocr' AND object_id=? AND page=?", (file_id, number))
                        index_text(db, "pdf", row[0], file_id, page=number, body=text)
                        extracted = True
                    else:
                        db.execute("DELETE FROM search_docs WHERE kind='pdf' AND object_id=? AND page=?", (file_id, number))
        else:
            status = "Indexed" if extracted else "No text"
    except (ValueError, OSError):
        with database.connect(write=True) as db:
            db.execute("UPDATE files SET index_state='Index error' WHERE id=?", (file_id,))
        raise
    with database.connect(write=True) as db:
        if db.execute("SELECT 1 FROM search_docs WHERE kind='ocr' AND object_id=? LIMIT 1", (file_id,)).fetchone():
            status = "Indexed with OCR"
        db.execute("UPDATE files SET index_state=? WHERE id=?", (status, file_id))
    return status


class Importer:
    def __init__(self, library: Library):
        self.library = library

    def pdf(self, path: Path, *, managed: bool = False, label: str = "", paper_id: int | None = None,
            cancelled: Callable[[], bool] = lambda: False) -> tuple[int, bool]:
        with _IMPORT_LOCKS[self.library.workspace.root.resolve()]:
            return self._pdf(path, managed, label, paper_id, cancelled)

    def _pdf(self, path, managed, label, paper_id, cancelled):
        path = path.resolve(strict=True)
        stat = path.stat()
        digest = sha256(path)
        existing = (self.library.file_by_hash(digest) if paper_id is None else
                    next((item for item in self.library.attachments(paper_id) if item.sha256 == digest), None))
        if existing and (paper_id is None or paper_id == existing.paper_id):
            if not existing.available:
                destination = self.library.workspace.files / f"{digest}.pdf" if managed else path
                if managed:
                    atomic_copy(path, destination, expected_hash=digest)
                self.library.reconnect(existing.id, destination, managed)
            if existing.index_state not in {"Indexed", "Indexed with OCR", "No text"} and not cancelled():
                index_pdf(self.library, existing.id, cancelled)
            return existing.paper_id, False
        info = inspect_pdf(path)
        observed = path.stat()
        if (observed.st_size, observed.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
            raise ValueError("The PDF changed during import. Try importing it again.")
        destination = self.library.workspace.files / f"{digest}.pdf" if managed else path
        if managed and (not destination.exists() or sha256(destination) != digest):
            atomic_copy(path, destination, expected_hash=digest)
        metadata = pdf_metadata(info.metadata, info.first_text)
        if paper_id is None and metadata.doi:
            with self.library.database.connect() as db:
                matching = db.execute("""SELECT p.id,(SELECT count(*) FROM files f WHERE f.paper_id=p.id)
                                         FROM papers p WHERE p.doi=?""", (metadata.doi,)).fetchall()
            if len(matching) == 1 and matching[0][1] == 0:
                paper_id = matching[0][0]
        new_record = paper_id is None
        paper_id, file_id = self.library.add_attachment(metadata, label or path.stem, destination, managed,
                                                        digest, info.pages, stat.st_size, paper_id=paper_id)
        if not cancelled():
            index_pdf(self.library, file_id, cancelled, verify_bytes=False)
        return paper_id, new_record

    def reconnect(self, file_id: int, path: Path) -> None:
        attachment = self.library.attachment(file_id)
        if attachment is None:
            raise ValueError("This PDF is no longer in the library.")
        path = path.resolve(strict=True)
        if sha256(path) != attachment.sha256:
            raise ValueError("This PDF has different contents. Attach it as another version to preserve page locations.")
        self.library.reconnect(file_id, path, managed=False)

    def run(self, items: Iterable[Path], *, managed: bool, recursive: bool = True,
            cancelled: Callable[[], bool] = lambda: False, progress: Callable[[str], None] = lambda _text: None
            ) -> ImportSummary:
        summary = ImportSummary()

        def add(path: Path, *, copy: bool, label: str = ""):
            if cancelled():
                return
            progress(f"Importing {label or path.name}")
            try:
                paper_id, added = self.pdf(path, managed=copy, label=label, cancelled=cancelled)
                summary.papers.append(paper_id)
                summary.added += int(added)
                summary.matched += int(not added)
            except (ValueError, OSError) as error:
                log.info("PDF import failed for %s", path.name, exc_info=True)
                summary.errors.append(f"{label or path.name}: {error}")

        for path in items:
            if cancelled():
                break
            try:
                if path.is_dir():
                    for pdf in scan_folder(path, recursive):
                        if cancelled():
                            break
                        add(pdf, copy=managed)
                elif path.suffix.casefold() == ".zip":
                    with extracted_pdfs(path, self.library.workspace.root, cancelled) as pdfs:
                        for staged, label in pdfs:
                            add(staged, copy=True, label=label)
                elif path.suffix.casefold() in {".bib", ".ris", ".csv"}:
                    records = read_bibliography(path)
                    if not records:
                        summary.errors.append(f"{path.name}: no bibliographic records found.")
                    for metadata, key in records:
                        if cancelled():
                            break
                        if not (metadata.title or metadata.doi or metadata.arxiv or metadata.pmid):
                            summary.errors.append(f"{path.name}: skipped a record without a title or identifier.")
                            continue
                        paper_id, added = self.library.import_record(metadata, key)
                        summary.papers.append(paper_id)
                        summary.added += int(added)
                        summary.matched += int(not added)
                elif path.suffix.casefold() == ".pdf":
                    add(path, copy=managed)
                else:
                    summary.errors.append(f"{path.name}: unsupported file type.")
            except (ValueError, OSError, BadZipFile, RuntimeError) as error:
                summary.errors.append(f"{path.name}: {error}")
        summary.cancelled = cancelled()
        return summary
