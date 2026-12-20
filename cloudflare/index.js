// The shelf and the AI behind the Nexus server. It holds no keys and needs none:
// Vercel signs a short-lived token for every request, and only the live Nexus server has the right one.
import { DurableObject } from 'cloudflare:workers';

const CHAT = '@cf/google/gemma-4-26b-a4b-it';
const EMBED = '@cf/google/embeddinggemma-2';

const say = (status, message) => Response.json({ error: { message, code: status } }, { status });

export default {
  async fetch(request, env) {
    try {
      if (!(await allowed(request.headers.get('authorization'), env))) return say(401, 'Only the Nexus server may ask.');
    } catch {
      return say(503, 'The signing keys could not be read.');
    }
    const { pathname } = new URL(request.url);
    const owner = pathname.match(/^\/shelf\/([0-9a-f]{64})(?:\/|$)/);
    if (owner) return env.SHELF.get(env.SHELF.idFromName(owner[1])).fetch(request);
    if (request.method !== 'POST') return say(404, 'Nothing here.');
    if (pathname === '/uses') return env.TALLY.get(env.TALLY.idFromName('all')).fetch(request);
    if (pathname === '/ai/chat/completions') {
      const { messages, max_tokens } = await request.json();
      return think(env, CHAT, { messages, max_tokens, chat_template_kwargs: { enable_thinking: false } });
    }
    if (pathname === '/ai/embeddings') return think(env, EMBED, { input: (await request.json()).input });
    return say(404, 'Nothing here.');
  },
};

async function think(env, model, input) {
  try {
    // The raw answer is passed straight on, so a long one costs no work here.
    return await env.AI.run(model, input, { returnRawResponse: true });
  } catch (e) {
    // 4006 is the day's free allowance, 3040 is no room right now.
    return /\b(4006|3036|3040)\b|allocation|capacity/i.test(String(e)) ? say(429, 'The free allowance is used up.') : say(502, 'The AI did not answer.');
  }
}

let keys = { from: 0, list: [] };

async function signingKey(kid, issuer) {
  const find = () => keys.list.find((k) => k.kid === kid);
  const age = Date.now() - keys.from;
  // An unknown key id is looked up again, but not more than once a minute.
  if (age > 3_600_000 || (!find() && age > 60_000)) {
    const r = await fetch(`${issuer}/.well-known/jwks`);
    if (!r.ok) throw new Error('no keys');
    keys = { from: Date.now(), list: (await r.json()).keys };
  }
  return find();
}

