import json
import re
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path

from rapidfuzz import fuzz, process

from paperweb.config import Workspace
from paperweb.database import Database, encode, index_text
from paperweb.metadata import normalize_doi
from paperweb.models import Attachment, Collection, Metadata, Paper, READING_STATUSES, utc_now


PAPER_SELECT = """
SELECT p.*, f.id AS file_id, f.path, f.managed, f.sha256, f.page_count, f.file_size, f.index_state,
    (SELECT count(*) FROM notes n WHERE n.paper_id=p.id) AS note_count,
    ((SELECT count(*) FROM paper_connections c WHERE c.a=p.id)
     + (SELECT count(*) FROM paper_connections c WHERE c.b=p.id)
     + (SELECT count(DISTINCT citing_id) FROM citations c WHERE c.target_id=p.id AND c.verified=1)
     + (SELECT count(DISTINCT target) FROM citations c WHERE c.citing_id=p.id AND c.verified=1)) AS connections,
    coalesce(100.0 * json_array_length(r.pages_seen) / max(f.page_count,1), 0) AS progress
FROM papers p LEFT JOIN files f ON f.paper_id=p.id AND f.is_primary=1
LEFT JOIN progress r ON r.file_id=f.id
"""
SORTS = {
    "Recently added": "p.created DESC, p.id DESC", "Recently opened": "p.last_opened DESC, p.id DESC",
    "Title": "fold(coalesce(nullif(p.title,''),p.label)), p.id",
    "Author": "fold(p.authors), p.id", "Year": "p.year DESC NULLS LAST,p.id",
    "Venue": "fold(p.venue),p.id", "Rating": "p.rating DESC,p.id",
    "Citations": "p.citation_count DESC NULLS LAST,p.id",
}


def like(value: str) -> str:
    return "%" + value.casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def paper_filters(filters: dict) -> tuple[list[str], list]:
    where, values = [], []
    for key, term in filters.items():
        if term in ("", None):
            continue
        if key in {"author", "journal", "doi", "tag", "topic", "collection"}:
            terms = {
                "author": "fold(p.authors)", "journal": "fold(p.venue)", "doi": "fold(p.doi)",
                "tag": "fold(t.title)", "topic": "fold(t.title)", "collection": "fold(c.title)",
            }
            sql = f"{terms[key]} LIKE ? ESCAPE '\\'"
            if key in {"tag", "topic"}:
                membership = (f"EXISTS (SELECT 1 FROM paper_tags pt JOIN tags t ON pt.tag_id=t.id"
                              f" WHERE pt.paper_id=p.id AND {sql})")
                sql = (f"({membership} OR EXISTS (SELECT 1 FROM json_each(p.metadata, '$.keywords') k"
                       " WHERE fold(k.value) LIKE ? ESCAPE '\\'))") if key == "topic" else membership
                if key == "topic":
                    values.append(like(str(term)))
            elif key == "collection":
                if isinstance(term, int):
                    sql = ("EXISTS (SELECT 1 FROM memberships m WHERE m.paper_id=p.id AND m.collection_id IN "
                           "(WITH RECURSIVE tree(id) AS (SELECT ? UNION ALL "
                           "SELECT c.id FROM collections c JOIN tree ON c.parent_id=tree.id) SELECT id FROM tree))")
                    where.append(sql)
                    values.append(term)
                    continue
                sql = (f"EXISTS (SELECT 1 FROM memberships m JOIN collections c ON m.collection_id=c.id"
                       f" WHERE m.paper_id=p.id AND {sql})")
            where.append(sql)
            values.append(like(str(term)))
        elif key in {"year", "after", "before", "rating", "citations"}:
            columns = {"year": "p.year=", "after": "p.year>=", "before": "p.year<=",
                       "rating": "p.rating>=", "citations": "p.citation_count>="}
            where.append(columns[key] + "?")
            values.append(int(term))
        elif key == "author_id":
            where.append("EXISTS (SELECT 1 FROM json_each(p.metadata,'$.authors') a WHERE json_extract(a.value,'$.orcid')=?)")
            values.append(str(term))
        elif key == "status":
            status = {"unread": "to read", "reading": "currently reading", "read": "completed"}.get(
                str(term).casefold(), str(term).casefold())
            where.append("fold(p.status)=?")
            values.append(status)
        elif key == "view":
            where.append({
                "All papers": "p.archived=0", "Favorites": "p.favorite=1 AND p.archived=0",
                "Reading queue": "p.status IN ('To read','Skimming','Currently reading','Revisit later') AND p.archived=0",
                "Recently opened": "p.last_opened!='' AND p.archived=0",
                "Recently added": "p.archived=0",
                "Archived": "p.archived=1", "Missing metadata": "(p.title='' OR p.authors='' OR p.year IS NULL) AND p.archived=0",
                "Missing PDFs": "p.archived=0",
            }.get(term, "1"))
    return where, values


