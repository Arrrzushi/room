"""Where documents live between requests.

Every read and write names the owner, a hash of the visitor's random session id,
so one visitor can never reach another visitor's documents. Documents stop being
readable the moment they expire and are erased at the next cleanup.

PostgresStore and CloudflareStore, in cloudflare.py, are for anything that runs online.
MemoryStore is for development: it forgets everything when the process stops.
"""

from __future__ import annotations

import math
import re
import threading
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

import psycopg
from psycopg.rows import namedtuple_row

from .ai import DIMENSIONS

# Common words and parts of words. Nothing is learned about a passage from them.
STOP_WORDS = set(
    "the a an and or but in on at to for of with by is are was were be been have has had do does did will would could should may might can "
    "this that these those what when where why how who which from about into it its as if than then there their they them he she his her you your "
    "we our me my i not no so any all some please tell give show find explain say says document documents file pdf".split()
)
MAX_TERMS = 12


class StoreDown(Exception):
    """The database cannot be reached."""


class TooManyDocuments(Exception):
    """This visitor already has as many documents as they may keep."""


class Document(NamedTuple):
    id: str
    name: str
    size: int
    expires_at: datetime


class Limit(NamedTuple):
    """No more than `most` uses of `bucket` before `resets`. `name` says which limit it is."""

    name: str
    bucket: str
    most: int
    resets: datetime


def terms(question: str) -> list[str]:
    """The words worth looking for, shortened so that "payments" also finds "payment"."""
    found = []
    for word in re.split(r"[\s!-/:-@\[-`{-~।“”‘’…]+", question.lower()):
        if len(word) < 2 or word in STOP_WORDS:
            continue
        short = re.sub(r"(?:ing|ed|es|s)$", "", word) if len(word) > 4 else word
        if short not in found:
            found.append(short)
    return found[:MAX_TERMS]


def merge(rankings: list[list[int]], count: int) -> list[int]:
    """Puts several rankings together. A passage that is high in more than one comes first."""
    scores: Counter[int] = Counter()
    for ranking in rankings:
        for place, item in enumerate(ranking):
            scores[item] += 1 / (60 + place)
    return [item for item, _ in scores.most_common(count)]


def pick(documents: list[tuple[str, list[str], list | None]], words: list[str], vector: list[float] | None, count: int) -> list[tuple[str, str]]:
    """The best passages out of (name, pieces, vectors or None), by words and by meaning together."""
    passages, by_word, by_meaning = [], Counter(), {}
    for name, chunks, vectors in documents:
        for i, text in enumerate(chunks):
            if vector and vectors:
                by_meaning[len(passages)] = sum(a * b for a, b in zip(vectors[i], vector, strict=True))
            passages.append((name, text))
    for word in words:
        hits = [i for i, (_, text) in enumerate(passages) if word in text.lower()]
        for i in hits:
            by_word[i] += math.log(1 + len(passages) / len(hits))
    rankings = [[i for i, _ in by_word.most_common(count)], sorted(by_meaning, key=by_meaning.get, reverse=True)[:count]]
    return [passages[i] for i in merge(rankings, count)] or passages[:count]


