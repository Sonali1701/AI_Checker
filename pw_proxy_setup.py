# -*- coding: utf-8 -*-
"""The kit's app-side switches, set in our code so pw_access.py stays the kit file.

``pw_access.py`` is the PW proxy kit, dropped in byte-for-byte except APP_NAME, so
the next kit can replace it without a merge. The kit ships these three switches
OFF, because other apps expect the older behaviour; this app has depended on all
three since before the kit had them (they came from our own fork, kit 2026-11-27).

Import this module once in anything that calls the proxy::

    import pw_access
    import pw_proxy_setup  # noqa: F401  (kit switches: see this module)

It is a module, not a start-up function, because a grading worker imports the
module tree afresh: a flag set only in the parent process would not reach it,
and the failure is silent — the helper would return the proxy's wrapper and the
reply would read as empty. ``tests/test_proxy_setup.py`` fails if a module that
calls a paid helper forgets this import.
"""
import pw_access

# Return the provider's own reply, not the proxy's {"ok", "request_id", "result"}
# wrapper. Our code has always read the provider reply directly; with the kit
# default a Mathpix page reads as "zero OCR lines" instead of failing loudly.
pw_access.RETURN_PROVIDER_RESULT = True

# 429 (rate limited) and 529 (model overloaded) are refused before the provider
# runs, so nothing is billed and a retry cannot bill twice. Without this a 529
# mid-batch throws away every OCR page already paid for on that sheet.
pw_access.CAPACITY_RETRIES = 4

# A dropped connection to Mathpix may re-bill one page (a few paise); losing the
# page costs the whole sheet's line geometry, which is worth far more.
pw_access.MATHPIX_NETWORK_RETRY = True

# --- Mathpix storage offload: OFF -------------------------------------------
# Kit 2026-11-27 uploads a Mathpix page image of 300 KB or more to Google
# storage and sends the link instead of the bytes. The PROXY cannot read that
# link reliably yet. Build 177's first live run, 28 Nov 2026: 1,227 images sent
# via storage, 144 of them the proxy could not read (the kit logged "proxy
# cannot read storage yet, sent inline"), and 32 of 140 copies died on Mathpix
# "Internal error" or on the proxy handing back an HTML error page instead of
# JSON - 23% of the batch. Every build up to 176 sent the same pages inline and
# lost 1 copy in 524 (0%).
#
# So keep Mathpix inline until the proxy side reads storage links properly.
# Safe to do: mathpix._OCR_TARGET_BYTES caps a page at 1.5 MB, ~2 MB as base64,
# well inside the proxy's ~4 MB request limit. Claude and GPT media offload is
# untouched and still works - only Mathpix is affected.
#
# Switch this to True to test the storage path again once the proxy is fixed;
# nothing else needs changing, and never edit pw_access.py to do it.
MATHPIX_STORAGE_OFFLOAD = False

if not MATHPIX_STORAGE_OFFLOAD:
    def _keep_mathpix_inline(google_token, app, request):
        """Hand mathpix_ocr the request untouched, so it takes the inline path."""
        return request

    # mathpix_ocr looks this up in the module namespace on every call, and
    # compares the result with `is`, so returning the same object is what sends
    # the image inline exactly as builds up to 176 did.
    pw_access._offload_mathpix_src = _keep_mathpix_inline
