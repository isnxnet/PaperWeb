# Third-party software

PaperWeb’s original code is under the repository’s MIT license. This file identifies separately licensed dependencies and data included in the Windows build. The distribution collects available wheel notices under _internal/licenses. The style files retain their original metadata, credits, and terms.

| Component | License and source |
| --- | --- |
| Qt Core, GUI, Widgets, SVG and Print Support, plus PySide6 Essentials and Shiboken | LGPLv3 distribution option. [Qt licensing](https://doc.qt.io/qt-6/licensing.html), [Qt for Python licensing](https://doc.qt.io/qtforpython-6/licenses.html), [Qt sources](https://download.qt.io/official_releases/qt/), [PySide sources](https://download.qt.io/official_releases/QtForPython/) |
| pypdfium2 and PDFium | The wrapper is offered under Apache-2.0 or BSD-3-Clause. PDFium uses BSD-style terms and incorporates separately licensed code. Include the exact PDFium notices shipped with the wheel. [PDFium build licensing](https://pypdfium2-team.github.io/pypdfium2/readme.html#licensing) |
| pypdf | BSD-3-Clause. [pypdf source and license](https://github.com/py-pdf/pypdf) |
| NetworkX, scikit-learn, NumPy, SciPy | BSD-family licenses. NumPy and SciPy wheel notices also cover bundled native dependencies. [NetworkX](https://github.com/networkx/networkx), [scikit-learn](https://github.com/scikit-learn/scikit-learn), [NumPy](https://github.com/numpy/numpy), [SciPy](https://github.com/scipy/scipy) |
| RapidFuzz, pyparsing | MIT. [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz), [pyparsing](https://github.com/pyparsing/pyparsing) |
| BibtexParser | BSD option. [BibtexParser](https://github.com/sciunto-org/python-bibtexparser/tree/v1.4.4) |
| citeproc-py, lxml | BSD licenses. Include lxml’s bundled dependency notices. [citeproc-py](https://github.com/citeproc-py/citeproc-py), [lxml](https://github.com/lxml/lxml) |
| Matplotlib and math fonts | Matplotlib uses PSF-derived terms and includes separately licensed font assets. PaperWeb uses its offline Mathtext engine. [Matplotlib licenses](https://matplotlib.org/stable/project/license.html), [Mathtext documentation](https://matplotlib.org/stable/tutorials/text/mathtext.html) |
| Citation Style Language styles | APA, IEEE, MLA, Chicago author–date, NLM/Vancouver, and Anglia Ruskin University Harvard definitions from the CSL project’s v1.0.2 branch, CC BY-SA 3.0. [CSL project](https://citationstyles.org/), [style definitions and attribution](https://github.com/citation-style-language/styles/tree/v1.0.2) |
| Python and PyInstaller | Python is under the PSF license. PyInstaller’s bootloader exception permits distributing the generated application under its own license. [Python license](https://docs.python.org/3/license.html), [PyInstaller license](https://pyinstaller.org/en/stable/license.html) |

## Redistributing a binary build

- Keep PaperWeb’s MIT license and the licenses for the exact wheel versions and other components shipped with the build. Include the Python runtime license and the GPL and LGPL license texts.
- Keep Qt’s libraries and plugins separately replaceable. The directory build dynamically loads these components and imposes no ban on reverse engineering for debugging changes to the LGPL libraries. Keep the information users need to install and run a compatible replacement.
- When distributing under LGPLv3, satisfy the corresponding-source requirements for the versions supplied, including Qt, PySide6, Shiboken, and any changes to those components. Use the versioned upstream source locations above to obtain the source that matches the build. Document how recipients can get the exact corresponding source when you distribute the binary.
- Preserve CSL style credits and the CC BY-SA notice. Share modifications to a style file under that file’s license.

The project uses PDFium for rendering and pypdf for annotated copies. PyMuPDF’s AGPL or commercial terms and Qt components exclusive to GPL licensing were factors in those choices. [PyMuPDF license](https://pymupdf.io/licensing), [Qt module licensing](https://doc.qt.io/qt-6/licensing.html)

Optional OCR uses a separately installed Tesseract executable and language data. PaperWeb does not bundle either. [Tesseract](https://github.com/tesseract-ocr/tesseract)
