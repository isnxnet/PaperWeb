import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath
from zipfile import ZIP_DEFLATED, ZipFile

from paperweb.config import Workspace
from paperweb.database import SCHEMA_VERSION
from paperweb.files import archive_name, atomic_copy, copy_limited, sha256
from paperweb.library import Library


def verify_database(path: Path) -> None:
    if not path.is_file():
        raise ValueError("Choose an existing PaperWeb database.")
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise ValueError("This backup uses a different PaperWeb schema version.")
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if not {"papers", "files", "settings", "search_docs", "notes"} <= names:
                raise ValueError("The backup does not contain a PaperWeb library.")
            check = connection.execute("PRAGMA integrity_check(1)").fetchone()[0]
            if check != "ok" or connection.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("The backup failed its SQLite integrity check.")
            for (name,) in connection.execute("SELECT path FROM files WHERE managed=1"):
                posix = PurePosixPath(name.replace("\\", "/"))
                if (posix.is_absolute() or len(posix.parts) != 2 or posix.parts[0] != "pdf"
                        or posix.parts[1] in {".", ".."} or ":" in name):
                    raise ValueError("The backup contains an invalid managed PDF path.")
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise ValueError("This file is not a readable PaperWeb backup.") from error


def snapshot(library: Library, target: Path) -> None:
    if target.resolve() == library.workspace.database.resolve():
        raise ValueError("Choose a different name from the active database.")
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".paperweb-", suffix=".sqlite3")
    os.close(fd)
    staging = Path(temporary)
    try:
        output = sqlite3.connect(staging)
        try:
            with library.database.connect() as current:
                current.backup(output)
        finally:
            output.close()
        verify_database(staging)
        os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)


def export_workspace(library: Library, path: Path, *, include_referenced: bool = True) -> tuple[int, int]:
    if path.resolve() == library.workspace.database.resolve():
        raise ValueError("Choose a ZIP outside the active database.")
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".paperweb-", suffix=".zip")
    os.close(fd)
    temporary = Path(filename)
    copied, missing = 0, 0
    try:
        with tempfile.TemporaryDirectory(dir=library.workspace.root) as temp:
            source = Path(temp) / "library.sqlite3"
            snapshot(library, source)
            with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=4) as contents:
                included = set()
                connection = sqlite3.connect(source)
                try:
                    for file_id, name, managed, digest in list(connection.execute("SELECT id,path,managed,sha256 FROM files")):
                        origin = library.workspace.root / name if managed else Path(name)
                        if not origin.is_file() or not managed and not include_referenced:
                            missing += int(not origin.is_file())
                            continue
                        if sha256(origin) != digest:
                            missing += 1
                            continue
                        member = f"pdf/{digest}.pdf"
                        if member not in included:
                            contents.write(origin, member)
                            included.add(member)
                        connection.execute("UPDATE files SET managed=1,path=? WHERE id=?", (member, file_id))
                        copied += 1
                    connection.commit()
                finally:
                    connection.close()
                for image in library.workspace.images.iterdir():
                    if image.is_file() and not image.is_symlink():
                        contents.write(image, "images/" + image.name)
                contents.write(source, "library.sqlite3")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return copied, missing


def _empty_target(target: Workspace) -> None:
    if target.root.exists() and any(target.root.iterdir()):
        raise ValueError("Choose an empty folder for the restored library.")
    target.root.parent.mkdir(parents=True, exist_ok=True)


def restore(source: Path, target: Workspace, current: Workspace | None = None) -> None:
    _empty_target(target)
    with tempfile.TemporaryDirectory(dir=target.root.parent, prefix=".paperweb-restore-") as temporary:
        staging = Workspace(Path(temporary) / "library")
        staging.prepare()
        if source.suffix.lower() == ".zip":
            with ZipFile(source) as zipped:
                entries = zipped.infolist()
                if len(entries) > 30000 or sum(info.file_size for info in entries) > 50 * 1024**3:
                    raise ValueError("This workspace archive exceeds the restoration size limit.")
                names = set()
                for info in entries:
                    path = archive_name(info)
                    if info.is_dir():
                        continue
                    if (str(path) != "library.sqlite3" and (len(path.parts) != 2 or path.parts[0] not in {"pdf", "images"})
                            or path.name.endswith((".", " ")) or path.name.startswith(".") or PureWindowsPath(path.name).is_reserved()
                            or str(path).casefold() in names):
                        raise ValueError("This workspace archive contains an unexpected or duplicate file.")
                    names.add(str(path).casefold())
                    with zipped.open(info) as reader, (staging.root / Path(*path.parts)).open("xb") as writer:
                        copy_limited(reader, writer, info.file_size)
        else:
            verify_database(source)
            atomic_copy(source, staging.database)
            if current:
                with closing(sqlite3.connect(staging.database)) as database:
                    files = [row[0] for row in database.execute("SELECT DISTINCT path FROM files WHERE managed=1")]
                for name in files:
                    source_file = current.root / name
                    if source_file.is_file():
                        atomic_copy(source_file, staging.files / source_file.name)
                for image in current.images.iterdir():
                    if image.is_file() and not image.is_symlink():
                        atomic_copy(image, staging.images / image.name)
        verify_database(staging.database)
        if target.root.exists():
            target.root.rmdir()
        os.replace(staging.root, target.root)
