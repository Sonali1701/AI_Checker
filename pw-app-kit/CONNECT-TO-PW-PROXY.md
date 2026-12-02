# Connect An App To The PW Shared Proxy

This is the implementation checklist for the developer or AI assistant wiring
an app to the proxy.

## Goal

The app must:

- sign in only `@pw.live` users,
- check the app allowlist before every paid/main action,
- call providers only through the PW proxy,
- ship zero provider API keys,
- send a `task_id` on every AI call,
- send a truthful `input_unit` + `count`,
- rely on proxy-side logging, not client-side combined logging.

## 0. First, Ask The User Two Questions

Before changing any code, ask the user these two questions in plain words and
wait for both answers. The user decides them. Do not guess them, and do not
take them from the code, the folder name or an older version of the app.

1. **What is your app's exact name?**
   It must match the control sheet letter for letter: the app's column header
   in the `Whitelisted` tab and its name in the `Key Map`. Capitals, spaces and
   underscores all count.
   Example: `AI_QC` (not `AI QC`, not `ai_qc`).

2. **What is one unit of work in your app?**
   The one thing you count to say how much work was done. Cost per unit is
   worked out from it, so pick what the user puts into the app.

   | App | Unit |
   |---|---|
   | AI_QC | No. of questions |
   | Module QC | No. of pages |
   | Video Studio | No. of slides |
   | AI Copy Checker | No. of copies |

   Use one unit for the whole app. It must match the app's **Unit** in the Key
   Map. If the app is not in the Key Map yet, the platform owner adds it with
   this unit.

Repeat both answers back and ask the user to confirm them. Then use the name as
`APP_NAME` (section 1) and the unit as `input_unit` on every call whose `count`
is input (section 6).

## Fixed Values

| Thing | Value |
|---|---|
| Proxy base URL | `https://pw-apps-proxy.vercel.app` |
| Control sheet | `https://docs.google.com/spreadsheets/d/1aaF3y0VsgyB_YcyfDK33VWcCagzwxBPOwjoe2TvfbHE` |
| Allowlist tab | `Whitelisted` |
| Cost sheet tab | `Usage Cost 2.0` |
| Allowed domain | `pw.live` |

## 1. Add The Client

Use:

- `pw_access.py` for Python local apps or Python backends.
- `pw_access.js` for browser, Node, Vercel, or edge apps.

Set:

```python
APP_NAME = "AI_QC"   # the exact name the user gave in section 0
```

or in JS:

```js
export const APP_NAME = "AI_QC"; // the exact name the user gave in section 0
```

The app name must exactly match a row-1 header in `Whitelisted`.

## 2. Verify App Registration

Open:

```text
https://pw-apps-proxy.vercel.app/api/apps
```

The app name must appear. If it does not, stop and ask the owner to fix the
sheet header.

## 3. Use The User's Google Token

Use the signed-in user's Google access token or ID token. The proxy verifies
the token and requires an `@pw.live` email.

The kit automatically exchanges the Google token for a proxy-issued 7-day
session pass. Apps do not need to manage this themselves.

For long-running apps, pass a token provider function when available, not an
old captured token string.

## 4. Gate Every Paid/Main Action

Python:

```python
if not pw_access.check_allowed(google_token):
    raise PermissionError("Not authorized for this app.")
```

JS:

```js
if (!(await checkAllowed(googleToken))) {
  throw new Error("Not authorized for this app.");
}
```

Fail closed: if the proxy cannot decide, deny the action.

## 5. Route Provider Calls Through The Proxy

Do not call Gemini, LiteLLM, Mathpix, Anthropic, Sarvam, ElevenLabs, OpenAI, or
any provider directly from the app.

Use these helpers:

- Python: `gemini_generate`, `gemini_native`, `claude_generate`,
  `gpt_generate`, `gemini_tts`, `gpt_tts`, `gemini_image`, `gpt_image`,
  `mathpix_ocr`, `sarvam_tts`, `sarvam_chat`, `elevenlabs_tts`,
  `elevenlabs_similar_voices`, `elevenlabs_add_voice`, `upload_audio`
- JS: `geminiGenerate`, `geminiNative`, `claudeGenerate`, `gptGenerate`,
  `geminiTts`, `gptTts`, `geminiImage`, `gptImage`, `mathpixOcr`, `sarvamTts`,
  `sarvamChat`, `elevenLabsTts`, `elevenLabsSimilarVoices`,
  `elevenLabsAddVoice`, `uploadAudio`

