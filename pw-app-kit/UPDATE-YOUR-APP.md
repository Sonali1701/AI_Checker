# Update your app to the latest kit

For apps **already connected to the PW proxy**. Use this **every time you
receive a new `pw-app-kit`**, however old your app's copy is. Nobody needs to
tell you what changed: the checklist below lists **everything the kit requires
today**, and your AI agent checks your app against all of it and fixes only
what is missing.

1. Put the new `pw-app-kit/` folder next to your app's code.
2. Open your app's folder in Claude Code (or Cursor).
3. Paste the prompt below.

It reports first and **changes nothing until you type `confirm`**.

---

## Paste this

````
You are updating an app that already uses the PW proxy to the latest
pw-app-kit, which is in pw-app-kit/. Read pw-app-kit/UPDATE-YOUR-APP.md in
full, then CONNECT-TO-PW-PROXY.md, before doing anything else.

STEP 1 - Find out where the app stands. Change nothing yet.
  - Find the app's copy of pw_access.py and/or pw_access.js. Note its
    KIT_VERSION (a copy without one is older than 2026-11-18) and its APP_NAME.
  - Compare it with the kit's copy. Apart from the APP_NAME line, list any
    differences that are in no kit version (local edits): they may be fixes the
    kit needs, and replacing the file would lose them.
  - Go through EVERY item of the checklist in UPDATE-YOUR-APP.md - all of
    them, not only the newest. For each, report OK, MISSING, NEEDS YOU
    (something only I can do or confirm) or NOT APPLICABLE, with the file and
    line you looked at.

STEP 2 - Show me the report as one table, then the changes you propose,
smallest first. Ask me to reply `confirm`.

STEP 3 - After I confirm:
  - Work on a new git branch, or in a copy of the folder if there is no git.
  - Replace pw_access.py / pw_access.js with the kit's copy, whole, then put
    back this app's APP_NAME line. Never merge line by line and never edit
    anything else in it. If STEP 1 found local edits I want to keep, stop and
    tell me: they belong in the kit, not in this app.
  - Fix each MISSING item one at a time, with the smallest change that does
    it. Do not refactor, rename or tidy anything else.
  - Never write a provider key or other secret into any file.

STEP 4 - Check your work: run the verifier
(python pw-app-kit/verify_onboarding.py .env, or
node pw-app-kit/verify_onboarding.mjs .env), make sure the app still starts,
then go through the whole checklist again and show me the final table. Tell
me exactly what is left for me to do by hand, and how to check after
releasing (the "After releasing" section).

Rules: stop and ask when anything is unclear rather than guessing. Do not
push, build or release - I do that after reviewing the changes.
````

---

## The checklist

Every item applies to every app, whatever kit version it had before. **New**
marks items added in the latest kit, only so you can see what changed; the
older items are checked just the same.

### A. Kit file

| # | Check | How to check | If it is missing |
|---|---|---|---|
| A1 | `pw_access.py` / `pw_access.js` is the kit's own copy with the kit's `KIT_VERSION`; the only line changed is `APP_NAME` | Compare with `pw-app-kit/` | Replace the whole file, then put back `APP_NAME` |
| A2 | No other file holds pasted copies of kit code (its own proxy calls, session handling or upload code) | Search for `pw-apps-proxy`, `/api/gemini`, `/api/session`, `upload-url` outside the kit file | Call the kit's helper instead |

### B. Name and access

| # | Check | How to check | If it is missing |
|---|---|---|---|
| B1 | `APP_NAME` is **exactly** the app's column header in the **Whitelisted** tab, which is also its "Current Version" in the **Key Map** | Read `APP_NAME`, and ask me for the exact name. Never guess it from the code | NEEDS YOU: I confirm the name |
| B2 | The proxy knows the app: `https://pw-apps-proxy.vercel.app/api/apps` lists `APP_NAME` | Open the URL | NEEDS YOU: I fix the sheet header |
| B3 | `check_allowed` / `checkAllowed` runs before every paid or main action, and denies when the proxy cannot decide | Find each action that makes an AI call | Add the check, failing closed |
| B4 | Calls use the **signed-in user's** Google token, through a function that returns a fresh token for long runs - never a shared or saved token | Read where the token comes from | Pass the user's token or a token function |

