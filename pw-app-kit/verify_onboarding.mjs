/**
 * verify_onboarding.mjs - PW App Kit self-check.
 *
 * Run it from your app's folder (the one holding your copy of pw_access.js),
 * wherever the kit folder is:
 *
 *   node pw-app-kit/verify_onboarding.mjs [path/to/.env] [google_token] [--client=path/to/pw_access.js]
 *
 * Same checks as verify_onboarding.py: finds THIS APP's pw_access.js (never
 * the kit's own blank copy) and says which file it checked; APP_NAME and
 * KIT_VERSION; the proxy knows the app; no provider keys in the .env or in
 * source files; old combined-logging code; optional live allowlist check.
 */

import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { basename, dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const KIT_DIR = dirname(fileURLToPath(import.meta.url));
const skipDirs = new Set([".git", "node_modules", "__pycache__", "dist", "build", ".venv", "venv", "env",
  "site-packages", ".next", ".vercel"]);
const codeExt = /\.(py|js|jsx|ts|tsx|mjs|cjs)$/i;
const providers = /GEMINI|MATHPIX|SARVAM|ELEVEN|ANTHROPIC|CLAUDE|LITELLM|OPENAI/i;
// A setting is a secret only when its name says so, as a whole word:
// GEMINI_API_KEY and MATHPIX_APP_ID are; GEMINI_MODEL and CLAUDE_MAX_TOKENS are not.
const secretWords = /(^|_)(API_?KEY|KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIALS?|APP_ID)(_|$)/i;
// Values that are provider keys whatever they are called.
const keyShapes = /\bsk-ant-[A-Za-z0-9_-]{20,}|\bsk[-_](?:proj-)?[A-Za-z0-9_-]{20,}|\bAIza[0-9A-Za-z_-]{35}/;
// Old combined logging. A bare ".flush()" is not one (files flush too); it is
// only reported in a file that also uses UsageSession.
const oldPatterns = ["log:false", '"log": false', "'log': false", "/api/usage-log", "log_usage(", "logUsage("];

const args = process.argv.slice(2).filter((a) => !a.startsWith("--client="));
const explicit = (process.argv.slice(2).find((a) => a.startsWith("--client=")) || "").slice(9);
const envPath = args[0] || ".env";
const token = args[1] || "";
let ok = true;

const inKit = (p) => resolve(p).toLowerCase().startsWith(KIT_DIR.toLowerCase() + sep);

function* walkFiles(root, test) {
  let entries = [];
  try { entries = readdirSync(root); } catch { return; }
  for (const entry of entries) {
    if (skipDirs.has(entry)) continue;
    const path = join(root, entry);
    if (inKit(path)) continue;
    let st;
    try { st = statSync(path); } catch { continue; }
    if (st.isDirectory()) yield* walkFiles(path, test);
    else if (test(entry, st)) yield path;
  }
}

function findClient() {
  if (explicit) return existsSync(explicit) ? { found: [explicit] } : { found: [], problem: `--client file not found: ${explicit}` };
  if (existsSync("pw_access.js") && !inKit("pw_access.js")) return { found: [resolve("pw_access.js")] };
  const found = [...walkFiles(".", (name) => name === "pw_access.js")];
  if (!found.length) {
    return { found, problem: "no pw_access.js found in this project (outside the kit folder). Copy "
      + "pw-app-kit/pw_access.js into your app, or pass --client=path/to/pw_access.js" };
  }
  if (found.length > 1) return { found, problem: "more than one pw_access.js found; pass --client=path/to/the/one/your/app/uses" };
  return { found };
}

const constant = (text, name) => (new RegExp(`export const ${name}\\s*=\\s*"([^"]*)"`).exec(text) || [])[1];
const mask = (s) => (s.length > 12 ? `${s.slice(0, 6)}...${s.slice(-3)}` : "...");

function scanEnvForKeys(path) {
  const leaked = [];
  if (!existsSync(path)) return leaked;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const s = line.trim();
    if (!s || s.startsWith("#") || !s.includes("=")) continue;
    const eq = s.indexOf("=");
    const name = s.slice(0, eq).trim();
    const value = s.slice(eq + 1).trim().replace(/^['"]|['"]$/g, "");
    if (!value) continue;
    if ((providers.test(name) && secretWords.test(name)) || keyShapes.test(value)) leaked.push(name);
  }
  return leaked;
}

function scanSourceForKeys() {
  const hits = [];
  const files = walkFiles(".", (name, st) => (codeExt.test(name) || /\.(json|ya?ml|toml|cfg|ini)$/i.test(name))
    && !/lock\.json$|\.lock$/i.test(name) && st.size <= 2_000_000);
  for (const path of files) {
    const lines = readFileSync(path, "utf8").split(/\r?\n/);
    const i = lines.findIndex((l) => keyShapes.test(l));
    if (i >= 0) hits.push(`${path}:${i + 1}: ${mask(keyShapes.exec(lines[i])[0])}`);
    if (hits.length >= 20) break;
  }
  return hits;
}

function scanOldPatterns() {
  const hits = [];
  for (const path of walkFiles(".", (name) => codeExt.test(name))) {
    if (["pw_access.py", "pw_access.js"].includes(basename(path))) continue;   // kit files define the legacy helper; that is fine
    const text = readFileSync(path, "utf8");
    let hit = oldPatterns.find((h) => text.includes(h));
    if (!hit && text.includes("UsageSession") && text.includes(".flush(")) hit = "UsageSession ... .flush()";
    if (hit) hits.push(`${path}: ${hit}`);
    if (hits.length >= 20) break;
  }
  return hits;
}

async function fetchWithTimeout(url, ms) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try {
    return await fetch(url, { signal: ctrl.signal, headers: { connection: "close" } });
  } finally {
    clearTimeout(timer);
  }
}

const { found, problem } = findClient();
if (problem) {
  console.log(`FAIL: ${problem}`);
  for (const p of found) console.log(`   ${p}`);
  console.log("\nRESULT: ISSUES FOUND");
  process.exit(1);
}
const clientPath = found[0];
const clientText = readFileSync(clientPath, "utf8");
const APP_NAME = constant(clientText, "APP_NAME");
const PROXY_BASE_URL = constant(clientText, "PROXY_BASE_URL") || "https://pw-apps-proxy.vercel.app";
console.log(`Checking   ${relative(".", clientPath) || basename(clientPath)}`);
console.log(`APP_NAME = ${JSON.stringify(APP_NAME)}`);
console.log(`PROXY    = ${PROXY_BASE_URL}`);

if (!APP_NAME || APP_NAME === "SET-YOUR-APP-NAME") {
  console.log("FAIL: APP_NAME is still the placeholder.");
  ok = false;
}

const mine = constant(clientText, "KIT_VERSION");
const kitFile = join(KIT_DIR, "pw_access.js");
const kits = existsSync(kitFile) ? constant(readFileSync(kitFile, "utf8"), "KIT_VERSION") : undefined;
if (kits && mine !== kits) {
  console.log(`WARN: this app's pw_access.js is kit ${mine || "older than 2026-11-18"}; the kit here is ${kits}. `
    + "Follow pw-app-kit/UPDATE-YOUR-APP.md.");
} else if (mine) {
  console.log(`PASS: kit version ${mine}`);
}

try {
  const r = await fetchWithTimeout(`${PROXY_BASE_URL}/api/apps`, 20000);
  const apps = r.ok ? (await r.json()).apps || [] : [];
  if (apps.includes(APP_NAME)) {
    console.log(`PASS: ${JSON.stringify(APP_NAME)} is registered on the proxy`);
  } else {
    console.log(`FAIL: ${JSON.stringify(APP_NAME)} not in /api/apps. Add its exact column to Whitelisted.`);
    ok = false;
  }
} catch (e) {
  console.log("WARN: could not reach /api/apps:", e.message);
  ok = false;
}

const leaked = scanEnvForKeys(envPath);
if (leaked.length) {
  console.log(`FAIL: provider keys still present in ${envPath}: ${leaked.join(", ")}`);
  ok = false;
} else {
  console.log(`PASS: no provider keys in ${envPath}`);
}

const inCode = scanSourceForKeys();
if (inCode.length) {
  console.log("FAIL: values that look like API keys in source files. Check each: a provider key must be");
  console.log("      removed and replaced (a public Firebase web key starting AIza is the one harmless case):");
  for (const hit of inCode) console.log(`  ${hit}`);
  ok = false;
} else {
  console.log("PASS: no key-shaped secrets in source files");
}

const oldHits = scanOldPatterns();
if (oldHits.length) {
  console.log("WARN: possible old combined-logging code:");
  for (const hit of oldHits) console.log(`  ${hit}`);
  console.log("      The proxy logs every call itself; remove these unless they are deliberate manual audit entries.");
} else {
  console.log("PASS: no old combined-logging code found");
}

if (token) {
  try {
    const { checkAllowedStatus } = await import(pathToFileURL(resolve(clientPath)).href);
    const status = await checkAllowedStatus(token);
    console.log(`allowlist check for supplied token: ${status}`);
    if (status === "error") console.log("  token invalid/expired, proxy unreachable, or server error");
    ok = ok && (status === "allowed" || status === "denied");
  } catch (e) {
    console.log(`WARN: could not load ${clientPath} to check the token: ${e.message}`);
    ok = false;
  }
}

console.log("\nRESULT:", ok ? "ALL GOOD" : "ISSUES FOUND");
process.exitCode = ok ? 0 : 1;
