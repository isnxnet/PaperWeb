import os
import sys
from dataclasses import dataclass
from pathlib import Path


ASSETS = Path(__file__).resolve().parent / "assets"


def application_root() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "PaperWeb"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "PaperWeb"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "paperweb"


@dataclass(frozen=True)
class Workspace:
    root: Path

    @property
    def database(self) -> Path:
        return self.root / "library.sqlite3"

    @property
    def files(self) -> Path:
        return self.root / "pdf"

    @property
    def images(self) -> Path:
        return self.root / "images"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    def prepare(self) -> None:
        for path in (self.root, self.files, self.images, self.backups):
            path.mkdir(parents=True, exist_ok=True)
