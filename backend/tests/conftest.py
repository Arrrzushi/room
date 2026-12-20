"""A stand-in for the AI service, and both kinds of storage. No test talks to a real AI."""

import base64
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
import zlib
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

import main
from room_rag import AI, CloudflareStore, MemoryStore, PostgresStore, RoomRAG
from room_rag.store import Limit

ALICE = {"X-Nexus-Session": "a" * 36}
BOB = {"X-Nexus-Session": "b" * 36}


def fake_vector(text: str) -> list[float]:
    """Texts that share words get vectors that are close together."""
    v = [0.0] * 3072
    for word in re.findall(r"\w+", text.lower()):
        v[zlib.crc32(word.encode()) % 700] += 1
    length = math.sqrt(sum(x * x for x in v)) or 1
    return [x / length for x in v]


@pytest.fixture
def ai(monkeypatch):
    """Answers like the Gemini service does. `seen` keeps what it was asked, `fail` maps a path to an error status."""
    it = SimpleNamespace(seen=[], fail={}, say="It is eleven thousand rupees.", finish="stop")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            kind = "embeddings" if self.path.endswith("/embeddings") else "chat"
            it.seen.append((kind, body))
            status = it.fail.get(kind, 200)
            if status != 200:
                said = {"error": {"message": it.fail.get("message", "no"), "code": status}}
            elif kind == "embeddings":
                said = {"object": "list", "model": body["model"], "data": [{"object": "embedding", "index": i, "embedding": fake_vector(t)} for i, t in enumerate(body["input"])]}
            else:
                choice = {"index": 0, "finish_reason": it.finish, "message": {"role": "assistant", "content": it.say}}
                said = {"id": "c", "object": "chat.completion", "created": 1, "model": body["model"], "choices": [choice]}
            out = json.dumps(said).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("CLOUDFLARE_URL", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_EMBED_MODEL", "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_EMBED_MODEL"):
        monkeypatch.delenv(name, raising=False)
    it.url = f"http://127.0.0.1:{server.server_port}/v1beta/openai/"
    monkeypatch.setenv("GEMINI_BASE_URL", it.url)
    monkeypatch.setenv("GEMINI_API_KEY", "stand-in")
    yield it
    server.shutdown()
    server.server_close()


CLAIMS = {"iss": "http://127.0.0.1:8799", "aud": "nexus-test", "sub": "nexus-test"}


@pytest.fixture(scope="session")
def sign():
    """Stands in for Vercel: publishes a public key on port 8799 and signs tokens with the private one."""
    private = rsa.generate_private_key(65537, 2048)
    numbers = private.public_key().public_numbers()
    part = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    kid = str(uuid.uuid4())
    jwks = {"keys": [{"kty": "RSA", "kid": kid, "e": "AQAB", "n": part(numbers.n.to_bytes(256, "big"))}]}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(jwks).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 8799), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def make(key=private, alg="RS256", **claims) -> str:
        body = {**CLAIMS, "exp": time.time() + 600, "nbf": time.time() - 5, **claims}
        text = f"{part(json.dumps({'alg': alg, 'kid': kid}).encode())}.{part(json.dumps(body).encode())}"
        return f"{text}.{part(key.sign(text.encode(), padding.PKCS1v15(), hashes.SHA256()))}"

    yield make
    server.shutdown()
    server.server_close()


@pytest.fixture
def cloudflare(sign, monkeypatch):
    url = os.getenv("TEST_CLOUDFLARE_URL")
    if not url:
        pytest.skip("set TEST_CLOUDFLARE_URL to a Worker started the way docs/how-it-works.md says")
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", sign())
    s = CloudflareStore(url, 5, timedelta(hours=24))
    for who in (ALICE, BOB):
        owner = hashlib.sha256(who["X-Nexus-Session"].encode()).hexdigest()
        for doc in s.documents(owner):
            s.remove(owner, doc.id)
    # The Worker has no way to clear its counters, so each test counts as a visitor of its own.
    fresh = str(uuid.uuid4())
    monkeypatch.setattr(main, "Limit", lambda name, bucket, most, resets: Limit(name, fresh + bucket, most, resets))
    return s


@pytest.fixture(params=["memory", "postgres", "cloudflare"])
def store(request):
    keep = timedelta(hours=24)
    if request.param == "memory":
        return MemoryStore(5, keep)
    if request.param == "cloudflare":
        return request.getfixturevalue("cloudflare")
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to a Postgres with pgvector, and nothing in it you care about")
    s = PostgresStore(url, 5, keep)
    s._run(lambda db: db.execute("TRUNCATE nexus_documents, nexus_chunks, nexus_uses"))
    return s


@pytest.fixture
def client(store, ai, monkeypatch):
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "engine", RoomRAG(store, AI.from_env()))
    monkeypatch.setattr(main, "LIMITS", {k: dict.fromkeys(v, 1000) for k, v in main.LIMITS.items()})
    return TestClient(main.app, raise_server_exceptions=False)


def make_pdf(*pages: str) -> bytes:
    """A small real PDF with one line of text on each page."""
    count = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {count} >>", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 40 700 Td ({text}) Tj ET" if text else ""
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents {5 + 2 * i} 0 R /Resources << /Font << /F1 3 0 R >> >> >>")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, places = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        places.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode()
    table = "".join(f"{p:010d} 00000 n \n" for p in places)
    return out + f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF".encode()
