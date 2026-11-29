import math
from collections.abc import Iterator
from contextlib import closing, contextmanager
from ctypes import byref, c_double, c_int, create_string_buffer
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from paperweb.metadata import web_url


PDF_LOCK = RLock()
Rect = tuple[float, float, float, float]
Point = tuple[float, float]


@dataclass(frozen=True)
class DocumentInfo:
    metadata: dict[str, str]
    pages: int
    first_text: str
    sizes: tuple[Point, ...]
    outline: tuple[tuple[int, str, int], ...]


@dataclass(frozen=True)
class PageGeometry:
    origin: Point
    right: Point
    bottom: Point

    def to_page(self, x: float, y: float) -> Point:
        x0, y0 = self.origin
        return (x0 + self.right[0] * x + self.bottom[0] * y,
                y0 + self.right[1] * x + self.bottom[1] * y)

    def to_view(self, x: float, y: float) -> Point:
        rx, ry = self.right
        bx, by = self.bottom
        x, y = x - self.origin[0], y - self.origin[1]
        det = rx * by - bx * ry
        return (x * by - bx * y) / det, (rx * y - x * ry) / det

    def view_rect(self, rect: Rect) -> Rect:
        return bounds(self.to_view(rect[0], rect[1]), self.to_view(rect[2], rect[3]))


@dataclass(frozen=True)
class Link:
    rect: Rect
    page: int | None = None
    url: str = ""


@dataclass(frozen=True)
class PageFrame:
    pixels: bytes
    width: int
    height: int
    stride: int
    geometry: PageGeometry
    links: tuple[Link, ...]


def bounds(a: Point, b: Point) -> Rect:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


@contextmanager
def document(path: Path):
    with PDF_LOCK:
        try:
            with pdfium.PdfDocument(path) as pdf:
                yield pdf
        except pdfium.PdfiumError as error:
            if "password" in str(error).casefold():
                raise ValueError("This PDF is password-protected. Import an authorized unlocked copy.") from error
            raise ValueError("This file could not be read as a PDF. It may be damaged or unsupported.") from error


def inspect_pdf(path: Path, *, structure: bool = False) -> DocumentInfo:
    with document(path) as pdf:
        if not len(pdf):
            raise ValueError("This PDF has no pages.")
        with closing(pdf[0]) as page, closing(page.get_textpage()) as text:
            first = text.get_text_bounded().replace("\x00", "")
        sizes, outline = (), ()
        if structure:
            sizes = tuple(pdf.get_page_size(index) for index in range(len(pdf)))
            outline = tuple((item.level, item.get_title(), target.get_index())
                            for item in pdf.get_toc() if (target := item.get_dest()) is not None)
        return DocumentInfo(pdf.get_metadata_dict(), len(pdf), first, sizes, outline)


def page_texts(path: Path, first: int, stop: int) -> Iterator[tuple[int, str]]:
    with document(path) as pdf:
        for index in range(first, min(stop, len(pdf))):
            with closing(pdf[index]) as page, closing(page.get_textpage()) as text:
                yield index, text.get_text_bounded().replace("\x00", "").replace("\r\n", "\n")


def _geometry(page, width: int, height: int, rotation: int) -> PageGeometry:
    def point(x: int, y: int) -> Point:
        left, top = c_double(), c_double()
        if not raw.FPDF_DeviceToPage(page, 0, 0, width, height, rotation // 90, x, y, byref(left), byref(top)):
            raise ValueError("The PDF page has invalid coordinates.")
        return left.value, top.value

    origin, right, bottom = point(0, 0), point(width, 0), point(0, height)
    return PageGeometry(origin, tuple(b - a for a, b in zip(origin, right)),
                        tuple(b - a for a, b in zip(origin, bottom)))


def _links(pdf, page) -> tuple[Link, ...]:
    result = []
    start, link = c_int(), raw.FPDF_LINK()
    while len(result) < 500 and raw.FPDFLink_Enumerate(page, byref(start), byref(link)):
        rect = raw.FS_RECTF()
        if not raw.FPDFLink_GetAnnotRect(link, byref(rect)):
            continue
        area = bounds((rect.left, rect.bottom), (rect.right, rect.top))
        destination = raw.FPDFLink_GetDest(pdf, link)
        action = raw.FPDFLink_GetAction(link)
        action_type = raw.FPDFAction_GetType(action) if action else 0
        if not destination and action_type == raw.PDFACTION_GOTO:
            destination = raw.FPDFAction_GetDest(pdf, action)
        if destination:
            number = raw.FPDFDest_GetDestPageIndex(pdf, destination)
            if 0 <= number < len(pdf):
                result.append(Link(area, page=number))
        elif action_type == raw.PDFACTION_URI:
            count = raw.FPDFAction_GetURIPath(pdf, action, None, 0)
            if 0 < count <= 8192:
                buffer = create_string_buffer(count)
                raw.FPDFAction_GetURIPath(pdf, action, buffer, count)
                if url := web_url(buffer.value.decode("utf-8", errors="ignore")):
                    result.append(Link(area, url=url))
    return tuple(result)


def render_page(path: Path, index: int, pixel_width: int, rotation: int = 0,
                background: str = "Paper", *, links: bool = True) -> PageFrame:
    with document(path) as pdf, closing(pdf[index]) as page:
        width, height = page.get_size()
        if rotation in (90, 270):
            width, height = height, width
        if min(width, height) <= 0 or not all(math.isfinite(v) for v in (width, height)):
            raise ValueError("The PDF page has an invalid size.")
        scale = min(pixel_width / width, 2600 / height, 2600 / width)
        fill = (250, 240, 215, 255) if background == "Warm" else (255, 255, 255, 255)
        with closing(page.render(scale=scale, rotation=rotation, fill_color=fill, rev_byteorder=True,
                                 may_draw_forms=False, draw_annots=True, limit_image_cache=True)) as bitmap:
            pixels = bytes(bitmap.buffer)
            if background == "Night":
                pixels = pixels.translate(bytes(255 - index for index in range(256)))
            return PageFrame(pixels, bitmap.width, bitmap.height, bitmap.stride,
                             _geometry(page, bitmap.width, bitmap.height, rotation),
                             _links(pdf, page) if links else ())


def _text_rects(text, index: int, count: int) -> tuple[Rect, ...]:
    count_rects = text.count_rects(index, count)
    return tuple(text.get_rect(i) for i in range(count_rects))


def select_text(path: Path, page_index: int, start: Point, end: Point) -> tuple[str, tuple[Rect, ...]]:
    with document(path) as pdf, closing(pdf[page_index]) as page, closing(page.get_textpage()) as text:
        first = text.get_index(*start, 15.0, 9.0)
        last = text.get_index(*end, 15.0, 9.0)
        if first is None or last is None or min(first, last) < 0:
            rect = bounds(start, end)
            selected = text.get_text_bounded(*rect).strip()
            return selected, (rect,) if selected else ()
        low, high = sorted((first, last))
        count = high - low + 1
        selected = text.get_text_range(low, count).strip()
        return selected, _text_rects(text, low, count) if selected else ()


def find_rects(path: Path, page_index: int, query: str) -> list[tuple[Rect, ...]]:
    if not query.strip():
        return []
    with document(path) as pdf, closing(pdf[page_index]) as page, closing(page.get_textpage()) as text:
        search = text.search(query)
        try:
            matches = []
            while len(matches) < 1000 and (match := search.get_next()) is not None:
                matches.append(_text_rects(text, *match))
            return matches
        finally:
            search.close()
