/**
 * pw_access.js - PW App Kit v2 client for browser, Node, Vercel, and edge apps.
 *
 * The app ships no provider keys. All paid provider calls go through the PW
 * proxy, which verifies the signed-in PW user, checks the app whitelist, calls
 * the provider with proxy-held keys, and writes trusted raw usage logs.
 *
 * Usage logging model:
 *   - One successful proxy/provider call is recorded by the proxy. You do not
 *     log anything yourself.
 *   - The proxy ROLLS UP those calls server-side into one row per
 *     (task, app, user, file, model) and the cost sheet reads the finished
 *     rows. Apps and dashboards no longer combine raw rows themselves.
 *   - ALWAYS pass a task_id. It is the only thing tying a job's calls
 *     together; without one the job's volume cannot be totalled at all.
 *   - `count` = what THIS call processed. See CONNECT-TO-PW-PROXY.md section 6.
 *   - `filename` = the user's input file (never a step name); `input_unit` =
 *     the tool's Unit in the Key Map; no new input -> leave `count` blank.
 */

export const APP_NAME = "SET-YOUR-APP-NAME";
// Which kit this file came from; UPDATE-YOUR-APP.md lists what changed. Keep
// it as shipped - the only line an app edits is APP_NAME.
export const KIT_VERSION = "2026-11-27";
export const PROXY_BASE_URL = "https://pw-apps-proxy.vercel.app";

const TIMEOUT_MS = 30_000;
const AI_TIMEOUT_MS = 300_000;
const LARGE_REQUEST_CHARS = 3_500_000;

/** status: the proxy's HTTP status (undefined when no reply came back), so an
 *  app can tell "busy, try later" (429/529) from "budget used up" (422) from a
 *  bad request (400). retryAfter: the server's wait hint in seconds, if any. */
export class PWAccessError extends Error {
  constructor(message, { status, retryAfter, provider = "" } = {}) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
    this.provider = provider;
  }
}

// Optional settings, changed in the app's own code (never in this file):
//   import { settings } from "./pw_access.js";
//   settings.capacityRetries = 4;   // retry "busy" replies up to 4 times
// capacityRetries (default 0 = off): a call answered 429 (rate limited; a
// used-up key budget comes back as 422 and is never retried) or 529 (model
// overloaded) was REJECTED before anything ran, so retrying it never bills
// twice. Waits are jittered and honour Retry-After. Each app decides.
export const settings = { capacityRetries: 0 };
const CAPACITY_STATUSES = new Set([429, 529]);
const CAPACITY_BACKOFF_MS = 5_000;
const MAX_BACKOFF_MS = 60_000;

function retryAfterSeconds(r) {
  const v = Number(r?.headers?.get?.("Retry-After"));
  return Number.isFinite(v) && v >= 0 ? Math.min(v, MAX_BACKOFF_MS / 1000) : undefined;
}

function backoffMs(r, attempt) {
  const told = retryAfterSeconds(r);
  if (told !== undefined) return told * 1000;
  return Math.min(CAPACITY_BACKOFF_MS * 2 ** attempt * (0.75 + Math.random() * 0.5), MAX_BACKOFF_MS);
}

export function newTaskId(prefix = "task") {
  const safe = String(prefix || "task").replace(/[^a-zA-Z0-9_-]/g, "") || "task";
  const c = globalThis.crypto;
  const id = c?.randomUUID
    ? c.randomUUID().replace(/-/g, "")
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
  return `${safe}-${id}`;
}

function authHeaders(token) {
  return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
}

async function resolveToken(googleToken) {
  return typeof googleToken === "function" ? await googleToken() : googleToken;
}

const sessionPass = { token: "", expiry: 0 };