### C. AI calls

| # | Check | How to check | If it is missing |
|---|---|---|---|
| C1 | Every provider call goes through a `pw_access` helper. No provider SDK or direct HTTP call remains | Search for `google.generativeai`, `genai`, `openai`, `anthropic`, `mathpix`, `sarvam`, `elevenlabs`, `litellm` | Route it through the helper (CONNECT-TO-PW-PROXY.md section 5) |
| C2 | No provider key anywhere: `.env`, source, build scripts, packaged desktop files, frontend bundle | Search for `GEMINI`, `LITELLM`, `MATHPIX`, `ANTHROPIC`, `CLAUDE`, `SARVAM`, `ELEVEN`, `OPENAI` | Remove it and tell me at once: the key must be replaced |
| C3 | Requests that use Gemini-native fields (`tools`, `audioTranscriptionConfig`, `safetySettings`, `speechConfig`) or need non-text output use `gemini_native`, not `gemini_generate` (which drops those fields) | Search the request bodies | Switch that call to `gemini_native` |
| C4 | Files are still sent the normal way (Gemini `inlineData`, GPT data URLs, Claude base64). The kit moves big ones to Google storage by itself. No home-made upload or blob step around it | Search for custom upload code | Remove it and let the kit do it |
| C5 | The app does not retry a call that failed with **"budget exceeded"** (HTTP 422). The proxy has already tried all four AI keys, so a retry only fails again | Look for retry loops around kit calls | Do not retry when the error mentions `budget` |
| C6 | **New.** Mathpix images go to `mathpix_ocr` / `mathpixOcr` as `src: "data:image/png;base64,..."` (or jpeg/gif/webp). The kit moves big ones to Google storage by itself. No home-made upload to a public link first | Read each Mathpix call's `src` | Pass the image as a data URI and let the kit do it |

### D. Usage fields

| # | Check | How to check | If it is missing |
|---|---|---|---|
| D1 | Every AI call passes a `task_id`: one per user task (`new_task_id`), the same on every call in it, a new one for a re-run | Read each kit call | Create one per task and pass it |
| D2 | `input_unit` is the app's Unit in the Key Map, the same across the app | Read each kit call | NEEDS YOU: I confirm the unit |
| D3 | `count` is what **this** call took in - never a running total, and one convention across the app. Calls that take in no new input (checks, retries, re-generation) leave it empty. One file split over several tasks: each task sends only its share | Read each kit call | Fix the value |
| D4 | `filename` is the user's input file on every call in the task, never a step name | Read each kit call | Pass the input file's name |
| D5 | No `log:false`, no `UsageSession.flush()` in new code, no `/api/usage-log` for normal calls - the proxy records everything | Search for them | Remove them |

### After releasing

1. Run the verifier: `python pw-app-kit/verify_onboarding.py .env` or
   `node pw-app-kit/verify_onboarding.mjs .env`.
2. Sign in as a whitelisted `@pw.live` user and run one small real job.
3. `Usage Cost 2.0` tab of the control sheet, after its 15-minute sync: one
   row per model, with your app name, the right Input Unit and a sensible
   Volume.
4. For a job with big files, the app's log shows `[pw_access] media offload:`
   lines.
5. Admins and access managers can also see the calls within a minute on the
   usage dashboard (`pw-ard-usage.vercel.app` → Live feed). Without that access,
   ask one of them to check.

---

## What changed

Newest first. For reference only: the checklist above is what to act on.

### 2026-11-27

- **Mathpix images go through Google storage.** A Mathpix image of 300 KB or
  more is uploaded to the proxy's storage and Mathpix reads it from there, so
  it no longer passes through Vercel (the biggest hosting cost). With a proxy
  older than this kit, the kit sends the image inline as before. Nothing to
  change in the app beyond C6.
- **Every call says which kit sent it** (`pw_kit: "py/2026-11-27"` in the
  request body). The usage dashboard (Settings → Apps & kit) shows each app's
  kit version, so an app still on an old copy is easy to spot. No app change:
  replace the kit file (A1).
