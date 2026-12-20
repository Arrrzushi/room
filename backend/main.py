"""NEXUS API. Nothing is kept in this process between requests, so any copy of it can answer any visitor."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import re
import traceback
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from room_rag import AI, AIError, CannotRead, CloudflareStore, MemoryStore, PostgresStore, RoomRAG, StoreDown, TooManyDocuments, signed_by_vercel
from room_rag.engine import LANGUAGES
from room_rag.store import Limit

log = logging.getLogger("nexus")


def number(name: str, usual: int) -> int:
    return int(os.getenv(name) or usual)


MAX_FILE = 4 * 1024 * 1024  # Vercel refuses a request over 4.5 MB before it gets here.
MAX_QUESTION = 1000
KEEP_HOURS = number("KEEP_HOURS", 24)
MAX_DOCUMENTS = number("MAX_DOCUMENTS", 5)
ONLINE = bool(os.getenv("VERCEL"))
ORIGINS = [o.strip().rstrip("/") for o in (os.getenv("CORS_ORIGINS") or "http://localhost:3000").split(",") if o.strip() not in ("", "*")]

# Uses allowed for each visitor and for all visitors together.
LIMITS = {
    "chat": {
        "visitor minute": number("CHATS_PER_VISITOR_MINUTE", 5),
        "visitor day": number("CHATS_PER_VISITOR_DAY", 40),
        "all minute": number("CHATS_PER_MINUTE", 10),
        "all day": number("CHATS_PER_DAY", 100),
    },
    "upload": {
        "visitor minute": number("UPLOADS_PER_VISITOR_MINUTE", 6),
        "visitor day": number("UPLOADS_PER_VISITOR_DAY", 20),
        "all minute": number("UPLOADS_PER_MINUTE", 12),
        "all day": number("UPLOADS_PER_DAY", 150),
    },
}
FULL = {
    "chat": {
        "visitor minute": "You are asking questions very quickly. Wait a minute and try again.",
        "visitor day": "You have asked as many questions as one visitor can in a day. Come back tomorrow.",
        "all minute": "Nexus is busy right now. Wait a minute and try again.",
        "all day": "Nexus has answered as many questions as it can today on its free allowance. Come back tomorrow.",
    },
    "upload": {
        "visitor minute": "You are uploading very quickly. Wait a minute and try again.",
        "visitor day": "You have uploaded as many documents as one visitor can in a day. Come back tomorrow.",
        "all minute": "Nexus is busy right now. Wait a minute and try again.",
        "all day": "Nexus has taken as many documents as it can today on its free allowance. Come back tomorrow.",
    },
}


def open_store() -> MemoryStore | PostgresStore | CloudflareStore | None:
    """Online there has to be a database: memory there is not shared and can be gone by the next request."""
    keep = timedelta(hours=KEEP_HOURS)
    if url := os.getenv("CLOUDFLARE_URL"):
        return CloudflareStore(url, MAX_DOCUMENTS, keep)
    if url := os.getenv("DATABASE_URL"):
        return PostgresStore(url, MAX_DOCUMENTS, keep)
    return None if ONLINE else MemoryStore(MAX_DOCUMENTS, keep)


store = open_store()
engine = RoomRAG(store, AI.from_env()) if store else None

app = FastAPI(
    title="NEXUS - Intelligent Document Analysis Platform",
    description="A sophisticated AI-powered document analysis and retrieval system for professionals",
    version="3.0.0",
)


@app.middleware("http")
async def plain_errors(request: Request, call_next):
    """Turns a crash into a plain message. Only the place it happened is logged, because the error itself may quote a document."""
    if ONLINE:  # Vercel writes this header itself.
        signed_by_vercel.set(request.headers.get("x-vercel-oidc-token", ""))
    try:
        return await call_next(request)
    except Exception as e:
        log.error("%s in %s\n%s", type(e).__name__, request.url.path, "".join(traceback.format_tb(e.__traceback__)[-4:]))
        return JSONResponse({"detail": "Something went wrong in Nexus. Try again in a minute."}, 500)


# Added last so that it is outermost, and the website can read error messages too.
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGINS,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-Nexus-Session"],
    max_age=3600,
)


@app.exception_handler(StoreDown)
async def store_down(_request: Request, e: StoreDown):
    log.error("database unreachable: %s", type(e.__cause__).__name__)
    return JSONResponse({"detail": "Nexus cannot reach its document storage right now. Try again in a minute."}, 503)


def rag() -> RoomRAG:
    if engine is None:
        raise HTTPException(503, "This site has no document storage set up yet, so it cannot keep or read documents.")
    return engine


def session_owner(x_nexus_session: Annotated[str, Header()] = "") -> str:
    """The session id is a secret between this visitor's browser and the server, so only its hash is stored."""
    if not re.fullmatch(r"[A-Za-z0-9-]{32,64}", x_nexus_session):
        raise HTTPException(400, "This page is out of date. Reload it and try again.")
    return hashlib.sha256(x_nexus_session.encode()).hexdigest()


RAG = Annotated[RoomRAG, Depends(rag)]
Owner = Annotated[str, Depends(session_owner)]


