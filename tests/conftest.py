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
    path = tmp_path / "optical-sensor.pdf"
    synthetic_pdf(path, "Phase-resolved sensing in silicon microrings", "Mira Chen; Devon Hale",
                  "An optical sensor isolates thermal drift using paired reference resonators.")
    return path


def record(library, title, *, year=None, doi="", author="Smith", keywords=(), abstract="", meta=None):
    metadata = meta or Metadata(title=title, year=year, doi=doi, authors=(Author("Rae", author),),
                                keywords=keywords, abstract=abstract).mark("Fixture")
    return library.add_record(metadata)
