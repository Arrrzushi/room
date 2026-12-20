<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/fall-still.webp">
    <img src="docs/fall.webp" alt="A page of text falls down a deep round well lined with bookshelves, past the word NEXUS" width="830">
  </picture>
</p>

<h1 align="center">NEXUS</h1>

<p align="center">
  Give it a PDF. Ask it a question. It finds the page that knows.<br>
  <a href="https://room-xi-liard.vercel.app"><b>Try it</b></a>
</p>

<p align="center"><sub>The story of page 6 of <i>Alice's Adventures in Wonderland</i>. The fall is drawn. The app, the cuts and the search results are real.</sub></p>

<br>

<h3 align="center">Page 6 goes in</h3>

<p align="center">You drop a book on the page. It has 94 pages, and page 6 is one of them.</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/upload-still.webp">
    <img src="docs/upload.webp" alt="alice.pdf is dropped on the upload box in Nexus, is processed, and appears in the list as Ready" width="830">
  </picture>
</p>

<h3 align="center">It is cut in two</h3>

<p align="center">Nexus does not care where a page ends. It reads the book as one long line and cuts it about every 2,000 characters. The knife lands in the middle of a sentence.</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/cut-still.webp">
    <img src="docs/cut.webp" alt="A line of light cuts page 6 after the words they would not. The top becomes part of piece 4 of 72, the rest part of piece 5" width="830">
  </picture>
</p>

<h3 align="center">A question comes down the well</h3>

<p align="center">72 pieces wait on a shelf. Then somebody asks about a bottle. Eight pieces light up, and the one with page 6 steps forward.</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/find-still.webp">
    <img src="docs/find.webp" alt="The question What did the label on the little bottle say lights up pieces 2, 3, 4, 5, 6, 17, 18 and 22. Piece 4 comes closer and shows the words DRINK ME" width="830">
  </picture>
</p>

<p align="center"><sub>These are the eight pieces the search by words really returned, best one first: 4, 17, 5, 18, 22, 2, 3, 6.</sub></p>

<h3 align="center">You get an answer, not a pile of pages</h3>

<p align="center">The AI reads those eight pieces and your question. It is told to answer only from them, and to say so when the answer is not there.</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/ask-still.webp">
    <img src="docs/ask.webp" alt="The question is typed into the Nexus chat, under the name of the uploaded book" width="830">
  </picture>
</p>

<p align="center">
  <img src="docs/answer.webp" alt="Nexus answers: the paper label round the neck of the little bottle said DRINK ME in large, beautifully printed letters, page 6" width="560">
</p>

<p align="center">A real answer from the live site. Page 6 is back.</p>

<h3 align="center">Nothing but a pack of cards</h3>

<p align="center">After 24 hours nobody can read the pieces any more, and they are cleared away. The bin icon does it at once.</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/cards-still.webp">
    <img src="docs/cards.webp" alt="All 72 pieces lift off the shelf and fly away like playing cards, until the shelf is empty" width="830">
  </picture>
</p>

<br>

<h2 align="center">How it works</h2>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/how-it-works-still.svg">
    <img src="docs/how-it-works.svg" alt="1. You upload a PDF, it is cut into pieces and put on a shelf, a small database. 2. You ask a question, and it searches by word and by meaning. 3. The AI reads the best 8 pieces and answers" width="830">
  </picture>
</p>

A short document skips the search: the AI reads all of it. [The longer version](docs/how-it-works.md) covers the search, privacy and limits.

## Before you use it

- It takes PDF, TXT, DOC and DOCX files of up to 4 MB, and up to 5 documents at a time.
- It cannot read scans and photos, because there is no text in them. It says so.
- Nobody else can see or ask about your documents. Their text is sent to the AI service, though, so **do not upload anything confidential**.
- There is no voice. The server can answer in Hindi, but the website has no switch for it yet.

## Run it

The live site needs no key at all. To run your own copy you need Python 3.12, Node and a Gemini key. Without a key you can upload, but not get answers.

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

Without `DATABASE_URL` the server keeps documents in memory and forgets them when it stops. To put it online, see [the guide](docs/how-it-works.md#put-it-online).

## Built with

React and Material UI. FastAPI on Vercel. A Cloudflare Worker with Durable Objects for the shelf, and Google's open Gemma 4 model on Workers AI for the answers. Postgres with pgvector, Gemini and OpenAI also work.

## Not finished yet

The live site runs on free plans, so everybody together gets about 100 answers a day. When they are used up, it says so.

The AI can still be wrong. It names the page, so you can check.

## License

MIT. NEXUS, built by Arushi. The book in the pictures is by Lewis Carroll, 1865, and in the public domain.
