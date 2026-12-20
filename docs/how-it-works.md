# How Nexus works

The short version is the picture in the [README](../README.md#how-it-works). This page has the details.

## The parts

- The website is React with Material UI, in `frontend`.
- The server is FastAPI, in `backend`. It keeps nothing in its own memory between requests, so it can run as a Vercel function.
- The shelf and the AI of the live site are one small Cloudflare Worker, in `cloudflare`. Each visitor has a shelf of their own there, and the AI is Google's open model Gemma 4, run by Cloudflare.
- The server can also use Postgres for the shelf, and Gemini, OpenAI or any service with the same API for the AI.

## No keys

The live site stores no password and no key for either of them. Vercel gives each request to the server a signed token that soon runs out. The Worker checks the signature and lets in only the live Nexus server. Anybody else gets a 401.

## From a document to an answer

- A document's text is split into pieces of at most 2,000 characters, always between two words, and put on the shelf.
- Documents of up to 80 pieces also get embeddings: numbers that stand for the meaning of a piece. A question gets them too, and the closest pieces win.
- Documents of up to 24,000 characters in all are given to the AI whole, so nothing can be missed.
- For longer ones, a search by meaning and a search by words are combined, and the best eight pieces are sent.
- If there is no allowance left for embeddings, the search by words carries on alone.
- If the answer is not in the text, the AI is told to say so.

## The example in the README

The book is a PDF of 94 small pages, made from the public domain text of *Alice's Adventures in Wonderland*. The server's own code cut it into 72 pieces. Page 6 is split between pieces 4 and 5, after the words "they would not". The question was "What did the label on the little bottle say?". The picture of the search was made without an AI, so it used words only. The answer comes from the live site.

## Privacy

- The browser makes a random id for each tab. The server stores only a hash of it and uses that to find your documents, so every visitor is kept apart.
- A document is erased after 24 hours. Each shelf sets an alarm for that moment. With Postgres it stops being readable then, and is erased at the next upload or at the nightly cleanup. The bin icon deletes one straight away.
- The text of your documents and questions goes to Cloudflare, which says it does not keep what its AI reads and does not train on it. It is still somebody else's computer, so do not upload anything confidential.
- If you run your own copy on Gemini's free plan, Google may use what is sent to improve its products.
- Document text is never written to the server's logs.

## Limits

The AI and the database run on free plans, so there are limits for each visitor and for everybody together. They are counted in one place, so they hold however many copies of the server are running. When one is reached, Nexus says which one and when to come back. `env.example` lists them all.

## Put it online

Use two Vercel projects from this one repository, and a free Cloudflare account.

- Write your own Vercel team and project names in `cloudflare/wrangler.jsonc`, then run `npx wrangler deploy` in that folder. It prints an address.
- The backend has the root folder `backend`. Set `CLOUDFLARE_URL` to that address and `CORS_ORIGINS` to the website's address.
- To use Postgres and Gemini instead, leave `CLOUDFLARE_URL` out and set `DATABASE_URL` and `GEMINI_API_KEY`. The tables are made on first use.
- Until it has a shelf, the server refuses uploads.
- The website has the root folder `frontend`. Set `REACT_APP_API_URL` to the backend's address and build again.

## Tests

```
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a stand-in for the AI service, not the real one. Set `TEST_DATABASE_URL` to an empty Postgres database with pgvector to test that storage too. Without it, those tests are skipped.

To test the Worker, start it in `cloudflare` and leave it running:

```
npx wrangler dev --port 8792 --var ISSUER:http://127.0.0.1:8799 --var AUDIENCE:nexus-test --var SUBJECT:nexus-test
```

Then set `TEST_CLOUDFLARE_URL` to `http://127.0.0.1:8792` for the tests. They sign their own tokens. Wait a minute between two runs, because the Worker looks for new signing keys at most once a minute.
