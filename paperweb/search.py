import re
from dataclasses import dataclass

from rapidfuzz import fuzz, process

from paperweb.library import Library, paper_filters
from paperweb.models import SearchHit


FIELDS = {"author", "year", "before", "after", "tag", "topic", "status", "collection",
          "journal", "citations", "rating", "doi"}
NUMERIC = {"year", "before", "after", "citations", "rating"}
TOKENS = re.compile(r'(?:(?P<key>[A-Za-z]+):)?(?:"(?P<phrase>[^"]*)"|(?P<word>[^\s()"]+)|(?P<paren>[()]))')


@dataclass(frozen=True)
class Query:
    expression: str
    filters: dict
    fuzzy: str = ""


def parse_query(text: str) -> Query:
    if len(text) > 1200:
        raise ValueError("Keep search queries under 1,200 characters.")
    tokens, filters = [], {}
    position = 0
    for match in TOKENS.finditer(text):
        if text[position:match.start()].strip():
            raise ValueError("Close the quotation mark or remove it.")
        position = match.end()
        key, phrase, word, parenthesis = match.groups()
        value = phrase if phrase is not None else word or parenthesis
        if key and key.lower() in FIELDS:
            key = key.lower()
            if not value or parenthesis:
                raise ValueError(f"Enter a value after {key}:")
            if key in NUMERIC:
                if not value.isascii() or not value.isdigit() or len(value) > 10:
                    raise ValueError(f"{key.capitalize()} needs a nonnegative number.")
                value = int(value)
            filters[key] = value
        elif parenthesis and not key:
            tokens.append((parenthesis, parenthesis))
        elif key is None and word in {"AND", "OR", "NOT"}:
            tokens.append((word, word))
        else:
            raw = f"{key}:{value}" if key else value
            if re.search(r"[^\W_]", raw, flags=re.UNICODE):
                prefix = phrase is None and len(raw) >= 2
                tokens.append(("term", (raw, prefix)))
    if text[position:].strip():
        raise ValueError("Close the quotation mark or remove it.")
    if not tokens:
        return Query("", filters)
    if len(tokens) > 80:
        raise ValueError("Use fewer words in this query.")

    output = []
    expect_term, depth = True, 0
    for index, (kind, value) in enumerate(tokens):
        if kind in {"term", "("}:
            if not expect_term:
                output.append("AND")
            if kind == "(":
                output.append("(")
                depth += 1
                expect_term = True
            else:
                raw, prefix = value
                output.append(f'"{raw}"' + ("*" if prefix else ""))
                expect_term = False
        elif kind == ")":
            if depth <= 0 or expect_term:
                raise ValueError("Check the parentheses in your search.")
            depth -= 1
            output.append(")")
        elif not expect_term:
            # FTS5 spells an exclusion as A NOT B.
            if not (kind == "AND" and index + 1 < len(tokens) and tokens[index + 1][0] == "NOT"):
                output.append(kind)
                expect_term = True
        else:
            raise ValueError("Put a search word or phrase on each side of AND, OR or NOT.")
    if depth or expect_term:
        raise ValueError("Finish the query with a search term and close any open parentheses.")
    fuzzy = ""
    if all(kind == "term" and value[1] for kind, value in tokens):
        fuzzy = " ".join(value[0] for _, value in tokens)
    return Query(" ".join(output), filters, fuzzy)


def search(library: Library, text: str, *, filters: dict | None = None, limit: int = 40,
           offset: int = 0, selected: tuple[int, ...] = (), file_id: int | None = None,
           kind: str = "", fuzzy: bool = True) -> list[SearchHit]:
    query = parse_query(text)
    values = {**(filters or {}), **query.filters}
    conditions, params = paper_filters(values)
    if values.get("view") == "All papers" and len(conditions) == 1 and not selected:
        conditions[0] = "(p.archived=0 OR p.id IS NULL)"
    if selected:
        conditions.append("p.id IN (" + ",".join("?" for _ in selected) + ")")
        params.extend(selected)
    if file_id is not None:
        conditions.append("d.kind IN ('pdf','ocr') AND d.object_id=?")
        params.append(file_id)
    elif kind:
        conditions.append("d.kind=?")
        params.append(kind)
    if query.expression:
        conditions.insert(0, "search_index MATCH ?")
        params.insert(0, query.expression)
        link = "search_index JOIN search_docs d ON d.id=search_index.rowid"
        score = "bm25(search_index,6.0,3.0,1.0)"
        snippet = "snippet(search_index,-1,char(1),char(2),' … ',24)"
    else:
        if file_id is None and not kind:
            conditions.append("d.kind='paper'")
        link, score, snippet = "search_docs d", "0.0", "substr(d.body,1,180)"
    join = f" FROM {link} LEFT JOIN papers p ON p.id=d.paper_id"
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with library.database.connect() as db:
        total = db.execute("SELECT count(*)" + join + where, params).fetchone()[0]
        rows = db.execute(
            f"""SELECT d.paper_id,d.kind,d.object_id,d.page,
                coalesce(nullif(d.title,''),nullif(p.title,''),nullif(p.label,''),'Untitled record') AS name,
                {snippet} AS excerpt,{score} AS rank""" + join + where
            + " ORDER BY rank,p.created DESC,d.object_id,d.page LIMIT ? OFFSET ?",
            (*params, limit, offset)).fetchall()
        if not total and query.fuzzy and len(query.fuzzy) >= 3 and fuzzy and file_id is None and kind != "note":
            return _fuzzy(db, query, filters or {}, selected, limit, offset)
    return [SearchHit(row["paper_id"], row["kind"], row["object_id"],
                      row["page"] if row["page"] >= 0 else None, row["name"],
                      row["excerpt"], row["rank"], total) for row in rows]


def _fuzzy(db, query: Query, filters: dict, selected: tuple[int, ...], limit: int, offset: int) -> list[SearchHit]:
    where, params = paper_filters({**filters, **query.filters})
    if selected:
        where.append("p.id IN (" + ",".join("?" for _ in selected) + ")")
        params.extend(selected)
    sql = "SELECT p.id,coalesce(nullif(p.title,''),p.label) AS name,p.authors FROM papers p"
    rows = db.execute(sql + (" WHERE " + " AND ".join(where) if where else ""), params).fetchall()
    choices = [(row["name"] + " " + row["authors"]).casefold() for row in rows]
    hits = process.extract(query.fuzzy.casefold(), choices, scorer=fuzz.WRatio, score_cutoff=72, limit=None)
    return [SearchHit(rows[index]["id"], "paper", rows[index]["id"], None, rows[index]["name"],
                      f"Approximate title or author match · {score:.0f}%", -score, len(hits))
            for _, score, index in hits[offset:offset + limit]]
