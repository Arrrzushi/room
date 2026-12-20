"""Nexus's RAG (Retrieval-Augmented Generation) engine: takes documents in, finds passages, gets answers."""

from __future__ import annotations

from .ai import AI
from .cloudflare import CloudflareStore
from .files import CannotRead, read_file
from .store import Document, MemoryStore, PostgresStore, terms

CHUNK_SIZE = 2000
TOP_K_CHUNKS = 8
MAX_CHARS = 600_000  # About 200 full pages.
SMALL_ENOUGH = 24_000  # Up to this length the AI reads everything, so nothing can be missed.
MAX_EMBEDDED_CHUNKS = 80  # Longer documents are searched by words, to keep the free embedding allowance for everybody.
LANGUAGES = {"en": "English", "hi": "Hindi"}


class RoomRAG:
    def __init__(self, store: MemoryStore | PostgresStore | CloudflareStore, ai: AI | None):
        self.store = store
        self.ai = ai

    def process_document(self, owner: str, name: str, data: bytes) -> Document:
        text = read_file(name, data)
        if len(text) > MAX_CHARS:
            raise CannotRead("This document is too long. Nexus reads up to about 200 full pages of text at a time.")
        chunks = chunk_text(text)
        vectors = self.ai.embed(chunks) if self.ai and len(chunks) <= MAX_EMBEDDED_CHUNKS else None
        return self.store.add(owner, name, len(data), chunks, vectors, self.ai.embed_model if self.ai else None)

    def find(self, owner: str, question: str) -> list[tuple[str, str]]:
        """The passages to answer from, each with the name of its document. Empty when the visitor has no documents."""
        passages = self.store.everything(owner, SMALL_ENOUGH)
        if passages is None:
            vectors = self.ai.embed([question], question=True) if self.ai else None
            passages = self.store.search(owner, terms(question), vectors[0] if vectors else None, self.ai.embed_model if self.ai else None, TOP_K_CHUNKS)
        return passages


def chunk_text(text: str, size: int = CHUNK_SIZE) -> list[str]:
    """Splits text between words into pieces of at most `size` characters."""
    chunks, current, length = [], [], 0
    for word in text.split():
        while len(word) > size:  # A run of text with no spaces at all.
            chunks += [" ".join(current)] if current else []
            chunks.append(word[:size])
            word, current, length = word[size:], [], 0
        if current and length + len(word) > size:
            chunks.append(" ".join(current))
            current, length = [], 0
        if word:
            current.append(word)
            length += len(word) + 1
    return chunks + [" ".join(current)] if current else chunks
