from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

import networkx as nx
import numpy as np
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from paperweb.library import Library
from paperweb.models import Paper
from paperweb.notes import resolve_link


NODE_COLORS = {"Paper": "#a99bff", "Author": "#eb9acf", "Topic": "#65d9be", "Note": "#f0bf74",
               "Collection": "#76aaf5", "Institution": "#fa9499", "Journal": "#8fc7df"}
EDGE_COLORS = {"Citation": "#9e92f1", "Unverified reference": "#778299", "Manual": "#f1c27a",
               "Author": "#bd83a9", "Topic": "#51b8a7", "Collection": "#6589bc", "Note": "#d1a365",
               "Institution": "#b97e8a", "Journal": "#6496aa", "Similarity": "#4eacdd",
               "Shared references": "#789add", "Co-citation": "#e99499"}
LAYOUTS = ("Force directed", "Circular", "Citation hierarchy", "Citation timeline", "Topic clusters", "Author centered")


@dataclass(frozen=True)
class Recommendation:
    paper: Paper
    score: float
    reasons: tuple[str, ...]


def _content(paper: Paper) -> str:
    metadata = paper.metadata
    return " ".join((metadata.title, metadata.abstract, " ".join(metadata.keywords)))


@lru_cache(maxsize=3)
def _vectors(texts: tuple[str, ...]):
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", max_features=18000,
                                 strip_accents="unicode", sublinear_tf=True)
    try:
        return vectorizer.fit_transform(texts), vectorizer.get_feature_names_out()
    except ValueError:
        return None, ()


def _reference_targets(library: Library) -> dict[int, set[str]]:
    refs = defaultdict(set)
    with library.database.connect() as db:
        for row in db.execute("""SELECT r.citing_id,r.target,r.target_id,p.doi FROM citations r LEFT JOIN papers p
            ON p.id=r.target_id WHERE r.verified=1"""):
            target = f"doi:{row['doi']}" if row["doi"] else (
                f"paper:{row['target_id']}" if row["target_id"] else row["target"])
            refs[row["citing_id"]].add(target)
    return refs


def recommend(library: Library, paper_id: int, limit: int = 12, *, collection_id: int | None = None,
              unread_only: bool = False) -> list[Recommendation]:
    focal = library.get(paper_id)
    if focal is None:
        return []
    papers = [focal, *(p for p in library.papers({"collection": collection_id, "view": "All papers"})
                       if p.id != focal.id and (not unread_only or p.status == "To read"))]
    if len(papers) < 2:
        return []
    vectors, terms = _vectors(tuple(_content(paper) for paper in papers))
    similarities = cosine_similarity(vectors[0], vectors[1:]).ravel() if vectors is not None else np.zeros(len(papers) - 1)
    references = _reference_targets(library)
    own_ids = {author.orcid for author in focal.metadata.authors if author.orcid}
    own_names = {author.name.casefold() for author in focal.metadata.authors if author.name}
    own_keywords = {word.casefold() for word in focal.metadata.keywords}
    output = []
    for i, (paper, similarity) in enumerate(zip(papers[1:], similarities), start=1):
        reasons = []
        score = float(similarity)
        if similarity >= 0.09:
            shared = vectors[0].multiply(vectors[i]).tocoo()
            strongest = sorted(zip(shared.data, shared.col), reverse=True)[:3]
            reasons.append("Overlapping vocabulary · " + ", ".join(str(terms[j]) for _, j in strongest))
        if overlap := own_keywords & {word.casefold() for word in paper.metadata.keywords}:
            score += min(len(overlap), 4) * 0.12
            reasons.append("Shared keywords · " + ", ".join(sorted(overlap)))
        if shared_count := len(references[focal.id] & references[paper.id]):
            score += 0.18 * min(shared_count, 5)
            reasons.append(f"{shared_count} shared reference{'s' if shared_count != 1 else ''} in recorded citations")
        if own_ids & {author.orcid for author in paper.metadata.authors if author.orcid}:
            score += 0.25
            reasons.append("Shared author identified by ORCID")
        elif reasons and own_names & {author.name.casefold() for author in paper.metadata.authors if author.name}:
            score += 0.06
            reasons.append("Author name overlap · identity unconfirmed")
        if reasons:
            output.append(Recommendation(paper, score, tuple(reasons)))
    return sorted(output, key=lambda item: (-item.score, item.paper.title.casefold()))[:limit]


