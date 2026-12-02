"""
verify_onboarding.py - PW App Kit self-check.

Run it from your app's folder (the one holding your copy of pw_access.py),
wherever the kit folder is:

    python pw-app-kit/verify_onboarding.py [path/to/.env] [google_token] [--client=path/to/pw_access.py]

Checks:
  1. Finds THIS APP's pw_access.py - the current folder first, then the rest
     of the project, never the kit's own blank copy - and says which file it
     checked. Pass --client=... when the project holds more than one.
  2. APP_NAME is set and registered on the proxy; KIT_VERSION matches the kit.
  3. No provider keys in the .env, and no key-shaped secrets in source files.
  4. Warns about old combined-logging code.
  5. Optional live allowlist check when a Google token is supplied.
"""

import importlib.util
import os
import re
import sys

KIT_DIR = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {".git", "node_modules", "__pycache__", "dist", "build", ".venv", "venv", "env",
             "site-packages", ".next", ".vercel"}
CODE_EXT = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")

PROVIDERS = ("GEMINI", "MATHPIX", "SARVAM", "ELEVEN", "ANTHROPIC", "CLAUDE", "LITELLM", "OPENAI")
# A setting is a secret only when its name says so, as a whole word:
# GEMINI_API_KEY and MATHPIX_APP_ID are; GEMINI_MODEL and CLAUDE_MAX_TOKENS are not.
SECRET_WORDS = re.compile(r"(^|_)(API_?KEY|KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIALS?|APP_ID)(_|$)", re.I)
# Values that are provider keys whatever they are called.
KEY_SHAPES = re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}|\bsk[-_](?:proj-)?[A-Za-z0-9_-]{20,}|\bAIza[0-9A-Za-z_-]{35}")

# Old combined logging. A bare ".flush()" is not one (files flush too); it is
# only reported in a file that also uses UsageSession.
OLD_PATTERNS = ("log:false", '"log": false', "'log': false", "/api/usage-log", "log_usage(", "logUsage(")


def in_kit(path):
    return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(KIT_DIR) + os.sep)


def walk_files(root, exts):
    """Project files with these extensions, leaving out the kit folder."""
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not in_kit(os.path.join(base, d, "x"))]
        for name in files:
            path = os.path.join(base, name)
            if name.endswith(exts) and not in_kit(path):
                yield path


def find_client(explicit):
    """This app's pw_access.py: --client, else ./pw_access.py, else the only
    one in the project. Never the kit's own copy."""
    if explicit:
        return ([explicit], None) if os.path.isfile(explicit) else ([], f"--client file not found: {explicit}")
    here = os.path.abspath("pw_access.py")
    if os.path.isfile(here) and not in_kit(here):
        return [here], None
    found = [p for p in walk_files(".", (".py",)) if os.path.basename(p) == "pw_access.py"]
    if not found:
        return [], ("no pw_access.py found in this project (outside the kit folder). Copy "
                    "pw-app-kit/pw_access.py into your app, or pass --client=path/to/pw_access.py")
    if len(found) > 1:
        return found, "more than one pw_access.py found; pass --client=path/to/the/one/your/app/uses"
    return found, None


def kit_version(path):
    try:
        m = re.search(r'^KIT_VERSION\s*=\s*"([^"]+)"', open(path, encoding="utf-8").read(), re.M)
        return m.group(1) if m else None
    except OSError:
        return None


def mask(s):
    return s[:6] + "..." + s[-3:] if len(s) > 12 else "..."


