from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from paperweb.annotations import save_annotation, save_progress
from paperweb.importer import Importer
from paperweb.library import Library
from paperweb.models import Author, Metadata
from paperweb.notes import save_note
from paperweb.pdf import find_rects
from paperweb.review import add_to_review, edit_cell, edit_source, save_project, save_task


DEMO_PAPERS = (
    ("Phase-Resolved Sensing in Silicon Microrings", "Mira Chen; Devon Hale", 2025, "Photonics",
     "Differential phase tracking in silicon microrings isolates refractive-index changes from thermal drift. "
     "The comparison evaluates resonator response under a controlled temperature sweep."),
    ("Thermal Drift Compensation for Optical Biosensors", "Rina Vale; Mira Chen", 2024, "Photonics",
     "A reference microring compensates for thermal drift in optical sensors. "
     "The protocol compares paired silicon resonators across repeated temperature sweeps."),
    ("Inverse Design of Low-Loss Waveguide Couplers", "Ellis Grant; Noor Sato", 2023, "Photonics",
     "An adjoint optimization method compares wavelength-dependent transmission in compact optical waveguides."),
    ("Noise-Aware Calibration of Integrated Spectrometers", "Devon Hale; Rina Vale", 2025, "Instrumentation",
     "The calibration protocol tests spectral resolution and sensitivity using repeated reference spectra "
     "and propagates readout uncertainty into concentration measurements."),
    ("Spectral Reconstruction with Sparse Detector Arrays", "Noor Sato; Jules Rivera", 2022, "Instrumentation",
     "Sparse detector arrays reconstruct reference spectra with a regularized inverse model evaluated across a wavelength sweep."),
    ("Repeatability Metrics for Benchtop Sensor Validation", "Jules Rivera; Devon Hale", 2026, "Instrumentation",
     "A repeatability worksheet tracks drift, instrument configuration, and reference sample preparation across independent trials."),
    ("Sparse Identification of Resonator Dynamics", "Anika Sol; Ellis Grant", 2026, "Modeling",
     "Sparse regression identifies damped resonator dynamics from synthetic time-series samples."),
    ("Uncertainty Propagation in Optical Readout Models", "Anika Sol; Mira Chen", 2024, "Modeling",
     "A numerical model propagates calibration uncertainty into estimated refractive index and resonator response."),
    ("Transferable Benchmarks for Photonic Sensor Models", "Jules Rivera; Noor Sato", 2023, "Modeling",
     "Shared synthetic waveguide benchmarks compare numerical sensitivity with controlled protocol variations."),
    ("Packaging Effects on Silicon Resonator Stability", "Rina Vale; Ellis Grant", 2021, "Photonics",
     "A comparison of package geometries documents experimental controls for long-duration resonator drift measurements."),
    ("Open Test Protocols for Optical Sensitivity", "Devon Hale; Jules Rivera", 2024, "Instrumentation",
     "A structured optical sensitivity protocol records measurement ranges and environmental conditions."),
    ("A Comparison of Calibration Transfer Methods", "Anika Sol; Noor Sato", 2022, "Modeling",
     "Transfer models are compared across sparse synthetic spectra with common reference conditions."),
)
TOPIC_COLORS = {"Photonics": "#a99bff", "Instrumentation": "#65d9be", "Modeling": "#78aaf4"}


def _pdf_content(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def synthetic_pdf(path: Path, title: str, authors: str, abstract: str) -> None:
    """Create a labeled synthetic document for the demo and repeatable offline tests."""
    from textwrap import wrap

    writer = PdfWriter()
    writer.add_metadata({"/Title": title, "/Author": authors})
    for page_num in range(3):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")}),
                NameObject("/F2"): DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica-Bold")}),
            }),
        })
        stream_commands = ["0.96 0.95 1 rg 0 704 612 88 re f", "0.35 0.29 0.60 RG 56 693 m 556 693 l S"]

        def label(text: str, y: int, size: int = 12, *, strong: bool = False, color: str = "0.13 0.15 0.22"):
            stream_commands.append(f"{color} rg BT /{'F2' if strong else 'F1'} {size} Tf 56 {y} Td ({_pdf_content(text)}) Tj ET")

        label("PAPERWEB  /  SYNTHETIC DEMONSTRATION", 746, 12, strong=True, color="0.36 0.29 0.61")
        label(f"Sample document   /   Page {page_num + 1}", 723, 10)
        y = 655
        for line in wrap(title, 38):
            label(line, y, 26, strong=True)
            y -= 32
        label(authors.replace(";", "  /"), y - 5, 11)
        y -= 60
        sections = (
            ("Abstract", abstract, "Introduction",
             "This fictional document demonstrates paper import, page-level search, and annotations. "
             "All authors, venues, relationships, and observations are illustrative."),
            ("Methodology", "The synthetic samples were compared under fixed reference conditions. "
             "Instrument settings, temperature, and signal processing parameters were recorded for each trial.",
             "Reading prompts", "Which conditions are held fixed? Which could affect the comparison?"),
            ("Limitations", "The sample uses simulated data and is intended only to exercise the desktop workflow.",
             "Research notes", "Try selecting this passage and attaching an observation to the review matrix."),
        )
        head, body, next_head, next_body = sections[page_num]
        for heading, paragraph in ((head, body), (next_head, next_body)):
            label(heading, y, 16, strong=True)
            y -= 26
            for line in wrap(paragraph, 79):
                label(line, y)
                y -= 21
            y -= 34
        label("Synthetic research record. Do not cite as published literature.", 50, 9)
        stream = DecodedStreamObject()
        stream.set_data("\n".join(stream_commands).encode("latin-1", errors="replace"))
        page.replace_contents(stream)
        writer.add_outline_item(title=head, page_number=page_num)
    with path.open("wb") as destination:
        writer.write(destination)


