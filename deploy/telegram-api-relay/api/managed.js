import { timingSafeEqual } from "node:crypto";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

// Claude Managed Agents for the EditorGPT backend: sessions, events (SSE), files. Base URL for the Anthropic SDK: https://<relay>/api/managed
export const config = { api: { bodyParser: false }, maxDuration: 300 };

const UPSTREAM = "https://api.anthropic.com";
const MAX_BODY = 4 * 1024 * 1024;                      // Vercel refuses more than 4.5 MB in a request; bigger files use /v1/files/from-url
const MAX_FILE = 500 * 1024 * 1024;
const LIFETIME = 285_000;                              // the function is killed at 300 s: end first, so the client sees a clean end and reconnects
const SOURCE_HOSTS = new Set(["editor.rafiei.co"]);    // the only place a big file may be pulled from
const MEDIA_HOSTS = new Set(["elevenlabsusercontent.com", "storage.googleapis.com"]);   // what ElevenLabs made; both refuse the editor's own server
const MAX_MEDIA = 80 * 1024 * 1024;
const ID = "[A-Za-z0-9_-]+";

// Only what the chat needs. Changing or deleting agents, environments, vaults and sessions stays in the Console.
const ROUTES = [
  ["GET", `/v1/models(/${ID})?`],
  ["GET", `/v1/agents/${ID}`],
  ["GET", `/v1/environments/${ID}`],
  ["GET", `/v1/vaults/${ID}(/credentials)?`],
  ["GET POST", `/v1/sessions(/${ID})?`],
  ["GET POST", `/v1/sessions/${ID}/(events|resources)`],
  ["GET", `/v1/sessions/${ID}/events/stream`],
  ["GET", `/v1/sessions/${ID}/threads(/${ID}(/(events|stream))?)?`],
  ["GET POST", "/v1/files"],
  ["GET DELETE", `/v1/files/${ID}`],
  ["GET", `/v1/files/${ID}/content`],
].map(([methods, path]) => [methods.split(" "), new RegExp(`^${path}$`)]);

function authorized(value, secret = process.env.RELAY_SECRET) {
  if (typeof value !== "string" || !secret || secret.length < 32) return false;
  const actual = Buffer.from(value);
  const expected = Buffer.from(secret);
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

function error(res, status, type, message) {
  return res.status(status).json({ type: "error", error: { type, message } });
}

// Vercel rewrites /api/managed/v1/x?a=1 to /api/managed?path=v1/x&a=1; a direct call keeps its own path.
export function target(raw) {
  const incoming = new URL(raw || "/", "https://relay.invalid");
  const query = new URLSearchParams(incoming.search);
  const parts = query.getAll("path");
  query.delete("path");
  const path = incoming.pathname.startsWith("/api/managed/") ? incoming.pathname.slice("/api/managed".length)
    : "/" + parts.join("/").replace(/^\/+/, "");
  return { path, query };
}

async function read(req) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    total += chunk.length;
    if (total > MAX_BODY) return null;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function sourceUrl(value, hosts = SOURCE_HOSTS) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.port && !url.username && !url.password && hosts.has(url.hostname) ? url : null;
  } catch { return null; }
}

