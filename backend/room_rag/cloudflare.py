"""Documents kept in the small Cloudflare Worker in `cloudflare`, one private shelf for each visitor.

The Worker also runs the AI. No key is stored for it on either side. Vercel gives every request
to this server a short-lived signed token, and the Worker checks that signature.
"""

from __future__ import annotations

import base64
import uuid
from array import array
from datetime import UTC, datetime, timedelta

import httpx

from .signed import token
from .store import Document, Limit, StoreDown, TooManyDocuments, pick


class CloudflareStore:
    kind = "cloudflare"

    def __init__(self, url: str, max_documents: int, keep: timedelta):
        self.url = url.rstrip("/")
        self.max_documents = max_documents
        self.keep = keep

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            # A new connection each time, for the same reason as in PostgresStore.
            with httpx.Client(timeout=20, transport=httpx.HTTPTransport(retries=2)) as http:
                r = http.request(method, f"{self.url}{path}", json=body, headers={"Authorization": f"Bearer {token()}"})
            if r.status_code == 409:
                raise TooManyDocuments
            return r.raise_for_status().json()
        except (httpx.HTTPError, ValueError) as e:
            raise StoreDown from e

    def add(self, owner: str, name: str, size: int, chunks: list[str], vectors: list[list[float]] | None, model: str | None) -> Document:
        doc = Document(str(uuid.uuid4()), name, size, datetime.now(UTC) + self.keep)
        body = {"id": doc.id, "name": name, "size": size, "model": model if vectors else None, "expires": _ms(doc.expires_at), "most": self.max_documents}
        self._call("POST", f"/shelf/{owner}", {**body, "chunks": chunks, "vectors": [_pack(v) for v in vectors] if vectors else None})
        return doc

    def _mine(self, owner: str) -> list[dict]:
        return self._call("GET", f"/shelf/{owner}")["documents"]

    def _chunks(self, owner: str) -> list[dict]:
        return self._call("GET", f"/shelf/{owner}/chunks")["documents"]

    def documents(self, owner: str) -> list[Document]:
        return [Document(d["id"], d["name"], d["size"], datetime.fromtimestamp(d["expires"] / 1000, UTC)) for d in self._mine(owner)]

    def remove(self, owner: str, document: str) -> bool:
        return self._call("DELETE", f"/shelf/{owner}/documents/{document}")["removed"]

    def everything(self, owner: str, most: int) -> list[tuple[str, str]] | None:
        if sum(d["chars"] for d in self._mine(owner)) > most:
            return None
        return [(d["name"], c["content"]) for d in self._chunks(owner) for c in d["chunks"]]

    def search(self, owner: str, words: list[str], vector: list[float] | None, model: str | None, count: int) -> list[tuple[str, str]]:
        found = []
        for d in self._chunks(owner):
            vectors = [_unpack(c["vector"]) for c in d["chunks"]] if vector and d["model"] == model else None
            found.append((d["name"], [c["content"] for c in d["chunks"]], vectors))
        return pick(found, words, vector, count)

    def use(self, limits: list[Limit]) -> Limit | None:
        """Counts one use against every limit. Returns the first one that is full, and then counts nothing."""
        full = self._call("POST", "/uses", {"limits": [{"bucket": i.bucket, "most": i.most, "resets": _ms(i.resets)} for i in limits]})["full"]
        return None if full is None else limits[full]

    def erase_expired(self) -> int:
        """Nothing to do: each shelf wakes up and erases a document the moment its time is over."""
        return 0


def _ms(when: datetime) -> int:
    return int(when.timestamp() * 1000)


def _pack(v: list[float]) -> str:
    return base64.b64encode(array("f", v).tobytes()).decode()


def _unpack(s: str) -> array:
    return array("f", base64.b64decode(s))
