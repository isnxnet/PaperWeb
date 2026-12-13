import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from paperweb.models import utc_now


SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    authors TEXT NOT NULL DEFAULT '',
    year INTEGER,
    venue TEXT NOT NULL DEFAULT '',
    doi TEXT NOT NULL DEFAULT '',
    arxiv TEXT NOT NULL DEFAULT '',
    pmid TEXT NOT NULL DEFAULT '',
    citation_count INTEGER,
    metadata TEXT NOT NULL,
    custom TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'To read',
    rating INTEGER NOT NULL DEFAULT 0 CHECK (rating BETWEEN 0 AND 5),
    favorite INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL,
    last_opened TEXT NOT NULL DEFAULT '',
    completed TEXT NOT NULL DEFAULT '',
    cite_key TEXT NOT NULL COLLATE NOCASE UNIQUE
);
CREATE INDEX paper_title ON papers(title COLLATE NOCASE);
CREATE INDEX paper_doi ON papers(doi) WHERE doi != '';
CREATE INDEX paper_arxiv ON papers(arxiv) WHERE arxiv != '';
CREATE INDEX paper_pmid ON papers(pmid) WHERE pmid != '';
CREATE INDEX paper_year ON papers(year);
CREATE INDEX paper_created ON papers(created DESC);
CREATE INDEX paper_opened ON papers(last_opened DESC);
CREATE TABLE paper_aliases (old_id INTEGER PRIMARY KEY, paper_id INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE);
CREATE TABLE files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
    path TEXT NOT NULL,
    managed INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    page_count INTEGER NOT NULL,
    file_size INTEGER NOT NULL,
    index_state TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX file_hash ON files(sha256);
CREATE INDEX attachment_paper ON files(paper_id, is_primary);
CREATE UNIQUE INDEX primary_attachment ON files(paper_id) WHERE is_primary = 1;
CREATE TABLE collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL COLLATE NOCASE,
    parent_id INTEGER REFERENCES collections ON DELETE SET NULL,
    color TEXT NOT NULL
);
CREATE UNIQUE INDEX collection_name ON collections(coalesce(parent_id, 0), title COLLATE NOCASE);
CREATE TABLE memberships (
    paper_id INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
    collection_id INTEGER NOT NULL REFERENCES collections ON DELETE CASCADE,
    PRIMARY KEY (paper_id, collection_id)
);
CREATE INDEX by_collection ON memberships(collection_id, paper_id);
CREATE TABLE tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL COLLATE NOCASE UNIQUE,
    color TEXT NOT NULL
);
CREATE TABLE paper_tags (
    paper_id INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags ON DELETE CASCADE,
    PRIMARY KEY (paper_id, tag_id)
);
CREATE INDEX by_tag ON paper_tags(tag_id, paper_id);
CREATE TABLE projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    question TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
    fields TEXT NOT NULL, collections TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE review (
    project_id INTEGER NOT NULL REFERENCES projects ON DELETE CASCADE,
    paper_id INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
    stage TEXT NOT NULL DEFAULT 'Unscreened',
    reason TEXT NOT NULL DEFAULT '',
    fields TEXT NOT NULL DEFAULT '{}', sources TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (project_id, paper_id)
);
CREATE TABLE notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL, paper_id INTEGER REFERENCES papers ON DELETE SET NULL,
    project_id INTEGER REFERENCES projects ON DELETE SET NULL, updated TEXT NOT NULL
);
CREATE INDEX note_paper ON notes(paper_id);
CREATE TABLE note_links (
    note_id INTEGER NOT NULL REFERENCES notes ON DELETE CASCADE,
    kind TEXT NOT NULL, target TEXT NOT NULL, label TEXT NOT NULL,
    PRIMARY KEY(note_id, kind, target)
);
CREATE INDEX backlink_target ON note_links(kind, target);
CREATE TABLE annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files ON DELETE CASCADE,
    page INTEGER NOT NULL CHECK (page >= 0), kind TEXT NOT NULL, rects TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '', color TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE INDEX annotations_page ON annotations(file_id, page);