// {url, filename, mime_type}: the file is streamed from the editor to Anthropic's Files API, never held in memory.
async function uploadFromUrl(body, headers, query, signal) {
  let input;
  try { input = JSON.parse(body.toString()); } catch { input = null; }
  const source = sourceUrl(input?.url);
  if (!source) return { status: 400, message: "url must be an https link of the editor" };
  const file = await fetch(source, { redirect: "error", signal });
  const size = Number(file.headers.get("content-length"));
  if (!file.ok || !file.body) { await file.body?.cancel(); return { status: 424, message: `The source file returned HTTP ${file.status}` }; }
  if (!Number.isSafeInteger(size) || size <= 0 || file.headers.get("content-encoding")) {
    await file.body.cancel(); return { status: 424, message: "The source file has no known size" };
  }
  if (size > MAX_FILE) { await file.body.cancel(); return { status: 413, message: "The file is larger than 500 MB" }; }
  const name = String(input.filename || "file").replace(/[\u0000-\u001f\u007f"\\/]/g, "_").slice(0, 200);
  const mime = /^[\w.+-]+\/[\w.+-]+$/.test(input.mime_type || "") ? input.mime_type : "application/octet-stream";
  const boundary = "editor-" + crypto.randomUUID();
  const head = Buffer.from(`--${boundary}\r\ncontent-disposition: form-data; name="file"; filename="${name}"\r\ncontent-type: ${mime}\r\n\r\n`);
  const tail = Buffer.from(`\r\n--${boundary}--\r\n`);
  async function* form() { yield head; yield* Readable.fromWeb(file.body); yield tail; }
  const url = new URL("/v1/files", UPSTREAM);
  url.search = query.toString();
  return fetch(url, {
    method: "POST", redirect: "error", signal, duplex: "half", body: Readable.toWeb(Readable.from(form(), { objectMode: false })),
    headers: { ...headers, "content-type": `multipart/form-data; boundary=${boundary}`, "content-length": String(head.length + size + tail.length) },
  });
}

// {url}: a generated voice, picture or clip, passed through for the preview in the chat. No key or header of the request goes along.
async function mediaFromUrl(body, signal) {
  let input;
  try { input = JSON.parse(body.toString()); } catch { input = null; }
  const source = sourceUrl(input?.url, MEDIA_HOSTS);
  if (!source) return { status: 400, message: "url must be an https link of generated media" };
  const file = await fetch(source, { redirect: "error", signal });
  if (!file.ok || !file.body) { await file.body?.cancel(); return { status: 424, message: `The media host returned HTTP ${file.status}` }; }
  if (Number(file.headers.get("content-length")) > MAX_MEDIA) { await file.body.cancel(); return { status: 413, message: "The media is larger than 80 MB" }; }
  return file;
}

export default async function handler(req, res) {
  if (!authorized(req.headers["x-relay-secret"])) return error(res, 401, "authentication_error", "Unauthorized relay request");
  const { path, query } = target(req.url);
  const fromUrl = path === "/v1/files/from-url";
  const media = path === "/v1/media/from-url";
  const route = ROUTES.find(([, pattern]) => pattern.test(path));
  if (!fromUrl && !media && !route) return error(res, 404, "not_found_error", "This path is not available through the relay");
  if (!(fromUrl || media ? ["POST"] : route[0]).includes(req.method)) return error(res, 405, "invalid_request_error", "Method not allowed");
  const key = req.headers["x-api-key"];
  if (typeof key !== "string" || !key.trim()) return error(res, 401, "authentication_error", "Missing Anthropic API key");

  const stop = new AbortController();
  const close = () => { if (!res.writableFinished) stop.abort(); };
  res.once("close", close);
  let expired = false;
  const timer = setTimeout(() => { expired = true; stop.abort(); }, LIFETIME);
  let sse = false;
  try {
    const headers = { "x-api-key": key, "anthropic-version": req.headers["anthropic-version"] || "2023-06-01" };
    for (const name of ["anthropic-beta", "accept", "content-type", "idempotency-key"]) {
      if (typeof req.headers[name] === "string") headers[name] = req.headers[name];
    }
    const body = req.method === "POST" ? await read(req) : undefined;
    if (body === null) return error(res, 413, "invalid_request_error", "Request exceeds the relay size limit; send big files with /v1/files/from-url");
    let upstream;
    if (fromUrl || media) {
      upstream = media ? await mediaFromUrl(body, stop.signal) : await uploadFromUrl(body, headers, query, stop.signal);
      if (!(upstream instanceof Response)) return error(res, upstream.status, "invalid_request_error", upstream.message);
    } else {
      const url = new URL(path, UPSTREAM);
      url.search = query.toString();
      upstream = await fetch(url, { method: req.method, headers, body, redirect: "error", signal: stop.signal });
    }
    for (const name of ["content-type", "content-disposition", "request-id", "retry-after"]) {
      const value = upstream.headers.get(name);
      if (value) res.setHeader(name, value);
    }
    const length = upstream.headers.get("content-length");
    if (length && !upstream.headers.get("content-encoding")) res.setHeader("x-file-length", length);
    sse = (upstream.headers.get("content-type") || "").startsWith("text/event-stream");
    res.setHeader("cache-control", "no-store, no-transform");
    res.status(upstream.status);
    res.flushHeaders();
    if (!upstream.body) return res.end();
    if (sse) {
      // An event stream that reaches the time limit ends cleanly; the client lists the missed events and reconnects.
      for await (const chunk of Readable.fromWeb(upstream.body)) {
        if (!res.write(chunk)) await new Promise(done => { res.once("drain", done); res.once("close", done); });
      }
      return res.end();
    }
    await pipeline(Readable.fromWeb(upstream.body), res);
  } catch {
    if (res.destroyed) return;
    if (!res.headersSent) return error(res, expired ? 504 : 502, "api_error", expired ? "The relay time limit was reached" : "Anthropic upstream unavailable");
    if (sse && expired) return res.end();
    res.destroy();                                     // a cut download must look cut, never complete
  } finally {
    clearTimeout(timer);
    res.off("close", close);
  }
}
