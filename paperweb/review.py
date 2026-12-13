import csv
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from paperweb.citations import csv_cell, formatted
from paperweb.database import encode
from paperweb.library import Library
from paperweb.models import SCREENING_STATUSES
from paperweb.notes import note_list


REVIEW_FIELDS = ("Research objective", "Methodology", "Experimental conditions", "Dataset or materials",
                 "Key findings", "Performance measurements", "Limitations", "Research relevance",
                 "Personal assessment")
WORKSHEET_FIELDS = ("Research question", "Research objective", "Scientific background", "Methodology",
                    "Experimental equipment", "Dataset or materials", "Key findings", "Quantitative results",
                    "Limitations", "Future research directions", "Personal evaluation")


def projects(library: Library) -> list[dict]:
    with library.database.connect() as db:
        return [{**dict(row), "fields": json.loads(row["fields"]), "collections": json.loads(row["collections"])}
                for row in db.execute("SELECT * FROM projects ORDER BY fold(title),id")]


def save_project(library: Library, title: str, question: str, description: str,
                 fields: list[str] | tuple[str, ...] = REVIEW_FIELDS, *,
                 project_id: int | None = None, collections: tuple[int, ...] = ()) -> int:
    title = title.strip()
    if not title:
        raise ValueError("Enter a project title.")
    columns = [name.strip() for name in fields if name.strip()]
    reserved = {"paper", "year", "screening", "exclusion reason"}
    folded = {column.casefold() for column in columns}
    if len(folded) != len(columns) or folded & reserved or len(columns) > 60:
        raise ValueError("Use up to 60 unique columns. Paper, Year, Screening and Exclusion reason are built in.")
    with library.database.connect(write=True) as db:
        data = (title, question, description, encode(columns), encode(collections))
        if project_id is None:
            return db.execute("INSERT INTO projects(title,question,description,fields,collections) VALUES (?,?,?,?,?)",
                              data).lastrowid
        db.execute("UPDATE projects SET title=?,question=?,description=?,fields=?,collections=? WHERE id=?",
                   (*data, project_id))
    return project_id


def add_to_review(library: Library, project_id: int, papers: list[int]) -> None:
    with library.database.connect(write=True) as db:
        db.executemany("INSERT OR IGNORE INTO review(project_id,paper_id) VALUES (?,?)",
                       ((project_id, paper_id) for paper_id in papers))


def review_rows(library: Library, project_id: int) -> list[dict]:
    with library.database.connect() as db:
        return [{**dict(row), "fields": json.loads(row["fields"]), "sources": json.loads(row["sources"])}
                for row in db.execute("""SELECT r.*,p.year,coalesce(nullif(p.title,''),nullif(p.label,''),'Untitled record') AS title
                    FROM review r JOIN papers p ON p.id=r.paper_id WHERE project_id=? ORDER BY fold(title)""", (project_id,))]


def edit_cell(library: Library, project_id: int, paper_id: int, field: str, value: str) -> None:
    with library.database.connect(write=True) as db:
        if field == "Screening":
            if value not in SCREENING_STATUSES:
                raise ValueError("Choose a valid screening stage.")
            db.execute("UPDATE review SET stage=? WHERE project_id=? AND paper_id=?", (value, project_id, paper_id))
        elif field == "Exclusion reason":
            db.execute("UPDATE review SET reason=? WHERE project_id=? AND paper_id=?", (value, project_id, paper_id))
        else:
            row = db.execute("SELECT fields FROM review WHERE project_id=? AND paper_id=?", (project_id, paper_id)).fetchone()
            if row:
                fields = json.loads(row[0])
                fields[field] = value
                db.execute("UPDATE review SET fields=? WHERE project_id=? AND paper_id=?",
                           (encode(fields), project_id, paper_id))


def edit_source(library: Library, project_id: int, paper_id: int, field: str, *,
                file_id: int, page: int, annotation_id: int | None = None) -> None:
    with library.database.connect(write=True) as db:
        file = db.execute("SELECT page_count FROM files WHERE id=? AND paper_id=?", (file_id, paper_id)).fetchone()
        if file is None or not 0 <= page < file[0]:
            raise ValueError("Choose a valid page in this paper.")
        if annotation_id and not db.execute("SELECT 1 FROM annotations WHERE id=? AND file_id=? AND page=?",
                                            (annotation_id, file_id, page)).fetchone():
            raise ValueError("This annotation is on a different page.")
        row = db.execute("SELECT sources FROM review WHERE project_id=? AND paper_id=?", (project_id, paper_id)).fetchone()
        if row:
            sources = json.loads(row[0])
            sources[field] = {"file": file_id, "page": page, "annotation": annotation_id}
            db.execute("UPDATE review SET sources=? WHERE project_id=? AND paper_id=?",
                       (encode(sources), project_id, paper_id))