class MemoryStore:
    kind = "memory"

    def __init__(self, max_documents: int, keep: timedelta):
        self.max_documents = max_documents
        self.keep = keep
        self._lock = threading.Lock()
        self._documents: dict[str, list[tuple[Document, list[str], list[list[float]] | None, str | None]]] = {}
        self._uses: dict[str, tuple[int, datetime]] = {}

    def _mine(self, owner: str) -> list:
        now = datetime.now(UTC)
        return [d for d in self._documents.get(owner, []) if d[0].expires_at > now]

    def add(self, owner: str, name: str, size: int, chunks: list[str], vectors: list[list[float]] | None, model: str | None) -> Document:
        with self._lock:
            mine = self._mine(owner)
            if len(mine) >= self.max_documents:
                raise TooManyDocuments
            doc = Document(str(uuid.uuid4()), name, size, datetime.now(UTC) + self.keep)
            self._documents[owner] = [*mine, (doc, chunks, vectors, model)]
            return doc

    def documents(self, owner: str) -> list[Document]:
        with self._lock:
            return [d[0] for d in self._mine(owner)]

    def remove(self, owner: str, document: str) -> bool:
        with self._lock:
            mine = self._mine(owner)
            self._documents[owner] = [d for d in mine if d[0].id != document]
            return len(self._documents[owner]) < len(mine)

    def everything(self, owner: str, most: int) -> list[tuple[str, str]] | None:
        with self._lock:
            found = [(doc.name, text) for doc, chunks, _, _ in self._mine(owner) for text in chunks]
        return found if sum(len(text) for _, text in found) <= most else None

    def search(self, owner: str, words: list[str], vector: list[float] | None, model: str | None, count: int) -> list[tuple[str, str]]:
        with self._lock:
            mine = self._mine(owner)
        return pick([(doc.name, chunks, vectors if made_by == model else None) for doc, chunks, vectors, made_by in mine], words, vector, count)

    def use(self, limits: list[Limit]) -> Limit | None:
        """Counts one use against every limit. Returns the first one that is full, and then counts nothing."""
        with self._lock:
            now = datetime.now(UTC)
            self._uses = {b: u for b, u in self._uses.items() if u[1] > now}
            for limit in limits:
                if self._uses.get(limit.bucket, (0, now))[0] >= limit.most:
                    return limit
            for limit in limits:
                self._uses[limit.bucket] = (self._uses.get(limit.bucket, (0, now))[0] + 1, limit.resets)
            return None

    def erase_expired(self) -> int:
        with self._lock:
            before = sum(len(d) for d in self._documents.values())
            self._documents = {owner: left for owner in self._documents if (left := self._mine(owner))}
            return before - sum(len(d) for d in self._documents.values())


SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS nexus_documents (
    id uuid PRIMARY KEY,
    owner text NOT NULL,
    name text NOT NULL,
    size integer NOT NULL,
    model text,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS nexus_documents_owner ON nexus_documents (owner);
CREATE INDEX IF NOT EXISTS nexus_documents_expires ON nexus_documents (expires_at);
CREATE TABLE IF NOT EXISTS nexus_chunks (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document uuid NOT NULL REFERENCES nexus_documents ON DELETE CASCADE,
    content text NOT NULL,
    embedding vector({DIMENSIONS})
);
CREATE INDEX IF NOT EXISTS nexus_chunks_document ON nexus_chunks (document);
CREATE TABLE IF NOT EXISTS nexus_uses (
    bucket text PRIMARY KEY,
    uses integer NOT NULL,
    resets_at timestamptz NOT NULL
);
"""

MINE = "FROM nexus_chunks c JOIN nexus_documents d ON d.id = c.document WHERE d.owner = %(owner)s AND d.expires_at > now()"


class PostgresStore:
    kind = "postgres"

    def __init__(self, url: str, max_documents: int, keep: timedelta):
        self.url = url
        self.max_documents = max_documents
        self.keep = keep
        self._ready = False

    def _open(self) -> psycopg.Connection:
        # One short connection for each piece of work: an instance can be frozen between requests, which breaks connections that are kept.
        # Prepared statements are off because Neon's pooler may hand each transaction to a different server.
        try:
            db = psycopg.connect(self.url, connect_timeout=10, prepare_threshold=None, row_factory=namedtuple_row)
            if not self._ready:
                with db.transaction():
                    db.execute("SELECT pg_advisory_xact_lock(hashtext('nexus schema'))")
                    db.execute(SCHEMA)
                db.commit()
                self._ready = True
            return db
        except psycopg.OperationalError as e:
            raise StoreDown from e

    def _run(self, work):
        try:
            with self._open() as db:
                return work(db)
        except psycopg.OperationalError as e:
            raise StoreDown from e

    def add(self, owner: str, name: str, size: int, chunks: list[str], vectors: list[list[float]] | None, model: str | None) -> Document:
        doc = Document(str(uuid.uuid4()), name, size, datetime.now(UTC) + self.keep)
        written = [_vector(v) for v in vectors] if vectors else [None] * len(chunks)

        def work(db: psycopg.Connection) -> Document:
            db.execute("DELETE FROM nexus_documents WHERE expires_at <= now()")
            # Two uploads at the same moment wait for each other here, so neither can slip past the limit.
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (owner,))
            if db.execute("SELECT count(*) AS n FROM nexus_documents WHERE owner = %s", (owner,)).fetchone().n >= self.max_documents:
                raise TooManyDocuments
            db.execute(
                "INSERT INTO nexus_documents (id, owner, name, size, model, expires_at) VALUES (%s, %s, %s, %s, %s, %s)",
                (doc.id, owner, name, size, model if vectors else None, doc.expires_at),
            )
            db.execute(
                "INSERT INTO nexus_chunks (document, content, embedding) "
                "SELECT %s, t.content, t.embedding::vector FROM unnest(%s::text[], %s::text[]) WITH ORDINALITY AS t(content, embedding, place) ORDER BY t.place",
                (doc.id, chunks, written),
            )
            return doc

        return self._run(work)

    def documents(self, owner: str) -> list[Document]:
        rows = self._run(
            lambda db: db.execute(
                "SELECT id::text, name, size, expires_at FROM nexus_documents WHERE owner = %s AND expires_at > now() ORDER BY created_at", (owner,)
            ).fetchall()
        )
        return [Document(*r) for r in rows]

    def remove(self, owner: str, document: str) -> bool:
        return self._run(lambda db: db.execute("DELETE FROM nexus_documents WHERE owner = %s AND id = %s", (owner, document)).rowcount > 0)

    def everything(self, owner: str, most: int) -> list[tuple[str, str]] | None:
        def work(db: psycopg.Connection) -> list[tuple[str, str]] | None:
            if db.execute(f"SELECT coalesce(sum(length(c.content)), 0) AS n {MINE}", {"owner": owner}).fetchone().n > most:
                return None
            return [(r.name, r.content) for r in db.execute(f"SELECT d.name, c.content {MINE} ORDER BY d.created_at, c.id", {"owner": owner})]

        return self._run(work)

    def search(self, owner: str, words: list[str], vector: list[float] | None, model: str | None, count: int) -> list[tuple[str, str]]:
        given = {"owner": owner, "words": words, "model": model, "count": count, "vector": _vector(vector) if vector else None}

        def work(db: psycopg.Connection) -> list[tuple[str, str]]:
            rankings = []
            if words:
                rows = db.execute(
                    f"""WITH mine AS (SELECT c.id, lower(c.content) AS content {MINE}),
                        hits AS (SELECT m.id, w.word FROM mine m JOIN unnest(%(words)s::text[]) AS w(word) ON strpos(m.content, w.word) > 0),
                        weights AS (SELECT word, ln(1 + (SELECT count(*) FROM mine)::float / count(*)) AS weight FROM hits GROUP BY word)
                        SELECT id FROM hits JOIN weights USING (word) GROUP BY id ORDER BY sum(weight) DESC, id LIMIT %(count)s""",
                    given,
                )
                rankings.append([r.id for r in rows])
            if vector:
                rows = db.execute(f"SELECT c.id {MINE} AND d.model = %(model)s ORDER BY c.embedding <=> %(vector)s::vector LIMIT %(count)s", given)
                rankings.append([r.id for r in rows])
            if best := merge(rankings, count):
                rows = db.execute(f"SELECT c.id, d.name, c.content {MINE} AND c.id = ANY(%(best)s)", {**given, "best": best}).fetchall()
                return [(r.name, r.content) for r in sorted(rows, key=lambda r: best.index(r.id))]
            return [(r.name, r.content) for r in db.execute(f"SELECT d.name, c.content {MINE} ORDER BY d.created_at, c.id LIMIT %(count)s", given)]

        return self._run(work)

    def use(self, limits: list[Limit]) -> Limit | None:
        """Counts one use against every limit. Returns the first one that is full, and then counts nothing."""

        def work(db: psycopg.Connection) -> Limit | None:
            for limit in limits:
                row = db.execute(
                    "INSERT INTO nexus_uses AS u (bucket, uses, resets_at) VALUES (%s, 1, %s) ON CONFLICT (bucket) DO UPDATE SET uses = u.uses + 1 RETURNING uses",
                    (limit.bucket, limit.resets),
                ).fetchone()
                if row.uses > limit.most:
                    db.rollback()
                    return limit
            return None

        return self._run(work)

    def erase_expired(self) -> int:
        def work(db: psycopg.Connection) -> int:
            db.execute("DELETE FROM nexus_uses WHERE resets_at <= now()")
            return db.execute("DELETE FROM nexus_documents WHERE expires_at <= now()").rowcount

        return self._run(work)


def _vector(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"
