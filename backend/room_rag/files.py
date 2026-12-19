"""Text out of PDF, Word and text files. The bytes are read in memory and never written down."""

from __future__ import annotations

import io
import re
import struct
import time
from zipfile import BadZipFile, ZipFile

import olefile
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

MAX_PAGES = 500
MAX_SECONDS = 45
MAX_UNZIPPED = 100 * 1024 * 1024
# PDFs often hold "fl" as one joined character, and then a search for "flat" would miss it.
JOINED = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})


class CannotRead(Exception):
    """Carries a message that is safe to show."""


def read_file(name: str, data: bytes) -> str:
    """The text of a file, on one line, with page marks for a PDF."""
    kind = name.lower().rsplit(".", 1)[-1]
    if data.startswith(b"%PDF") or kind == "pdf":
        text = _pdf(data)
    elif kind == "docx":
        text = _docx(data)
    elif kind == "doc":
        text = _doc(data)
    elif kind == "txt":
        text = _txt(data)
    else:
        raise CannotRead("Nexus reads PDF, TXT, DOC and DOCX files. This is something else.")
    text = re.sub(r"\s+", " ", text.replace("\x00", "").translate(JOINED)).strip()
    if len(re.sub(r"Page \d+:|\W", "", text)) < 20:
        raise CannotRead("There is almost no readable text in this file. If it is a scan or a photo, Nexus cannot read it.")
    return text


def _pdf(data: bytes) -> str:
    started = time.monotonic()
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise CannotRead("This PDF has a password. Save a copy without one and upload that.")
        if len(reader.pages) > MAX_PAGES:
            raise CannotRead(f"This PDF has more than {MAX_PAGES} pages. Upload a shorter part of it.")
        pages = []
        for number, page in enumerate(reader.pages, 1):
            if time.monotonic() - started > MAX_SECONDS:
                raise CannotRead("This PDF took too long to read. Upload a shorter part of it.")
            if text := page.extract_text().strip():
                pages.append(f"Page {number}: {text}")
        return "\n\n".join(pages)
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError) as e:
        raise CannotRead("This PDF could not be opened. It may be damaged.") from e


def _docx(data: bytes) -> str:
    try:
        with ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
                raise CannotRead("This Word file is too large to read.")
        doc = Document(io.BytesIO(data))
        lines = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            lines += [" | ".join(cell.text for cell in row.cells) for row in table.rows]
        return "\n".join(lines)
    except (BadZipFile, PackageNotFoundError, KeyError, ValueError) as e:
        raise CannotRead("This Word file could not be opened. It may be damaged.") from e


def _doc(data: bytes) -> str:
    """The main text of a Word 97 to 2003 file, followed through its piece table."""
    damaged = "This DOC file could not be opened. Save it as DOCX or PDF and upload that."
    try:
        with olefile.OleFileIO(io.BytesIO(data)) as ole:
            main = ole.openstream("WordDocument").read()
            magic, flags = struct.unpack_from("<H8xH", main, 0)
            if magic != 0xA5EC:
                raise CannotRead(damaged)
            if flags & 0x0100:
                raise CannotRead("This DOC file has a password. Save a copy without one and upload that.")
            table = ole.openstream("1Table" if flags & 0x0200 else "0Table").read()
        length = struct.unpack_from("<I", main, 0x4C)[0]
        start, size = struct.unpack_from("<II", main, 0x01A2)
        pieces = table[start : start + size]
        at = 0
        while pieces[at] == 1:  # Formatting runs come first, each with its own length.
            at += 3 + struct.unpack_from("<H", pieces, at + 1)[0]
        if pieces[at] != 2:
            raise CannotRead(damaged)
        count = (struct.unpack_from("<I", pieces, at + 1)[0] - 4) // 12
        at += 5
        ends = struct.unpack_from(f"<{count + 1}I", pieces, at)
        at += 4 * (count + 1)
        out = []
        for i in range(count):
            chars = min(ends[i + 1], length) - ends[i]
            if chars <= 0:
                break
            place = struct.unpack_from("<I", pieces, at + 8 * i + 2)[0]
            if place & 0x40000000:
                first = (place & 0x3FFFFFFF) // 2
                out.append(main[first : first + chars].decode("cp1252", "replace"))
            else:
                out.append(main[place : place + 2 * chars].decode("utf-16-le", "replace"))
    except (OSError, struct.error, IndexError) as e:
        raise CannotRead(damaged) from e
    text = re.sub(r"\x13[^\x13\x14\x15]*\x14?|\x15", "", "".join(out))  # Field codes, such as the address behind a link.
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "\n", text)


def _txt(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")