def visitor(request: Request) -> str:
    """A keyed hash of the address, good for counting and useless for anything else. A new session id does not reset it."""
    # Vercel writes this header itself and drops what a visitor sends. Anywhere else it could be made up.
    given = request.headers.get("x-vercel-forwarded-for") if ONLINE else None
    address = (given or (request.client.host if request.client else "")).split(",")[0].strip()
    try:
        ip = ipaddress.ip_address(address)
        address = str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)
    except ValueError:
        pass
    return hmac.new((os.getenv("DATABASE_URL") or "local").encode(), address.encode(), hashlib.sha256).hexdigest()[:32]


def count_one(kind: str, request: Request, rag: RoomRAG) -> None:
    now = datetime.now(UTC)
    minute = now.replace(second=0, microsecond=0)
    # Cloudflare's daily allowance starts again at midnight UTC, so ours does too.
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    windows = {"minute": (minute, minute + timedelta(minutes=1)), "day": (day, day + timedelta(days=1))}
    who = {"visitor": visitor(request), "all": "all"}
    limits = []
    for name, most in LIMITS[kind].items():
        whose, window = name.split()
        start, end = windows[window]
        limits.append(Limit(name, f"{kind}:{window}:{start:%Y%m%d%H%M}:{who[whose]}", most, end.astimezone(UTC)))
    if full := rag.store.use(limits):
        wait = max(1, int((full.resets - now).total_seconds()))
        raise HTTPException(429, FULL[kind][full.name], {"Retry-After": str(wait)})


class ChatRequest(BaseModel):
    message: str
    language: str = "en"
    use_voice: bool = False


class ChatResponse(BaseModel):
    response: str
    language: str
    voice_url: None = None
    notice: str | None = None


NO_VOICE = "Voice is not available in Nexus. Answers are text only."


@app.get("/")
def root() -> dict:
    return {"message": "Welcome to NEXUS - Where intelligence meets your documents"}


@app.get("/health")
def health_check() -> dict:
    ai = engine.ai if engine else AI.from_env()
    ready = engine is not None and ai is not None
    return {
        "status": "healthy" if ready else "not_ready",
        "message": "NEXUS is running smoothly!" if ready else "NEXUS is running, but it is missing a setting.",
        "services": {"storage": store.kind if store else "not_configured", "ai": ai.model if ai else "not_configured", "voice": "unavailable"},
        "host": "vercel" if ONLINE else "local",
    }


@app.get("/languages")
def get_supported_languages() -> dict:
    return {"answers": LANGUAGES, "voice": {}, "notice": NO_VOICE}


@app.post("/upload")
def upload_document(file: UploadFile, request: Request, owner: Owner, rag: RAG) -> dict:
    data = file.file.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise HTTPException(413, "This file is over 4 MB, which is the most Nexus can take.")
    if len(rag.store.documents(owner)) >= MAX_DOCUMENTS:
        raise HTTPException(409, f"You can keep {MAX_DOCUMENTS} documents at a time. Remove one and try again.")
    count_one("upload", request, rag)
    name = re.sub(r"[\x00-\x1f]", "", file.filename or "document")[:200]
    try:
        doc = rag.process_document(owner, name, data)
    except CannotRead as e:
        raise HTTPException(422, str(e)) from e
    except TooManyDocuments as e:
        raise HTTPException(409, f"You can keep {MAX_DOCUMENTS} documents at a time. Remove one and try again.") from e
    return {"message": "Document processed successfully!", "filename": doc.name, "id": doc.id, "expires_at": doc.expires_at}


@app.get("/documents")
def list_documents(owner: Owner, rag: RAG) -> dict:
    return {"documents": [d._asdict() for d in rag.store.documents(owner)]}


@app.delete("/documents/{document}")
def remove_document(document: uuid.UUID, owner: Owner, rag: RAG) -> dict:
    """Also fine when it is already gone, so that removing twice is not an error."""
    return {"removed": rag.store.remove(owner, str(document))}


@app.post("/chat", response_model=ChatResponse)
def chat_with_documents(body: ChatRequest, request: Request, owner: Owner, rag: RAG) -> ChatResponse:
    question = body.message.replace("\x00", "").strip()
    if not question:
        raise HTTPException(422, "Type a question first.")
    if len(question) > MAX_QUESTION:
        raise HTTPException(413, f"This question is too long. Keep it under {MAX_QUESTION} characters.")
    if body.language not in LANGUAGES:
        raise HTTPException(422, "Nexus answers in English or Hindi.")
    if not rag.store.documents(owner):
        raise HTTPException(409, f"I don't have any documents to work with. Please upload one first. Documents are deleted after {KEEP_HOURS} hours.")
    if rag.ai is None:
        raise HTTPException(503, "This site has no AI key set up yet, so it cannot answer questions. Your documents were kept.")
    count_one("chat", request, rag)
    try:
        answer = rag.ai.answer(question, rag.find(owner, question), LANGUAGES[body.language])
    except AIError as e:
        raise HTTPException(503, str(e)) from e
    return ChatResponse(response=answer, language=body.language, notice=NO_VOICE if body.use_voice else None)


@app.get("/cleanup")
def cleanup(rag: RAG) -> dict:
    """Called once a day by Vercel. Safe for anybody to call, because it only erases what has already expired."""
    rag.store.erase_expired()
    return {"ok": True}
