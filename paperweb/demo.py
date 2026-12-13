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
    ("Study Habits and Long-Term Memory", "Alex Rivera; Noor Ali", 2025, "Learning",
     "Short review sessions spread over a week may help readers remember more of a text. "
     "We compare these study habits with a single longer session, using recall tests one month later."),
    ("How Taking Notes Shapes Recall", "Priya Shah; Alex Rivera", 2024, "Learning",
     "Readers summarize a chapter in their own words or copy key passages. A follow-up quiz "
     "compares recall of specific facts with understanding of the main argument."),
    ("Peer Feedback in Online Courses", "Ellis Grant; Sam Park", 2023, "Learning",
     "This study follows small groups as they exchange feedback on early drafts. "
     "Revision histories show which suggestions students use in their final submissions."),
    ("Remote Work and Everyday Focus", "Noor Ali; Priya Shah", 2025, "Work",
     "How does remote work affect the ability to focus? Daily diaries track interruptions, "
     "work location and time spent on tasks that require sustained attention."),
    ("Meeting Schedules and Team Communication", "Sam Park; Maya Lee", 2022, "Work",
     "Teams compare weeks with clustered meetings and weeks with meetings spread across the day. "
     "A short survey records how easily colleagues can get a timely answer."),
    ("Making Time for Mentoring at Work", "Maya Lee; Noor Ali", 2026, "Work",
     "Interviews with new employees and mentors explore how shared calendars and informal "
     "check-ins shape learning in the first few months of a job."),
    ("Neighborhood Parks and Daily Activity", "Taylor Bell; Ellis Grant", 2026, "Well-being",
     "Walking diaries and neighborhood maps document how access to nearby parks shapes daily activity. "
     "The analysis compares weekday routines with weekend visits."),
    ("Sleep Quality and Attention During the Day", "Taylor Bell; Alex Rivera", 2024, "Well-being",
     "Participants log sleep and complete brief attention tasks each morning. We compare changes "
     "within the same person over two weeks to account for differences in daily routines."),
    ("Social Support and Student Stress", "Maya Lee; Sam Park", 2023, "Well-being",
     "Weekly surveys track how often students seek help from classmates and how their reported "
     "stress changes during the first term."),
    ("Reading on Paper and on Screens", "Priya Shah; Ellis Grant", 2021, "Learning",
     "Students read the same article in print or on a screen. A reading quiz and interviews "
     "explore how readers navigate the text and remember its main ideas."),
    ("Designing Quiet Spaces for Shared Offices", "Noor Ali; Maya Lee", 2024, "Work",
     "Office teams test reservable quiet spaces for individual work. Activity logs and surveys "
     "compare interruptions before and after the spaces become available."),
    ("Short Breaks and Afternoon Energy", "Taylor Bell; Sam Park", 2022, "Well-being",
     "Participants compare short walks with seated breaks between meetings. Daily ratings "
     "capture changes in perceived energy and stress throughout the afternoon."),
)
TOPIC_COLORS = {"Learning": "#9c92ed", "Work": "#539fe7", "Well-being": "#42bb9e"}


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
        stream_commands = ["0.96 0.96 1 rg 0 704 612 88 re f", "0.38 0.32 0.76 rg 0 704 7 88 re f"]

        def label(text: str, y: int, size: int = 12, *, strong: bool = False, color: str = "0.13 0.15 0.22"):
            stream_commands.append(f"{color} rg BT /{'F2' if strong else 'F1'} {size} Tf 56 {y} Td ({_pdf_content(text)}) Tj ET")

        label("PAPERWEB    /    SAMPLE LIBRARY", 746, 12, strong=True, color="0.36 0.29 0.61")
        label(f"Fictional research article    /    Page {page_num + 1}", 723, 10)
        y = 655
        for line in wrap(title, 38):
            label(line, y, 26, strong=True)
            y -= 32
        label(authors.replace(";", "  /"), y - 5, 11)
        y -= 60
        sections = (
            ("Abstract", abstract, "Introduction",
             "This example is part of a collection about learning, work and well-being. "
             "As you read, consider what the authors compare and how they measure the outcome."),
            ("Methodology", "The authors use the same questions for each group. They review the responses "
             "alongside notes about when and where each observation took place.",
             "Reading prompts", "What else might explain the differences between groups?"),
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
                            year=year, venue="PaperWeb Sample Studies", abstract=abstract,
                            keywords=(topic, "Attention") if index in {0, 3, 7} else (topic,),
                            citation_count=(24, 16, 8, 31, 45, 2, 4, 18, 12, 56, 14, 27)[index],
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
    library.connect_papers(ids[0], ids[7], "Compare when each study tests attention and recall.")
    first = library.get(ids[0]).attachment
    save_progress(library, first.id, 0, 0, 1.0, "Continuous")
    quoted = "Short review sessions spread over a week"
    boxes = find_rects(first.path, 0, quoted)
    save_annotation(library, first.id, 0, "Highlight", boxes[0] if boxes else (),
                    quoted, "#f8cc62", "Compare the spacing of sessions with the timing of the recall test.")
    save_annotation(library, first.id, 1, "Bookmark", (), "", "#b3a2fa", "Methods for the review")
    project = save_project(library, "Focus and memory in daily life",
                           "Which everyday habits help people stay focused and remember what they read?",
                           "A sample review of learning, work and sleep habits.")
    add_to_review(library, project, [ids[i] for i in (0, 1, 3, 7)])
    for index, objective, method in (
        (0, "Compare study schedules", "Recall test after one month"),
        (1, "Assess note-taking strategies", "Quiz after reading a chapter"),
        (3, "Identify interruptions at work", "Daily work diaries"),
        (7, "Link sleep to attention", "Morning attention tasks"),
    ):
        edit_cell(library, project, ids[index], "Research objective", objective)
        edit_cell(library, project, ids[index], "Methodology", method)
    edit_cell(library, project, ids[0], "Experimental conditions", "Short sessions or one long session")
    edit_cell(library, project, ids[3], "Dataset or materials", "Daily entries from remote workers")
    edit_source(library, project, ids[0], "Methodology", file_id=first.id, page=1)
    edit_cell(library, project, ids[0], "Screening", "Included")
    edit_cell(library, project, ids[3], "Screening", "Abstract screened")
    edit_cell(library, project, ids[1], "Screening", "Full-text screened")
    save_note(library, "When should we test recall?",
              "# When should we test recall?\n\n- [ ] Compare the time between reading and testing.\n"
              f"- [x] Link [[paper:{ids[0]}|study habits]] to [[paper:{ids[7]}|sleep and attention]].\n",
              "Research question", paper_id=ids[0], project_id=project)
    save_note(library, "Reading checklist", "## First pass\n\nRecord the participants, method and follow-up period.",
              "Project note", project_id=project)
    save_task(library, "Compare follow-up periods", "Check when each group took the quiz.", "", "Normal", ids[0], project)
    library.database.set_setting("library_sort", "Year")
    library.database.set_setting("demo_initialized", True)