def topic_clusters(papers: list[Paper], count: int = 5) -> list[dict]:
    active = [paper for paper in papers if _content(paper).strip()]
    if not active:
        return []
    vectors, terms = _vectors(tuple(_content(paper) for paper in active))
    if vectors is None:
        return []
    count = max(1, min(count, len({ _content(paper) for paper in active })))
    model = KMeans(n_clusters=count, random_state=27, n_init=7)
    labels = model.fit_predict(vectors)
    output = []
    for label in sorted(set(labels)):
        top = model.cluster_centers_[label].argsort()[-4:][::-1]
        keywords = [str(terms[index]) for index in top if model.cluster_centers_[label][index] > 0]
        output.append({"name": " / ".join(keywords[:2]), "keywords": keywords,
                       "papers": [paper.id for paper, current in zip(active, labels) if current == label]})
    return sorted(output, key=lambda cluster: (-len(cluster["papers"]), cluster["name"]))


def build_graph(library: Library, *, filters: dict | None = None, node_types: set[str] | None = None,
                edge_types: set[str] | None = None, limit: int = 80, threshold: float = 0.34,
                focus: int | None = None, depth: int = 0) -> nx.MultiDiGraph:
    nodes = set(NODE_COLORS) if node_types is None else node_types
    edges = set(EDGE_COLORS) if edge_types is None else edge_types
    limit = max(1, min(limit, 500))
    graph = nx.MultiDiGraph()
    papers = library.papers(filters or {"view": "All papers"}, limit=limit if not focus else None)
    with library.database.connect() as db:
        citations = [dict(row) for row in db.execute("SELECT * FROM citations")]
        manual = [tuple(row) for row in db.execute("SELECT * FROM paper_connections")]
        if focus:
            nearby = nx.Graph()
            nearby.add_edges_from((row["citing_id"], row["target_id"]) for row in citations if row["target_id"])
            nearby.add_edges_from((a, b) for a, b, _ in manual)
            distances = nx.single_source_shortest_path_length(nearby, focus, cutoff=depth) if focus in nearby else {}
            papers.sort(key=lambda paper: (0 if paper.id == focus else distances.get(paper.id, 999), -paper.id))
        if focus and depth:
            local = {focus, *distances}
            semantic = [item.paper.id for item in recommend(library, focus, limit=min(10 * depth, 30))]
            local.update(semantic)
            papers = [paper for paper in papers if paper.id in local]
        papers = papers[:limit]
        ids = {paper.id for paper in papers}
        if not ids:
            return graph
        args = ",".join("?" for _ in ids)
        collections = db.execute(f"""SELECT m.paper_id,c.id,c.title,c.color FROM memberships m JOIN collections c
                                     ON m.collection_id=c.id WHERE m.paper_id IN ({args}) ORDER BY c.title""", tuple(ids)).fetchall()
        tags = db.execute(f"""SELECT pt.paper_id,t.id,t.title,t.color FROM paper_tags pt JOIN tags t
                             ON pt.tag_id=t.id WHERE pt.paper_id IN ({args}) ORDER BY t.title""", tuple(ids)).fetchall()
        notes = db.execute(f"""SELECT distinct n.id,n.title,n.paper_id FROM notes n LEFT JOIN note_links l ON l.note_id=n.id
            WHERE n.paper_id IN ({args}) OR l.kind IN ('paper','page','annotation','note','collection','topic','author')
            ORDER BY n.updated DESC LIMIT ?""", (*ids, limit)).fetchall()
        note_links = []
        for row in db.execute("SELECT * FROM note_links"):
            kind, target = row["kind"], row["target"]
            if kind == "unresolved":
                kind, target, _ = resolve_link(db, row["label"])
            if kind == "page":
                file_id, _, _ = target.partition("/")
                found = db.execute("SELECT paper_id FROM files WHERE id=?", (file_id,)).fetchone()
                if found:
                    kind, target = "paper", str(found[0])
            if kind == "annotation":
                found = db.execute("""SELECT f.paper_id FROM annotations a JOIN files f ON f.id=a.file_id
                                      WHERE a.id=?""", (target,)).fetchone()
                if found:
                    kind, target = "paper", str(found[0])
            note_links.append((row["note_id"], kind, target))
        aliases = dict(db.execute("SELECT old_id,paper_id FROM paper_aliases"))

    paper_ids = {paper.id: f"paper:{paper.id}" for paper in papers}
    tag_by_paper: dict[int, list] = defaultdict(list)
    for tag in tags:
        tag_by_paper[tag["paper_id"]].append(tag["title"])

    def add_node(uid: str, label: str, kind: str, **info):
        if kind not in nodes:
            return
        if uid not in graph and graph.number_of_nodes() < limit:
            graph.add_node(uid, label=label, kind=kind, color=info.pop("color", NODE_COLORS[kind]), **info)

    def add_edge(a: str, b: str, kind: str, *, source: str, weight: float = 1.0, **info):
        if kind in edges and a in graph and b in graph and a != b:
            graph.add_edge(a, b, key=kind + "|" + source, kind=kind, source=source, weight=weight, **info)

    auxiliary_groups = sum(kind != "Paper" for kind in nodes)
    if not focus and auxiliary_groups and "Paper" in nodes and len(papers) >= limit and limit >= 8:
        # Reserve room for linked entities even in a library larger than the display budget.
        papers = papers[: max(4, int(limit * 0.7))]
    for paper in papers:
        meta = paper.metadata
        topic = next(iter(tag_by_paper[paper.id] or meta.keywords), "")
        add_node(paper_ids[paper.id], paper.title, "Paper", ref=paper.id,
                 summary=" · ".join(part for part in (paper.author_line, str(meta.year or ""), meta.venue) if part),
                 year=meta.year or 0, rating=paper.rating, citations=meta.citation_count or 0,
                 topic=topic, author=next((a.name for a in meta.authors if a.name), ""))

    # Add one topic per paper before secondary associations so dense papers leave room for peers.
    for paper in papers:
        primary = graph.nodes[paper_ids[paper.id]].get("topic", "") if paper_ids[paper.id] in graph else next(
            iter(tag_by_paper[paper.id] or paper.metadata.keywords), "")
        if primary:
            topic = "topic:" + primary.casefold()
            add_node(topic, primary, "Topic", ref=primary, summary="Local tag or reported keyword")
            add_edge(paper_ids[paper.id], topic, "Topic", source="Local tag or metadata keyword")
    for row in notes:
        uid = f"note:{row['id']}"
        add_node(uid, row["title"], "Note", ref=row["id"], summary="Research note")
        if row["paper_id"] in paper_ids:
            add_edge(uid, paper_ids[row["paper_id"]], "Note", source="Paper-specific note")
    for row in collections:
        uid = f"collection:{row['id']}"
        add_node(uid, row["title"], "Collection", ref=row["id"], summary="Library collection", color=row["color"])
        add_edge(paper_ids[row["paper_id"]], uid, "Collection", source="Collection membership")
    for paper in papers:
        meta, uid = paper.metadata, paper_ids[paper.id]
        for keyword in (*tag_by_paper[paper.id], *meta.keywords):
            tag = "topic:" + keyword.casefold()
            add_node(tag, keyword, "Topic", ref=keyword, summary="Local tag or reported keyword")
            add_edge(uid, tag, "Topic", source="Local tag or metadata keyword")
        for index, author in enumerate(meta.authors):
            if not author.name:
                continue
            aid = f"author:{author.orcid or f'{paper.id}/{index}'}"
            add_node(aid, author.name, "Author", ref=author.orcid or author.name,
                     orcid=author.orcid, summary=f"ORCID {author.orcid}" if author.orcid else "Author identity unresolved")
            add_edge(uid, aid, "Author", source="Bibliographic authors")
            for affiliation in author.affiliations:
                institute = "institution:" + affiliation.casefold()
                add_node(institute, affiliation, "Institution", ref=affiliation, summary="Reported author affiliation")
                add_edge(aid, institute, "Institution", source="Bibliographic affiliation")
                add_edge(uid, institute, "Institution", source="Bibliographic affiliation")
        if meta.venue:
            venue = "journal:" + meta.venue.casefold()
            add_node(venue, meta.venue, "Journal", ref=meta.venue, summary="Journal or conference")
            add_edge(uid, venue, "Journal", source="Bibliographic venue")
    for note_id, kind, target in note_links:
        source = f"note:{note_id}"
        if kind == "paper" and target.isdigit():
            target = str(aliases.get(int(target), int(target)))
        if kind == "author" and f"author:{target}" not in graph:
            authors = [uid for uid, data in graph.nodes(data=True) if data["kind"] == "Author" and data["label"].casefold() == target]
            if len(authors) == 1:
                target = authors[0].split(":", 1)[1]
        if kind in {"paper", "note", "collection", "topic", "author"}:
            add_edge(source, f"{kind}:{target}", "Note", source="Internal note link")
    for row in citations:
        if row["citing_id"] in paper_ids and row["target_id"] in paper_ids:
            kind = "Citation" if row["verified"] else "Unverified reference"
            add_edge(paper_ids[row["citing_id"]], paper_ids[row["target_id"]], kind,
                     source=row["source"], verified=bool(row["verified"]))
    for a, b, description in manual:
        if a in paper_ids and b in paper_ids:
            add_edge(paper_ids[a], paper_ids[b], "Manual", source="User connection", description=description)

    if "Similarity" in edges:
        shown = [paper for paper in papers if paper_ids[paper.id] in graph]
        vectors, _ = _vectors(tuple(_content(paper) for paper in shown))
        if vectors is not None and len(shown) > 1:
            similarities = cosine_similarity(vectors)
            for i, paper in enumerate(shown):
                for j in np.argsort(similarities[i])[-6:-1]:
                    if i != j and similarities[i, j] >= threshold:
                        a, b = sorted((paper_ids[paper.id], paper_ids[shown[j].id]))
                        add_edge(a, b, "Similarity", source="TF-IDF cosine similarity", weight=float(similarities[i, j]))
    if edges & {"Shared references", "Co-citation"}:
        refs = _reference_targets(library)
        listed = sorted(paper.id for paper in papers if paper_ids[paper.id] in graph)
        if "Shared references" in edges:
            for a, b in combinations(listed, 2):
                if count := len(refs[a] & refs[b]):
                    add_edge(paper_ids[a], paper_ids[b], "Shared references", source="Recorded references",
                             weight=float(count))
        if "Co-citation" in edges:
            cited = defaultdict(set)
            for row in citations:
                if row["verified"] and row["target_id"] in listed:
                    cited[row["citing_id"]].add(row["target_id"])
            for (a, b), count in Counter(pair for group in cited.values() for pair in combinations(sorted(group), 2)).items():
                add_edge(paper_ids[a], paper_ids[b], "Co-citation", source="Recorded citations", weight=float(count))
    return graph


