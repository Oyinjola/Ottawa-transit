// Stores the newest summaries sent by the server, and hands them to visitors.
// It never contacts OC Transpo and holds no OC Transpo key.
import { DurableObject } from "cloudflare:workers";

const MAX_BYTES = 1_500_000;
const CACHE_SECONDS = { live: 15, arrivals: 15, stops: 3600 };
const memory = new Map(); // saves storage requests when many people are watching

export class Board extends DurableObject {
  async save(name, body, at) {
    await this.ctx.storage.put(name, { body, at });
  }
  async load(name) {
    return (await this.ctx.storage.get(name)) ?? null;
  }
}

const board = (env) => env.BOARD.get(env.BOARD.idFromName("main"), { locationHint: "enam" });

function problem(status, error) {
  return Response.json({ error }, { status, headers: { "Cache-Control": "no-store" } });
}

async function sameToken(given, expected) {
  const digest = (text) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return crypto.subtle.timingSafeEqual(await digest(given), await digest(expected));
}

async function receive(request, env, name) {
  const given = request.headers.get("Authorization")?.replace(/^Bearer /, "") ?? "";
  if (!env.UPLOAD_TOKEN || !(await sameToken(given, env.UPLOAD_TOKEN))) {
    return problem(401, "wrong_token");
  }
  if (Number(request.headers.get("Content-Length") ?? 0) > MAX_BYTES) return problem(413, "too_big");
  const body = await request.arrayBuffer();
  const start = new Uint8Array(body, 0, Math.min(2, body.byteLength));
  if (body.byteLength > MAX_BYTES) return problem(413, "too_big");
  if (start[0] !== 0x1f || start[1] !== 0x8b) return problem(400, "not_gzip");
  await board(env).save(name, body, Date.now());
  memory.delete(name);
  return Response.json({ ok: true });
}

async function show(request, env, name) {
  const now = Date.now();
  let entry = memory.get(name);
  if (!entry || entry.until < now) {
    const saved = await board(env).load(name);
    if (!saved) return problem(404, "no_data_yet");
    entry = { ...saved, until: now + CACHE_SECONDS[name] * 1000 };
    memory.set(name, entry);
  }
  const headers = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": `public, max-age=${CACHE_SECONDS[name]}`,
    ETag: `"${name}-${entry.at}"`,
    "X-Server-Time": String(now),
    "X-Content-Type-Options": "nosniff",
  };
  if (request.headers.get("If-None-Match")?.includes(headers.ETag)) {
    return new Response(null, { status: 304, headers });
  }
  headers["Content-Encoding"] = "gzip";
  return new Response(entry.body, { headers, encodeBody: "manual" });
}

export default {
  async fetch(request, env) {
    const name = new URL(request.url).pathname.match(/^\/api\/([a-z]+)$/)?.[1];
    if (!name || !Object.hasOwn(CACHE_SECONDS, name)) return problem(404, "not_found");
    try {
      if (request.method === "GET") return await show(request, env, name);
      if (request.method === "PUT") return await receive(request, env, name);
      return problem(405, "not_allowed");
    } catch (error) {
      console.error(error?.message);
      const limited = /free tier|exceeded|limit/i.test(error?.message ?? "");
      return problem(limited ? 429 : 503, limited ? "daily_limit" : "unavailable");
    }
  },
};
