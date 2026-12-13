import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from paperweb.database import index_text
from paperweb.files import sha256
from paperweb.library import Library
from paperweb.pdf import PageFrame, render_page


def _ppm(frame: PageFrame) -> bytes:
    header = f"P6\n{frame.width} {frame.height}\n255\n".encode("ascii")
    pitch = frame.width * 3
    return header + b"".join(frame.pixels[row * frame.stride:row * frame.stride + pitch]
                             for row in range(frame.height))


def ocr_pdf(library: Library, file_id: int, executable: Path, languages: str,
            cancelled: Callable[[], bool], progress: Callable[[str], None]) -> int:
    if executable.name.casefold() not in {"tesseract", "tesseract.exe"} or not executable.is_file():
        raise ValueError("Select the installed Tesseract executable in Settings.")
    if not re.fullmatch(r"[A-Za-z0-9_+]{1,40}", languages):
        raise ValueError("Enter installed Tesseract language codes, such as eng or eng+fra.")
    file = library.attachment(file_id)
    if not file or not file.available:
        raise ValueError("Reconnect the PDF before running OCR.")
    if sha256(file.path) != file.sha256:
        raise ValueError("The PDF contents changed. Attach the current file as another version before running OCR.")
    with library.database.connect() as db:
        text_pages = {row[0] for row in db.execute(
            "SELECT page FROM search_docs WHERE kind IN ('pdf','ocr') AND object_id=?", (file_id,))}
    processed = 0
    for index in range(file.page_count):
        if cancelled():
            break
        if index in text_pages:
            continue
        progress(f"OCR page {index + 1} of {file.page_count}")
        raster = render_page(file.path, index, 1800, links=False)
        try:
            result = subprocess.run(
                [str(executable.resolve()), "stdin", "stdout", "-l", languages, "--dpi", "230"],
                input=_ppm(raster), capture_output=True, timeout=40, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError("Tesseract could not read this page. Check the configured language data and executable.") from exc
        body = result.stdout.decode("utf-8", errors="replace").replace("\x00", "").strip()
        if body:
            with library.database.connect(write=True) as db:
                paper = db.execute("SELECT paper_id FROM files WHERE id=?", (file_id,)).fetchone()
                if not paper:
                    break
                index_text(db, "ocr", paper[0], file_id, page=index, body=body)
                db.execute("UPDATE files SET index_state='Indexed with OCR' WHERE id=?", (file_id,))
            processed += 1
    return processed
