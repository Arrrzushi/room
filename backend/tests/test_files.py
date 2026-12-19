import io
from pathlib import Path

import pytest
from conftest import make_pdf
from docx import Document
from pypdf import PdfReader, PdfWriter

from room_rag.engine import chunk_text
from room_rag.files import CannotRead, read_file


def test_pdf_keeps_page_numbers():
    text = read_file("a.pdf", make_pdf("The rent is eleven thousand rupees.", "The deposit is returned in thirty days."))
    assert "Page 1: The rent is eleven" in text and "Page 2: The deposit" in text


def test_pdf_that_only_has_an_owner_password_opens():
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf("The rent is eleven thousand rupees."))))
    writer.encrypt(user_password="", owner_password="secret", algorithm="AES-256")
    out = io.BytesIO()
    writer.write(out)
    assert "eleven thousand" in read_file("a.pdf", out.getvalue())


def test_word_files_old_and_new():
    doc = Document()
    doc.add_paragraph("The rent is eleven thousand rupees.")
    table = doc.add_table(1, 2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Deposit", "Two months"
    out = io.BytesIO()
    doc.save(out)
    assert "eleven thousand rupees. Deposit | Two months" in read_file("a.docx", out.getvalue())
    old = read_file("old.DOC", (Path(__file__).parent / "old-word.doc").read_bytes())
    assert old == "The flat rent is eleven thousand rupees. किराया समय पर दें। The “deposit” is returned within thirty days."


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_text_in_common_encodings(encoding):
    assert read_file("a.txt", "The café opens at nine every morning.".encode(encoding)) == "The café opens at nine every morning."


@pytest.mark.parametrize(
    ("name", "data", "says"),
    [
        ("photo.jpg", b"\xff\xd8\xff", "reads PDF, TXT, DOC and DOCX"),
        ("broken.pdf", b"%PDF-1.7 nothing here", "could not be opened"),
        ("broken.docx", b"not a zip", "could not be opened"),
        ("broken.doc", b"not a word file", "could not be opened"),
        ("scan.pdf", make_pdf("", "", ""), "scan"),
        ("empty.txt", b"", "almost no readable text"),
    ],
)
def test_says_why_a_file_cannot_be_read(name, data, says):
    with pytest.raises(CannotRead, match=says):
        read_file(name, data)


def test_joined_letters_are_taken_apart():
    assert read_file("a.txt", "The ﬂat is on the ﬁrst ﬂoor of the oﬃce.".encode()) == "The flat is on the first floor of the office."


def test_chunks_lose_nothing():
    text = " ".join(f"word{i}" for i in range(3000)) + " " + "x" * 5000 + " end"
    chunks = chunk_text(text)
    assert max(map(len, chunks)) <= 2000
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")