def seed_demo(library: Library) -> None:
    if library.database.setting("demo_initialized", False) or library.papers(limit=1):
        return
    folder = library.workspace.root / "synthetic-sources"
    folder.mkdir(exist_ok=True)
    collections = {topic: library.save_collection(topic, None, color) for topic, color in TOPIC_COLORS.items()}
    ids = []
    importer = Importer(library)
    for index, (title, authors, year, topic, abstract) in enumerate(DEMO_PAPERS):
        metadata = Metadata(title=title, authors=tuple(Author(*name.split(" ", 1)) for name in authors.split("; ")),
                            year=year, venue="PaperWeb Synthetic Research Series", abstract=abstract,
                            keywords=(topic, "calibration", "thermal drift") if index in {0, 1, 3} else (topic,),
                            publication_type="journal-article").mark("Synthetic demo")
        paper_id = library.add_record(metadata)
        if index not in {8, 11}:
            path = folder / f"sample-{index + 1:02}.pdf"
            synthetic_pdf(path, title, authors, abstract)
            importer.pdf(path, managed=True, paper_id=paper_id)
        library.set_memberships([paper_id], [collections[topic]])
        library.set_tags([paper_id], [(topic, TOPIC_COLORS[topic])])
        if index in {0, 1, 3, 7}:
            library.update_papers([paper_id], favorite=index in {0, 3}, rating=(5 if index == 0 else 4),
                                  status="Currently reading" if index == 0 else "Completed")
        ids.append(paper_id)
    for a, b in ((0, 1), (0, 9), (1, 9), (3, 4), (3, 10), (5, 10), (6, 7), (7, 1), (8, 2), (11, 4), (10, 9)):
        library.add_reference(ids[a], target_id=ids[b], source="PaperWeb synthetic reference", verified=True)
    library.connect_papers(ids[0], ids[7], "Compare drift assumptions in the readout models.")
    first = library.get(ids[0]).attachment
    save_progress(library, first.id, 0, 0, 1.0, "Continuous")
    quoted = "Differential phase tracking in silicon microrings"
    boxes = find_rects(first.path, 0, quoted)
    save_annotation(library, first.id, 0, "Highlight", boxes[0] if boxes else (),
                    quoted, "#f8cc62", "Record the drift control in the matrix.")
    save_annotation(library, first.id, 1, "Bookmark", (), "", "#b3a2fa", "Methods for the review")
    project = save_project(library, "Integrated optical sensor review",
                           "How do calibration and reference designs affect stability across optical sensor methods?",
                           "A synthetic demonstration of source-linked comparison.")
    add_to_review(library, project, [ids[i] for i in (0, 1, 3, 7)])
    edit_cell(library, project, ids[0], "Methodology", "Paired resonator comparison under a temperature sweep.")
    edit_cell(library, project, ids[0], "Research objective", "Separate sensor response from thermal drift.")
    edit_cell(library, project, ids[0], "Experimental conditions", "Controlled temperature sweep")
    edit_cell(library, project, ids[1], "Methodology", "Compare a sensing ring with a reference ring.")
    edit_cell(library, project, ids[1], "Research objective", "Compensate temperature-dependent drift.")
    edit_cell(library, project, ids[3], "Research objective", "Record uncertainty in a spectrometer calibration.")
    edit_cell(library, project, ids[3], "Dataset or materials", "Repeated synthetic reference spectra")
    edit_cell(library, project, ids[7], "Methodology", "Propagate calibration uncertainty in a numerical model.")
    edit_source(library, project, ids[0], "Methodology", file_id=first.id, page=1)
    edit_cell(library, project, ids[0], "Screening", "Included")
    edit_cell(library, project, ids[3], "Screening", "Abstract screened")
    edit_cell(library, project, ids[1], "Screening", "Full-text screened")
    save_note(library, "Calibration questions",
              "# Calibration questions\n\n- [ ] Compare temperature sweep conditions.\n"
              f"- [x] Connect [[paper:{ids[0]}|phase-resolved sensing]] to [[paper:{ids[7]}|the readout model]].\n",
              "Research question", paper_id=ids[0], project_id=project)
    save_note(library, "Reading protocol", "## First pass\n\nCheck controls and assumptions before comparing reported results.",
              "Project note", project_id=project)
    save_task(library, "Compare calibration controls", "Consult the sample methods section.", "", "Normal", ids[0], project)
    library.database.set_setting("library_sort", "Year")
    library.database.set_setting("demo_initialized", True)