CREATE TABLE progress (
    file_id INTEGER PRIMARY KEY REFERENCES files ON DELETE CASCADE,
    page INTEGER NOT NULL DEFAULT 0, scroll REAL NOT NULL DEFAULT 0,
    zoom REAL NOT NULL DEFAULT 1, mode TEXT NOT NULL DEFAULT 'Continuous',
    pages_seen TEXT NOT NULL DEFAULT '[]', updated TEXT NOT NULL
);
CREATE TABLE reading_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files ON DELETE CASCADE,
    day TEXT NOT NULL, seconds INTEGER NOT NULL,
    UNIQUE(file_id, day)
);
CREATE TABLE citations (
    citing_id INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
    target TEXT NOT NULL, target_id INTEGER REFERENCES papers ON DELETE SET NULL,
    title TEXT NOT NULL DEFAULT '', source TEXT NOT NULL, verified INTEGER NOT NULL,
    PRIMARY KEY (citing_id, target, source)
);
CREATE INDEX cited_paper ON citations(target_id, citing_id);
CREATE INDEX citation_target ON citations(target);
CREATE TABLE paper_connections (
    a INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
    b INTEGER NOT NULL REFERENCES papers ON DELETE CASCADE,
    description TEXT NOT NULL,
    PRIMARY KEY(a,b), CHECK (a < b)
);
CREATE INDEX connection_b ON paper_connections(b);
CREATE TABLE graph_layouts (name TEXT PRIMARY KEY, definition TEXT NOT NULL);
CREATE TABLE academic_cache (
    key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '', due TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'Normal', done INTEGER NOT NULL DEFAULT 0,
    paper_id INTEGER REFERENCES papers ON DELETE SET NULL,
    note_id INTEGER REFERENCES notes ON DELETE SET NULL,
    project_id INTEGER REFERENCES projects ON DELETE SET NULL
);
CREATE TABLE search_docs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL, paper_id INTEGER REFERENCES papers ON DELETE CASCADE,
    object_id INTEGER NOT NULL, page INTEGER NOT NULL DEFAULT -1,
    title TEXT NOT NULL DEFAULT '', authors TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
    UNIQUE(kind, object_id, page)
);
CREATE INDEX search_paper ON search_docs(paper_id);
CREATE VIRTUAL TABLE search_index USING fts5(title, authors, body, content='search_docs',
    content_rowid='id', tokenize='unicode61 remove_diacritics 2', prefix='2 3 4');
CREATE TRIGGER search_insert AFTER INSERT ON search_docs BEGIN
    INSERT INTO search_index(rowid,title,authors,body) VALUES(new.id,new.title,new.authors,new.body);
END;
CREATE TRIGGER search_delete AFTER DELETE ON search_docs BEGIN
    INSERT INTO search_index(search_index,rowid,title,authors,body)
        VALUES('delete',old.id,old.title,old.authors,old.body);
END;
CREATE TRIGGER search_update AFTER UPDATE OF title,authors,body ON search_docs BEGIN
    INSERT INTO search_index(search_index,rowid,title,authors,body)
        VALUES('delete',old.id,old.title,old.authors,old.body);
    INSERT INTO search_index(rowid,title,authors,body) VALUES(new.id,new.title,new.authors,new.body);
END;
"""


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Database:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise ValueError("This library was created by a newer version of PaperWeb.")
            db.execute("PRAGMA journal_mode=WAL")
        if version == 0:
            with self.connect(write=True) as db:
                if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                    statement = ""
                    for line in SCHEMA.splitlines(keepends=True):
                        statement += line
                        if sqlite3.complete_statement(statement):
                            db.execute(statement)
                            statement = ""
                    db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.create_function("fold", 1, lambda value: value.casefold() if value else "")
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def setting(self, key: str, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, key: str, value) -> None:
        with self.connect(write=True) as db:
            db.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, encode(value)))

    def cached(self, key: str) -> tuple[str, object] | None:
        with self.connect() as db:
            row = db.execute("SELECT updated,payload FROM academic_cache WHERE key=?", (key,)).fetchone()
        return (row["updated"], json.loads(row["payload"])) if row else None

    def set_cached(self, key: str, value) -> None:
        with self.connect(write=True) as db:
            db.execute("INSERT OR REPLACE INTO academic_cache VALUES (?,?,?)", (key, encode(value), utc_now()))


def index_text(db: sqlite3.Connection, kind: str, paper_id: int | None, object_id: int,
               *, page: int = -1, title: str = "", authors: str = "", body: str = "") -> None:
    db.execute("""INSERT INTO search_docs(kind,paper_id,object_id,page,title,authors,body)
                  VALUES (?,?,?,?,?,?,?) ON CONFLICT(kind,object_id,page) DO UPDATE SET
                  paper_id=excluded.paper_id,title=excluded.title,authors=excluded.authors,body=excluded.body""",
               (kind, paper_id, object_id, page, title, authors, body))
