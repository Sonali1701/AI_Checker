"""
pw_access.py - PW App Kit v2 client for Python backends/local apps.

Copy this file into an app, set APP_NAME, and route all paid provider calls
through the shared PW proxy. The app ships no provider keys. The proxy verifies
the signed-in PW user, checks the app whitelist, makes the provider call with
proxy-held keys, and writes trusted raw usage logs to the usage database
(apps never connect to it themselves).

Usage logging model:
  - One successful proxy/provider call is recorded by the proxy. You do not
    log anything yourself.
  - The proxy ROLLS UP those calls server-side into one row per
    (task, app, user, file, model) and the cost sheet reads the finished rows.
    Apps and dashboards no longer combine raw rows themselves.
  - ALWAYS pass a task_id. It is the only thing tying a job's calls together;
    without one the job's volume cannot be totalled at all.
  - count = what THIS call processed. See CONNECT-TO-PW-PROXY.md section 6.
  - filename = the user's input file (never a step name); input_unit = the
    tool's Unit in the Key Map; no new input -> leave count blank.
  - Do not use client-side combined logging for normal AI calls.

Everywhere a google_token is accepted you may pass either:
  - the token string from login, or
  - a zero-arg function returning a fresh Google token.

The kit automatically exchanges the Google token for a proxy-issued 7-day
session pass, so long runs do not fail just because Google's token expires.
"""

import base64
import copy
import hashlib
import os
import random
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import DefaultCookiePolicy
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ---------------------------------------------------------------------------
# One pooled connection set per process (from AI Copy Checker, measured
# 2026-10-06: a laptop marking 75 copies at once opened hundreds of fresh
# connections and hit 110 cut-short TLS handshakes and 104 resets; not one 429).
# A connection that could not even be opened (DNS, refused, connect timeout)
# never carried the request, so that is retried for every call, paid or not.
# ---------------------------------------------------------------------------
_POOL_CONNECTIONS = 64
_CONNECT_RETRIES = 3
_HTTP: Optional[requests.Session] = None
_HTTP_LOCK = threading.Lock()


def _http() -> requests.Session:
    """This process's pooled session (a worker process makes its own)."""
    global _HTTP
    with _HTTP_LOCK:
        if _HTTP is None:
            s = requests.Session()
            # Calls for different signed-in users share the pool, never cookies.
            s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
            adapter = HTTPAdapter(
                pool_connections=4, pool_maxsize=_POOL_CONNECTIONS,
                max_retries=Retry(total=_CONNECT_RETRIES, connect=_CONNECT_RETRIES,
                                  read=0, status=0, other=0, redirect=0,
                                  backoff_factor=0.5, raise_on_status=False))
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            _HTTP = s
        return _HTTP


def _http_post(url: str, **kwargs):
    return _http().post(url, **kwargs)


def _http_put(url: str, **kwargs):
    return _http().put(url, **kwargs)


# ---------------------------------------------------------------------------
# Per-app config. APP_NAME must exactly match a header in Whitelisted row 1.
# ---------------------------------------------------------------------------
APP_NAME = "SET-YOUR-APP-NAME"
# Which kit this file came from; UPDATE-YOUR-APP.md lists what changed. Keep
# it as shipped - the only line an app edits is APP_NAME.
KIT_VERSION = "2026-11-27"

PROXY_BASE_URL = os.environ.get(
    "PW_PROXY_BASE_URL", "https://pw-apps-proxy.vercel.app"
).rstrip("/")

_TIMEOUT = 30
_AI_TIMEOUT = 300
_LARGE_REQUEST_BYTES = 3_500_000


