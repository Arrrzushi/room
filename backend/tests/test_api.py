import hashlib
import time
from datetime import timedelta

import httpx
import pytest
from conftest import ALICE, BOB, make_pdf
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import main
from room_rag import AI, MemoryStore, PostgresStore, RoomRAG, signed_by_vercel

LEASE = make_pdf("The monthly rent is eleven thousand rupees.", "The deposit is returned within thirty days.")


def upload(client, who=ALICE, name="lease.pdf", data=LEASE):
    return client.post("/upload", files={"file": (name, data)}, headers=who)


def ask(client, question="How much is the rent?", who=ALICE, **more):
    return client.post("/chat", json={"message": question, **more}, headers=who)


def sent(ai):
    """The last thing the AI was asked."""
    return [body for kind, body in ai.seen if kind == "chat"][-1]


def long_document(pages=40):
    filler = "Ordinary words about the garden and the weather, repeated to fill the page. " * 25
    parts = [f"{filler} Topic {i}." for i in range(pages)]
    parts[27] = filler + " The zebra crossing was painted by Mehul in 1987."
    return "\n".join(parts).encode()


def test_upload_then_ask(client, ai):
    r = upload(client)
    assert r.status_code == 200 and r.json()["filename"] == "lease.pdf"
    r = ask(client)
    assert r.json()["response"] == "It is eleven thousand rupees."
    message = sent(ai)["messages"][1]["content"]
    assert "How much is the rent?" in message and "Page 1: The monthly rent is eleven thousand rupees." in message and "from lease.pdf" in message
    assert sent(ai)["model"] == "gemini-3.5-flash-lite"


def test_a_second_visitor_sees_nothing(client, ai):
    doc = upload(client).json()["id"]
    assert client.get("/documents", headers=BOB).json() == {"documents": []}
    assert ask(client, who=BOB).status_code == 409
    assert client.delete(f"/documents/{doc}", headers=BOB).json() == {"removed": False}
    upload(client, BOB, "garden.txt", b"Tomatoes want six hours of sun every day.")
    ask(client, who=BOB)
    assert "Tomatoes" in str(sent(ai)) and "eleven thousand" not in str(sent(ai))
    assert [d["name"] for d in client.get("/documents", headers=ALICE).json()["documents"]] == ["lease.pdf"]


def test_no_session_means_no_access(client):
    for headers in ({}, {"X-Nexus-Session": "short"}, {"X-Nexus-Session": "'; drop table nexus_documents; --xxxxxxxx"}):
        assert client.get("/documents", headers=headers).status_code == 400
        assert ask(client, who=headers).status_code == 400


def test_a_new_server_process_still_has_the_document(client, store, ai, monkeypatch):
    if store.kind == "memory":
        pytest.skip("memory is for development and is meant to forget")
    upload(client)
    fresh = type(store)(store.url, 5, timedelta(hours=24))
    monkeypatch.setattr(main, "engine", RoomRAG(fresh, AI.from_env()))
    assert ask(TestClient(main.app)).status_code == 200
    assert "eleven thousand" in str(sent(ai))


@pytest.mark.parametrize("embeddings", ["work", "fail"])
def test_finds_the_right_passage_in_a_long_document(client, ai, embeddings):
    if embeddings == "fail":
        ai.fail["embeddings"] = 429
    assert upload(client, name="long.txt", data=long_document()).status_code == 200
    ask(client, "Who painted the zebra crossing?")
    message = sent(ai)["messages"][1]["content"]
    assert "Mehul in 1987" in message.split("Context 2")[0]
    assert len(message) < 20_000


def test_hindi_words_are_searched_whole(client, ai):
    ai.fail["embeddings"] = 500
    upload(client, name="hi.txt", data=("यह सामान्य वाक्य है। " * 2000 + "बिजली का बिल किरायेदार देगा। " + "यह सामान्य वाक्य है। " * 2000).encode())
    ask(client, "बिजली का बिल कौन देगा?", language="hi")
    assert "बिजली का बिल किरायेदार" in sent(ai)["messages"][1]["content"].split("Context 2")[0]
    assert "Answer in Hindi." in sent(ai)["messages"][0]["content"]


def test_a_question_with_no_matching_words_still_gets_passages(client, ai):
    ai.fail["embeddings"] = 500
    upload(client, name="long.txt", data=long_document())
    assert ask(client, "What is this about?").status_code == 200
    assert "Context 8" in sent(ai)["messages"][1]["content"]


