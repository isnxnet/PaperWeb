from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


READING_STATUSES = ("To read", "Skimming", "Currently reading", "Completed",
                    "Revisit later", "Not relevant")
SCREENING_STATUSES = ("Unscreened", "Title screened", "Abstract screened",
                      "Full-text screened", "Included", "Excluded")
DEFAULT_ANNOTATION_COLORS = {
    "#f8cc62": "Important", "#66b9f2": "Methodology", "#7bd9a6": "Results",
    "#b3a2fa": "Research idea", "#f08f9d": "Limitations",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Author:
    given: str = ""
    family: str = ""
    literal: str = ""
    orcid: str = ""
    affiliations: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return self.literal or " ".join(part for part in (self.given, self.family) if part)


@dataclass
class Metadata:
    title: str = ""
    authors: tuple[Author, ...] = ()
    year: int | None = None
    date: str = ""
    venue: str = ""
    doi: str = ""
    abstract: str = ""
    keywords: tuple[str, ...] = ()
    publisher: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    issn: str = ""
    isbn: str = ""
    arxiv: str = ""
    pmid: str = ""
    publication_type: str = ""
    url: str = ""
    citation_count: int | None = None
    open_access: bool | None = None
    provenance: dict[str, dict[str, str]] = field(default_factory=dict)

    def mark(self, source: str, confidence: str = "Reported") -> "Metadata":
        for key, value in asdict(self).items():
            if key != "provenance" and value is not None and value != "" and value != ():
                self.provenance.setdefault(key, {"source": source, "confidence": confidence})
        return self

    @classmethod
    def from_dict(cls, data: dict) -> "Metadata":
        data = dict(data)
        data["authors"] = tuple(
            Author(**{**author, "affiliations": tuple(author.get("affiliations", ()))})
            for author in data.get("authors", ())
        )
        data["keywords"] = tuple(data.get("keywords", ()))
        return cls(**data)


@dataclass(frozen=True)
class Attachment:
    id: int
    paper_id: int
    path: Path
    managed: bool
    sha256: str
    page_count: int
    file_size: int
    index_state: str
    primary: bool

    @property
    def available(self) -> bool:
        return self.path.is_file()


@dataclass(frozen=True)
class Paper:
    id: int
    metadata: Metadata
    label: str
    status: str
    rating: int
    favorite: bool
    archived: bool
    created: str
    last_opened: str
    cite_key: str
    attachment: Attachment | None
    note_count: int = 0
    connection_count: int = 0
    progress: float = 0

    @property
    def title(self) -> str:
        return self.metadata.title or self.label or "Untitled record"

    @property
    def author_line(self) -> str:
        return ", ".join(author.name for author in self.metadata.authors if author.name)


@dataclass(frozen=True)
class Collection:
    id: int
    title: str
    parent_id: int | None
    color: str


@dataclass(frozen=True)
class Note:
    id: int
    title: str
    body: str
    kind: str
    paper_id: int | None
    project_id: int | None
    updated: str


@dataclass(frozen=True)
class Annotation:
    id: int
    file_id: int
    page: int
    kind: str
    rects: tuple[tuple[float, float, float, float], ...]
    text: str
    color: str
    comment: str
    created: str
    updated: str


@dataclass(frozen=True)
class SearchHit:
    paper_id: int | None
    kind: str
    object_id: int
    page: int | None
    title: str
    snippet: str
    rank: float
    total: int
