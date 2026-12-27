import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import test from "node:test";
import handler, { target } from "./api/managed.js";

const secret = "local-test-secret".repeat(3);
process.env.RELAY_SECRET = secret;
const native = globalThis.fetch;
const headers = { "x-relay-secret": secret, "x-api-key": "test-key", "anthropic-beta": "managed-agents-2026-04-01" };

async function relay(t, fake) {
  const calls = [];
  globalThis.fetch = async (url, options) => { calls.push({ url: String(url), options }); return fake(String(url), options, calls); };
  const server = createServer((req, res) => {
    res.status = code => { res.statusCode = code; return res; };
    res.json = value => { res.setHeader("content-type", "application/json"); res.end(JSON.stringify(value)); };
    void handler(req, res);
  }).listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => { globalThis.fetch = native; server.closeAllConnections(); server.close(); });
  return { calls, base: `http://127.0.0.1:${server.address().port}` };
}

test("paths: both the rewritten and the direct form keep the query", () => {
  assert.deepEqual([target("/api/managed?path=v1/files&scope_id=s1").path, target("/api/managed?path=v1/files&scope_id=s1").query.toString()], ["/v1/files", "scope_id=s1"]);
  assert.equal(target("/api/managed/v1/sessions?beta=true").path, "/v1/sessions");
  assert.equal(target("/api/managed/v1/sessions?path=v1/sessions&beta=true").query.toString(), "beta=true");
});

test("secret, key, path and method are checked before anything is sent", async t => {
  const { calls, base } = await relay(t, () => new Response("{}"));
  const status = async (path, options) => (await native(base + path, options)).status;
  assert.equal(await status("/api/managed/v1/sessions"), 401);
  assert.equal(await status("/api/managed/v1/sessions", { headers: { "x-relay-secret": secret } }), 401);
  for (const path of ["v1/messages", "v1/organizations/x", "v1/sessions/../organizations", "v1/sessions/a/b/c", ""])
    assert.equal(await status(`/api/managed?path=${encodeURIComponent(path)}`, { headers }), 404, path);
  assert.equal(await status("/api/managed/v1/agents/agent_1", { method: "POST", headers }), 405);
  assert.equal(await status("/api/managed/v1/sessions/sesn_1", { method: "DELETE", headers }), 405);
  assert.equal(await status("/api/managed/v1/sessions", { method: "POST", headers, body: "x".repeat(4 * 1024 * 1024 + 1) }), 413);
  assert.equal(calls.length, 0);
});

test("events stream live and the secret never leaves the relay", async t => {
  let next;
  const { calls, base } = await relay(t, () => new Response(new ReadableStream({ start(c) {
    c.enqueue(Buffer.from("data: 1\n\n")); next = () => { c.enqueue(Buffer.from("data: 2\n\n")); c.close(); };
  } }), { headers: { "content-type": "text/event-stream" } }));
  const r = await native(`${base}/api/managed/v1/sessions/sesn_1/events/stream?beta=true&event_deltas%5B%5D=agent.message`, { headers });
  const reader = r.body.getReader();
  assert.equal(Buffer.from((await reader.read()).value).toString(), "data: 1\n\n");
  next();
  assert.equal(Buffer.from((await reader.read()).value).toString(), "data: 2\n\n");
  assert.equal((await reader.read()).done, true);
  assert.equal(calls[0].url, "https://api.anthropic.com/v1/sessions/sesn_1/events/stream?beta=true&event_deltas%5B%5D=agent.message");
  assert.equal(calls[0].options.headers["x-relay-secret"], undefined);
  assert.equal(calls[0].options.headers["x-api-key"], "test-key");
});