def test_remove_really_removes(client):
    doc = upload(client).json()["id"]
    assert client.delete(f"/documents/{doc}", headers=ALICE).json() == {"removed": True}
    assert client.get("/documents", headers=ALICE).json() == {"documents": []}
    assert ask(client).status_code == 409


def test_old_documents_are_gone(client, store):
    store.keep = timedelta(seconds=-1)
    upload(client)
    assert client.get("/documents", headers=ALICE).json() == {"documents": []}
    assert ask(client).status_code == 409
    if store.kind == "cloudflare":
        owner = hashlib.sha256(ALICE["X-Nexus-Session"].encode()).hexdigest()
        assert store._chunks(owner) == []
        return  # Each shelf erases by itself.
    assert store.erase_expired() == 1
    if store.kind == "postgres":
        assert store._run(lambda db: db.execute("SELECT count(*) AS n FROM nexus_chunks").fetchone().n) == 0


def test_caps(client):
    for i in range(5):
        assert upload(client, name=f"{i}.pdf").status_code == 200
    r = upload(client)
    assert r.status_code == 409 and "5 documents at a time" in r.json()["detail"]
    r = upload(client, BOB, "big.txt", b"a" * (main.MAX_FILE + 1))
    assert r.status_code == 413 and "4 MB" in r.json()["detail"]
    r = upload(client, BOB, "long.txt", b"word " * 200_000)
    assert r.status_code == 422 and "too long" in r.json()["detail"]
    assert ask(client, "x" * 1001).status_code == 413
    assert ask(client, "  ").status_code == 422
    assert ask(client, language="fr").status_code == 422


@pytest.mark.parametrize(("limit", "says"), [("visitor minute", "very quickly"), ("visitor day", "one visitor"), ("all minute", "busy"), ("all day", "free allowance")])
def test_question_limits(client, monkeypatch, limit, says):
    upload(client)
    main.LIMITS["chat"][limit] = 2
    assert [ask(client).status_code for _ in range(3)] == [200, 200, 429]
    r = ask(client)
    assert says in r.json()["detail"] and int(r.headers["retry-after"]) >= 1


def test_a_new_session_does_not_reset_the_visitor_limit(client):
    main.LIMITS["upload"]["visitor day"] = 1
    assert upload(client, ALICE).status_code == 200
    assert upload(client, BOB).status_code == 429


def test_refused_requests_do_not_use_up_the_shared_limit(client, store):
    upload(client)
    main.LIMITS["chat"] |= {"visitor day": 1, "all day": 3}
    assert [ask(client).status_code for _ in range(6)] == [200] + [429] * 5
    main.LIMITS["chat"]["visitor day"] = 1000
    assert [ask(client).status_code for _ in range(3)] == [200, 200, 429]


@pytest.mark.parametrize(
    ("status", "message", "says"),
    [
        (429, "quota", "allowance is used up"),
        (400, "API key not valid. Please pass a valid API key.", "did not accept this site's key"),
        (403, "no", "did not accept this site's key"),
        (404, "no such model", "model this site is set to use"),
        (500, "oops", "not responding"),
    ],
)
def test_ai_trouble_is_explained(client, ai, status, message, says):
    upload(client)
    ai.fail |= {"chat": status, "message": message}
    r = ask(client)
    assert r.status_code == 503 and says in r.json()["detail"]


def test_an_empty_or_cut_answer_is_not_passed_off_as_complete(client, ai):
    upload(client)
    ai.finish = "length"
    assert "cut short" in ask(client).json()["response"]
    ai.say = ""
    assert ask(client).status_code == 503


def test_markdown_marks_do_not_reach_the_page(client, ai):
    upload(client)
    ai.say = "## Costs\n\n\n*   **Rent:** 11,000 (page 1)\n- 2 * 3 = 6 and 2**3 is 8\nSee page 6. Then page 7."
    assert ask(client).json()["response"] == "Costs\n\n• Rent: 11,000 (page 1)\n• 2 * 3 = 6 and 2**3 is 8\nSee page 6. Then page 7."


