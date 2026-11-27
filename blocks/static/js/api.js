/* api.js: the one way the pages talk to the server. Owner: frontend.
 *
 *   api.get(path)          -> parsed JSON            e.g. await api.get('/api/problem/two-sum')
 *   api.post(path, body)   -> parsed JSON            body is sent as JSON
 *   api.put(path, body)    -> parsed JSON
 *       On a non-2xx answer these throw an Error whose message is the server's {error} sentence
 *       (err.status = HTTP status, err.data = the parsed body).
 *   api.stream(path, body, {signal}) -> async iterator of {event, data}
 *       POSTs JSON and reads a text/event-stream answer (fetch + ReadableStream), e.g. /api/chat:
 *       for await (const {event, data} of api.stream('/api/chat', {...})) ...
 *   api.fixtures           true when the page URL has ?fixtures=1: the graph, block, trace, chat and AI status
 *                          endpoints are then answered from /static/fixtures/*.json (see js/fixtures.js);
 *                          every other path still goes to the server.
 */

const fixtures = new URLSearchParams(location.search).has('fixtures');
let fx = null;
const loadFixtures = () => (fx ??= import('./fixtures.js'));

async function fail(response) {
  let data = null;
  let text = '';
  try {
    text = await response.text();
    data = JSON.parse(text);
  } catch { /* not JSON */ }
  const err = new Error(data?.error || `${response.status} ${response.statusText || 'Request failed'}`.trim());
  err.status = response.status;
  err.data = data ?? text;
  return err;
}

async function request(method, path, body) {
  if (fixtures) {
    const hit = await (await loadFixtures()).handle(method, path, body);
    if (hit) return hit.data;
  }
  const init = { method, headers: { Accept: 'application/json' } };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new Error('The blocks server is not answering. Is it still running?');
  }
  if (!response.ok) throw await fail(response);
  if (response.status === 204) return null;
  const text = await response.text();
  try {
    return text ? JSON.parse(text) : null;
  } catch {
    throw new Error(`${path} did not answer with JSON.`);
  }
}

function parseEvent(raw) {
  let event = 'message';
  const data = [];
  for (const line of raw.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue;
    const i = line.indexOf(':');
    const field = i < 0 ? line : line.slice(0, i);
    const value = i < 0 ? '' : line.slice(i + 1).replace(/^ /, '');
    if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
  }
  if (!data.length && event === 'message') return null;
  const joined = data.join('\n');
  try {
    return { event, data: joined ? JSON.parse(joined) : {} };
  } catch {
    return { event, data: { text: joined } };
  }
}

async function* readEvents(stream) {
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  let buf = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += value;
      for (let m; (m = /\r?\n\r?\n/.exec(buf));) {
        const ev = parseEvent(buf.slice(0, m.index));
        buf = buf.slice(m.index + m[0].length);
        if (ev) yield ev;
      }
    }
    const last = buf.trim() && parseEvent(buf);
    if (last) yield last;
  } finally {
    reader.cancel().catch(() => {});
  }
}

async function* stream(path, body, { signal } = {}) {
  let response = null;
  if (fixtures) response = await (await loadFixtures()).stream(path, body, signal);
  if (!response) {
    response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(body),
      signal,
    });
  }
  if (!response.ok) throw await fail(response);
  if (!response.body) throw new Error('The server sent no stream.');
  yield* readEvents(response.body);
}

export const api = {
  fixtures,
  get: (path) => request('GET', path),
  post: (path, body = {}) => request('POST', path, body),
  put: (path, body = {}) => request('PUT', path, body),
  stream,
};
