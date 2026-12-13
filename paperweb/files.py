import hashlib
import os
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from shutil import copyfileobj
from zipfile import ZipFile, ZipInfo


FILE_LIMIT = 256 * 1024 * 1024
ARCHIVE_LIMIT = 1024 * 1024 * 1024


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def scan_folder(root: Path, recursive: bool = True) -> Iterator[Path]:
    for directory, folders, files in os.walk(root, followlinks=False, onerror=_scan_error):
        folders[:] = sorted(folder for folder in folders if recursive and not folder.startswith("."))
        for filename in sorted(files):
            path = Path(directory) / filename
            if path.suffix.casefold() == ".pdf" and path.is_file() and not path.is_symlink():
                yield path


def _scan_error(error: OSError) -> None:
    raise error


def archive_name(info: ZipInfo) -> PurePosixPath:
    name = info.filename
    path = PurePosixPath(name.replace("\\", "/"))
    windows = PureWindowsPath(name)
    if (path.is_absolute() or windows.drive or windows.root or ".." in path.parts
            or any(":" in part for part in path.parts) or stat.S_ISLNK(info.external_attr >> 16)
            or info.flag_bits & 1 or not path.parts):
        raise ValueError(f"The archive contains an unsafe or encrypted entry: {name!r}")
    return path


def copy_limited(source, target, limit: int = FILE_LIMIT) -> None:
    total = 0
    while chunk := source.read(1024 * 1024):
        total += len(chunk)
        if total > limit:
            raise ValueError("An archive entry exceeded its allowed size.")
        target.write(chunk)


@contextmanager
def extracted_pdfs(archive: Path, temporary_root: Path, cancelled: Callable[[], bool] = lambda: False):
    """Stage entries under generated names; an archive member never controls its output path."""
    with ZipFile(archive) as zipped, tempfile.TemporaryDirectory(dir=temporary_root) as staging:
        entries = [(entry, archive_name(entry)) for entry in zipped.infolist()]
        pdfs = [(entry, name) for entry, name in entries if not entry.is_dir() and name.suffix.lower() == ".pdf"]
        if (len(entries) > 10000 or sum(entry.file_size for entry, _ in pdfs) > ARCHIVE_LIMIT
                or any(entry.file_size > FILE_LIMIT for entry, _ in pdfs)):
            raise ValueError("The ZIP is too large to import safely.")

        def stage():
            for index, (entry, name) in enumerate(pdfs):
                if cancelled():
                    return
                target = Path(staging) / f"{index}.pdf"
                with zipped.open(entry) as source, target.open("xb") as output:
                    copy_limited(source, output, entry.file_size)
                yield target, name.stem
                target.unlink(missing_ok=True)

        yield stage()


def atomic_copy(source: Path, destination: Path, *, expected_hash: str = "") -> None:
    fd, filename = tempfile.mkstemp(dir=destination.parent, prefix=".copy-")
    stage = Path(filename)
    try:
        with os.fdopen(fd, "wb") as writer, source.open("rb") as reader:
            copyfileobj(reader, writer, length=1024 * 1024)
        if expected_hash and sha256(stage) != expected_hash:
            raise ValueError("The PDF changed during import. Try importing it again.")
        os.replace(stage, destination)
    finally:
        stage.unlink(missing_ok=True)


def portable_name(title: str, fallback: str = "untitled") -> str:
    clean = "".join(character if character.isalnum() or character in "-_. " else "_" for character in title)
    clean = clean.strip(" .")[:100].rstrip(" .")
    if not clean or PureWindowsPath(clean).is_reserved():
        return fallback
    return clean