class Library:
    def __init__(self, workspace: Workspace):
        self.workspace = workspace
        workspace.prepare()
        self.database = Database(workspace.database)

    def _attachment(self, row, *, joined: bool = False) -> Attachment:
        path = self.workspace.root / row["path"] if row["managed"] else Path(row["path"])
        return Attachment(row["file_id" if joined else "id"], row["id" if joined else "paper_id"], path,
                          bool(row["managed"]), row["sha256"], row["page_count"], row["file_size"],
                          row["index_state"], bool(1 if joined else row["is_primary"]))

    def _paper(self, row) -> Paper:
        return Paper(row["id"], Metadata.from_dict(json.loads(row["metadata"])), row["label"], row["status"],
                     row["rating"], bool(row["favorite"]), bool(row["archived"]), row["created"],
                     row["last_opened"], row["cite_key"], self._attachment(row, joined=True) if row["file_id"] else None,
                     row["note_count"], row["connections"], row["progress"])

    def get(self, paper_id: int) -> Paper | None:
        with self.database.connect() as db:
            row = db.execute(PAPER_SELECT + " WHERE p.id=coalesce((SELECT paper_id FROM paper_aliases WHERE old_id=?),?)",
                             (paper_id, paper_id)).fetchone()
        return self._paper(row) if row else None

    def papers(self, filters: dict | None = None, sort: str = "Recently added",
               limit: int | None = None, offset: int = 0) -> list[Paper]:
        filters = filters or {}
        clauses, values = paper_filters(filters)
        statement = PAPER_SELECT + (" WHERE " + " AND ".join(clauses) if clauses else "")
        statement += " ORDER BY " + SORTS.get(sort, SORTS["Recently added"])
        missing = filters.get("view") == "Missing PDFs"
        if limit is not None and not missing:
            statement += " LIMIT ? OFFSET ?"
            values.extend((limit, offset))
        with self.database.connect() as db:
            result = [self._paper(row) for row in db.execute(statement, values)]
        if missing:
            result = [p for p in result if p.attachment is None or not p.attachment.available]
            return result[offset:offset + limit if limit is not None else None]
        return result

    @staticmethod
    def _metadata_values(meta: Metadata) -> tuple:
        authors = "; ".join(author.name for author in meta.authors if author.name)
        return (meta.title, authors, meta.year, meta.venue, meta.doi, meta.arxiv, meta.pmid,
                meta.citation_count, encode(asdict(meta)))

    @staticmethod
    def _unique_key(db, metadata: Metadata, key: str) -> str:
        family = metadata.authors[0].family or metadata.authors[0].literal if metadata.authors else ""
        base = re.sub(r"[^A-Za-z0-9_:.-]", "", key or (family + str(metadata.year or ""))) or "paper"
        base = base[:70]
        candidate, suffix = base, 1
        while db.execute("SELECT id FROM papers WHERE cite_key=?", (candidate,)).fetchone():
            suffix += 1
            candidate = f"{base}{suffix}"
        return candidate

    def _insert(self, db, metadata: Metadata, label: str = "", key: str = "") -> int:
        cite_key = self._unique_key(db, metadata, key)
        paper_id = db.execute("""INSERT INTO papers
            (title,authors,year,venue,doi,arxiv,pmid,citation_count,metadata,label,created,cite_key)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                               (*self._metadata_values(metadata), label, utc_now(), cite_key)).lastrowid
        self._index_metadata(db, paper_id, metadata, label)
        self._resolve_doi(db, metadata.doi)
        return paper_id

    def add_record(self, metadata: Metadata, label: str = "", key: str = "") -> int:
        with self.database.connect(write=True) as db:
            return self._insert(db, metadata, label, key)

    def import_record(self, metadata: Metadata, key: str = "") -> tuple[int, bool]:
        """Recognize an exact bibliographic identifier and only fill absent fields."""
        with self.database.connect(write=True) as db:
            matches: set[int] = set()
            for field in ("doi", "arxiv", "pmid"):
                if value := getattr(metadata, field):
                    matches.update(row[0] for row in db.execute(f"SELECT id FROM papers WHERE {field}=?", (value,)))
            if len(matches) == 1:
                paper_id = matches.pop()
                row = db.execute("SELECT metadata,label FROM papers WHERE id=?", (paper_id,)).fetchone()
                current = Metadata.from_dict(json.loads(row["metadata"]))
                conflict = any(getattr(current, field) and getattr(metadata, field)
                               and getattr(current, field) != getattr(metadata, field)
                               for field in ("doi", "arxiv", "pmid"))
                preprint_kinds = {"preprint", "posted-content", "manuscript"}
                different_kind = (current.publication_type and metadata.publication_type
                                  and (current.publication_type in preprint_kinds) != (metadata.publication_type in preprint_kinds))
                arxiv_versions = [re.search(r"v(\d+)$", item.url) for item in (current, metadata) if item.arxiv]
                different_version = (len(arxiv_versions) == 2 and all(arxiv_versions)
                                     and arxiv_versions[0].group(1) != arxiv_versions[1].group(1))
                if not (conflict or different_kind or different_version):
                    self._write_metadata(db, paper_id, self._combine(current, metadata), row["label"])
                    return paper_id, False
            return self._insert(db, metadata, key=key), True

    @staticmethod
    def _combine(primary: Metadata, additional: Metadata) -> Metadata:
        for field in Metadata.__dataclass_fields__:
            if field == "provenance" or primary.provenance.get(field, {}).get("source") == "Manual":
                continue
            current, new = getattr(primary, field), getattr(additional, field)
            if current in (None, "", ()) and new not in (None, "", ()):
                setattr(primary, field, new)
                if field in additional.provenance:
                    primary.provenance[field] = additional.provenance[field]
        return primary

    def _write_metadata(self, db, paper_id: int, metadata: Metadata, label: str) -> None:
        old_doi = db.execute("SELECT doi FROM papers WHERE id=?", (paper_id,)).fetchone()[0]
        db.execute("""UPDATE papers SET title=?,authors=?,year=?,venue=?,doi=?,arxiv=?,pmid=?,citation_count=?,
                      metadata=? WHERE id=?""", (*self._metadata_values(metadata), paper_id))
        self._index_metadata(db, paper_id, metadata, label)
        self._resolve_doi(db, old_doi)
        if metadata.doi != old_doi:
            self._resolve_doi(db, metadata.doi)

    def edit_metadata(self, paper_id: int, data: Metadata, *, key: str | None = None,
                      custom: dict | None = None, manual: bool = False) -> None:
        with self.database.connect(write=True) as db:
            row = db.execute("SELECT metadata,label FROM papers WHERE id=?", (paper_id,)).fetchone()
            if row is None:
                raise ValueError("The record no longer exists.")
            previous = Metadata.from_dict(json.loads(row["metadata"]))
            if manual:
                data.provenance = previous.provenance.copy()
                for field in Metadata.__dataclass_fields__:
                    if field != "provenance" and getattr(previous, field) != getattr(data, field):
                        data.provenance[field] = {"source": "Manual", "confidence": "User entered"}
            self._write_metadata(db, paper_id, data, row["label"])
            if key is not None:
                if not re.fullmatch(r"[A-Za-z0-9_:.-]{1,80}", key):
                    raise ValueError("Use letters, digits, dots, underscores, colons or hyphens in a citation key.")
                if db.execute("SELECT 1 FROM papers WHERE cite_key=? AND id!=?", (key, paper_id)).fetchone():
                    raise ValueError("That citation key is already in use.")
                db.execute("UPDATE papers SET cite_key=? WHERE id=?", (key, paper_id))
            if custom is not None:
                db.execute("UPDATE papers SET custom=? WHERE id=?", (encode(custom), paper_id))

    def custom_fields(self, paper_id: int) -> dict[str, str]:
        with self.database.connect() as db:
            row = db.execute("SELECT custom FROM papers WHERE id=?", (paper_id,)).fetchone()
        return json.loads(row[0]) if row else {}

    def _index_metadata(self, db, paper_id: int, metadata: Metadata, label: str) -> None:
        tag_rows = db.execute("SELECT t.title FROM tags t JOIN paper_tags pt ON t.id=pt.tag_id WHERE pt.paper_id=?",
                              (paper_id,))
        keywords = " ".join((*metadata.keywords, *(row[0] for row in tag_rows)))
        body = " ".join((metadata.abstract, keywords, metadata.venue, metadata.publisher,
                         metadata.doi, metadata.arxiv, metadata.pmid, metadata.publication_type,
                         metadata.issn, metadata.isbn, metadata.date, metadata.pages,
                         str(metadata.year or ""), metadata.volume, metadata.issue,
                         " ".join(a for author in metadata.authors for a in author.affiliations)))
        index_text(db, "paper", paper_id, paper_id, title=metadata.title or label,
                   authors="; ".join(author.name for author in metadata.authors), body=body)

    def update_papers(self, ids: Iterable[int], *, status: str | None = None, rating: int | None = None,
                      favorite: bool | None = None, archived: bool | None = None) -> None:
        if status is not None and status not in self.reading_statuses():
            raise ValueError("Choose a valid reading status.")
        fields = {"status": status, "rating": rating, "favorite": favorite, "archived": archived}
        if status is not None:
            fields["completed"] = utc_now() if status == "Completed" else ""
        values = {name: value for name, value in fields.items() if value is not None}
        if values:
            assignments = ",".join(f"{name}=?" for name in values)
            with self.database.connect(write=True) as db:
                db.executemany(f"UPDATE papers SET {assignments} WHERE id=?",
                               ((*values.values(), paper_id) for paper_id in ids))

    def reading_statuses(self) -> tuple[str, ...]:
        return READING_STATUSES + tuple(self.database.setting("reading_statuses", []))

    def mark_open(self, paper_id: int) -> None:
        with self.database.connect(write=True) as db:
            db.execute("UPDATE papers SET last_opened=? WHERE id=?", (utc_now(), paper_id))

    def file_by_hash(self, digest: str) -> Attachment | None:
        with self.database.connect() as db:
            rows = db.execute("SELECT * FROM files WHERE sha256=? ORDER BY is_primary DESC,id", (digest,))
            files = [self._attachment(row) for row in rows]
        return next((file for file in files if file.available), files[0] if files else None)

    def attachments(self, paper_id: int) -> list[Attachment]:
        with self.database.connect() as db:
            return [self._attachment(row) for row in db.execute(
                "SELECT * FROM files WHERE paper_id=? ORDER BY is_primary DESC,id", (paper_id,))]

    def attachment(self, file_id: int) -> Attachment | None:
        with self.database.connect() as db:
            row = db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
        return self._attachment(row) if row else None

    def reconnect(self, file_id: int, path: Path, managed: bool) -> None:
        stored = str(path.relative_to(self.workspace.root) if managed else path)
        with self.database.connect(write=True) as db:
            db.execute("UPDATE files SET path=?,managed=? WHERE id=?", (stored, managed, file_id))

    def add_attachment(self, metadata: Metadata, label: str, path: Path, managed: bool,
                       digest: str, pages: int, size: int, *, paper_id: int | None = None,
                       index_state: str = "Pending") -> tuple[int, int]:
        stored = str(path.relative_to(self.workspace.root) if managed else path)
        with self.database.connect(write=True) as db:
            if paper_id is None:
                paper_id = self._insert(db, metadata, label)
            else:
                row = db.execute("SELECT metadata,label FROM papers WHERE id=?", (paper_id,)).fetchone()
                if not row:
                    raise ValueError("The selected record no longer exists.")
                updated = self._combine(Metadata.from_dict(json.loads(row["metadata"])), metadata)
                self._write_metadata(db, paper_id, updated, row["label"] or label)
            primary = not db.execute("SELECT 1 FROM files WHERE paper_id=? AND is_primary=1", (paper_id,)).fetchone()
            file_id = db.execute("""INSERT INTO files(paper_id,path,managed,sha256,page_count,file_size,index_state,is_primary)
                                    VALUES (?,?,?,?,?,?,?,?)""",
                                 (paper_id, stored, managed, digest, pages, size, index_state, primary)).lastrowid
        return paper_id, file_id

    def set_primary(self, paper_id: int, file_id: int) -> None:
        with self.database.connect(write=True) as db:
            if not db.execute("SELECT 1 FROM files WHERE id=? AND paper_id=?", (file_id, paper_id)).fetchone():
                raise ValueError("The document does not belong to this paper.")
            db.execute("UPDATE files SET is_primary=0 WHERE paper_id=? AND is_primary=1", (paper_id,))
            db.execute("UPDATE files SET is_primary=1 WHERE id=?", (file_id,))

    def collections(self) -> list[Collection]:
        with self.database.connect() as db:
            return [Collection(*row) for row in db.execute("SELECT id,title,parent_id,color FROM collections ORDER BY fold(title)")]

    def collection_ids(self, paper_id: int) -> set[int]:
        with self.database.connect() as db:
            return {row[0] for row in db.execute("SELECT collection_id FROM memberships WHERE paper_id=?", (paper_id,))}

    def save_collection(self, title: str, parent_id: int | None, color: str, collection_id: int | None = None) -> int:
        title = title.strip()
        if not title:
            raise ValueError("Enter a collection name.")
        with self.database.connect(write=True) as db:
            if collection_id is None:
                return db.execute("INSERT INTO collections(title,parent_id,color) VALUES (?,?,?)",
                                  (title, parent_id, color)).lastrowid
            descendants = db.execute("""WITH RECURSIVE tree(id) AS (SELECT ? UNION ALL
                SELECT c.id FROM collections c JOIN tree ON c.parent_id=tree.id) SELECT id FROM tree""", (collection_id,))
            if parent_id in {row[0] for row in descendants}:
                raise ValueError("A collection cannot contain itself.")
            db.execute("UPDATE collections SET title=?,parent_id=?,color=? WHERE id=?",
                       (title, parent_id, color, collection_id))
            return collection_id

    def set_memberships(self, ids: Iterable[int], collections: Iterable[int], *, replace: bool = True) -> None:
        selected = tuple(collections)
        with self.database.connect(write=True) as db:
            for paper_id in ids:
                if replace:
                    db.execute("DELETE FROM memberships WHERE paper_id=?", (paper_id,))
                db.executemany("INSERT OR IGNORE INTO memberships VALUES (?,?)",
                               ((paper_id, collection_id) for collection_id in selected))

    def tags(self, paper_id: int | None = None) -> list[tuple[str, str]]:
        with self.database.connect() as db:
            if paper_id is None:
                rows = db.execute("SELECT title,color FROM tags ORDER BY fold(title)")
            else:
                rows = db.execute("""SELECT t.title,t.color FROM tags t JOIN paper_tags pt ON t.id=pt.tag_id
                                     WHERE pt.paper_id=? ORDER BY fold(t.title)""", (paper_id,))
            return [tuple(row) for row in rows]

    def set_tags(self, ids: Iterable[int], tags: Iterable[tuple[str, str]], *, replace: bool = True) -> None:
        tags = tuple((title.strip(), color) for title, color in tags if title.strip())
        with self.database.connect(write=True) as db:
            for paper_id in ids:
                if replace:
                    db.execute("DELETE FROM paper_tags WHERE paper_id=?", (paper_id,))
                for title, color in tags:
                    db.execute("INSERT OR IGNORE INTO tags(title,color) VALUES (?,?)", (title, color))
                    db.execute("UPDATE tags SET color=? WHERE title=?", (color, title))
                    db.execute("INSERT OR IGNORE INTO paper_tags SELECT ?,id FROM tags WHERE title=?", (paper_id, title))
                row = db.execute("SELECT metadata,label FROM papers WHERE id=?", (paper_id,)).fetchone()
                self._index_metadata(db, paper_id, Metadata.from_dict(json.loads(row["metadata"])), row["label"])

    def connect_papers(self, a: int, b: int, description: str) -> None:
        if a == b:
            raise ValueError("Choose two different papers.")
        with self.database.connect(write=True) as db:
            db.execute("""INSERT INTO paper_connections VALUES (?,?,?) ON CONFLICT(a,b)
                          DO UPDATE SET description=excluded.description""", (*sorted((a, b)), description))

    @staticmethod
    def _resolve_doi(db, doi: str) -> None:
        if doi:
            target = "doi:" + doi
            ids = db.execute("SELECT id FROM papers WHERE doi=?", (doi,)).fetchall()
            paper_id = ids[0][0] if len(ids) == 1 else None
            db.execute("UPDATE citations SET target_id=CASE WHEN citing_id=? THEN NULL ELSE ? END WHERE target=?",
                       (paper_id, paper_id, target))

    def add_reference(self, citing: int, *, target_id: int | None = None, doi: str = "", title: str = "",
                      source: str, verified: bool) -> None:
        doi = normalize_doi(doi)
        if not (target_id or doi) or citing == target_id:
            raise ValueError("Choose a different local paper or enter a valid reference DOI.")
        target = f"paper:{target_id}" if target_id else f"doi:{doi}"
        if not source.strip():
            raise ValueError("A citation needs a source.")
        with self.database.connect(write=True) as db:
            db.execute("INSERT OR REPLACE INTO citations VALUES (?,?,?,?,?,?)",
                       (citing, target, target_id, title, source, verified))
            self._resolve_doi(db, doi if target_id is None else "")

    def references(self, paper_id: int, *, incoming: bool = False) -> list[dict]:
        condition = "r.target_id=?" if incoming else "r.citing_id=?"
        join_key = "r.citing_id" if incoming else "r.target_id"
        with self.database.connect() as db:
            return [dict(row) for row in db.execute(
                f"""SELECT r.*,coalesce(nullif(p.title,''),nullif(p.label,''),nullif(r.title,''),r.target) AS name,
                    {join_key} AS related_id FROM citations r LEFT JOIN papers p ON p.id={join_key}
                    WHERE {condition} ORDER BY r.verified DESC, name""", (paper_id,))]

    def duplicate_candidates(self, paper_id: int, limit: int = 15) -> list[tuple[Paper, str]]:
        paper = self.get(paper_id)
        if paper is None:
            return []
        others = [other for other in self.papers() if other.id != paper.id]
        fuzzy = dict((index, score) for _, score, index in
                     process.extract(paper.title.casefold(), [p.title.casefold() for p in others],
                                     scorer=fuzz.ratio, score_cutoff=83, limit=limit))
        candidates = []
        for index, other in enumerate(others):
            for field, label in (("doi", "Same DOI"), ("arxiv", "Same arXiv record"), ("pmid", "Same PubMed record")):
                if getattr(paper.metadata, field) and getattr(paper.metadata, field) == getattr(other.metadata, field):
                    candidates.append((100, other, label))
                    break
            else:
                if paper.attachment and other.attachment and paper.attachment.sha256 == other.attachment.sha256:
                    candidates.append((100, other, "Identical PDF bytes"))
                elif index in fuzzy:
                    score = fuzzy[index]
                    reason = f"{score:.0f}% title match"
                    if (paper.metadata.year is not None and paper.metadata.year == other.metadata.year
                            and paper.author_line and paper.author_line.casefold() == other.author_line.casefold()):
                        reason += " · matching author list and year"
                    candidates.append((score, other, reason))
        return [(other, reason) for _, other, reason in sorted(candidates, key=lambda item: -item[0])[:limit]]

    def merge(self, keep: int, duplicate: int) -> None:
        if keep == duplicate:
            raise ValueError("Choose two different records.")
        with self.database.connect(write=True) as db:
            main = db.execute("SELECT * FROM papers WHERE id=?", (keep,)).fetchone()
            extra = db.execute("SELECT * FROM papers WHERE id=?", (duplicate,)).fetchone()
            if main is None or extra is None:
                raise ValueError("A record changed since this merge was opened.")
            merged = self._combine(Metadata.from_dict(json.loads(main["metadata"])),
                                   Metadata.from_dict(json.loads(extra["metadata"])))
            custom = {**json.loads(extra["custom"]), **json.loads(main["custom"])}
            db.execute("UPDATE papers SET favorite=?,rating=?,last_opened=?,custom=? WHERE id=?",
                       (main["favorite"] or extra["favorite"], max(main["rating"], extra["rating"]),
                        max(main["last_opened"], extra["last_opened"]), encode(custom), keep))
            if db.execute("SELECT 1 FROM files WHERE paper_id=? AND is_primary=1", (keep,)).fetchone():
                db.execute("UPDATE files SET is_primary=0 WHERE paper_id=?", (duplicate,))
            for table in ("files", "notes", "tasks", "paper_aliases"):
                db.execute(f"UPDATE {table} SET paper_id=? WHERE paper_id=?", (keep, duplicate))
            db.execute("INSERT INTO paper_aliases VALUES (?,?)", (duplicate, keep))
            db.execute("UPDATE search_docs SET paper_id=? WHERE paper_id=? AND kind!='paper'", (keep, duplicate))
            for table, key in (("memberships", "collection_id"), ("paper_tags", "tag_id")):
                db.execute(f"INSERT OR IGNORE INTO {table} SELECT ?,{key} FROM {table} WHERE paper_id=?",
                           (keep, duplicate))
            for row in list(db.execute("SELECT * FROM review WHERE paper_id=?", (duplicate,))):
                current = db.execute("SELECT * FROM review WHERE project_id=? AND paper_id=?",
                                     (row["project_id"], keep)).fetchone()
                if current:
                    fields = json.loads(current["fields"])
                    sources = json.loads(current["sources"])
                    extra_sources = json.loads(row["sources"])
                    for field, value in json.loads(row["fields"]).items():
                        if value and fields.get(field) not in ("", None, value):
                            alternate = f"{field} (merged record)"
                            while alternate in fields:
                                alternate += " +"
                            fields[alternate] = value
                            if field in extra_sources:
                                sources[alternate] = extra_sources[field]
                        elif field not in fields or not fields[field]:
                            fields[field] = value
                            if field in extra_sources:
                                sources[field] = extra_sources[field]
                    reason = "\n".join(dict.fromkeys(text for text in (current["reason"], row["reason"]) if text))
                    db.execute("UPDATE review SET fields=?,sources=?,reason=? WHERE project_id=? AND paper_id=?",
                               (encode(fields), encode(sources), reason, row["project_id"], keep))
                else:
                    db.execute("UPDATE review SET paper_id=? WHERE project_id=? AND paper_id=?",
                               (keep, row["project_id"], duplicate))
            connections = list(db.execute("SELECT * FROM paper_connections WHERE a=? OR b=?", (duplicate, duplicate)))
            for row in connections:
                other = row["b"] if row["a"] == duplicate else row["a"]
                if other != keep:
                    db.execute("INSERT OR IGNORE INTO paper_connections VALUES (?,?,?)",
                               (*sorted((keep, other)), row["description"]))
            references = list(db.execute("SELECT * FROM citations WHERE citing_id=? OR target_id=? OR target=?",
                                          (duplicate, duplicate, f"paper:{duplicate}")))
            for row in references:
                citing = keep if row["citing_id"] == duplicate else row["citing_id"]
                target_id = keep if row["target_id"] == duplicate else row["target_id"]
                target = f"paper:{keep}" if row["target"] == f"paper:{duplicate}" else row["target"]
                db.execute("DELETE FROM citations WHERE citing_id=? AND target=? AND source=?",
                           (row["citing_id"], row["target"], row["source"]))
                if citing != target_id:
                    db.execute("""INSERT INTO citations VALUES (?,?,?,?,?,?) ON CONFLICT(citing_id,target,source)
                        DO UPDATE SET verified=max(citations.verified,excluded.verified)""",
                               (citing, target, target_id, row["title"], row["source"], row["verified"]))
            db.execute("DELETE FROM papers WHERE id=?", (duplicate,))
            self._write_metadata(db, keep, merged, main["label"])
            self._resolve_doi(db, extra["doi"])