### ElevenLabs voices

`elevenlabs_tts` needs a `voice_id`. Two helpers get you one.

`elevenlabs_similar_voices(audio=...)` finds the closest Voice Library
matches for a reference clip, so you can audition candidates on the same
script before committing. Each result carries a `voice_id` and a
`preview_url`.

`elevenlabs_add_voice(name=..., files=[...], consent={...})` makes an Instant
Voice Clone from recordings of a real person. Two rules:

1. **`consent` is required.** Send `consent={"speaker": "<whose voice>",
   "authorized_by": "<pw.live address of whoever confirmed they agreed>"}`.
   The proxy records both against the new `voice_id` permanently. Nothing is
   checked against a list — it is a record, kept so the question can be
   answered later. Do not clone a voice you do not have permission to clone.
2. **Check `requires_verification` in the response.** When it is true,
   ElevenLabs will not synthesise with the voice until it has been verified
   in the dashboard, so `elevenlabs_tts` will fail. The response carries a
   plain-language `note` whenever that happens.

Pass a local file path (Python) or a `File`/`Blob` (JS) and the kit uploads
the audio to Google storage first, so the clip never passes through the proxy
and is never billed as transfer. A clip over ~3 MB can only go that way.
Both routes cost ₹0 and carry their own `input_unit`, so neither touches
your app's volume figure.

Two Gemini helpers, and the difference matters: `gemini_generate` goes through
the gateway, which speaks OpenAI, so it carries text only and silently drops
Gemini-native fields (`tools`, `audioTranscriptionConfig`, `safetySettings`,
`speechConfig`). If your request uses any of those, or you need non-text parts
back, use `gemini_native` instead - it passes the body through untouched.

For Gemini/Claude, keep sending the existing request body shape. Large requests
above about 3.5 MB are automatically uploaded through the proxy's blob route.

## 6. Task ID, Input Unit, And Count

### Always send a task_id

Create one `task_id` at the start of a user task and pass it to every helper
call in that task - including tasks that currently make only one call, since
they rarely stay that way.

This is not optional bookkeeping. The proxy groups a job's calls by `task_id`.
Without one, every call for that app/user/model falls into a single
day-long bucket that cannot be split back into jobs, and the tool's volume
shows as blank on the dashboard. Two live apps have this problem today.

Python:

```python
task_id = pw_access.new_task_id("ai-qc")

pw_access.gemini_generate(
    google_token,
    model="gemini-2.5-flash",
    request=generate_content_body,
    filename="chapter.pdf",
    input_unit="No. of pages",
    count=20,
    task_id=task_id,
)
```

JS:

```js
const task_id = newTaskId("ai-qc");

await geminiGenerate(googleToken, {
  model: "gemini-2.5-flash",
  request: generateContentBody,
  filename: "chapter.pdf",
  input_unit: "No. of pages",
  count: 20,
  task_id,
});
```

### What `count` must mean

`count` is the only field the proxy cannot interpret on its own, so state it
plainly in your app and stay consistent.

**Send what THIS call processed.** One call that OCRs 3 pages sends `count=3`.
Ten calls, one page each, send `count=1` ten times. The proxy adds them up.

```python
for page in pages:                       # 20 calls
    pw_access.mathpix_ocr(token, request=req(page),
                          input_unit="No. of pages", count=1,
                          task_id=task_id)
# -> 20 pages
```

The other convention also works - repeating the job total on every call
(`count=20` on all 20 calls) - and the proxy detects it. But it can only detect
it when an app is CONSISTENT. Mixing both inside one app and unit makes the
volume unrecoverable.

- **`count` must not be a running total.** Sending 1, 2, 3, ... 20 as you go
  reads as per-call quantities and sums to 210.

### The input rules (unit cost depends on these)

The cost sheet's **Unit Cost = cost ÷ input**, where input is counted **once
per user, per file, per day**, in the tool's **Unit** from the Key Map. Every
rupee spent counts; only the input is de-duplicated. These rules keep the
input figure honest - each one fixes a real over-count found in October 2026.

1. **`filename` is always the user's input file** - on every call in the task,
   including verification, recovery and clean-up steps. Never a step name.
   *(AI QC logged steps as `cross-q-verify` with "2 questions", so each step
   counted as an extra paper.)*