def test_no_key(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setattr(main.engine, "ai", AI.from_env())
    assert upload(client).status_code == 200
    r = ask(client)
    assert r.status_code == 503 and "no AI key" in r.json()["detail"]
    assert client.get("/health").json()["status"] == "not_ready"


def test_openai_still_works_as_a_choice(client, ai, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setenv("OPENAI_API_KEY", "stand-in")
    monkeypatch.setenv("OPENAI_BASE_URL", ai.url)
    main.engine.ai = AI.from_env()
    upload(client)
    assert ask(client).status_code == 200
    assert sent(ai)["model"] == "gpt-4o-mini"


def test_voice_is_not_faked(client):
    upload(client)
    r = ask(client, use_voice=True).json()
    assert r["voice_url"] is None and "not available" in r["notice"]


def test_no_database_is_explained(monkeypatch):
    monkeypatch.setattr(main, "engine", None)
    r = upload(TestClient(main.app))
    assert r.status_code == 503 and "no document storage" in r.json()["detail"]


def test_a_dead_database_is_explained(client, monkeypatch):
    monkeypatch.setattr(main.engine, "store", PostgresStore("postgresql://x:y@127.0.0.1:1/z", 5, timedelta(hours=1)))
    r = upload(client)
    assert r.status_code == 503 and "cannot reach its document storage" in r.json()["detail"]


def test_the_worker_lets_in_only_the_live_server(cloudflare, sign):
    def knock(token, path="/shelf/" + "a" * 64):
        return httpx.get(cloudflare.url + path, headers={"Authorization": f"Bearer {token}"} if token else {}).status_code

    good = sign()
    head, body, signature = good.split(".")
    assert knock(good) == 200
    bad = {
        "nothing": None,
        "nonsense": "a.b.c",
        "another key": sign(key=rsa.generate_private_key(65537, 2048)),
        "another project": sign(sub="owner:someone:project:other:environment:production"),
        "a preview": sign(sub="nexus-test:preview"),
        "another audience": sign(aud="else"),
        "another issuer": sign(iss="https://oidc.vercel.com/someone"),
        "too old": sign(exp=time.time() - 60),
        "no end": sign(exp=None),
        "not yet": sign(nbf=time.time() + 600),
        "no algorithm": sign(alg="none"),
        "no signature": f"{head}.{body}.",
        "changed": f"{head}.{sign(extra=1).split('.')[1]}.{signature}",
    }
    assert {why: knock(t) for why, t in bad.items()} == dict.fromkeys(bad, 401)
    for path in ("/uses", "/ai/chat/completions", "/ai/embeddings"):
        assert httpx.post(cloudflare.url + path, json={}).status_code == 401


def test_the_token_comes_from_vercel_and_goes_only_to_the_worker(client, monkeypatch):
    seen = []
    monkeypatch.setattr(main.engine.store, "documents", lambda _: seen.append(signed_by_vercel.get()) or [])
    sent = {**ALICE, "x-vercel-oidc-token": "signed"}
    client.get("/documents", headers=sent)
    monkeypatch.setattr(main, "ONLINE", True)
    client.get("/documents", headers=sent)
    client.get("/documents", headers=ALICE)
    assert seen == ["", "signed", ""]


def test_online_without_a_database_does_not_pretend(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("CLOUDFLARE_URL", raising=False)
    monkeypatch.setattr(main, "ONLINE", True)
    assert main.open_store() is None
    monkeypatch.setattr(main, "ONLINE", False)
    assert isinstance(main.open_store(), MemoryStore)


def test_logs_never_hold_document_text(client, ai, caplog, capfd):
    secret = "The vault code is marmalade seventeen."
    upload(client, name="secret.txt", data=secret.encode())
    ai.fail |= {"chat": 400, "message": f"could not handle: {secret}"}
    ask(client, "What is the marmalade code?")
    main.engine.find = lambda *_: 1 / 0 if secret else None
    r = ask(client, "What is the marmalade code?")
    assert r.status_code == 500 and "Something went wrong" in r.json()["detail"]
    out = capfd.readouterr()
    assert "ZeroDivisionError" in caplog.text
    assert "marmalade" not in caplog.text + out.out + out.err


def test_only_the_website_may_call(client):
    ours = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert ours.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-origin" not in client.get("/health", headers={"Origin": "https://elsewhere.example"}).headers
    error = client.get("/documents", headers={"Origin": "http://localhost:3000"})
    assert error.status_code == 400 and "access-control-allow-origin" in error.headers


def test_nobody_can_set_a_key(client):
    assert set(client.get("/openapi.json").json()["paths"]) == {"/", "/health", "/languages", "/upload", "/documents", "/documents/{document}", "/chat", "/cleanup"}