class PWAccessError(Exception):
    """Raised when a paid proxy/provider call fails.

    status_code is the proxy's HTTP status (None when no reply came back), so an
    app can tell "busy, try later" (429/529) from "budget used up" (422) from a
    bad request (400). retry_after is the server's wait hint in seconds, if any.
    """

    def __init__(self, message: str, *, status_code: Optional[int] = None,
                 retry_after: Optional[float] = None, provider: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.provider = provider


# Off by default: every helper returns the proxy's reply as is,
# {"ok": ..., "request_id": ..., "result": <provider reply>, "usage": ..., ...},
# which is what existing apps read. An app that wants only the provider's own
# reply sets `pw_access.RETURN_PROVIDER_RESULT = True` once in its own code (do
# not edit it here), or calls unwrap_result() on a reply.
RETURN_PROVIDER_RESULT = False


def unwrap_result(data):
    """The provider's own reply from a proxy reply; anything else unchanged.

    The wrapper is recognised by its own shape (a `result` object plus the
    proxy's `request_id`/`ok`), never by guessing provider fields: guessing
    once returned the wrapper silently and Mathpix replies read as "zero OCR
    lines" for weeks (AI Copy Checker)."""
    if (
        isinstance(data, dict)
        and isinstance(data.get("result"), (dict, list))
        and ("request_id" in data or "ok" in data)
    ):
        return data["result"]
    return data


def _reply(r):
    data = r.json()
    return unwrap_result(data) if RETURN_PROVIDER_RESULT else data


def new_task_id(prefix: str = "task") -> str:
    """Create a stable id for one user task/run."""
    safe = "".join(ch for ch in str(prefix or "task") if ch.isalnum() or ch in "-_")
    return f"{safe or 'task'}-{uuid.uuid4().hex}"


def _headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _resolve_token(google_token) -> str:
    return google_token() if callable(google_token) else google_token


# Session passes, keyed by the Google token that minted them.
#
# This was a single shared slot, which is correct for a desktop build — one
# process, one user — and wrong the moment the app runs as a server. There, the
# first user to sign in filled the slot and every later request reused THEIR
# pass, so the proxy saw one identity for everybody: usage was billed to the
# wrong person, and the app-wise allowlist answered for the cached user rather
# than the caller. Observed in production, Sep 2026.
_sessions: Dict[str, Dict[str, Any]] = {}
_sessions_lock = threading.Lock()
_MAX_SESSIONS = 500


def _session_key(google_token: str) -> str:
    return hashlib.sha256((google_token or "").encode("utf-8")).hexdigest()


def _auth_token(google_token, force_new: bool = False) -> str:
    """Return this user's cached 7-day proxy session pass, or mint one."""
    g = _resolve_token(google_token)
    key = _session_key(g)

    if not force_new:
        with _sessions_lock:
            hit = _sessions.get(key)
            if hit and time.time() < hit["expiry"] - 60:
                return hit["token"]

    try:
        r = _http_post(
            f"{PROXY_BASE_URL}/api/session",
            headers=_headers(g),
            json={},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            data = r.json()
            token = data.get("session_token") or ""
            if token:
                with _sessions_lock:
                    # Cheap bound: this is a cache, not a registry, and a
                    # dropped entry only costs one extra mint.
                    if len(_sessions) >= _MAX_SESSIONS:
                        _sessions.clear()
                    _sessions[key] = {
                        "token": token,
                        "expiry": float(data.get("expires_at_ms") or 0) / 1000.0,
                    }
                return token
    except Exception:
        pass
    return g


def session_pass_expiry(google_token) -> float:
    """Mint (or reuse) this user's 7-day proxy pass and return when it expires,
    in Unix seconds; 0.0 when the proxy issued none (the Google token is then
    the only credential and lasts its usual hour). Lets an app's own sign-in
    session last as long as the pass does."""
    g = _resolve_token(google_token)
    _auth_token(g)
    with _sessions_lock:
        return float((_sessions.get(_session_key(g)) or {}).get("expiry") or 0.0)


# Optional retries (from AI Copy Checker). OFF unless the app switches them on
# in its own code - each app decides what suits it:
#
#   pw_access.CAPACITY_RETRIES = 4   # retry "busy" replies up to 4 times
#   pw_access.MATHPIX_NETWORK_RETRY = True
#
# CAPACITY_RETRIES: a paid call answered 429 (rate limited; the proxy has
# already tried its own retries) or 529 (model overloaded) was REJECTED before
# anything ran, so retrying it can never bill twice. Waits are jittered and
# honour Retry-After. A used-up key budget comes back as 422: never retried.
#
# MATHPIX_NETWORK_RETRY: a dropped connection or timeout is billing-ambiguous
# (the page may already have been read), so a retry can occasionally bill one
# Mathpix page twice - a few paise. Worth it where losing a page loses the job.
#
# A 5xx, timeout or dropped connection on any other paid call is never retried.
CAPACITY_RETRIES = 0
MATHPIX_NETWORK_RETRY = False

_CAPACITY_STATUSES = frozenset((429, 529))
_RETRY_ATTEMPTS = 5     # storage uploads (never billed) and opted-in network retries
_RETRY_BACKOFF_SECONDS = 1.5
_CAPACITY_BACKOFF_SECONDS = 5.0
_MAX_BACKOFF_SECONDS = 60.0


def _retry_after(r) -> Optional[float]:
    """The server's own instruction on when to come back, when it gives one."""
    try:
        value = float((getattr(r, "headers", None) or {}).get("Retry-After", ""))
    except (AttributeError, TypeError, ValueError):
        return None
    return max(0.0, min(value, _MAX_BACKOFF_SECONDS))


def _backoff_seconds(r, attempt: int) -> float:
    """Wait before the next attempt: the server's Retry-After if given, else
    exponential with jitter, so pages fired together do not all retry at the
    same instant and collide again (how a rate limit becomes a rate-limit loop)."""
    told = _retry_after(r)
    if told is not None:
        return told
    base = (_CAPACITY_BACKOFF_SECONDS if getattr(r, "status_code", None) in _CAPACITY_STATUSES
            else _RETRY_BACKOFF_SECONDS)
    # Clamp after jittering, so the +25% cannot push past the maximum.
    return min(base * (2 ** attempt) * (0.75 + random.random() * 0.5), _MAX_BACKOFF_SECONDS)


def _post_once(path: str, google_token, payload: Dict[str, Any], timeout: int,
               force_new: bool = False):
    return _http_post(
        f"{PROXY_BASE_URL}{path}",
        headers=_headers(_auth_token(google_token, force_new=force_new)),
        json=payload,
        timeout=timeout,
    )


def _post(path: str, google_token, payload: Dict[str, Any], timeout: int,
          retry_network: bool = False):
    """POST to the proxy. On 401, mint a fresh proxy session pass once.
    Retries 429/529 only up to CAPACITY_RETRIES times (0 = never), and a dropped
    connection or timeout only when retry_network=True (see above)."""
    # Every call says which kit sent it, so the dashboard can show which apps
    # still run an old copy. A body field, not a header (headers need CORS).
    if isinstance(payload, dict) and "pw_kit" not in payload:
        payload = {**payload, "pw_kit": f"py/{KIT_VERSION}"}
    capacity_left = max(0, int(CAPACITY_RETRIES or 0))
    network_left = _RETRY_ATTEMPTS - 1 if retry_network else 0
    attempt = 0
    while True:
        try:
            r = _post_once(path, google_token, payload, timeout)
            if r.status_code == 401:
                r = _post_once(path, google_token, payload, timeout, force_new=True)
        except (requests.exceptions.Timeout,
                requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError) as exc:
            if network_left <= 0:
                raise
            network_left -= 1
            wait = min(_RETRY_BACKOFF_SECONDS * (2 ** attempt) * (0.75 + random.random() * 0.5),
                       _MAX_BACKOFF_SECONDS)
            print(f"[pw_access] {path}: {type(exc).__name__}, retrying in {wait:.0f}s", flush=True)
            time.sleep(wait)
            attempt += 1
            continue
        if r.status_code not in _CAPACITY_STATUSES or capacity_left <= 0:
            return r
        capacity_left -= 1
        wait = _backoff_seconds(r, attempt)
        what = "the model is overloaded" if r.status_code == 529 else "rate limited"
        print(f"[pw_access] {path}: {what}, waiting {wait:.0f}s then retrying "
              f"({capacity_left} retries left)", flush=True)
        time.sleep(wait)
        attempt += 1


def check_allowed(google_token, app: str = APP_NAME) -> bool:
    """Call before every paid/main action. Fail closed."""
    return check_allowed_status(google_token, app) == "allowed"


def check_allowed_status(google_token, app: str = APP_NAME) -> str:
    """Return one of: allowed, denied, error."""
    return check_allowed_diagnostic(google_token, app)[0]


def check_allowed_diagnostic(google_token, app: str = APP_NAME) -> tuple:
    """Return (decision, reason) - decision is allowed, denied or error; reason
    says why (missing_token, not_allowlisted, credential_rejected,
    proxy_unavailable, proxy_unreachable, ...), so a sign-in screen can tell an
    expired Google sign-in from "not on the list". Still fails closed."""
    if not google_token:
        return "denied", "missing_token"
    try:
        r = _post("/api/allowlist", google_token, {"app": app}, _TIMEOUT)
        if r.status_code == 200:
            return ("allowed", "allowed") if bool(r.json().get("allowed")) else (
                "denied", "not_allowlisted")
        if r.status_code == 403:
            return "denied", "not_allowlisted"
        if r.status_code == 401:
            return "error", "credential_rejected"
        if 500 <= r.status_code <= 599:
            return "error", "proxy_unavailable"
        return "error", f"proxy_http_{int(r.status_code)}"
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        return "error", "proxy_unreachable"
    except Exception:
        return "error", "proxy_error"


def log_usage(
    google_token,
    *,
    filename: str,
    input_unit: str,
    count: Any,
    items: List[Dict[str, Any]],
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
) -> Optional[dict]:
    """Legacy/manual audit endpoint.

    Do not use this for normal AI calls. The provider helpers below already
    create trusted raw logs inside the proxy. This function exists only for
    unusual/manual audit cases and never writes trusted cost rows to the raw
    export sheet.
    """
    try:
        r = _post(
            "/api/usage-log",
            google_token,
            {
                "app": app,
                "filename": filename,
                "task_id": task_id,
                "input_unit": input_unit,
                "count": count,
                "items": items,
                "video_duration": video_duration,
            },
            _TIMEOUT,
        )
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


class UsageSession:
    """Backward-compatible task context.

    Old kit versions used UsageSession to suppress per-call logging and write a
    combined manual row on flush(). In v2, the proxy logs every raw provider
    call. This class now only provides one shared task_id plus optional default
    metadata for old code that already passes session=.
    """

    def __init__(
        self,
        google_token,
        *,
        filename: str = "",
        input_unit: str = "",
        count: Any = None,
        video_duration: str = "",
        app: str = APP_NAME,
        task_id: str = "",
    ):
        self.token = google_token
        self.task_id = task_id or new_task_id()
        self.filename = filename
        self.input_unit = input_unit
        self.count = count
        self.video_duration = video_duration
        self.app = app

    def add(self, model="", tokens_in=0, tokens_out=0, cost_inr=None):
        return None

    def flush(self):
        """Compatibility no-op. Raw provider rows are already logged."""
        return {
            "ok": True,
            "task_id": self.task_id,
            "note": "raw provider calls already logged by proxy",
        }


def _apply_task_context(payload: Dict[str, Any], session=None, task_id: str = "") -> None:
    if session is not None:
        if not task_id:
            task_id = getattr(session, "task_id", "")
        if payload.get("app") == APP_NAME and getattr(session, "app", APP_NAME) != APP_NAME:
            payload["app"] = getattr(session, "app")
        for key in ("filename", "input_unit", "video_duration"):
            if not payload.get(key) and getattr(session, key, ""):
                payload[key] = getattr(session, key)
        if (
            (payload.get("count") is None or payload.get("count") == "")
            and getattr(session, "count", None) is not None
        ):
            payload["count"] = getattr(session, "count")
    if task_id:
        payload["task_id"] = task_id


def _raise_proxy_error(name: str, r) -> None:
    if r.status_code == 200:
        return
    # Still busy after the app's own chosen retries: say so in words a user can
    # act on. With retries off the message stays exactly as it always was.
    if r.status_code in _CAPACITY_STATUSES and int(CAPACITY_RETRIES or 0) > 0:
        what = "is busy right now" if r.status_code == 529 else "is rate limiting us"
        raise PWAccessError(
            f"The {name} model {what} and did not recover after {int(CAPACITY_RETRIES) + 1} "
            f"attempts. Nothing is wrong with the input - try again in a few minutes.",
            status_code=r.status_code, retry_after=_retry_after(r), provider=name)
    raise PWAccessError(f"{name} proxy error {r.status_code}: {r.text[:300]}",
                        status_code=r.status_code, provider=name)


class _BlobUnavailable(Exception):
    """Blob storage answered 5xx: nothing ran and nothing was billed, so retry."""


# AI Copy Checker, 2026-10-06: "Blob service is currently unavailable" failed a
# copy outright - on the biggest answer books, the only ones that need this path.
_BLOB_RETRY_STATUSES = frozenset((500, 502, 503, 504))


def _upload_large_json(google_token, app: str, request: dict, provider_name: str) -> str:
    import json

    request_bytes = json.dumps(request).encode("utf-8")
    if len(request_bytes) <= _LARGE_REQUEST_BYTES:
        return ""

    # Parking the request in storage is not the provider call: nothing has run
    # and nothing is billed until the request that points at it is sent, so a
    # failure here is free to replay.
    last_exc = None
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            up = _post("/api/gemini/upload-url", google_token, {"app": app}, _TIMEOUT,
                       retry_network=True)
            if up.status_code in _BLOB_RETRY_STATUSES:
                raise _BlobUnavailable(f"{provider_name} upload-url error {up.status_code}: {up.text[:300]}")
            if up.status_code != 200:
                raise PWAccessError(f"{provider_name} upload-url error {up.status_code}: {up.text[:300]}",
                                    status_code=up.status_code, provider=provider_name)
            pr = _http_put(
                up.json()["upload_url"],
                data=request_bytes,
                headers={"Content-Type": "application/json"},
                timeout=_AI_TIMEOUT,
            )
            if pr.status_code in _BLOB_RETRY_STATUSES:
                raise _BlobUnavailable(f"{provider_name} upload error {pr.status_code}: {pr.text[:300]}")
            if pr.status_code != 200:
                raise PWAccessError(f"{provider_name} upload error {pr.status_code}: {pr.text[:300]}",
                                    status_code=pr.status_code, provider=provider_name)
            return pr.json().get("url", "")
        except (requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
                requests.exceptions.ChunkedEncodingError,
                _BlobUnavailable) as exc:
            last_exc = exc
            if attempt >= _RETRY_ATTEMPTS - 1:
                break
            wait = min(_RETRY_BACKOFF_SECONDS * (2 ** attempt) * (0.75 + random.random() * 0.5),
                       _MAX_BACKOFF_SECONDS)
            print(f"[pw_access] {provider_name} request upload dropped ({type(exc).__name__}); "
                  f"retrying in {wait:.0f}s ({attempt + 1}/{_RETRY_ATTEMPTS - 1})", flush=True)
            time.sleep(wait)
    raise PWAccessError(f"{provider_name} request upload failed after {_RETRY_ATTEMPTS} "
                        f"attempts: {last_exc}", provider=provider_name)


# ---------------------------------------------------------------------------
# Media offload. Vercel bills every byte an app sends INTO the proxy, so
# shipping base64 images, PDFs and video *through* it is the single largest
# line on the hosting bill. Instead the kit uploads the raw bytes once,
# straight to the proxy's private Google storage bucket, and sends only a link:
#   Gemini       reads the file from Google storage itself
#   GPT, Claude  the proxy fetches it from storage (not billed as transfer)
# Files delete themselves after 7 days. Nothing in an app changes - keep
# sending inline data exactly as before and this swaps it underneath. With an
# older proxy, or on any failure, the request goes inline exactly as before.
# ---------------------------------------------------------------------------
# Per-part floor. Real payloads turned out to be many small page crops rather
# than a few big images (Module QC, 2026-09-07: ~967 KB spread thin), so a high
# floor silently offloaded nothing at all.
_MEDIA_OFFLOAD_MIN_BYTES = 40_000
# ...but each offloaded part costs two extra HTTP round trips, so a request is
# only worth offloading once its media adds up to something meaningful.
_MEDIA_OFFLOAD_MIN_TOTAL = 300_000
# Bound the added latency on pathological requests.
_MEDIA_OFFLOAD_MAX_PARTS = 24
_MEDIA_UPLOAD_WORKERS = 6
# What Google storage takes. Gemini reads all of these; GPT and Claude take
# the images and PDFs.
_STORAGE_TYPES = {
    "application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif",
    "video/mp4", "video/quicktime", "video/webm", "video/mpeg",
    "audio/mpeg", "audio/wav", "audio/mp4", "audio/aac", "audio/ogg", "audio/flac",
}
_IMAGE_PDF_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"}
# The older proxy store (Vercel Blob): Gemini only, used when the proxy has no
# storage route yet, and only for these types.
_OFFLOADABLE = {"application/pdf", "image/png", "image/jpeg", "image/webp"}
_DATA_URL = re.compile(r"^data:([\w/+.-]+);base64,(.*)$", re.S)
_storage_route_missing = False


def _offload_note(msg: str) -> None:
    """One line so an offload that does nothing is visible instead of silent —
    the failure mode that made this take four database queries to find."""
    try:
        print(f"[pw_access] media offload: {msg}", flush=True)
    except Exception:
        pass


def _upload_to_storage(google_token, app: str, raw: bytes, content_type: str) -> str:
    """Upload one file straight to Google storage and return its gs:// link,
    or '' when the proxy has no storage route (older proxy) or it fails."""
    global _storage_route_missing
    if _storage_route_missing:
        return ""
    up = _post("/api/files/upload-url", google_token,
               {"app": app, "content_type": content_type}, _TIMEOUT)
    if up.status_code == 404:
        _storage_route_missing = True      # older proxy: stop asking this run
        return ""
    if up.status_code != 200:
        return ""
    info = up.json()
    gs_uri = info.get("gs_uri") or ""
    if not gs_uri:
        return ""
    pr = _http_put(info["upload_url"], data=raw,
                      headers={"Content-Type": content_type}, timeout=_AI_TIMEOUT)
    if pr.status_code not in (200, 201):
        _offload_note(f"storage upload failed {pr.status_code}: {pr.text[:120]}")
        return ""
    return gs_uri


def _upload_media(google_token, app: str, raw: bytes, content_type: str) -> str:
    """Upload one file to the older proxy store, return its pathname ('' if the
    proxy is older still). Fallback for Gemini when storage is unavailable."""
    up = _post("/api/gemini/upload-url", google_token,
               {"app": app, "content_type": content_type}, _TIMEOUT)
    if up.status_code != 200:
        return ""
    info = up.json()
    pathname = info.get("pathname") or ""
    if not pathname:
        return ""      # proxy predates media offload — caller keeps the inline path
    pr = _http_put(info["upload_url"], data=raw,
                      headers={"Content-Type": content_type}, timeout=_AI_TIMEOUT)
    if pr.status_code != 200:
        raise PWAccessError(f"media upload failed {pr.status_code}: {pr.text[:200]}")
    # The store returns where the object ACTUALLY landed, which need not match
    # the pathname we asked for. _upload_large_json has always used this value;
    # trusting the proposed pathname instead produced links to nothing and a
    # Vertex BadRequestError (2026-09-07). Prefer the authoritative location.
    try:
        body = pr.json()
    except Exception:
        body = {}
    return body.get("url") or body.get("pathname") or pathname


def _offload(google_token, app: str, found: list, label: str, blob_fallback: bool = False) -> int:
    """`found` lists every inline media part as (raw_bytes, mime, apply).
    Uploads the ones worth moving (size rules above), several at a time, and
    calls apply(ref) on each with {"gs_uri" | "pathname": ..., "mime_type": ...}.
    Returns how many parts moved. Never raises: a part that cannot be moved
    simply stays inline."""
    small = sum(1 for raw, _, _ in found if len(raw) < _MEDIA_OFFLOAD_MIN_BYTES)
    cands = [f for f in found if len(f[0]) >= _MEDIA_OFFLOAD_MIN_BYTES]
    if not cands:
        if small:
            _offload_note(f"{label}: nothing offloaded — {small} media part(s) "
                          f"below {_MEDIA_OFFLOAD_MIN_BYTES // 1000} KB")
        return 0
    total = sum(len(raw) for raw, _, _ in cands)
    if total < _MEDIA_OFFLOAD_MIN_TOTAL:
        _offload_note(f"{label}: skipped — only {total // 1024} KB of media, "
                      f"below the {_MEDIA_OFFLOAD_MIN_TOTAL // 1024} KB floor")
        return 0
    # Biggest first, so a capped request still sheds the most bytes.
    cands.sort(key=lambda f: len(f[0]), reverse=True)
    if len(cands) > _MEDIA_OFFLOAD_MAX_PARTS:
        _offload_note(f"{label}: capping at {_MEDIA_OFFLOAD_MAX_PARTS} of "
                      f"{len(cands)} parts to bound latency")
        cands = cands[:_MEDIA_OFFLOAD_MAX_PARTS]

    def store(item):
        raw, mime, _ = item
        try:
            gs_uri = _upload_to_storage(google_token, app, raw, mime)
            if gs_uri:
                return {"gs_uri": gs_uri, "mime_type": mime}
            if blob_fallback and mime in _OFFLOADABLE:
                pathname = _upload_media(google_token, app, raw, mime)
                if pathname:
                    return {"pathname": pathname, "mime_type": mime}
        except Exception as e:
            _offload_note(f"{label}: a part stayed inline after an error: {e}")
        return None

    with ThreadPoolExecutor(max_workers=_MEDIA_UPLOAD_WORKERS) as pool:
        refs = list(pool.map(store, cands))
    moved = [(item, ref) for item, ref in zip(cands, refs) if ref]
    for (raw, mime, apply), ref in moved:
        apply(ref)
    if moved:
        kb = sum(len(item[0]) for item, _ in moved) // 1024
        where = "Google storage" if "gs_uri" in moved[0][1] else "the proxy store"
        _offload_note(f"{label}: offloaded {len(moved)} part(s), {kb} KB now read from {where}")
    else:
        _offload_note(f"{label}: nothing offloaded (older proxy or upload failed); "
                      "sending inline as before")
    return len(moved)


def _offload_media_parts(google_token, app: str, request: dict) -> dict:
    """Gemini: replace large inlineData parts with file_ref parts."""
    contents = (request or {}).get("contents") or []
    if not contents:
        return request
    try:
        out = copy.deepcopy(contents)
        found = []
        for content in out:
            for part in content.get("parts") or []:
                blob = (part or {}).get("inlineData") or (part or {}).get("inline_data")
                if not blob or not blob.get("data"):
                    continue
                mime = blob.get("mimeType") or blob.get("mime_type") or ""
                if mime not in _STORAGE_TYPES:
                    continue

                def apply(ref, part=part):
                    part.pop("inlineData", None)
                    part.pop("inline_data", None)
                    part["file_ref"] = ref
                found.append((base64.b64decode(blob["data"]), mime, apply))
        if not _offload(google_token, app, found, "gemini", blob_fallback=True):
            return request
        return {**request, "contents": out}
    except Exception as e:
        _offload_note(f"gemini: fell back to inline after an error: {e}")
        return request


def _offload_claude_media(google_token, app: str, request: dict) -> dict:
    """Claude: base64 image/document sources become gs:// url sources."""
    messages = (request or {}).get("messages") or []
    try:
        out = copy.deepcopy(messages)
        found = []
        for message in out:
            content = message.get("content") if isinstance(message, dict) else None
            for part in content if isinstance(content, list) else []:
                src = (part or {}).get("source") or {}
                if part.get("type") not in ("image", "document") or src.get("type") != "base64":
                    continue
                mime = src.get("media_type") or ""
                if mime not in _IMAGE_PDF_TYPES or not src.get("data"):
                    continue

                def apply(ref, part=part):
                    part["source"] = {"type": "url", "url": ref["gs_uri"]}
                found.append((base64.b64decode(src["data"]), mime, apply))
        if not _offload(google_token, app, found, "claude"):
            return request
        return {**request, "messages": out}
    except Exception as e:
        _offload_note(f"claude: fell back to inline after an error: {e}")
        return request


def _offload_openai_media(google_token, app: str, request: dict) -> dict:
    """GPT: data-URL images and PDF files become gs:// links."""
    messages = (request or {}).get("messages") or []
    try:
        out = copy.deepcopy(messages)
        found = []
        for message in out:
            content = message.get("content") if isinstance(message, dict) else None
            for part in content if isinstance(content, list) else []:
                kind = (part or {}).get("type")
                if kind == "image_url":
                    m = _DATA_URL.match(((part.get("image_url") or {}).get("url")) or "")
                    if not m or m.group(1) not in _IMAGE_PDF_TYPES:
                        continue

                    def apply(ref, part=part):
                        part["image_url"] = {**part["image_url"], "url": ref["gs_uri"]}
                    found.append((base64.b64decode(m.group(2)), m.group(1), apply))
                elif kind == "file":
                    f = part.get("file") or {}
                    m = _DATA_URL.match(f.get("file_data") or "")
                    if not m or m.group(1) not in _IMAGE_PDF_TYPES:
                        continue

                    def apply(ref, part=part, name=f.get("filename")):
                        part["file"] = {"file_id": ref["gs_uri"], **({"filename": name} if name else {})}
                    found.append((base64.b64decode(m.group(2)), m.group(1), apply))
        if not _offload(google_token, app, found, "gpt"):
            return request
        return {**request, "messages": out}
    except Exception as e:
        _offload_note(f"gpt: fell back to inline after an error: {e}")
        return request

def gemini_generate(
    google_token,
    *,
    model: str,
    request: dict,
    filename: str = "",
    input_unit: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call Gemini through the proxy. Returns a Gemini-shaped result."""
    payload = {
        "app": app,
        "model": model,
        "request": request,
        "filename": filename,
        "input_unit": input_unit,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    # Send big media by reference; only then decide if the remainder still needs
    # the whole-request detour (usually it no longer does).
    request = _offload_media_parts(google_token, payload["app"], request)
    payload["request"] = request
    blob_url = _upload_large_json(google_token, payload["app"], request, "gemini")
    if blob_url:
        payload.pop("request")
        payload["request_blob_url"] = blob_url

    r = _post("/api/gemini/generate", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("gemini", r)
    return _reply(r)


def mathpix_ocr(
    google_token,
    *,
    request: dict,
    filename: str = "",
    count: Any = 1,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call Mathpix OCR through the proxy.

    A big inline image (data: URI, 300 KB or more) is uploaded to Google
    storage first and sent as a link, so its bytes never pass through Vercel.
    Nothing changes for the app."""
    payload = {
        "app": app,
        "request": request,
        "filename": filename,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    sent = _offload_mathpix_src(google_token, app, request)
    if sent is not request:
        r = _post("/api/mathpix/ocr", google_token, {**payload, "request": sent}, _AI_TIMEOUT, retry_network=MATHPIX_NETWORK_RETRY)
        if _mathpix_needs_inline_retry(r):
            # Older proxy: it passed the storage link to Mathpix unread. Send
            # the image inline exactly as before.
            _offload_note("mathpix: proxy cannot read storage yet, sent inline")
            r = _post("/api/mathpix/ocr", google_token, payload, _AI_TIMEOUT, retry_network=MATHPIX_NETWORK_RETRY)
    else:
        r = _post("/api/mathpix/ocr", google_token, payload, _AI_TIMEOUT, retry_network=MATHPIX_NETWORK_RETRY)
    _raise_proxy_error("mathpix", r)
    return _reply(r)


_MATHPIX_IMAGE = re.compile(r"^data:(image/(?:png|jpeg|gif|webp));base64,(.*)$", re.S)


def _offload_mathpix_src(google_token, app: str, request: dict) -> dict:
    """Return the request with a big data: URI `src` swapped for a gs:// link,
    or the same object unchanged (small image, URL src, or upload failed)."""
    try:
        src = request.get("src") if isinstance(request, dict) else None
        m = _MATHPIX_IMAGE.match(src) if isinstance(src, str) else None
        if not m:
            return request
        # base64 is 4/3 of the bytes; skip decoding small images entirely.
        if len(m.group(2)) * 3 // 4 < _MEDIA_OFFLOAD_MIN_TOTAL:
            return request
        raw = base64.b64decode(m.group(2))
        gs_uri = _upload_to_storage(google_token, app, raw, m.group(1))
        if not gs_uri:
            return request
        _offload_note(f"mathpix: 1 image ({len(raw) // 1024} KB) sent via storage")
        return {**request, "src": gs_uri}
    except Exception as e:
        _offload_note(f"mathpix: kept inline ({type(e).__name__})")
        return request


def _mathpix_needs_inline_retry(r) -> bool:
    """True when the proxy did not read the storage link itself (older proxy)
    and the call failed or Mathpix could not fetch the image."""
    try:
        data = r.json()
    except Exception:
        return r.status_code != 200
    if not isinstance(data, dict) or data.get("src_from_storage"):
        return False
    result = data.get("result") if isinstance(data.get("result"), dict) else {}
    return r.status_code != 200 or bool(result.get("error"))


def sarvam_tts(
    google_token,
    *,
    request: dict,
    filename: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call Sarvam TTS through the proxy."""
    payload = {
        "app": app,
        "request": request,
        "filename": filename,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/sarvam/tts", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("sarvam", r)
    return _reply(r)


def sarvam_chat(
    google_token,
    *,
    request: dict,
    model: str = "sarvam-105b",
    api_version: str = "v1",
    filename: str = "",
    input_unit: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call a Sarvam chat model through the proxy.

    `request` is the raw Sarvam chat body - OpenAI-compatible, so
    {"messages": [...], "temperature": 0.2, "max_tokens": 2048}. It is sent
    unchanged and the reply comes back unchanged under result["result"].

    Models: sarvam-105b (default), gemma4, glm5.3, glm5.3-flash,
    deepseekv4.1-flash. api_version="v2" opts into Sarvam's beta API and
    needs beta access on the account; leave it at "v1" unless you know
    otherwise.

    Streaming is not supported - the proxy answers with one JSON object.
    """
    payload = {
        "app": app,
        "model": model,
        "api_version": api_version,
        "request": request,
        "filename": filename,
        "input_unit": input_unit,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    blob_url = _upload_large_json(google_token, payload["app"], request, "sarvam")
    if blob_url:
        payload.pop("request")
        payload["request_blob_url"] = blob_url

    r = _post("/api/sarvam/chat", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("sarvam", r)
    return _reply(r)


def elevenlabs_tts(
    google_token,
    *,
    voice_id: str,
    request: dict,
    output_format: str = "mp3_44100_128",
    filename: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call ElevenLabs TTS through the proxy."""
    payload = {
        "app": app,
        "voice_id": voice_id,
        "request": request,
        "output_format": output_format,
        "filename": filename,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/elevenlabs/tts", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("elevenlabs", r)
    return _reply(r)


_AUDIO_MIME_BY_EXT = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
}

# Over this, an inline clip would brush Vercel's ~4.5 MB inbound body cap once
# base64 adds its third, so we refuse instead of letting it fail as a 413.
_INLINE_AUDIO_LIMIT = 3 * 1024 * 1024


def _audio_mime(path: str) -> str:
    ext = os.path.splitext(str(path))[1].lower()
    mime = _AUDIO_MIME_BY_EXT.get(ext)
    if not mime:
        raise PWAccessError(
            "cannot tell the audio type of '%s' - pass "
            "{'bytes': ..., 'mime_type': 'audio/mpeg'} instead" % path
        )
    return mime


def upload_audio(
    google_token,
    source,
    *,
    content_type: str = "",
    app: str = APP_NAME,
) -> str:
    """Upload one audio clip to Google storage, return its gs:// link.

    source is a local file path or raw bytes (bytes need content_type).
    The link is what the ElevenLabs voice routes want: the bytes go straight to
    the bucket, so they never pass through Vercel and are never billed as
    origin transfer. Files delete themselves after 7 days.
    """
    if isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
        if not content_type:
            raise PWAccessError("content_type is required when uploading raw bytes")
        mime = content_type
    else:
        mime = content_type or _audio_mime(source)
        with open(source, "rb") as fh:
            raw = fh.read()
    gs_uri = _upload_to_storage(google_token, app, raw, mime)
    if not gs_uri:
        raise PWAccessError("proxy storage upload failed - cannot send this clip")
    return gs_uri


def _audio_ref(google_token, app: str, item, label: str) -> dict:
    """One caller-supplied clip -> a reference the proxy accepts.

    Takes a local file path, a dict of raw bytes, or a dict already shaped for
    the proxy, and prefers the storage link every time. Inline base64 is only a
    fallback for a small clip against an older proxy.
    """
    if isinstance(item, dict):
        if item.get("gs_uri") or item.get("audio_base64"):
            return item                      # already a proxy reference
        raw = item.get("bytes")
        if raw is None:
            raise PWAccessError(
                "%s: give a file path, or a dict with 'bytes' + 'mime_type', "
                "or one with 'gs_uri'" % label
            )
        mime = item.get("mime_type") or ""
        if not mime:
            raise PWAccessError("%s: 'mime_type' is required with 'bytes'" % label)
        name = item.get("filename") or ""
        raw = bytes(raw)
    elif isinstance(item, (bytes, bytearray)):
        raise PWAccessError(
            "%s: raw bytes need a type - pass "
            "{'bytes': ..., 'mime_type': 'audio/mpeg'}" % label
        )
    else:
        mime = _audio_mime(item)       # reject a wrong type before any read
        with open(item, "rb") as fh:
            raw = fh.read()
        name = os.path.basename(str(item))

    gs_uri = _upload_to_storage(google_token, app, raw, mime)
    if gs_uri:
        ref = {"gs_uri": gs_uri, "mime_type": mime}
        if name:
            ref["filename"] = name
        return ref

    if len(raw) > _INLINE_AUDIO_LIMIT:
        raise PWAccessError(
            "%s: %.1f MB cannot be sent inline and the proxy storage route is "
            "unavailable - update the proxy" % (label, len(raw) / 1048576)
        )
    _offload_note("%s: storage unavailable, sending %d bytes inline" % (label, len(raw)))
    ref = {"audio_base64": base64.b64encode(raw).decode("ascii"), "mime_type": mime}
    if name:
        ref["filename"] = name
    return ref


def elevenlabs_similar_voices(
    google_token,
    *,
    audio,
    similarity_threshold: Any = None,
    top_k: Any = None,
    filename: str = "",
    task_id: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Find the closest Voice Library matches for a reference clip.

    audio is a local file path (or a dict - see _audio_ref). Returns the
    upstream body under ["result"]: {"voices": [...], "has_more": ...}. Each
    voice has a voice_id and a preview_url, so you can audition candidates and
    then pass the chosen voice_id to elevenlabs_tts().

    similarity_threshold is 0-2 and SMALLER means more similar; top_k is 1-100.
    """
    ref = _audio_ref(google_token, app, audio, "audio")
    payload = {
        "app": app,
        "audio": ref,
        "similarity_threshold": similarity_threshold,
        "top_k": top_k,
        "filename": filename or ref.get("filename", ""),
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/elevenlabs/similar-voices", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("elevenlabs", r)
    return _reply(r)


def elevenlabs_add_voice(
    google_token,
    *,
    name: str,
    files,
    consent: Dict[str, str],
    description: str = "",
    labels: Dict[str, str] = None,
    remove_background_noise: Any = None,
    filename: str = "",
    task_id: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Create an Instant Voice Clone in PW's ElevenLabs workspace.

    files is one local file path or a list of them (dicts also accepted - see
    _audio_ref). consent must say whose voice this is and who confirmed they
    agreed; the proxy records both against the new voice_id:

        consent={"speaker": "Atul Kumar (Physics faculty)",
                 "authorized_by": "atul.kumar@pw.live"}

    Returns {"voice_id": ..., "requires_verification": bool, ...}. CHECK
    requires_verification before using the voice: when it is true, ElevenLabs
    will not synthesise with it until it has been verified in the dashboard,
    and elevenlabs_tts() will fail. The response then carries a "note" saying so.
    """
    items = list(files) if isinstance(files, (list, tuple)) else [files]
    if not items:
        raise PWAccessError("files: at least one audio sample is required")
    refs = [
        _audio_ref(google_token, app, item, "files[%d]" % i)
        for i, item in enumerate(items)
    ]
    payload = {
        "app": app,
        "name": name,
        "files": refs,
        "consent": consent,
        "description": description,
        "labels": labels,
        "remove_background_noise": remove_background_noise,
        "filename": filename or refs[0].get("filename", ""),
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/elevenlabs/voices/add", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("elevenlabs", r)
    return _reply(r)


def claude_generate(
    google_token,
    *,
    model: str,
    request: dict,
    filename: str = "",
    input_unit: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call Claude through the proxy."""
    payload = {
        "app": app,
        "model": model,
        "request": request,
        "filename": filename,
        "input_unit": input_unit,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    # Send big images/PDFs by link; only then decide if the remainder still
    # needs the whole-request detour (usually it no longer does).
    request = _offload_claude_media(google_token, payload["app"], request)
    payload["request"] = request
    blob_url = _upload_large_json(google_token, payload["app"], request, "claude")
    if blob_url:
        payload.pop("request")
        payload["request_blob_url"] = blob_url

    r = _post("/api/claude/generate", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("claude", r)
    return _reply(r)


def gemini_tts(
    google_token,
    *,
    text: str,
    voice: str = "Kore",
    model: str = "gemini-3.1-flash-tts-preview",
    filename: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call Gemini TTS through the proxy."""
    payload = {
        "app": app,
        "model": model,
        "text": text,
        "voice": voice,
        "filename": filename,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/gemini/tts", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("gemini tts", r)
    return _reply(r)


def gemini_image(
    google_token,
    *,
    prompt: str,
    model: str = "gemini-3.1-flash-image",
    filename: str = "",
    count: Any = 1,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call Gemini image generation through the proxy."""
    payload = {
        "app": app,
        "model": model,
        "prompt": prompt,
        "filename": filename,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/gemini/image", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("gemini image", r)
    return _reply(r)


def gpt_generate(
    google_token,
    *,
    request: dict,
    model: str = "gpt-5.6-luna-ard-content",
    filename: str = "",
    input_unit: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call a ChatGPT model through the proxy.

    `request` is a native OpenAI chat.completions body and is sent through
    unchanged, e.g. {"messages": [{"role": "user", "content": "hi"}]}. Images
    and PDFs go in as base64 data URLs in the usual OpenAI content-part form.
    Models: gpt-5.6-luna-ard-content | gpt-5.6-sol-ard-content |
    gpt-5.6-terra-ard-content. Check what is live: GET /api/gpt/models.
    """
    payload = {
        "app": app,
        "model": model,
        "request": request,
        "filename": filename,
        "input_unit": input_unit,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    # Send big images/PDFs by link; only then decide if the remainder still
    # needs the whole-request detour (usually it no longer does).
    request = _offload_openai_media(google_token, payload["app"], request)
    payload["request"] = request
    blob_url = _upload_large_json(google_token, payload["app"], request, "gpt")
    if blob_url:
        payload.pop("request")
        payload["request_blob_url"] = blob_url

    r = _post("/api/gpt/generate", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("gpt", r)
    return _reply(r)


def gpt_tts(
    google_token,
    *,
    text: str,
    voice: str = "alloy",
    model: str = "tts-ard-content",
    response_format: str = "mp3",
    filename: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call OpenAI text-to-speech through the proxy.

    Voices: alloy | echo | fable | onyx | nova | shimmer.
    Models: tts-ard-content (standard) | tts-hd-ard-content (higher quality).
    Returns {"result": {"audio_base64": ..., "content_type": ...}, ...}.
    """
    payload = {
        "app": app,
        "model": model,
        "text": text,
        "voice": voice,
        "response_format": response_format,
        "filename": filename,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/gpt/tts", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("gpt tts", r)
    return _reply(r)


def gpt_image(
    google_token,
    *,
    prompt: str,
    model: str = "gpt-image-2-litellm",
    size: str = "",
    quality: str = "",
    filename: str = "",
    count: Any = 1,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call OpenAI image generation through the proxy.

    Returns {"result": {"images": [{"image_base64"|"url", "content_type"}],
    "revised_prompt": ...}, ...}. `count` is the number of images (n).
    """
    payload = {
        "app": app,
        "model": model,
        "prompt": prompt,
        "size": size,
        "quality": quality,
        "filename": filename,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    r = _post("/api/gpt/image", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("gpt image", r)
    return _reply(r)


def gemini_native(
    google_token,
    *,
    model: str,
    request: dict,
    filename: str = "",
    input_unit: str = "",
    count: Any = None,
    task_id: str = "",
    video_duration: str = "",
    app: str = APP_NAME,
    session: UsageSession = None,
) -> dict:
    """Call Gemini WITHOUT the OpenAI translation.

    Use this when the request or reply needs Gemini-native fields that the
    normal path cannot carry: tools (codeExecution, grounding),
    audioTranscriptionConfig (word timestamps), safetySettings, speechConfig,
    cachedContent. `request` is a native generateContent body and is sent
    unchanged; `result` is the provider reply unchanged.

    gemini_generate() remains correct for ordinary text and image prompts.
    """
    payload = {
        "app": app,
        "model": model,
        "request": request,
        "filename": filename,
        "input_unit": input_unit,
        "count": count,
        "video_duration": video_duration,
    }
    _apply_task_context(payload, session, task_id)
    request = _offload_media_parts(google_token, payload["app"], request)
    payload["request"] = request
    blob_url = _upload_large_json(google_token, payload["app"], request, "gemini native")
    if blob_url:
        payload.pop("request")
        payload["request_blob_url"] = blob_url

    r = _post("/api/gemini/native", google_token, payload, _AI_TIMEOUT)
    _raise_proxy_error("gemini native", r)
    return _reply(r)
