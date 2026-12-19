# How Nexus works

The short version is the picture in the [README](../README.md#how-it-works). This page has the details.

## The parts

- The website is React with Material UI, in `frontend`.
- The server is FastAPI, in `backend`. It keeps nothing in its own memory between requests, so it can run as a Vercel function.
- The AI is Google Gemini. OpenAI, or any service with the same API, works too.

## From a document to an answer

- A document's text is split into pieces of at most 2,000 characters, always between two words, and stored in Postgres.
- Documents of up to 80 pieces also get embeddings: numbers that stand for the meaning of a piece. They are compared with pgvector.
- Documents of up to 24,000 characters in all are given to the AI whole, so nothing can be missed.
- For longer ones, a search by meaning and a search by words are combined, and the best eight pieces are sent.
- If the embedding service is out of quota, the search by words carries on alone.
- If the answer is not in the text, the AI is told to say so.

## The example in the README

The book is a PDF of 94 small pages, made from the public domain text of *Alice's Adventures in Wonderland*. The server's own code cut it into 72 pieces. Page 6 is split between pieces 4 and 5, after the words "they would not". The question was "What did the label on the little bottle say?". The search ran without an AI key, so it used words only.

## Privacy

- The browser makes a random id for each tab. The server stores only a hash of it and uses that to find your documents, so every visitor is kept apart.
- A document stops being readable after 24 hours. It is erased from the database at the next upload or at the nightly cleanup. The bin icon deletes one straight away.
- The text of your documents and questions is sent to the AI service. On Gemini's free plan, Google may use what is sent to improve its products, so do not upload anything confidential.
- Document text is never written to the server's logs.

## Limits

The AI and the database run on free plans, so there are limits for each visitor and for everybody together. They are counted in the database, so they hold however many copies of the server are running. When one is reached, Nexus says which one and when to come back. `env.example` lists them all.

## Put it online

Use two Vercel projects from this one repository.

- The backend has the root folder `backend`. Set `GEMINI_API_KEY`, `DATABASE_URL` and `CORS_ORIGINS`, where the last one is the website's address. The tables are made on first use. Until a database is set, the server refuses uploads.
- The website has the root folder `frontend`. Set `REACT_APP_API_URL` to the backend's address and build again.

## Tests

```
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a stand-in for the AI service, not the real one. Set `TEST_DATABASE_URL` to an empty Postgres database with pgvector to test that storage too. Without it, those tests are skipped.