def scan_env_for_keys(env_path):
    leaked = []
    if not os.path.exists(env_path):
        return leaked
    with open(env_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            name, _, value = s.partition("=")
            name, value = name.strip(), value.strip().strip("'\"")
            if not value:
                continue
            named = any(p in name.upper() for p in PROVIDERS) and SECRET_WORDS.search(name)
            if named or KEY_SHAPES.search(value):
                leaked.append(name)
    return leaked


def scan_source_for_keys(root):
    hits = []
    for path in walk_files(root, CODE_EXT + (".json", ".yml", ".yaml", ".toml", ".cfg", ".ini")):
        if os.path.basename(path).endswith(("lock.json", ".lock")):
            continue
        try:
            if os.path.getsize(path) > 2_000_000:
                continue
            for i, line in enumerate(open(path, encoding="utf-8", errors="ignore"), 1):
                m = KEY_SHAPES.search(line)
                if m:
                    hits.append(f"{path}:{i}: {mask(m.group(0))}")
                    break
        except OSError:
            continue
    return hits[:20]


def scan_old_patterns(root):
    hits = []
    for path in walk_files(root, CODE_EXT):
        if os.path.basename(path) in ("pw_access.py", "pw_access.js"):
            continue                        # kit files define the legacy helper; that is fine
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        hit = next((h for h in OLD_PATTERNS if h in text), None)
        if not hit and "UsageSession" in text and ".flush(" in text:
            hit = "UsageSession ... .flush()"
        if hit:
            hits.append(f"{path}: {hit}")
    return hits[:20]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--client=")]
    explicit = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--client=")), "")
    env_path = args[0] if args else ".env"
    token = args[1] if len(args) > 1 else ""
    ok = True

    found, problem = find_client(explicit)
    if problem:
        print("FAIL:", problem)
        for p in found:
            print("  ", p)
        print("\nRESULT: ISSUES FOUND")
        sys.exit(1)
    client_path = found[0]
    print(f"Checking   {os.path.relpath(client_path)}")

    sys.path.insert(0, os.path.dirname(os.path.abspath(client_path)))
    try:
        spec = importlib.util.spec_from_file_location("pw_access", client_path)
        pw_access = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pw_access)
    except Exception as e:
        print("FAIL: cannot import", client_path, ":", e)
        sys.exit(1)

    print(f"APP_NAME = {pw_access.APP_NAME!r}")
    print(f"PROXY    = {pw_access.PROXY_BASE_URL}")

    if pw_access.APP_NAME == "SET-YOUR-APP-NAME":
        print("FAIL: APP_NAME is still the placeholder.")
        ok = False

    mine = getattr(pw_access, "KIT_VERSION", None)
    kits = kit_version(os.path.join(KIT_DIR, "pw_access.py"))
    if kits and mine != kits:
        print(f"WARN: this app's pw_access.py is kit {mine or 'older than 2026-11-18'}; the kit here is {kits}. "
              "Follow pw-app-kit/UPDATE-YOUR-APP.md.")
    elif mine:
        print(f"PASS: kit version {mine}")

    import requests

    try:
        r = requests.get(f"{pw_access.PROXY_BASE_URL}/api/apps", timeout=20)
        apps = r.json().get("apps", []) if r.status_code == 200 else []
        if pw_access.APP_NAME in apps:
            print(f"PASS: {pw_access.APP_NAME!r} is registered on the proxy")
        else:
            print(f"FAIL: {pw_access.APP_NAME!r} not in /api/apps. Add its exact column to Whitelisted.")
            ok = False
    except Exception as e:
        print("WARN: could not reach /api/apps:", e)
        ok = False

    leaked = scan_env_for_keys(env_path)
    if leaked:
        print(f"FAIL: provider keys still present in {env_path}: {', '.join(leaked)}")
        ok = False
    else:
        print(f"PASS: no provider keys in {env_path}")

    in_code = scan_source_for_keys(".")
    if in_code:
        print("FAIL: values that look like API keys in source files. Check each: a provider key must be")
        print("      removed and replaced (a public Firebase web key starting AIza is the one harmless case):")
        for hit in in_code:
            print("  " + hit)
        ok = False
    else:
        print("PASS: no key-shaped secrets in source files")

    old_hits = scan_old_patterns(".")
    if old_hits:
        print("WARN: possible old combined-logging code:")
        for hit in old_hits:
            print("  " + hit)
        print("      The proxy logs every call itself; remove these unless they are deliberate manual audit entries.")
    else:
        print("PASS: no old combined-logging code found")

    if token:
        status = pw_access.check_allowed_status(token)
        print(f"allowlist check for supplied token: {status}")
        if status == "error":
            print("  token invalid/expired, proxy unreachable, or server error")
        ok = ok and status in ("allowed", "denied")

    print("\nRESULT:", "ALL GOOD" if ok else "ISSUES FOUND")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