async function postOnce(path, token, body, timeoutMs) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  // Every call says which kit sent it, so the dashboard can show which apps
  // still run an old copy. A body field, not a header (headers need CORS).
  const sent = body && typeof body === "object" && !Array.isArray(body) && !("pw_kit" in body)
    ? { ...body, pw_kit: `js/${KIT_VERSION}` }
    : body;
  try {
    return await fetch(`${PROXY_BASE_URL}${path}`, {
      method: "POST",
      headers: authHeaders(token),
      body: JSON.stringify(sent),
      signal: ctrl.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

async function authToken(googleToken, forceNew = false) {
  if (!forceNew && sessionPass.token && Date.now() < sessionPass.expiry - 60_000) {
    return sessionPass.token;
  }

  const google = await resolveToken(googleToken);
  try {
    const r = await postOnce("/api/session", google, {}, TIMEOUT_MS);
    if (r.status === 200) {
      const data = await r.json();
      if (data.session_token) {
        sessionPass.token = data.session_token;
        sessionPass.expiry = Number(data.expires_at_ms) || 0;
        return sessionPass.token;
      }
    }
  } catch {
    // Network blip: fall back to the Google token for this call.
  }
  return google;
}

async function postJSON(path, googleToken, body, timeoutMs) {
  const retries = Math.max(0, Math.floor(Number(settings.capacityRetries) || 0));
  for (let attempt = 0; ; attempt++) {
    let r = await postOnce(path, await authToken(googleToken), body, timeoutMs);
    if (r.status === 401) {
      r = await postOnce(path, await authToken(googleToken, true), body, timeoutMs);
    }
    if (!CAPACITY_STATUSES.has(r.status) || attempt >= retries) return r;
    const wait = backoffMs(r, attempt);
    console.log(`[pw_access] ${path}: ${r.status === 529 ? "the model is overloaded" : "rate limited"}, `
      + `waiting ${Math.round(wait / 1000)}s then retrying (${retries - attempt - 1} retries left)`);
    await new Promise((res) => setTimeout(res, wait));
  }
}

export async function checkAllowedStatus(googleToken, app = APP_NAME) {
  if (!googleToken) return "denied";
  try {
    const r = await postJSON("/api/allowlist", googleToken, { app }, TIMEOUT_MS);
    if (r.status === 200) return (await r.json()).allowed ? "allowed" : "denied";
    if (r.status === 403) return "denied";
    return "error";
  } catch {
    return "error";
  }
}

export async function checkAllowed(googleToken, app = APP_NAME) {
  return (await checkAllowedStatus(googleToken, app)) === "allowed";
}

export async function logUsage(
  googleToken,
  { filename, input_unit, count, items, task_id = "", taskId = "", video_duration = "", app = APP_NAME }
) {
  try {
    const r = await postJSON(
      "/api/usage-log",
      googleToken,
      { app, filename, input_unit, count, items, task_id: task_id || taskId, video_duration },
      TIMEOUT_MS,
    );
    return r.status === 200 ? await r.json() : null;
  } catch {
    return null;
  }
}

export class UsageSession {
  constructor(
    googleToken,
    {
      filename = "",
      input_unit = "",
      count = null,
      video_duration = "",
      app = APP_NAME,
      task_id = "",
      taskId = "",
    } = {},
  ) {
    this.token = googleToken;
    this.task_id = task_id || taskId || newTaskId();
    this.filename = filename;
    this.input_unit = input_unit;
    this.count = count;
    this.video_duration = video_duration;
    this.app = app;
  }
  add() {
    return null;
  }
  async flush() {
    return {
      ok: true,
      task_id: this.task_id,
      note: "raw provider calls already logged by proxy",
    };
  }
}

function applyTaskContext(body, session = null, taskIdValue = "") {
  let id = taskIdValue;
  if (session) {
    if (!id) id = session.task_id || "";
    if (body.app === APP_NAME && session.app && session.app !== APP_NAME) body.app = session.app;
    for (const key of ["filename", "input_unit", "video_duration"]) {
      if (!body[key] && session[key]) body[key] = session[key];
    }
    if ((body.count == null || body.count === "") && session.count != null) body.count = session.count;
  }
  if (id) body.task_id = id;
}

async function raiseProxyError(name, r) {
  if (r.status === 200) return;
  // With retries off the message stays exactly as it always was.
  const retries = Math.max(0, Math.floor(Number(settings.capacityRetries) || 0));
  if (CAPACITY_STATUSES.has(r.status) && retries > 0) {
    throw new PWAccessError(
      `The ${name} model ${r.status === 529 ? "is busy right now" : "is rate limiting us"} and did not recover `
      + `after ${retries + 1} attempts. Nothing is wrong with the input - try again in a few minutes.`,
      { status: r.status, retryAfter: retryAfterSeconds(r), provider: name });
  }
  throw new PWAccessError(`${name} proxy ${r.status}: ${(await r.text()).slice(0, 300)}`,
    { status: r.status, provider: name });
}

async function uploadLargeJson(googleToken, app, request, providerName) {
  const requestJson = JSON.stringify(request);
  if (requestJson.length <= LARGE_REQUEST_CHARS) return "";

  const up = await postJSON("/api/gemini/upload-url", googleToken, { app }, TIMEOUT_MS);
  if (up.status !== 200) {
    throw new PWAccessError(`${providerName} upload-url ${up.status}: ${(await up.text()).slice(0, 300)}`);
  }
  const { upload_url } = await up.json();
  const pr = await fetch(upload_url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: requestJson,
  });
  if (pr.status !== 200) {
    throw new PWAccessError(`${providerName} upload ${pr.status}: ${(await pr.text()).slice(0, 300)}`);
  }
  return (await pr.json()).url || "";
}

// ---------------------------------------------------------------------------
// Media offload. Vercel bills every byte an app sends INTO the proxy, so
// pushing base64 images, PDFs and video *through* it is the largest line on the
// hosting bill. We upload the raw bytes once, straight to the proxy's private
// Google storage bucket, and send only a link:
//   Gemini       reads the file from Google storage itself
//   GPT, Claude  the proxy fetches it from storage (not billed as transfer)
// Files delete themselves after 7 days. Apps change nothing — keep sending
// inline data as before and this swaps it underneath. With an older proxy, or
// on any failure, the request goes inline exactly as before.
// ---------------------------------------------------------------------------
const MEDIA_OFFLOAD_MIN_BYTES = 40_000;    // real payloads are many small crops
const MEDIA_OFFLOAD_MIN_TOTAL = 300_000;   // two round trips per part must be worth it
const MEDIA_OFFLOAD_MAX_PARTS = 24;        // bound the added latency
const MEDIA_UPLOAD_WORKERS = 6;
// What Google storage takes. Gemini reads all of these; GPT and Claude take the
// images and PDFs.
const STORAGE_TYPES = new Set([
  "application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif",
  "video/mp4", "video/quicktime", "video/webm", "video/mpeg",
  "audio/mpeg", "audio/wav", "audio/mp4", "audio/aac", "audio/ogg", "audio/flac",
]);
const IMAGE_PDF_TYPES = new Set(["application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"]);
// The older proxy store (Vercel Blob): Gemini only, used when the proxy has no
// storage route yet, and only for these types.
const OFFLOADABLE = new Set(["application/pdf", "image/png", "image/jpeg", "image/webp"]);
const DATA_URL = /^data:([\w/+.-]+);base64,([\s\S]*)$/;
let storageRouteMissing = false;

/** One line so an offload that does nothing is visible instead of silent. */
function offloadNote(msg) {
  try { console.log(`[pw_access] media offload: ${msg}`); } catch (_) { /* ignore */ }
}

function b64ToBytes(b64) {
  if (typeof Buffer !== "undefined") return Buffer.from(b64, "base64");
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** Upload one file straight to Google storage; return its gs:// link, or ""
 *  when the proxy has no storage route (older proxy) or the upload fails. */
async function uploadToStorage(googleToken, app, bytes, contentType) {
  if (storageRouteMissing) return "";
  const up = await postJSON("/api/files/upload-url", googleToken,
    { app, content_type: contentType }, TIMEOUT_MS);
  if (up.status === 404) { storageRouteMissing = true; return ""; }  // older proxy
  if (up.status !== 200) return "";
  const info = await up.json();
  if (!info.gs_uri) return "";
  const pr = await fetch(info.upload_url, {
    method: "PUT", headers: { "Content-Type": contentType }, body: bytes,
  });
  if (pr.status !== 200 && pr.status !== 201) {
    offloadNote(`storage upload failed ${pr.status}: ${(await pr.text()).slice(0, 120)}`);
    return "";
  }
  return info.gs_uri;
}

/** Upload one file to the older proxy store (Gemini fallback). */
async function uploadMedia(googleToken, app, bytes, contentType) {
  const up = await postJSON("/api/gemini/upload-url", googleToken,
    { app, content_type: contentType }, TIMEOUT_MS);
  if (up.status !== 200) return "";
  const info = await up.json();
  if (!info.pathname) return "";
  const pr = await fetch(info.upload_url, {
    method: "PUT", headers: { "Content-Type": contentType }, body: bytes,
  });
  if (pr.status !== 200) {
    throw new PWAccessError(`media upload ${pr.status}: ${(await pr.text()).slice(0, 200)}`);
  }
  // The store returns where the object actually landed; that can differ from the
  // pathname we requested. uploadLargeJson has always used this value.
  let body = {};
  try { body = await pr.json(); } catch (_) { /* non-JSON */ }
  return body.url || body.pathname || info.pathname;
}

/** `found` lists every inline media part as { bytes, mime, apply }. Uploads the
 *  ones worth moving (size rules above), several at a time, and calls
 *  apply(ref) with { gs_uri | pathname, mime_type }. Returns how many moved.
 *  Never throws: a part that cannot be moved simply stays inline. */
async function offloadAll(googleToken, app, found, label, blobFallback = false) {
  const small = found.filter((f) => f.bytes.length < MEDIA_OFFLOAD_MIN_BYTES).length;
  let cands = found.filter((f) => f.bytes.length >= MEDIA_OFFLOAD_MIN_BYTES);
  if (!cands.length) {
    if (small) offloadNote(`${label}: nothing offloaded — ${small} media part(s) below ${MEDIA_OFFLOAD_MIN_BYTES / 1000} KB`);
    return 0;
  }
  const total = cands.reduce((n, c) => n + c.bytes.length, 0);
  if (total < MEDIA_OFFLOAD_MIN_TOTAL) {
    offloadNote(`${label}: skipped — only ${Math.round(total / 1024)} KB of media, below the ${Math.round(MEDIA_OFFLOAD_MIN_TOTAL / 1024)} KB floor`);
    return 0;
  }
  // Biggest first, so a capped request still sheds the most bytes.
  cands.sort((a, b) => b.bytes.length - a.bytes.length);
  if (cands.length > MEDIA_OFFLOAD_MAX_PARTS) {
    offloadNote(`${label}: capping at ${MEDIA_OFFLOAD_MAX_PARTS} of ${cands.length} parts to bound latency`);
    cands = cands.slice(0, MEDIA_OFFLOAD_MAX_PARTS);
  }

  const store = async (c) => {
    try {
      const gsUri = await uploadToStorage(googleToken, app, c.bytes, c.mime);
      if (gsUri) return { gs_uri: gsUri, mime_type: c.mime };
      if (blobFallback && OFFLOADABLE.has(c.mime)) {
        const pathname = await uploadMedia(googleToken, app, c.bytes, c.mime);
        if (pathname) return { pathname, mime_type: c.mime };
      }
    } catch (e) {
      offloadNote(`${label}: a part stayed inline after an error: ${e.message}`);
    }
    return null;
  };
  const refs = [];
  for (let i = 0; i < cands.length; i += MEDIA_UPLOAD_WORKERS) {
    refs.push(...await Promise.all(cands.slice(i, i + MEDIA_UPLOAD_WORKERS).map(store)));
  }
  let moved = 0, bytes = 0, where = "";
  cands.forEach((c, i) => {
    if (!refs[i]) return;
    c.apply(refs[i]);
    moved++; bytes += c.bytes.length;
    where = where || (refs[i].gs_uri ? "Google storage" : "the proxy store");
  });
  offloadNote(moved
    ? `${label}: offloaded ${moved} part(s), ${Math.round(bytes / 1024)} KB now read from ${where}`
    : `${label}: nothing offloaded (older proxy or upload failed); sending inline as before`);
  return moved;
}

/** Gemini: replace large inlineData parts with file_ref parts. */
async function offloadMediaParts(googleToken, app, request) {
  const contents = (request || {}).contents || [];
  if (!contents.length) return request;
  try {
    const out = JSON.parse(JSON.stringify(contents));
    const found = [];
    for (const content of out) {
      for (const part of content.parts || []) {
        const blob = (part || {}).inlineData || (part || {}).inline_data;
        if (!blob || !blob.data) continue;
        const mime = blob.mimeType || blob.mime_type || "";
        if (!STORAGE_TYPES.has(mime)) continue;
        found.push({
          bytes: b64ToBytes(blob.data), mime,
          apply: (ref) => { delete part.inlineData; delete part.inline_data; part.file_ref = ref; },
        });
      }
    }
    if (!(await offloadAll(googleToken, app, found, "gemini", true))) return request;
    return { ...request, contents: out };
  } catch (e) {
    offloadNote(`gemini: fell back to inline after an error: ${e.message}`);
    return request;
  }
}

/** Claude: base64 image/document sources become gs:// url sources. */
async function offloadClaudeMedia(googleToken, app, request) {
  const messages = (request || {}).messages || [];
  try {
    const out = JSON.parse(JSON.stringify(messages));
    const found = [];
    for (const m of out) {
      if (!m || !Array.isArray(m.content)) continue;
      for (const part of m.content) {
        const src = (part || {}).source || {};
        if (!["image", "document"].includes(part.type) || src.type !== "base64") continue;
        if (!IMAGE_PDF_TYPES.has(src.media_type) || !src.data) continue;
        found.push({
          bytes: b64ToBytes(src.data), mime: src.media_type,
          apply: (ref) => { part.source = { type: "url", url: ref.gs_uri }; },
        });
      }
    }
    if (!(await offloadAll(googleToken, app, found, "claude"))) return request;
    return { ...request, messages: out };
  } catch (e) {
    offloadNote(`claude: fell back to inline after an error: ${e.message}`);
    return request;
  }
}

/** GPT: data-URL images and PDF files become gs:// links. */
async function offloadOpenAIMedia(googleToken, app, request) {
  const messages = (request || {}).messages || [];
  try {
    const out = JSON.parse(JSON.stringify(messages));
    const found = [];
    for (const m of out) {
      if (!m || !Array.isArray(m.content)) continue;
      for (const part of m.content) {
        if (part && part.type === "image_url") {
          const d = DATA_URL.exec(((part.image_url || {}).url) || "");
          if (!d || !IMAGE_PDF_TYPES.has(d[1])) continue;
          found.push({
            bytes: b64ToBytes(d[2]), mime: d[1],
            apply: (ref) => { part.image_url = { ...part.image_url, url: ref.gs_uri }; },
          });
        } else if (part && part.type === "file") {
          const f = part.file || {};
          const d = DATA_URL.exec(f.file_data || "");
          if (!d || !IMAGE_PDF_TYPES.has(d[1])) continue;
          found.push({
            bytes: b64ToBytes(d[2]), mime: d[1],
            apply: (ref) => { part.file = { file_id: ref.gs_uri, ...(f.filename ? { filename: f.filename } : {}) }; },
          });
        }
      }
    }
    if (!(await offloadAll(googleToken, app, found, "gpt"))) return request;
    return { ...request, messages: out };
  } catch (e) {
    offloadNote(`gpt: fell back to inline after an error: ${e.message}`);
    return request;
  }
}

export async function geminiGenerate(
  googleToken,
  {
    model,
    request,
    filename = "",
    input_unit = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, request, filename, input_unit, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  // Send big media by reference first; the whole-request detour is usually
  // unnecessary afterwards.
  request = await offloadMediaParts(googleToken, body.app, request);
  body.request = request;
  const blobUrl = await uploadLargeJson(googleToken, body.app, request, "gemini");
  if (blobUrl) {
    delete body.request;
    body.request_blob_url = blobUrl;
  }
  const r = await postJSON("/api/gemini/generate", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("gemini", r);
  return await r.json();
}

export async function mathpixOcr(
  googleToken,
  { request, filename = "", count = 1, task_id = "", taskId = "", video_duration = "", app = APP_NAME, session = null },
) {
  const body = { app, request, filename, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  // A big inline image goes to Google storage and Mathpix gets a link, so its
  // bytes never pass through Vercel. Nothing changes for the app.
  const sent = await offloadMathpixSrc(googleToken, app, request);
  let r;
  if (sent !== request) {
    r = await postJSON("/api/mathpix/ocr", googleToken, { ...body, request: sent }, AI_TIMEOUT_MS);
    if (await mathpixNeedsInlineRetry(r)) {
      // Older proxy: it passed the storage link to Mathpix unread.
      offloadNote("mathpix: proxy cannot read storage yet, sent inline");
      r = await postJSON("/api/mathpix/ocr", googleToken, body, AI_TIMEOUT_MS);
    }
  } else {
    r = await postJSON("/api/mathpix/ocr", googleToken, body, AI_TIMEOUT_MS);
  }
  await raiseProxyError("mathpix", r);
  return await r.json();
}

const MATHPIX_IMAGE = /^data:(image\/(?:png|jpeg|gif|webp));base64,([\s\S]*)$/;

/** The request with a big data: URI `src` swapped for a gs:// link, or the
 *  same object unchanged (small image, URL src, or upload failed). */
async function offloadMathpixSrc(googleToken, app, request) {
  try {
    const src = request && typeof request.src === "string" ? request.src : "";
    const m = MATHPIX_IMAGE.exec(src);
    if (!m) return request;
    // base64 is 4/3 of the bytes; skip decoding small images entirely.
    if (Math.floor(m[2].length * 3 / 4) < MEDIA_OFFLOAD_MIN_TOTAL) return request;
    const bytes = b64ToBytes(m[2]);
    const gsUri = await uploadToStorage(googleToken, app, bytes, m[1]);
    if (!gsUri) return request;
    offloadNote(`mathpix: 1 image (${Math.round(bytes.length / 1024)} KB) sent via storage`);
    return { ...request, src: gsUri };
  } catch (e) {
    offloadNote(`mathpix: kept inline (${e && e.message})`);
    return request;
  }
}

/** True when the proxy did not read the storage link itself (older proxy) and
 *  the call failed or Mathpix could not fetch the image. */
async function mathpixNeedsInlineRetry(r) {
  let data;
  try { data = await r.clone().json(); } catch { return r.status !== 200; }
  if (!data || typeof data !== "object" || data.src_from_storage) return false;
  const result = data.result && typeof data.result === "object" ? data.result : {};
  return r.status !== 200 || Boolean(result.error);
}

export async function sarvamTts(
  googleToken,
  { request, filename = "", count = null, task_id = "", taskId = "", video_duration = "", app = APP_NAME, session = null },
) {
  const body = { app, request, filename, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/sarvam/tts", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("sarvam", r);
  return await r.json();
}

/**
 * Call a Sarvam chat model through the proxy.
 *
 * `request` is the raw Sarvam chat body - OpenAI-compatible, so
 * { messages: [...], temperature: 0.2, max_tokens: 2048 }. It is sent
 * unchanged and the reply comes back unchanged under result.result.
 *
 * Models: sarvam-105b (default), gemma4, glm5.3, glm5.3-flash,
 * deepseekv4.1-flash. api_version "v2" opts into Sarvam's beta API and needs
 * beta access on the account; leave it at "v1" unless you know otherwise.
 *
 * Streaming is not supported - the proxy answers with one JSON object.
 */
export async function sarvamChat(
  googleToken,
  {
    request,
    model = "sarvam-105b",
    api_version = "v1",
    apiVersion = "",
    filename = "",
    input_unit = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = {
    app, model, api_version: apiVersion || api_version,
    request, filename, input_unit, count, video_duration,
  };
  applyTaskContext(body, session, task_id || taskId);
  const blobUrl = await uploadLargeJson(googleToken, body.app, request, "sarvam");
  if (blobUrl) {
    delete body.request;
    body.request_blob_url = blobUrl;
  }
  const r = await postJSON("/api/sarvam/chat", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("sarvam", r);
  return await r.json();
}

export async function elevenLabsTts(
  googleToken,
  {
    voice_id,
    request,
    output_format = "mp3_44100_128",
    filename = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, voice_id, request, output_format, filename, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/elevenlabs/tts", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("elevenlabs", r);
  return await r.json();
}

// Over this, an inline clip would brush Vercel's ~4.5 MB inbound body cap once
// base64 adds its third, so we refuse instead of letting it fail as a 413.
const INLINE_AUDIO_LIMIT = 3 * 1024 * 1024;

function bytesToB64(bytes) {
  if (typeof Buffer !== "undefined") return Buffer.from(bytes).toString("base64");
  let bin = "";
  const u8 = new Uint8Array(bytes);
  for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i]);
  return btoa(bin);
}

/**
 * One caller-supplied clip -> a reference the proxy accepts.
 *
 * This module stays isomorphic (browser, Node, edge), so it never reads from
 * disk: pass a File/Blob, or { bytes, mime_type }, or a reference already
 * shaped for the proxy ({ gs_uri } / { audio_base64, mime_type }). A Node
 * caller reads the file itself and passes the bytes.
 *
 * The storage link is preferred every time — those bytes go straight to the
 * bucket and are never billed as Vercel origin transfer. Inline base64 is only
 * a fallback for a small clip against an older proxy.
 */
async function audioRef(googleToken, app, item, label) {
  let bytes;
  let mime = "";
  let name = "";

  if (item && typeof item === "object" && (item.gs_uri || item.audio_base64)) {
    return item;                                   // already a proxy reference
  }
  if (typeof Blob !== "undefined" && item instanceof Blob) {
    bytes = new Uint8Array(await item.arrayBuffer());
    mime = item.type || "";
    name = item.name || "";
    if (!mime) throw new PWAccessError(`${label}: this Blob has no type — set it, or pass { bytes, mime_type }`);
  } else if (item && typeof item === "object" && item.bytes) {
    bytes = item.bytes;
    mime = item.mime_type || "";
    name = item.filename || "";
    if (!mime) throw new PWAccessError(`${label}: 'mime_type' is required with 'bytes'`);
  } else {
    throw new PWAccessError(
      `${label}: pass a File/Blob, { bytes, mime_type }, or { gs_uri } — `
      + "this module cannot read file paths",
    );
  }

  const gsUri = await uploadToStorage(googleToken, app, bytes, mime);
  if (gsUri) return { gs_uri: gsUri, mime_type: mime, ...(name ? { filename: name } : {}) };

  const size = bytes.byteLength ?? bytes.length ?? 0;
  if (size > INLINE_AUDIO_LIMIT) {
    throw new PWAccessError(
      `${label}: ${(size / 1048576).toFixed(1)} MB cannot be sent inline and the `
      + "proxy storage route is unavailable — update the proxy",
    );
  }
  offloadNote(`${label}: storage unavailable, sending ${size} bytes inline`);
  return {
    audio_base64: bytesToB64(bytes),
    mime_type: mime,
    ...(name ? { filename: name } : {}),
  };
}

/** Upload one audio clip to Google storage and return its gs:// link.
 *  Exported for apps that want to upload once and reuse the link. */
export async function uploadAudio(googleToken, { audio, app = APP_NAME }) {
  const ref = await audioRef(googleToken, app, audio, "audio");
  if (!ref.gs_uri) throw new PWAccessError("proxy storage upload failed — cannot send this clip");
  return ref.gs_uri;
}

/**
 * Find the closest Voice Library matches for a reference clip.
 *
 * Returns the upstream body under `.result`: { voices: [...], has_more }. Each
 * voice has a voice_id and a preview_url, so you can audition candidates and
 * then pass the chosen voice_id to elevenLabsTts().
 *
 * similarity_threshold is 0-2 and SMALLER means more similar; top_k is 1-100.
 */
export async function elevenLabsSimilarVoices(
  googleToken,
  {
    audio,
    similarity_threshold = null,
    top_k = null,
    filename = "",
    task_id = "",
    taskId = "",
    app = APP_NAME,
    session = null,
  },
) {
  const ref = await audioRef(googleToken, app, audio, "audio");
  const body = {
    app,
    audio: ref,
    similarity_threshold,
    top_k,
    filename: filename || ref.filename || "",
  };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/elevenlabs/similar-voices", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("elevenlabs", r);
  return await r.json();
}

/**
 * Create an Instant Voice Clone in PW's ElevenLabs workspace.
 *
 * `files` is one clip or an array of them (File/Blob, { bytes, mime_type }, or
 * { gs_uri }). `consent` must say whose voice this is and who confirmed they
 * agreed; the proxy records both against the new voice_id:
 *
 *   consent: { speaker: "Atul Kumar (Physics faculty)",
 *              authorized_by: "atul.kumar@pw.live" }
 *
 * Returns { voice_id, requires_verification, ... }. CHECK requires_verification
 * before using the voice: when it is true, ElevenLabs will not synthesise with
 * it until it has been verified in the dashboard, and elevenLabsTts() will
 * fail. The response then carries a `note` saying so.
 */
export async function elevenLabsAddVoice(
  googleToken,
  {
    name,
    files,
    consent,
    description = "",
    labels = null,
    remove_background_noise = null,
    filename = "",
    task_id = "",
    taskId = "",
    app = APP_NAME,
    session = null,
  },
) {
  const items = Array.isArray(files) ? files : [files];
  if (!items.length) throw new PWAccessError("files: at least one audio sample is required");
  const refs = [];
  for (let i = 0; i < items.length; i++) {
    // Sequential on purpose: several multi-MB PUTs at once on a teacher's
    // laptop connection is slower than one at a time, not faster.
    refs.push(await audioRef(googleToken, app, items[i], `files[${i}]`));
  }
  const body = {
    app,
    name,
    files: refs,
    consent,
    description,
    labels,
    remove_background_noise,
    filename: filename || refs[0].filename || "",
  };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/elevenlabs/voices/add", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("elevenlabs", r);
  return await r.json();
}

export async function claudeGenerate(
  googleToken,
  {
    model,
    request,
    filename = "",
    input_unit = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, request, filename, input_unit, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  // Send big images/PDFs by link; only then decide if the remainder still needs
  // the whole-request detour (usually it no longer does).
  request = await offloadClaudeMedia(googleToken, body.app, request);
  body.request = request;
  const blobUrl = await uploadLargeJson(googleToken, body.app, request, "claude");
  if (blobUrl) {
    delete body.request;
    body.request_blob_url = blobUrl;
  }
  const r = await postJSON("/api/claude/generate", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("claude", r);
  return await r.json();
}

export async function geminiTts(
  googleToken,
  {
    text,
    voice = "Kore",
    model = "gemini-3.1-flash-tts-preview",
    filename = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, text, voice, filename, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/gemini/tts", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("gemini tts", r);
  return await r.json();
}

export async function geminiImage(
  googleToken,
  {
    prompt,
    model = "gemini-3.1-flash-image",
    filename = "",
    count = 1,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, prompt, filename, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/gemini/image", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("gemini image", r);
  return await r.json();
}

/**
 * Call a ChatGPT model through the proxy.
 *
 * `request` is a native OpenAI chat.completions body and is sent through
 * unchanged, e.g. { messages: [{ role: "user", content: "hi" }] }. Images and
 * PDFs go in as base64 data URLs in the usual OpenAI content-part form.
 * Models: gpt-5.6-luna-ard-content | gpt-5.6-sol-ard-content |
 * gpt-5.6-terra-ard-content. Check what is live: GET /api/gpt/models.
 */
export async function gptGenerate(
  googleToken,
  {
    request,
    model = "gpt-5.6-luna-ard-content",
    filename = "",
    input_unit = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, request, filename, input_unit, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  // Send big images/PDFs by link; only then decide if the remainder still needs
  // the whole-request detour (usually it no longer does).
  request = await offloadOpenAIMedia(googleToken, body.app, request);
  body.request = request;
  const blobUrl = await uploadLargeJson(googleToken, body.app, request, "gpt");
  if (blobUrl) {
    delete body.request;
    body.request_blob_url = blobUrl;
  }
  const r = await postJSON("/api/gpt/generate", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("gpt", r);
  return await r.json();
}

/**
 * Call OpenAI text-to-speech through the proxy.
 * Voices: alloy | echo | fable | onyx | nova | shimmer.
 * Models: tts-ard-content (standard) | tts-hd-ard-content (higher quality).
 * Returns { result: { audio_base64, content_type }, ... }.
 */
export async function gptTts(
  googleToken,
  {
    text,
    voice = "alloy",
    model = "tts-ard-content",
    response_format = "mp3",
    filename = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, text, voice, response_format, filename, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/gpt/tts", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("gpt tts", r);
  return await r.json();
}

/**
 * Call OpenAI image generation through the proxy.
 * Returns { result: { images: [{ image_base64 | url, content_type }],
 * revised_prompt }, ... }. `count` is the number of images (n).
 */
export async function gptImage(
  googleToken,
  {
    prompt,
    model = "gpt-image-2-litellm",
    size = "",
    quality = "",
    filename = "",
    count = 1,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, prompt, size, quality, filename, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  const r = await postJSON("/api/gpt/image", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("gpt image", r);
  return await r.json();
}

/**
 * Call Gemini WITHOUT the OpenAI translation.
 *
 * Use when the request or reply needs Gemini-native fields the normal path
 * cannot carry: tools (codeExecution, grounding), audioTranscriptionConfig
 * (word timestamps), safetySettings, speechConfig, cachedContent.
 * `request` is a native generateContent body, sent unchanged; `result` is the
 * provider reply unchanged.
 *
 * geminiGenerate() stays correct for ordinary text and image prompts.
 */
export async function geminiNative(
  googleToken,
  {
    model,
    request,
    filename = "",
    input_unit = "",
    count = null,
    task_id = "",
    taskId = "",
    video_duration = "",
    app = APP_NAME,
    session = null,
  },
) {
  const body = { app, model, request, filename, input_unit, count, video_duration };
  applyTaskContext(body, session, task_id || taskId);
  request = await offloadMediaParts(googleToken, body.app, request);
  body.request = request;
  const blobUrl = await uploadLargeJson(googleToken, body.app, request, "gemini native");
  if (blobUrl) {
    delete body.request;
    body.request_blob_url = blobUrl;
  }
  const r = await postJSON("/api/gemini/native", googleToken, body, AI_TIMEOUT_MS);
  await raiseProxyError("gemini native", r);
  return await r.json();
}
