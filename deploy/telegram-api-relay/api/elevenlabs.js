import { Readable } from "node:stream";

export const config = {
  api: { bodyParser: false },
};

const ALLOWED = [
  { method: "GET", pattern: /^v[12]\/voices$/ },
  { method: "GET", pattern: /^v1\/shared-voices$/ },
  { method: "GET", pattern: /^v1\/user\/subscription$/ },
  { method: "POST", pattern: /^v1\/speech-to-text$/ },
  { method: "POST", pattern: /^v1\/text-to-speech\/[A-Za-z0-9_-]{3,100}$/ },
  { method: "POST", pattern: /^v1\/text-to-speech\/[A-Za-z0-9_-]{3,100}\/with-timestamps$/ },
  // Sound effects (the studio's SFX for Vox films and the Pro / Claude engines).
  { method: "POST", pattern: /^v1\/sound-generation$/ },
];

const CATALOG_QUERY = new Set([
  "language", "locale", "page_size", "page", "next_page_token", "search",
  "category", "gender", "age", "accent", "use_cases", "descriptives",
  "featured", "sort", "voice_type", "collection_id", "include_total_count",
]);

export function upstreamUrl(path, query = {}) {
  const target = new URL(`https://api.elevenlabs.io/${path}`);
  if (/^v[12]\/voices$|^v1\/shared-voices$/.test(path)) {
    for (const [key, value] of Object.entries(query)) {
      if (!CATALOG_QUERY.has(key)) continue;
      for (const item of Array.isArray(value) ? value : [value]) {
        if (typeof item === "string" && item.length <= 500) target.searchParams.append(key, item);
      }
    }
  }
  if (path === "v1/sound-generation" && typeof query.output_format === "string" && /^[a-z0-9_]{3,40}$/.test(query.output_format)) {
    target.searchParams.set("output_format", query.output_format);
  }
  return target;
}

function requestKey(req) {
  const value = req.headers["xi-api-key"];
  return Array.isArray(value) ? value[0] : value;
}

function requestedPath(req) {
  const raw = req.query?.path;
  const value = Array.isArray(raw) ? raw.join("/") : typeof raw === "string" ? raw : "";
  return decodeURIComponent(value).replace(/^\/+/, "");
}

function copyResponseHeaders(upstream, res) {
  for (const name of ["content-type", "content-length", "request-id", "character-cost"]) {
    const value = upstream.headers.get(name);
    if (value) res.setHeader(name, value);
  }
}

export default async function handler(req, res) {
  try {
    const serverKey = process.env.ELEVENLABS_API_KEY;
    if (!serverKey) {
      return res.status(503).json({ error: { message: "ElevenLabs relay is not configured" } });
    }
    if (requestKey(req) !== serverKey) {
      return res.status(401).json({ error: { message: "Unauthorized" } });
    }

    const path = requestedPath(req);
    const method = String(req.method || "GET").toUpperCase();
    if (!ALLOWED.some((rule) => rule.method === method && rule.pattern.test(path))) {
      return res.status(404).json({ error: { message: "ElevenLabs route is not allowed" } });
    }

    const headers = { "xi-api-key": serverKey };
    for (const name of ["accept", "content-type", "content-length"]) {
      const value = req.headers[name];
      if (typeof value === "string") headers[name] = value;
    }

    const options = { method, headers, signal: AbortSignal.timeout(290_000) };
    if (method !== "GET" && method !== "HEAD") {
      options.body = Readable.toWeb(req);
      options.duplex = "half";
    }

    const upstream = await fetch(upstreamUrl(path, req.query), options);
    copyResponseHeaders(upstream, res);
    res.status(upstream.status);
    if (!upstream.body) return res.end();
    Readable.fromWeb(upstream.body).pipe(res);
  } catch (error) {
    console.error("elevenlabs_relay_error", error instanceof Error ? error.message : "unknown");
    if (!res.headersSent) return res.status(502).json({ error: { message: "ElevenLabs upstream failed" } });
    res.end();
  }
}
