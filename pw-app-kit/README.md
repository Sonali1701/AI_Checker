# PW App Kit v2 - Member Guide

Use this kit to connect an app to the shared PW proxy with zero provider API
keys in the app.

**App already connected?** Every time you get a new kit, use
[`UPDATE-YOUR-APP.md`](UPDATE-YOUR-APP.md): your AI agent checks the app
against everything the kit requires and fixes only what is missing.

What the kit gives you:

- per-user, per-app allowlist checks
- provider calls through the shared proxy
- proxy-side usage logging to the usage database, rolled up per task (the
  app never connects to the database and needs no database settings)
- cost rows in the `Usage Cost 2.0` sheet tab
- 7-day proxy session pass so long runs do not fail after Google's token expiry
- big images, PDFs and video sent as Google storage links instead of through
  the proxy (Gemini, GPT and Claude; automatic, files auto-delete after 7 days)

The app sends only the signed-in user's Google token. The proxy verifies the
user, checks the `Whitelisted` sheet, calls the provider with proxy-held keys,
and logs trusted usage.

## Files

| File | Purpose |
|---|---|
| `CONNECT-TO-PW-PROXY.md` | instruction file for the developer/AI assistant wiring the app |
| `pw_access.py` | Python client for local apps and Python backends |
| `pw_access.js` | JavaScript client for browser, Node, Vercel, and edge apps |
| `verify_onboarding.py` | Python onboarding self-check |
| `verify_onboarding.mjs` | JS onboarding self-check |
| `ONBOARD.md` | short version of this guide |
| `UPDATE-YOUR-APP.md` | for apps ALREADY on the proxy: the prompt and the full checklist to bring an app up to the latest kit, and what changed |
| `NOTE-InDesign-Translator.md` | app-specific note; delete if not relevant to you |

## Fixed Facts

| Thing | Value |
|---|---|
| Proxy URL | `https://pw-apps-proxy.vercel.app` |
| Control sheet | `https://docs.google.com/spreadsheets/d/1aaF3y0VsgyB_YcyfDK33VWcCagzwxBPOwjoe2TvfbHE` |
| Allowed account domain | `pw.live` |
| Cost sheet tab | `Usage Cost 2.0` |
| Providers | Gemini text, Gemini TTS, Gemini image, Claude, ChatGPT, Mathpix, Sarvam TTS, Sarvam chat, ElevenLabs TTS, ElevenLabs voice clone + voice search |

## What Changed In v2

- Normal AI calls are logged by the proxy itself.
- Apps should not use client-side combined logging for provider calls.
- `log:false` is not part of the developer workflow.
- `UsageSession.flush()` is now a compatibility no-op.
- Apps pass one `task_id` to every provider call in a user task.
- Combining happens in the PROXY, not downstream. It rolls calls up into one
  row per (task, app, user, file, model), and the sheet reads finished rows.
- `count` means what a single call processed. Be consistent - see
  `CONNECT-TO-PW-PROXY.md` section 6.
- `filename` is the user's input file on every call (never a step name), and
  `input_unit` is the tool's Unit in the Key Map. Steps that take in no new
  input leave `count` blank. Full rules: section 6, "The input rules".

## Human Steps

1. **Decide two things** (the AI assistant will ask you for both):
   - your app's **exact name**, for example `AI_QC`, spelled the same
     everywhere;
   - its **unit of work**, the one thing counted to measure how much work was
     done. For example, AI_QC counts **No. of questions**; Module QC counts
     **No. of pages**.
2. Open the control sheet and go to `Whitelisted`.
3. Add the exact app name as a new header in row 1.
4. Add allowed `@pw.live` emails under that app column.
5. Ask the platform owner to add the app and its unit to the `Key Map`.
6. Give the app project and this kit to the developer/AI assistant.

Use this prompt:

```text
Onboard this app to the PW proxy following pw-app-kit/CONNECT-TO-PW-PROXY.md.
First ask me my app's exact name and its unit of work (section 0), and wait
for my answers before changing anything.
Set APP_NAME to my exact name, check allowlist before every paid/main action,
route all provider calls through the pw_access helpers, remove all local
provider API keys, and for any task with more than one AI call create one
task_id and pass it to every call. Send my unit as input_unit on every call
that takes in input. Do not use client-side combined logging or
UsageSession.flush() for new code. Run the verification and show me the result.
```

## Task ID Pattern

For a task with multiple calls:

```python
task_id = pw_access.new_task_id("final-zip")

pw_access.gemini_generate(token, model="gemini-2.5-flash", request=req1, task_id=task_id)
pw_access.mathpix_ocr(token, request=req2, task_id=task_id)
pw_access.gemini_generate(token, model="gemini-2.5-flash", request=req3, task_id=task_id)
```

The proxy groups those calls for you. In `Usage Cost 2.0` they appear as one
row per model used by the task, all sharing the `task_id` - not one row per
call. Cost adds up across those rows; volume does not, because each row repeats
the same job.

## Verify

- Python app: `python pw-app-kit/verify_onboarding.py .env`
- JS app: `node pw-app-kit/verify_onboarding.mjs .env`
- Run it from your app's folder. It checks your app's own copy of
  `pw_access`, never the kit's blank one, and prints which file it checked. If
  your project holds more than one copy, add `--client=path/to/pw_access.py`.
- Live test: sign in as a whitelisted user, make one AI call, then check the
  `Usage Cost 2.0` tab (syncs every 15 minutes).

## Rule

Never put Gemini, LiteLLM, Mathpix, Anthropic, Sarvam, ElevenLabs, OpenAI, or
any other provider key in the app, `.env`, desktop build, frontend bundle, or
shared repo.