async function allowed(header, env) {
  const token = /^Bearer ([\w-]+)\.([\w-]+)\.([\w-]+)$/.exec(header ?? '');
  if (!token) return false;
  const bytes = (s) => Uint8Array.from(atob(s.replaceAll('-', '+').replaceAll('_', '/')), (c) => c.charCodeAt(0));
  let head, claims, signature;
  try {
    [head, claims] = [token[1], token[2]].map((s) => JSON.parse(new TextDecoder().decode(bytes(s))));
    signature = bytes(token[3]);
  } catch {
    return false;
  }
  const now = Date.now() / 1000;
  if (head.alg !== 'RS256' || claims.iss !== env.ISSUER || claims.aud !== env.AUDIENCE || claims.sub !== env.SUBJECT) return false;
  if (!(claims.exp > now - 5) || claims.nbf > now + 30) return false;
  const jwk = await signingKey(head.kid, env.ISSUER);
  if (!jwk) return false;
  const rsa = { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' };
  const key = await crypto.subtle.importKey('jwk', { kty: jwk.kty, n: jwk.n, e: jwk.e }, rsa, false, ['verify']);
  return crypto.subtle.verify(rsa, key, signature, new TextEncoder().encode(`${token[1]}.${token[2]}`));
}

// One visitor's documents. Every visitor has an object of their own, so there is nobody else's document in it to find.
export class Shelf extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.build();
  }

  build() {
    this.sql.exec(`CREATE TABLE IF NOT EXISTS documents (n INTEGER PRIMARY KEY, id TEXT UNIQUE, name TEXT, size INTEGER, model TEXT, chars INTEGER, expires INTEGER);
      CREATE TABLE IF NOT EXISTS chunks (n INTEGER PRIMARY KEY, document TEXT, content TEXT, vector TEXT);
      CREATE INDEX IF NOT EXISTS chunks_document ON chunks (document);`);
  }

  async fetch(request) {
    const [, , , what, id] = new URL(request.url).pathname.split('/');
    if (request.method === 'GET' && !what) return Response.json({ documents: this.list() });
    if (request.method === 'GET' && what === 'chunks') {
      const documents = this.list();
      for (const d of documents) d.chunks = this.sql.exec('SELECT content, vector FROM chunks WHERE document = ? ORDER BY n', d.id).toArray();
      return Response.json({ documents });
    }
    if (request.method === 'POST' && !what) return this.add(await request.json());
    if (request.method === 'DELETE' && what === 'documents') {
      const removed = this.list().some((d) => d.id === id);
      if (removed) this.ctx.storage.transactionSync(() => this.drop(id));
      await this.next();
      return Response.json({ removed });
    }
    return say(404, 'Nothing here.');
  }

  list() {
    return this.sql.exec('SELECT id, name, size, model, chars, expires FROM documents WHERE expires > ? ORDER BY n', Date.now()).toArray();
  }

  async add({ id, name, size, model, expires, most, chunks, vectors }) {
    if (this.list().length >= most) return say(409, 'full');
    this.ctx.storage.transactionSync(() => {
      const chars = chunks.reduce((sum, c) => sum + c.length, 0);
      this.sql.exec('INSERT INTO documents (id, name, size, model, chars, expires) VALUES (?, ?, ?, ?, ?, ?)', id, name, size, model, chars, expires);
      chunks.forEach((c, i) => this.sql.exec('INSERT INTO chunks (document, content, vector) VALUES (?, ?, ?)', id, c, vectors?.[i] ?? null));
    });
    await this.next();
    return Response.json({ ok: true });
  }

  drop(id) {
    this.sql.exec('DELETE FROM chunks WHERE document = ?', id);
    this.sql.exec('DELETE FROM documents WHERE id = ?', id);
  }

  // Wakes up when the next document runs out. An empty shelf is thrown away.
  async next() {
    const { at } = this.sql.exec('SELECT min(expires) AS at FROM documents').one();
    if (at !== null) return this.ctx.storage.setAlarm(at);
    await this.ctx.storage.deleteAlarm();
    await this.ctx.storage.deleteAll();
    this.build();
  }

  async alarm() {
    this.ctx.storage.transactionSync(() => {
      for (const { id } of this.sql.exec('SELECT id FROM documents WHERE expires <= ?', Date.now()).toArray()) this.drop(id);
    });
    await this.next();
  }
}

// Counts uses for everybody. Names are mixed with a random word that never leaves here, and go when their minute or day is over.
export class Tally extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec(`CREATE TABLE IF NOT EXISTS uses (bucket TEXT PRIMARY KEY, uses INTEGER, resets INTEGER);
      CREATE TABLE IF NOT EXISTS salt (word TEXT);
      INSERT INTO salt SELECT hex(randomblob(16)) WHERE NOT EXISTS (SELECT 1 FROM salt);`);
    this.salt = this.sql.exec('SELECT word FROM salt').one().word;
  }

  async fetch(request) {
    const { limits } = await request.json();
    for (const l of limits) {
      const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(this.salt + l.bucket));
      l.key = btoa(String.fromCharCode(...new Uint8Array(hash)));
    }
    // From here on nothing waits, so two visitors cannot both take the last place.
    this.sql.exec('DELETE FROM uses WHERE resets <= ?', Date.now());
    const used = (key) => this.sql.exec('SELECT uses FROM uses WHERE bucket = ?', key).toArray()[0]?.uses ?? 0;
    const full = limits.findIndex((l) => used(l.key) >= l.most);
    if (full < 0) {
      for (const l of limits) this.sql.exec('INSERT INTO uses VALUES (?, 1, ?) ON CONFLICT (bucket) DO UPDATE SET uses = uses + 1', l.key, l.resets);
      if ((await this.ctx.storage.getAlarm()) === null) await this.ctx.storage.setAlarm(Date.now() + 3_600_000);
    }
    return Response.json({ full: full < 0 ? null : full });
  }

  async alarm() {
    this.sql.exec('DELETE FROM uses WHERE resets <= ?', Date.now());
    const { at } = this.sql.exec('SELECT min(resets) AS at FROM uses').one();
    if (at !== null) await this.ctx.storage.setAlarm(at);
  }
}