def positions(graph: nx.MultiDiGraph, method: str, pinned: dict | None = None) -> dict[str, tuple[float, float]]:
    if not graph:
        return {}
    if method == "Circular":
        points = nx.circular_layout(graph)
    elif method == "Citation hierarchy":
        directed = nx.DiGraph()
        directed.add_nodes_from(graph.nodes)
        directed.add_edges_from((a, b) for a, b, d in graph.edges(data=True) if d["kind"] == "Citation")
        groups = nx.condensation(directed)
        for tier, group in enumerate(nx.topological_generations(groups)):
            for member in group:
                for uid in groups.nodes[member]["members"]:
                    directed.nodes[uid]["tier"] = tier
        points = nx.multipartite_layout(directed, subset_key="tier", align="horizontal")
    elif method in {"Citation timeline", "Topic clusters", "Author centered"}:
        by = {"Citation timeline": "year", "Topic clusters": "topic", "Author centered": "author"}[method]
        tiers = defaultdict(list)
        for uid, data in graph.nodes(data=True):
            value = data.get(by)
            tiers[str(value) if value else ("Unknown year" if by == "year" else "Unassigned")].append(uid)
        points = {}
        order = sorted(tiers)
        if method == "Author centered":
            author_nodes = {data["label"].casefold(): uid for uid, data in graph.nodes(data=True)
                            if data["kind"] == "Author"}
            for i, name in enumerate(order):
                center = np.array([np.cos(2 * np.pi * i / len(order)), np.sin(2 * np.pi * i / len(order))]) * 0.68
                if node := author_nodes.get(name.casefold()):
                    points[node] = center
                for j, uid in enumerate(tiers[name]):
                    if uid not in points:
                        angle = 2 * np.pi * j / len(tiers[name])
                        points[uid] = center + 0.24 * np.array([np.cos(angle), np.sin(angle)])
        else:
            for i, name in enumerate(order):
                x = i * 1.8 / max(len(order) - 1, 1) - (0.9 if len(order) > 1 else 0)
                for j, uid in enumerate(tiers[name]):
                    points[uid] = (x, (j - (len(tiers[name]) - 1) / 2) * min(0.22, 1.6 / len(tiers[name])))
    else:
        points = nx.spring_layout(graph.to_undirected(), seed=28, iterations=53, weight=None)
    scale = min(960.0, max(390.0, len(graph) ** 0.5 * 93.0))
    result = {uid: (float(x * scale * 1.20), float(y * scale * 0.72)) for uid, (x, y) in points.items()}
    for uid, point in (pinned or {}).items():
        if uid in result:
            result[uid] = tuple(point)
    return result


def citation_metrics(graph: nx.MultiDiGraph) -> dict:
    citations = nx.DiGraph()
    citations.add_nodes_from(uid for uid, data in graph.nodes(data=True) if data["kind"] == "Paper")
    citations.add_edges_from((a, b) for a, b, edge in graph.edges(data=True) if edge["kind"] == "Citation")
    if not citations:
        return {"papers": {}, "components": 0, "communities": 0}
    degree = nx.degree_centrality(citations)
    between = nx.betweenness_centrality(citations, k=min(80, len(citations)), seed=13)
    rank = nx.pagerank(citations)
    undirected = citations.to_undirected()
    communities = nx.community.greedy_modularity_communities(undirected) if undirected.number_of_edges() else list(undirected)
    return {"components": nx.number_connected_components(undirected), "communities": len(communities),
            "papers": {node: {"local_citations": citations.in_degree(node), "degree": degree[node],
                              "betweenness": between[node], "pagerank": rank[node]} for node in citations.nodes}}
