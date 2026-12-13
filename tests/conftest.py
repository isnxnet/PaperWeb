import os

import pytest

from paperweb.config import Workspace
from paperweb.demo import synthetic_pdf
from paperweb.library import Library
from paperweb.models import Author, Metadata


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def library(tmp_path):
    return Library(Workspace(tmp_path / "library"))


@pytest.fixture
def sample_pdf(tmp_path):
    path = tmp_path / "reading-habits.pdf"
    synthetic_pdf(path, "Daily reading and childhood literacy", "Alex Rivera; Noor Ali",
                  "A school survey compares daily reading and library visits.")
    return path


def record(library, title, *, year=None, doi="", author="Smith", keywords=(), abstract="", meta=None):
    metadata = meta or Metadata(title=title, year=year, doi=doi, authors=(Author("Rae", author),),
                                keywords=keywords, abstract=abstract).mark("Fixture")
    return library.add_record(metadata)