- **From AI Copy Checker's own fixes, always on** (nothing changes for the
  app):
  - Errors carry their HTTP status: `PWAccessError.status_code` (Python) /
    `.status` (JS), plus `retry_after` and `provider`.
  - Python only: one shared pool of connections instead of a new one per
    call; big-request uploads are retried (nothing is billed at that step);
    `check_allowed_diagnostic()` says *why* access failed;
    `session_pass_expiry()` says when the 7-day pass ends.
- **Optional retries, OFF unless the app switches them on** in its own code
  (never in the kit file). Each app decides what suits it:
  - `pw_access.CAPACITY_RETRIES = 4` (Python) / `settings.capacityRetries = 4`
    (JS): retry "busy" replies (429 rate limited, 529 model overloaded) up to
    that many times, with a short random wait that honours Retry-After. These
    were rejected before anything ran, so a retry never bills twice. 5xx,
    timeouts and "budget exceeded" (422) are never retried.
  - `pw_access.MATHPIX_NETWORK_RETRY = True` (Python): retry a Mathpix page
    after a dropped connection. It can occasionally bill one page twice (a
    few paise).
  - With both off (the default), calls and error messages behave exactly as
    in the previous kit.
- **Optional: the provider's reply without the proxy's wrapper.** Helpers
  still return the proxy's reply (`{"ok", "request_id", "result", ...}`) as
  before. An app that wants only `result` sets
  `pw_access.RETURN_PROVIDER_RESULT = True` once in its own code (not in the
  kit file), or calls `pw_access.unwrap_result(reply)`. An app whose copy of
  the kit unwrapped replies itself (AI Copy Checker) must set it, or it will
  read the wrapper instead of the result.
- **AI Copy Checker**, to keep exactly what its own copy did, adds these three
  lines to its own code once, after importing the kit:
  `pw_access.RETURN_PROVIDER_RESULT = True`, `pw_access.CAPACITY_RETRIES = 4`,
  `pw_access.MATHPIX_NETWORK_RETRY = True`.
- New checklist item: C6.

### 2026-11-19

- **The verifier checks your app, not the kit.** Run as documented from the
  app's folder, it used to load the kit's own blank `pw_access` and always
  fail with "APP_NAME is still the placeholder". It now finds the app's copy,
  says which file it checked, and takes `--client=...` when a project has
  more than one.
- **Fewer false alarms.** A plain `.flush()` (files, streams) and settings
  such as `GEMINI_MODEL` or `CLAUDE_MAX_TOKENS` are no longer reported; the
  kit's own files are not flagged for the legacy helper they define.
- **More real problems caught.** Key-shaped values (`sk-...`, `AIza...`) are
  found in the `.env` under any name and in source files, and an app copy
  older than the kit is pointed to this file.
- No change to what an app must do; no new checklist item.

### 2026-11-18

- **Big files go through Google storage for GPT and Claude too**, not only
  Gemini. Nothing to change in the app: replace the kit file (A1).
- **Key failover (in the proxy).** When the app's Gemini key has used up its
  daily budget, the proxy uses another of Keys 1-4 instead of failing, and goes
  back once the key works again. No app change; only "budget exceeded" when
  all four are used up, which should not be retried (C5).
- **Caching is measured** by the proxy for every call, and the usage dashboard
  shows each tool's Cache % and ₹ saved. No app change.
- **`KIT_VERSION`** in `pw_access.py` / `pw_access.js`, and this file.

### 2026-11-17

- Big images, PDFs, video and audio for **Gemini** go through Google storage
  instead of through the proxy. Replace the kit file to pick it up.

### Before 2026-11-17

No version marker. Kit v2 moved usage logging into the proxy and made
`task_id`, `input_unit` and `count` the three fields that decide whether a
tool's volume can be measured (section D). A copy without `KIT_VERSION` is
from before 2026-11-18: run the whole checklist.

---

## For whoever changes the kit

When `pw_access.py` or `pw_access.js` changes: set `KIT_VERSION` in **both** to
the date, add an entry under "What changed", and add or update a checklist
item for anything an app has to do itself. Mark new items **New** and remove
the mark from older ones. Never delete an item because it is old: an app that
missed it still needs it.

When you share the new kit, set **`kit_latest`** to the new `KIT_VERSION` in
the usage dashboard (Settings → Config). Settings → Apps & kit then marks every
app still on an older kit as **Behind**.