2. **`input_unit` is your tool's Unit in the Key Map** (column "Unit": Slides,
   Questions, Pages...) on every call whose `count` is input. Plural, "No. of"
   and capitals do not matter. A call that measures something else (TTS
   characters, images made) may use its own unit - it is recorded, but never
   used as the tool's volume, and never added to it.
3. **Calls that take in no new input leave `count` blank** - verification,
   recovery, retries, re-generating output that already exists. Their cost is
   still recorded; they just add no input.
4. **One file split across several tasks: each task logs only its share.** A
   49-slide deck processed in 5 parallel chunks sends each chunk's own slide
   count, never 49 on every chunk. *(Video Studio logged the whole deck on each
   of 55 jobs: 2,695 "slides" for a 49-slide deck - unit cost showed ₹8 instead
   of ₹57.)*
5. **A re-run gets a new `task_id` but the same `filename`.** The sheet then
   counts the file once and keeps every run's cost - so re-runs raise the unit
   cost, as real rework should, instead of hiding as extra input.

The proxy rolls the calls up server-side into one row per
(task, app, user, file, model). Nothing downstream needs to combine raw rows.

## 7. Do Not Use Old Combined Logging

Do not add `log:false`.

Do not use `UsageSession.flush()` for new code. It remains only so older code
does not crash; in v2 it is a no-op and raw provider calls are already logged.

Do not call `/api/usage-log` for normal proxy-supported providers. The helper
`log_usage` / `logUsage` is legacy/manual audit only.


## Media offload (automatic; Google storage since 2026-11-17)

Large images, PDFs, video and audio are no longer pushed through the proxy.
The kit uploads the raw bytes straight to the proxy's private Google storage
bucket and sends only a link. This removes the largest line on the hosting
bill: every byte an app sends into the proxy is billed by Vercel.

| Model | What happens to the file |
|---|---|
| Gemini (`gemini_generate`, `gemini_native`) | Google reads it from storage. Images, PDFs, **video and audio**. |
| GPT (`gpt_generate`) | The proxy fetches it from storage. Images and PDFs. |
| Claude (`claude_generate`) | The proxy fetches it from storage. Images and PDFs. |

**Nothing to change in your app.** Keep building requests exactly as before:
Gemini `inlineData`, GPT base64 data URLs, Claude base64 sources. The kit swaps
in a link underneath when a file is over 40 KB and the call's files add up to
300 KB or more. Anything smaller still goes inline.

Uploaded files sit in the app's own folder (no other app can use them) and
delete themselves after 7 days.

It fails safe: if the proxy is an older build, or an upload errors, that file
goes inline exactly as before. The app's log shows one `[pw_access] media
offload:` line per call saying what moved.

To pick this up: replace `pw_access.py` / `pw_access.js` with the latest copy
and keep your `APP_NAME` line. No other changes.

## 8. Remove Keys

Remove provider keys from:

- `.env`
- source files
- build scripts
- desktop packaged files
- frontend bundles

Search for at least:

`GEMINI`, `LITELLM`, `MATHPIX`, `ANTHROPIC`, `CLAUDE`, `SARVAM`, `ELEVEN`, `OPENAI`

## 9. Test

Run the verifier from the app's folder. It checks the app's own copy of
`pw_access` (never the kit's blank one), prints which file it checked, and
looks for provider keys in `.env` and in source files:

```bash
python pw-app-kit/verify_onboarding.py .env
```

or:

```bash
node pw-app-kit/verify_onboarding.mjs .env
```

Then sign in as a whitelisted `@pw.live` user and make one real AI call.

Confirm a row appears in the `Usage Cost 2.0` tab of the control sheet, with
your app name, the right `Input Unit`, and a sensible `Volume`.

That tab syncs every 15 minutes, so allow one cycle - or ask the sheet owner to
run `Usage Cost 2.0 -> Sync now`. The old `Raw Usage Ledger Export` tab is
retired and is no longer written to; do not verify against it.

## Completion Checklist

- [ ] app name and unit were given and confirmed by the user (section 0), not guessed
- [ ] `APP_NAME` exactly matches `Whitelisted` sheet header
- [ ] `/api/apps` lists the app
- [ ] allowlist check runs before every paid/main action
- [ ] all provider calls use `pw_access`
- [ ] every AI call passes a `task_id` (one per user task)
- [ ] `input_unit` is the user's unit from section 0 on every input call, and `count` is what each call did
- [ ] no provider keys remain in the app
- [ ] a live run appears in `Usage Cost 2.0` with a sensible Volume