def export_matrix(path: Path, project: dict, rows: list[dict]) -> None:
    fields = list(project["fields"])
    for row in rows:
        fields.extend(field for field in row["fields"] if field not in fields)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Paper", "Year", "Screening", "Exclusion reason", *fields, "Source locations"])
        for row in rows:
            sources = "; ".join(f"{field} (page {loc['page'] + 1}"
                                + (f", annotation {loc['annotation']}" if loc.get("annotation") else "") + ")"
                                for field, loc in row["sources"].items())
            writer.writerow(map(csv_cell, [row["title"], row["year"], row["stage"], row["reason"],
                            *(row["fields"].get(field, "") for field in fields), sources]))


def review_coverage(library: Library, project_id: int) -> dict:
    rows = review_rows(library, project_id)
    observations = {field: Counter(value for row in rows if (value := row["fields"].get(field, "").strip()))
                    for field in ("Methodology", "Limitations")}
    topics, pairs = Counter(), Counter()
    for row in rows:
        names = sorted(name for name, _ in library.tags(row["paper_id"]))
        topics.update(names)
        pairs.update(combinations(names, 2))
    top = [name for name, _ in topics.most_common(12)]
    return {
        "methods": observations["Methodology"].most_common(8),
        "limits": observations["Limitations"].most_common(8),
        "topics": sorted(topics.items(), key=lambda item: (item[1], item[0])),
        "pairs": sorted((count, left, right) for left, right in combinations(sorted(top), 2)
                        if (count := pairs[(left, right)]) <= 1)[:12],
        "questions": [(item.id, item.title) for item in note_list(library, project_id=project_id)
                      if item.kind == "Research question"],
    }


def report(library: Library, project: dict, style: str, optional: set[str] | None = None) -> str:
    optional = optional if optional is not None else {"Project notes", "Bibliography"}
    rows = review_rows(library, project["id"])
    counts = {stage: sum(row["stage"] == stage for row in rows) for stage in SCREENING_STATUSES}
    sections = [f"# {project['title']}", "## Research question", project["question"] or "Unspecified",
                "## Project description", project["description"] or "Unspecified", "## Recorded screening counts",
                "\n".join(f"- {stage} · {count}" for stage, count in counts.items()), "## User-authored review observations"]
    for row in rows:
        observations = [f"### {row['title']}", f"Screening stage · {row['stage']}"]
        if row["reason"]:
            observations.append(f"Exclusion reason · {row['reason']}")
        for field, value in row["fields"].items():
            if value:
                source = row["sources"].get(field)
                location = f" (source page {source['page'] + 1})" if source else ""
                observations.append(f"- **{field}**{location} — {value}")
        sections.extend(observations)
    notes = note_list(library, project_id=project["id"])
    if notes and "Project notes" in optional:
        sections.append("## User-authored project notes")
        for note in notes:
            sections.extend((f"### {note.title}", note.body))
    papers = [library.get(row["paper_id"]) for row in rows]
    if "Publication timeline" in optional:
        years = Counter(str(p.metadata.year or "Year unavailable") for p in papers if p)
        sections.extend(("## Publication timeline · local record counts",
                         "\n".join(f"- {year} · {count}" for year, count in sorted(years.items())) or "No records."))
    if "Topic distribution" in optional:
        topics = Counter(name for p in papers if p for name, _ in library.tags(p.id))
        sections.extend(("## Topic distribution · local tags",
                         "\n".join(f"- {name} · {count} papers" for name, count in topics.most_common()) or "No topic tags."))
    if "Citation network" in optional:
        ids = {p.id for p in papers if p}
        references = [f"- {paper.title} → {row['name']} · {row['source']}" for paper in papers if paper
                      for row in library.references(paper.id) if row["verified"] and row["related_id"] in ids]
        sections.extend(("## Verified citations between project papers", "\n".join(references) or "No recorded links."))
    if "Annotations" in optional:
        from paperweb.annotations import annotations
        excerpts = [f"- {paper.title}, p. {item.page + 1} · {item.text}\n  {item.comment}" for paper in papers if paper
                    for file in library.attachments(paper.id) for item in annotations(library, file.id)]
        sections.extend(("## Selected passages and user annotation comments", "\n".join(excerpts) or "No annotations."))
    if "Bibliography" in optional:
        sections.append("## Bibliography of the recorded papers")
        sections.append(formatted([paper for paper in papers if paper], style))
    return "\n\n".join(sections) + "\n"


def tasks(library: Library) -> list[dict]:
    with library.database.connect() as db:
        return [dict(row) for row in db.execute("SELECT * FROM tasks ORDER BY done,due='',due,id DESC")]


def save_task(library: Library, title: str, description: str, due: str, priority: str,
              paper_id: int | None, project_id: int | None, *, done: bool = False, task_id: int | None = None) -> int:
    if not title.strip():
        raise ValueError("Enter a task title.")
    with library.database.connect(write=True) as db:
        values = (title.strip(), description, due, priority, paper_id, project_id, int(done))
        if task_id is None:
            return db.execute("""INSERT INTO tasks(title,description,due,priority,paper_id,project_id,done)
                                 VALUES (?,?,?,?,?,?,?)""", values).lastrowid
        db.execute("UPDATE tasks SET title=?,description=?,due=?,priority=?,paper_id=?,project_id=?,done=? WHERE id=?",
                   (*values, task_id))
    return task_id
