# PaperWeb implementation plan

The first release starts with the complete offline workflow in section 38 of the brief. Each release stage should leave the application runnable. An unchecked item still needs implementation or verification.

- [x] Foundation. Native Qt shell, versioned SQLite schema, local import, metadata provenance, collections, tags, PDF reader, and reading progress.
- [x] Knowledge graph. Interactive local graph with evidence-backed citation edges, manual connections, shared references, co-citations, and explainable text similarity.
- [x] Research workflow. PDF annotation layers, Markdown links and backlinks, page-level FTS5, editable literature review matrices with source locations, citations, and exports.
- [x] Discovery. Local recommendations, opt-in Crossref, arXiv and PubMed adapters, identifier lookup, and duplicate review with attachment-preserving merge.
- [x] Library utilities. Topic suggestions, project screening and coverage views, statistics, tasks, isolated synthetic demo, and backups with portable restore.
- [x] Local OCR integration. Invoke a separately installed Tesseract executable on demand. Automated tests use a mocked OCR process.
- [x] Release checks. Capture screenshots from the running Qt app, run pytest in an isolated environment, build the Windows x64 directory distribution, and verify it opens the sample, formats a citation, renders a PDF, builds the graph, and persists state.
- [ ] Additional academic providers and online forward-citation traversal.
- [ ] Historical screening audit, richer author identity resolution, and automatic figure, table, and equation extraction.
- [ ] Optional local source-grounded AI and platform verification on macOS and Linux.

The Windows end-to-end Qt test imported a folder, opened a full-text result, saved an annotation and linked note, showed the graph, and reopened the document at its saved page and zoom. All 27 tests passed. Combined branch-aware coverage was 91% for the database, library, importer, search, and graph modules.
