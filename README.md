# NEXUS - Intelligent Document Analysis Platform

A minimal, modern way to get insights from your files. Upload a document, ask questions, and get answers taken from it.

Website: https://room-xi-liard.vercel.app/

## What it does

- Takes PDF, TXT, DOC and DOCX files of up to 4 MB, and up to 5 documents at a time.
- Answers questions from the text of your documents. If the answer is not there, it is told to say so.
- Keeps every visitor apart. Nobody can see or ask about somebody else's documents.
- Deletes documents by itself after 24 hours. The bin icon deletes one straight away.

Scanned pages and photos have no text in them, so Nexus cannot read those and says so. There is no voice feature. The server can answer in Hindi when it is asked to, but the website has no switch for it yet.

## How it works

- The website is React with Material UI, in `frontend`.
- The server is FastAPI, in `backend`. It keeps nothing in its own memory between requests, so it can run as a Vercel function.
- A document's text is split into passages and stored in Postgres. Documents of up to about 80 passages also get embeddings, which are compared with pgvector.
- Short documents are given to the AI whole. For longer ones, a search by meaning and a search by words are combined, and the best eight passages are sent. If the embedding service is out of quota, the search by words carries on alone.
- The AI is Google Gemini. OpenAI, or any service with the same API, works too.

## Privacy

- The browser makes a random id for each tab. The server stores only a hash of it and uses that to find your documents.
- A document stops being readable after 24 hours. It is erased from the database at the next upload or at the nightly cleanup.
- The text of your documents and questions is sent to the AI service. On Gemini's free plan, Google may use what is sent to improve its products, so do not upload anything confidential.
- Document text is never written to the server's logs.

## Limits

The AI and the database run on free plans, so there are limits for each visitor and for everybody together. They are counted in the database, so they hold however many copies of the server are running. When one is reached, Nexus says which one and when to come back. `env.example` lists them all.

## Run it on your computer

You need Python 3.12 and Node.

```
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export GEMINI_API_KEY=your-key
uvicorn main:app --port 8000
```

```
cd frontend
npm install
npm start
```

Without `DATABASE_URL` the server keeps documents in memory and forgets them when it stops. That is only for development. On Vercel the server refuses uploads until a database is set.

## Put it online

Use two Vercel projects from this one repository.

- The backend has the root folder `backend`. Set `GEMINI_API_KEY`, `DATABASE_URL` and `CORS_ORIGINS`, where the last one is the website's address. The tables are made on first use.
- The website has the root folder `frontend`. Set `REACT_APP_API_URL` to the backend's address and build again.

## Tests

```
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a stand-in for the AI service, not the real one. Set `TEST_DATABASE_URL` to an empty Postgres database with pgvector to test that storage too. Without it, those tests are skipped.

## License

MIT

NEXUS, built by Arushi