test("upstream errors keep their status and a cut download fails", async t => {
  const { base } = await relay(t, url => url.includes("/content")
    ? new Response(new ReadableStream({ start(c) { c.enqueue(Buffer.from("half")); setTimeout(() => c.error(new Error("cut")), 50); } }), { headers: { "content-type": "video/mp4" } })
    : new Response('{"type":"error"}', { status: 429, headers: { "retry-after": "2" } }));
  const limited = await native(`${base}/api/managed/v1/sessions/s`, { headers });
  assert.deepEqual([limited.status, limited.headers.get("retry-after")], [429, "2"]);
  await assert.rejects(async () => (await native(`${base}/api/managed/v1/files/f/content`, { headers })).arrayBuffer());
});

test("a big file is pulled from the editor and streamed as a valid form", async t => {
  const size = 24 * 1024 * 1024, block = Buffer.alloc(1024 * 1024, 7);
  let got;
  const sink = createServer(async (req, res) => {
    const chunks = []; for await (const c of req) chunks.push(c);
    got = { length: req.headers["content-length"], type: req.headers["content-type"], body: Buffer.concat(chunks) };
    res.setHeader("content-type", "application/json"); res.end('{"id":"file_1"}');
  }).listen(0, "127.0.0.1");
  await once(sink, "listening");
  t.after(() => { sink.closeAllConnections(); sink.close(); });
  let sent = 0;
  const { calls, base } = await relay(t, (url, options) => url.startsWith("https://editor.rafiei.co/")
    ? new Response(new ReadableStream({ pull(c) { if (sent++ < 24) c.enqueue(block); else c.close(); } }), { headers: { "content-length": String(size) } })
    : native(`http://127.0.0.1:${sink.address().port}/`, options));
  const send = body => native(`${base}/api/managed/v1/files/from-url`, { method: "POST", headers, body: JSON.stringify(body) });
  for (const url of ["http://editor.rafiei.co/a", "https://evil.example/a", "https://editor.rafiei.co@evil.example/a", "https://editor.rafiei.co:8443/a", "https://editor.rafiei.co.evil.example/a", "file:///etc/passwd", undefined])
    assert.equal((await send({ url })).status, 400, String(url));
  assert.equal(calls.length, 0);
  const r = await send({ url: "https://editor.rafiei.co/api/x", filename: 'فیلم"\r\nx.mp4', mime_type: "video/mp4" });
  assert.deepEqual(await r.json(), { id: "file_1" });
  assert.equal(Number(got.length), got.body.length);
  const form = await new Response(got.body, { headers: { "content-type": got.type } }).formData();
  assert.equal(form.get("file").size, size);
  assert.equal(form.get("file").type, "video/mp4");
  assert.equal(form.get("file").name, "فیلم___x.mp4");
});

test("generated media passes through without any key, only from its own hosts", async t => {
  const { calls, base } = await relay(t, url => url.includes("gone") ? new Response("no", { status: 403 })
    : url.includes("huge") ? new Response("x", { headers: { "content-length": String(81 * 1024 * 1024) } })
    : new Response("ID3voice", { headers: { "content-type": "audio/mpeg" } }));
  const get = (url, method = "POST") => native(`${base}/api/managed/v1/media/from-url`, { method, headers, body: method === "POST" ? JSON.stringify({ url }) : undefined });
  for (const url of ["http://elevenlabsusercontent.com/a", "https://evil.example/a", "https://elevenlabsusercontent.com@evil.example/a", "https://editor.rafiei.co/a", "https://storage.googleapis.com.evil.example/a", undefined])
    assert.equal((await get(url)).status, 400, String(url));
  assert.equal((await get("https://elevenlabsusercontent.com/a", "GET")).status, 405);
  assert.equal(calls.length, 0);
  const r = await get("https://elevenlabsusercontent.com/a.mp3?Signature=x");
  assert.deepEqual([r.status, r.headers.get("content-type"), await r.text()], [200, "audio/mpeg", "ID3voice"]);
  assert.equal(calls[0].options.headers, undefined);
  assert.equal((await get("https://storage.googleapis.com/gone")).status, 424);
  assert.equal((await get("https://storage.googleapis.com/huge")).status, 413);
});
