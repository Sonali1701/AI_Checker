# -*- coding: utf-8 -*-
"""The kit's app-side switches must reach every process that calls the proxy.

Kit 2026-11-27 took this app's own fixes upstream and put three of them behind
switches that ship OFF, so pw_access.py can be dropped in unchanged by every
app. Ours needs all three (see pw_proxy_setup.py). Two ways that goes wrong:

  * A module calls a paid helper without importing pw_proxy_setup. In a grading
    worker, which imports the module tree afresh, the helper then returns the
    proxy's {"ok", "request_id", "result"} wrapper instead of the provider's
    reply — and a Mathpix page reads as "zero OCR lines" rather than failing.
    That exact mistake, made by shape-guessing, went unnoticed for weeks.
  * Someone edits pw_access.py to set the switches there. It then stops being
    the kit file and the next kit cannot be dropped in without a merge.
"""
import io
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pw_access
import pw_proxy_setup  # noqa: F401

FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


check("provider reply, not the proxy wrapper", pw_access.RETURN_PROVIDER_RESULT is True)
check("busy replies are retried", int(pw_access.CAPACITY_RETRIES or 0) >= 1)
check("a dropped Mathpix page is retried", pw_access.MATHPIX_NETWORK_RETRY is True)

# unwrap_result must still recognise the wrapper by its own shape, never by
# guessing which provider fields a reply carries.
check("wrapper is unwrapped",
      pw_access.unwrap_result({"ok": True, "request_id": "r", "result": {"text": "hi"}}) == {"text": "hi"})
check("a bare provider reply is left alone",
      pw_access.unwrap_result({"text": "hi"}) == {"text": "hi"})
check("a reply whose own field is called result is left alone",
      pw_access.unwrap_result({"result": {"a": 1}}) == {"result": {"a": 1}})

# Mathpix storage offload stays OFF until the proxy can read a storage link.
# Build 177's first live run lost 32 of 140 copies to it (23%); inline lost 1 in
# 524. The kit decides inline-vs-storage by whether _offload_mathpix_src returns
# the SAME object, so identity is what this checks, not a flag alone.
import base64

check("mathpix storage offload is off", pw_proxy_setup.MATHPIX_STORAGE_OFFLOAD is False)
_req = {"src": "data:image/png;base64," + base64.standard_b64encode(b"x" * 900_000).decode(),
        "formats": ["text"]}
check("a 900 KB page image is not sent via storage",
      pw_access._offload_mathpix_src("tok", pw_access.APP_NAME, _req) is _req)
check("claude media offload is still the kit's",
      getattr(pw_access._offload_claude_media, "__module__", "") == "pw_access")
check("gpt media offload is still the kit's",
      getattr(pw_access._offload_openai_media, "__module__", "") == "pw_access")

PAID = re.compile(r"pw_access\.(claude_generate|gpt_generate|mathpix_ocr)\b")
SKIP = ("build", "dist", "tests", "pw-app-kit", ".pt27", ".pt31", "portal_vendor")
missing = []
for base, dirs, files in os.walk(ROOT):
    dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith((".", "__"))]
    for name in files:
        if not name.endswith(".py") or name == "pw_proxy_setup.py":
            continue
        path = os.path.join(base, name)
        try:
            src = io.open(path, encoding="utf-8").read()
        except OSError:
            continue
        if PAID.search(src) and "import pw_proxy_setup" not in src:
            missing.append(os.path.relpath(path, ROOT))
check("every caller of a paid helper imports pw_proxy_setup", not missing, ", ".join(missing))

# pw_access.py stays the kit file: APP_NAME is the one line we own.
kit = io.open(os.path.join(ROOT, "pw-app-kit", "pw_access.py"), encoding="utf-8").read()
ours = io.open(os.path.join(ROOT, "pw_access.py"), encoding="utf-8").read()
kit_norm = kit.replace('APP_NAME = "SET-YOUR-APP-NAME"', f'APP_NAME = "{pw_access.APP_NAME}"')
check("pw_access.py is the shipped kit, APP_NAME aside", ours == kit_norm,
      "pw_access.py has local edits; put app settings in pw_proxy_setup.py instead")
check("app is named for the proxy allowlist", pw_access.APP_NAME == "AI Copy Checker")

print(("FAILED: " + ", ".join(FAILS)) if FAILS else "all checks passed")
sys.exit(1 if FAILS else 0)
