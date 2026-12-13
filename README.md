# PaperWeb

PaperWeb is a desktop library for research papers. Collect PDFs, search across your notes, follow citations, and compare findings in a literature review. Your library stays on your device and works offline.

## Download for Windows

**[Download PaperWeb for Windows x64](https://github.com/isnxnet/PaperWeb/releases/latest/download/PaperWeb-Windows-x64.zip)**

1. Right-click the ZIP and choose **Extract All**.
2. Open **PaperWeb.exe** in the extracted **PaperWeb** folder. Keep the **_internal** folder beside it.

The ZIP includes everything you need to run PaperWeb. No separate installation is required.

Start by dragging PDFs into the library, or choose **Open sample library** to explore 12 fictional studies about learning, work, and well-being. The sample has its own workspace with highlights, notes, and a review matrix.

![PaperWeb library with sample papers, collections, and reading progress](docs/screenshots/library.png)

## Run from source

The commands below use Python 3.13 on Windows. [Python for Windows](https://www.python.org/downloads/windows/)

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

On Windows, `launch.cmd` opens the build in `dist\PaperWeb` when available. Otherwise it uses the project’s virtual environment. Use the command above to run your latest source changes directly.

- Pass `--demo` to explore the sample library or `--workspace "My Library"` to choose a library folder.
- The default library is in `%LOCALAPPDATA%\PaperWeb` on Windows, Application Support on macOS, or the XDG data directory on Linux.
- Windows x64 has been tested. macOS and Linux builds remain unverified.

## Research workflow

1. **Import a folder.** PaperWeb can recursively import PDFs, accept dragged files, and scan watched folders for changes. ZIPs are validated and staged locally. BibTeX, RIS, and CSV can create metadata-only records.
2. **Review the metadata.** Open the metadata editor and check the **Provenance** tab. Automatic PDF headings and bylines are suggestions. Bibliographic sources fill missing fields while preserving manually entered values.
3. **Organize the collection.** Create nested collections and add papers to as many as needed. Set color-coded tags, a reading status, a rating, or a favorite. The Library supports table, compact, card, and filtered views.
4. **Read and annotate.** Open a PDF, drag across a passage, and use **Annotate** or the passage’s context menu. Highlights, underlines, strikethroughs, regions, sticky notes, bookmarks, and comments are stored against a specific attachment and page. The reader supports single-page, continuous, and two-page views, thumbnails, PDF bookmarks, rotation, text selection, find, and reading progress.
5. **Connect the evidence.** Use **New paper note** to link a Markdown note to a record or page. Type `[[` for link suggestions. For a literature review, associate a matrix cell with a PDF page or annotation using its context menu.
6. **Explore and export.** Open **Knowledge Graph** or use **Find related papers** from a record. Copy a citation in the selected style, export a bibliography, or export all notes as ordinary Markdown with their attached images.

### Search the full library

Press **Ctrl+Shift+F** to search papers, PDFs, notes, and annotations. Open a match to jump to the source. Choose the **Search tips** icon next to the search box to run an example. Each of these searches works in the sample library.

| Query | Matches |
| --- | --- |
| `"study habits"` | The exact phrase |
| `"remote work" AND focus` | Both terms in the same record, page, or note |
| `sleep NOT stress` | Mentions of sleep that exclude stress in the same source |
| `author:Rivera year:2025` | Papers by Rivera published in 2025 |
| `tag:learning status:unread` | Papers tagged Learning in the to-read queue |
| `citations:20 after:2020` | Papers from 2020 onward with at least 20 reported citations |
| `collection:"Work" citations:20` | Papers in the Work collection with at least 20 reported citations |

If there are no text matches, PaperWeb can suggest similar titles or author names. Unquoted words match prefixes. Separate filter expressions with spaces. Use a paper-selection context menu to search only those papers. Image-only PDFs show **No text** until searchable text is added. Optional OCR uses a locally installed Tesseract executable selected in Settings. OCR matches are labeled in the results and link to the source page.

## Knowledge graph

![PaperWeb Knowledge Graph with a selected paper and its relationships](docs/screenshots/knowledge-graph.png)

The graph shows papers, authors, topics, notes, collections, institutions, and venues from the library. Drag nodes, zoom with the wheel, and use the **Pan** mode to move the canvas. Use **Display** to choose node and edge types, size metric, colors, label visibility, similarity threshold, and maximum node count. Filter the graph, expand a paper’s neighborhood to three steps, pin positions, or save a layout. Exports include PNG, SVG, GraphML, and GEXF.

| Relationship | Recorded evidence |
| --- | --- |
| Verified citation | A reference DOI deposited with Crossref or a reference confirmed by the user. The edge preserves its direction and source. |
| Unverified reference | A recorded candidate the user has yet to confirm. |
| Similarity | Cosine similarity on TF-IDF-weighted title, abstract, and keyword vocabulary. Some views also surface shared terms or references as explanations. |
| Shared references | Two papers point to the same recorded reference. |
| Co-citation | Another record cites both papers. |
| Manual or organizational | A user-created link, note backlink, collection membership, bibliographic author, topic, or affiliation. |

Author records with no ORCID stay unresolved across papers. Name overlap may be shown as a weak recommendation signal. Local citation metrics use only the verified citations available in the visible graph. Degree, betweenness, PageRank, components, and communities describe that dataset. Provider citation counts are shown separately and may be unavailable.

## Reader and literature review

![PaperWeb reader with page thumbnails and a saved passage highlight](docs/screenshots/reader.png)

Reader state persists per attachment. PaperWeb can export selected regions as images, extract text with page markers, and export annotations in Markdown, text, JSON, or a separate PDF copy. Markdown notes support tables, checklists, code blocks, attached images, and the offline Mathtext subset of LaTeX. Use the paper worksheet to capture a source passage with its page number.

![PaperWeb review matrix with screening stages and sample observations](docs/screenshots/literature-review.png)

Create a review project with a research question, add papers, edit and reorder matrix columns, and record screening stages and exclusion reasons. Project tools summarize current screening counts and let you inspect local coverage of topics, methods, limitations, and questions. Export a CSV matrix or build a Markdown, HTML, or PDF report with selected bibliography, notes, annotations, publication counts, or verified citation links. Reading tasks and publication milestones are also available.

## Academic providers and privacy

Online discovery is off by default. After you enable it, a search sends your bibliographic query and configured contact information to the selected provider. PaperWeb uses fixed HTTPS provider endpoints with timeouts, serialized access, caching, and bounded retries. No accounts or paid keys are needed for the offline workflow.

- **Crossref** retrieves DOI metadata, bibliographic search results, provider counts, and reference DOIs when deposited. A contact email is optional. [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/), [access and rate limits](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/)
- **arXiv** searches preprints and resolves arXiv identifiers. Save a metadata-only record or explicitly choose to download its PDF from arXiv for personal research. [arXiv API manual](https://info.arxiv.org/help/api/user-manual.html), [terms of use](https://info.arxiv.org/help/api/tou.html)
- **PubMed** searches NCBI records and looks up PMIDs. Its adapter sends the contact email configured in Settings and works at the public, key-free rate. [NCBI E-utilities parameters](https://www.ncbi.nlm.nih.gov/books/NBK25499/)

PDFs and note bodies stay local. Reading-time measurement is optional and local. PaperWeb can reference original PDFs or copy them to its managed folder. Use **Manage PDF attachments** to reconnect a moved file or retain a different revision as an alternate attachment.

SQLite snapshots preserve database records and the search index. Use **Export workspace** for a portable ZIP that also includes available PDFs and note images. Restore opens the result in a new empty destination folder. Backups can contain personal notes and file paths, so choose a destination appropriate for your research data.

## Keyboard shortcuts

| Shortcut | Action | Shortcut | Action |
| --- | --- | --- | --- |
| Ctrl+O | Import files | Ctrl+Shift+O | Import folder |
| Ctrl+F | Find in current workspace | Ctrl+Shift+F | Search the library |
| Ctrl+N | New research note | Ctrl+S | Save note |
| Ctrl+T | Open document tab | Ctrl+W | Close document tab |
| Ctrl+G | Knowledge Graph | Ctrl+L | Library |
| Ctrl+D | Bookmark a page or favorite a paper | Ctrl+Shift+C | Copy formatted citation |
| Ctrl+E | Export from current workspace | F11 | Full screen |
| Esc | Clear a focused search or exit full screen or focus mode | F1 | Find shortcuts |

## Architecture and verification

The PySide6 Widgets layer lives under `paperweb/ui`. SQLite owns records, annotations, versioned PDF attachments, and the FTS5 index. PDFium reads and renders PDF pages on demand. pypdf writes synthetic demo documents and separate annotated copies. NetworkX handles graph topology and scikit-learn supplies TF-IDF, cosine similarity, and editable topic suggestions. Provider adapters and data-processing modules can run independently of Qt.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pytest --cov=paperweb.database --cov=paperweb.library --cov=paperweb.importer --cov=paperweb.search --cov=paperweb.graph --cov-report=term-missing
```

The suite uses synthetic PDFs, SQLite workspaces, mocked provider responses, and a Qt end-to-end smoke test. It covers import, exact duplicate detection and merging, provenance, page-level search, annotation export, note links, graph relationships, review sources, and Windows restore.

### Build the Windows distribution

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm PaperWeb.spec
.\dist\PaperWeb\PaperWeb.exe --demo
```

The build is an unsigned x64 directory distribution. It includes Qt runtime DLLs, PDFium, offline CSL definitions, and bundled license notices. Keep the entire directory when copying or sharing it. See the distribution obligations in [third-party notices](THIRD_PARTY_NOTICES.md).

## Known limits and next steps

- Page-level Boolean matching operates within one indexed metadata record, page, note, or annotation. OCR results provide page locations. Scanned text selection depends on an embedded text layer, and OCR does not modify the original file.
- Password-protected PDFs require an authorized unlocked copy. Structured extraction consists of reported metadata, the PDF outline, selected passages, and manually edited worksheets. Automatic figure, table, and equation recognition remains out of scope for this release.
- Citation styles use upstream CSL definitions through citeproc-py. Advanced CSL constructs have renderer limitations. Review incomplete references before publication. [citeproc-py](https://github.com/citeproc-py/citeproc-py)
- Provider search results and citation coverage depend on the provider. Incoming links currently come from citations already recorded in the library. Full online citation traversal, further providers, and richer author identity resolution are next steps.
- Screening reflects current recorded decisions. A complete historical screening audit, systematic-review compliance, and optional local AI are follow-up work. Review matrices currently export CSV for spreadsheets.
- The next platform work is testing and signing releases on Windows, macOS, and Linux and profiling large collections on representative hardware.

The original project is [MIT licensed](LICENSE). See [implementation progress](IMPLEMENTATION_PLAN.md) and [third-party notices](THIRD_PARTY_NOTICES.md).
