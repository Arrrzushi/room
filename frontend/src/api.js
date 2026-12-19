import API_BASE from './config';

// The server takes files up to this size.
export const MAX_FILE_SIZE = 4 * 1024 * 1024;

// A random id for this tab. The server uses it to keep each visitor's documents apart.
// It survives a reload and is forgotten when the tab is closed.
const KEY = 'nexus-session';
let memory = null;

function sessionId() {
  if (memory) return memory;
  try {
    memory = sessionStorage.getItem(KEY);
  } catch (e) {
    // Storage is switched off. The id then lasts until the page is reloaded.
  }
  if (!memory) {
    const bytes = crypto.getRandomValues(new Uint8Array(24));
    memory = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    try {
      sessionStorage.setItem(KEY, memory);
    } catch (e) {
      // As above.
    }
  }
  return memory;
}

// Calls the server. Throws an Error whose message can be shown as it is.
async function call(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers: { ...options.headers, 'X-Nexus-Session': sessionId() },
    });
  } catch (e) {
    throw new Error('The NEXUS server could not be reached. Check your connection and try again.');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const detail = data && typeof data.detail === 'string' ? data.detail : null;
    throw new Error(detail || 'The NEXUS server had a problem. Please try again in a minute.');
  }
  return data;
}

export function uploadDocument(file) {
  const body = new FormData();
  body.append('file', file);
  return call('/upload', { method: 'POST', body });
}

export const listDocuments = () => call('/documents').then((data) => data.documents);

export const removeDocument = (id) => call(`/documents/${id}`, { method: 'DELETE' });

export const askNexus = (message, language) =>
  call('/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, language, use_voice: false }),
  }).then((data) => data.response);
