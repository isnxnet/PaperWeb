from collections import Counter, defaultdict

from paperweb.library import Library


def statistics(library: Library) -> dict:
    papers = library.papers()
    years, venue, authors, types, status, ratings, added, completed, citations = (Counter() for _ in range(9))
    metrics, group_progress = Counter(), defaultdict(list)
    for paper in papers:
        meta = paper.metadata
        years[str(meta.year or "Unknown")] += 1
        venue[meta.venue or "Unspecified"] += 1
        types[meta.publication_type or "Unspecified"] += 1
        for author in meta.authors:
            if author.name:
                authors[author.name] += 1
        status[paper.status] += 1
        ratings[str(paper.rating)] += 1
        added[paper.created[:7]] += 1
        if meta.citation_count is not None:
            count = meta.citation_count
            citations["0" if count == 0 else "1–9" if count < 10 else
                      "10–99" if count < 100 else "100+"] += 1
        if paper.connection_count:
            metrics[paper.title] += paper.connection_count
    with library.database.connect() as db:
        totals = dict(db.execute("""SELECT 'notes',count(*) FROM notes UNION ALL
            SELECT 'annotations',count(*) FROM annotations UNION ALL SELECT 'pdfs',count(*) FROM files UNION ALL
            SELECT 'topics',count(DISTINCT tag_id) FROM paper_tags UNION ALL
            SELECT 'bytes',coalesce(sum(file_size),0) FROM (SELECT DISTINCT sha256,file_size FROM files) UNION ALL
            SELECT 'seconds',coalesce(sum(seconds),0) FROM reading_sessions UNION ALL
            SELECT 'pages',coalesce(sum(json_array_length(pages_seen)),0) FROM progress"""))
        tags = dict(db.execute("""SELECT t.title,count(*) FROM tags t JOIN paper_tags p ON p.tag_id=t.id GROUP BY t.id
                                 ORDER BY count(*) DESC, t.title"""))
        for row in db.execute("SELECT completed FROM papers WHERE completed!=''"):
            completed[row[0][:10]] += 1
        for row in db.execute("""SELECT c.title,coalesce(100.0*json_array_length(r.pages_seen)/max(f.page_count,1),0)
            FROM collections c JOIN memberships m ON c.id=m.collection_id LEFT JOIN files f ON f.paper_id=m.paper_id
            AND f.is_primary=1 LEFT JOIN progress r ON f.id=r.file_id"""):
            group_progress[row[0]].append(row[1])
        local_citations = dict(db.execute("""SELECT coalesce(nullif(p.title,''),p.label),count(DISTINCT r.citing_id)
            FROM citations r JOIN papers p ON r.target_id=p.id WHERE r.verified=1 GROUP BY p.id ORDER BY 2 DESC"""))
    totals.update(papers=len(papers), author_names=len(authors))
    return {
        "totals": totals,
        "breakdowns": {
            "Publication years": dict(sorted(years.items())), "Reading status": dict(status),
            "Venue": dict(venue.most_common()), "Author names": dict(authors.most_common()),
            "Publication type": dict(types.most_common()), "Topics and tags": tags,
            "Personal rating": dict(sorted(ratings.items())), "Imported by month": dict(sorted(added.items())),
            "Completed by day": dict(sorted(completed.items())), "Provider citation counts": dict(citations),
            "Local verified citations": local_citations, "Local record connections": dict(metrics.most_common()),
            "Pages viewed by collection (%)": {key: round(sum(items) / len(items)) for key, items in group_progress.items()},
        },
    }
