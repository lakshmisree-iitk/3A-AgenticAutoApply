"""Bot-challenge handling: detection + solving.

Detection is site-agnostic (no per-ATS branches): it looks for
reCAPTCHA / hCaptcha iframe sources, Cloudflare markers ("Just a
moment" title, cf- tokens), and generic "verify you are human" text.

Solving order (Pachu-style):
  1. When a 2Captcha key is configured (2CAPTCHA_API_KEY, legacy
     TWOCAPTCHA_KEY), the service solver attempts the challenge first
     (bounded, ~180s). It is a real integration: sitekey extraction,
     in.php submission, res.php polling, token injection.
  2. Otherwise — or when the service fails — the DEFAULT solver is
     "supervised": the agent pauses, keeps a HEADED browser open, and
     waits for the user to solve the challenge in the window. It
     polls every 5s for up to 600s, then resumes automatically and
     re-snapshots before acting.

Nothing is submitted through an active challenge — the agent loop
re-checks before any submit click. Keys come from the Bitwarden
vault first (see applybot/vault.py), env vars as fallback; they are
never written to disk, logs, or the repo, and never appear in error
messages.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from applybot import vault

CHALLENGE_TYPES = ("recaptcha", "hcaptcha", "cloudflare",
                   "human-verification")

_RECAPTCHA_HTML_MARKERS = ("recaptcha", "g-recaptcha")
_HCAPTCHA_HTML_MARKERS = ("hcaptcha", "h-captcha")
_CLOUDFLARE_TITLE_MARKERS = ("just a moment",)
_CLOUDFLARE_HTML_MARKERS = ("cf-turnstile", "cf_chl", "challenges.cloudflare.com",
                            "attention required! | cloudflare")
_HUMAN_HTML_MARKERS = (
    "verify you are human",
    "verify you're a human",
    "confirm you are human",
    "confirm you're a human",
    "are you a robot",
    "unusual traffic",
    "complete the security check",
)

_SOLVER_IN_URL = "https://2captcha.com/in.php"
_SOLVER_RES_URL = "https://2captcha.com/res.php"
# 2Captcha method + the form field the returned token goes into.
_SOLVER_METHODS = {
    "recaptcha": ("userrecaptcha", "g-recaptcha-response"),
    "hcaptcha": ("hcaptcha", "h-captcha-response"),
    # Cloudflare Turnstile is solved as a "turnstile" task.
    "cloudflare": ("turnstile", "cf-turnstile-response"),
}
_SERVICE_TIMEOUT_S = 180
_SERVICE_POLL_S = 5
_SITEKEY_RE = re.compile(r'data-sitekey="([^"]+)"')
_RECAPTCHA_KEY_RE = re.compile(r"[?&]k=([A-Za-z0-9_-]{10,})")
# A filled challenge-response field means the challenge is SOLVED —
# the provider iframes stay on the page after solving, so detection
# must check this first or a solved challenge would look active
# forever (supervised_wait would never return).
_SOLVED_FIELD_RES = (
    re.compile(r'g-recaptcha-response[^>]*>\s*([A-Za-z0-9_\-]{10,})<'),
    re.compile(r'h-captcha-response[^>]*>\s*([A-Za-z0-9_\-]{10,})<'),
    re.compile(r'cf-turnstile-response[^>]*>\s*([A-Za-z0-9_\-]{10,})<'),
    re.compile(r'name="(?:g-recaptcha-response|h-captcha-response|'
               r'cf-turnstile-response)"[^>]*value="([A-Za-z0-9_\-]{10,})"'),
)


def _challenge_solved(html: str) -> bool:
    """True when a challenge-response field on the page holds a token
    (the challenge was solved — by the user or the service)."""
    h = html or ""
    return any(p.search(h) for p in _SOLVED_FIELD_RES)


def detect_challenge_html(html: str = "", title: str = "",
                          frame_urls: tuple | list = ()) -> str | None:
    """Pure detection over page text. Returns the challenge type or None.

    frame_urls: the src of every iframe on the page (most reliable for
    reCAPTCHA / hCaptcha). html: page.content(). title: page.title().
    A filled response field means the challenge is already solved.
    """
    if _challenge_solved(html):
        return None
    frames = [(u or "").lower() for u in (frame_urls or ())]
    if any("recaptcha" in u for u in frames):
        return "recaptcha"
    if any("hcaptcha" in u for u in frames):
        return "hcaptcha"

    low_title = (title or "").lower()
    if any(m in low_title for m in _CLOUDFLARE_TITLE_MARKERS):
        return "cloudflare"

    h = (html or "").lower()
    if any(m in h for m in _RECAPTCHA_HTML_MARKERS):
        return "recaptcha"
    if any(m in h for m in _HCAPTCHA_HTML_MARKERS):
        return "hcaptcha"
    if any(m in h for m in _CLOUDFLARE_HTML_MARKERS):
        return "cloudflare"
    if any(m in h for m in _HUMAN_HTML_MARKERS):
        return "human-verification"
    return None


def detect(page) -> str | None:
    """Detect a bot challenge on a Playwright page. Never raises: a
    detection failure returns None rather than killing the run."""
    try:
        title = page.title() or ""
    except Exception:  # noqa: BLE001 - page unreadable
        title = ""
    try:
        html = page.content() or ""
    except Exception:  # noqa: BLE001
        html = ""
    try:
        frames = [(f.url or "") for f in page.frames]
    except Exception:  # noqa: BLE001
        frames = []
    return detect_challenge_html(html, title=title, frame_urls=frames)


def supervised_wait(page, challenge: str, say=print,
                    timeout_s: int = 600, poll_s: int = 5) -> bool:
    """Supervised solve (the default): pause the agent, keep the HEADED
    browser open, and wait for the user to solve the challenge in the
    window. Polls until the challenge clears, then returns True so the
    agent can re-snapshot before acting. Returns False on timeout."""
    say("")
    say(f"BOT CHALLENGE: {challenge} detected. The agent is paused.")
    say("Please solve the challenge in the open browser window.")
    say("The bot will resume automatically once it clears — nothing is")
    say(f"submitted through a challenge. (timeout: {timeout_s}s; Ctrl+C stops)")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(poll_s)
        try:
            if detect(page) is None:
                say("Challenge cleared — resuming.")
                return True
        except Exception:  # noqa: BLE001 - keep polling through blips
            continue
    say("Challenge was not cleared in time — parking this job.")
    return False


class SolverNotConfigured(Exception):
    """Raised when an external solving service was requested but no key
    is configured."""


class SolverError(Exception):
    """The solving service failed (bad sitekey, service error, ...)."""


def solver_key_from_env() -> str:
    """2Captcha key: Bitwarden vault first (item "3A 2Captcha API Key"),
    then 2CAPTCHA_API_KEY, then the legacy TWOCAPTCHA_KEY alias.
    Never logged."""
    return (vault.get_secret("2CAPTCHA_API_KEY")
            or vault.get_secret("TWOCAPTCHA_KEY"))


def extract_sitekey(html: str, challenge: str,
                    frame_urls: tuple | list = ()) -> str | None:
    """The challenge's public sitekey, from the page HTML or its
    iframes. Returns None when it cannot be found."""
    m = _SITEKEY_RE.search(html or "")
    if m:
        return m.group(1)
    for url in frame_urls or ():
        m = _RECAPTCHA_KEY_RE.search(url or "")
        if m:
            return m.group(1)
    return None


def parse_in_response(body: str | dict) -> str:
    """Task id from a 2Captcha in.php response (JSON or `OK|id`).

    Raises SolverError on `ERROR_*` responses."""
    if isinstance(body, dict):
        if body.get("status") == 1:
            return str(body["request"])
        raise SolverError(f"2Captcha submit failed: {body.get('request')}")
    text = str(body or "").strip()
    if text.startswith("OK|"):
        return text[3:].strip()
    raise SolverError(f"2Captcha submit failed: {text[:120]}")


def parse_result_response(body: str | dict) -> str | None:
    """Token from a 2Captcha res.php response, or None when the
    captcha is not solved yet. Raises SolverError on `ERROR_*`."""
    if isinstance(body, dict):
        if body.get("status") == 1:
            return str(body["request"])
        if body.get("request") == "CAPCHA_NOT_READY":
            return None
        raise SolverError(f"2Captcha result failed: {body.get('request')}")
    text = str(body or "").strip()
    if text.startswith("OK|"):
        return text[3:].strip()
    if text == "CAPCHA_NOT_READY":
        return None
    raise SolverError(f"2Captcha result failed: {text[:120]}")


def injection_js(token: str, challenge: str) -> str:
    """JavaScript that places the solved token into the challenge's
    response field and notifies the page. The token is JSON-encoded,
    never interpolated raw."""
    _method, field = _SOLVER_METHODS.get(
        challenge, ("userrecaptcha", "g-recaptcha-response"))
    tok = json.dumps(token)
    return (
        "(function(){"
        f"var t={tok};"
        f"var f=document.querySelector('[name=\"{field}\"]')"
        "||document.getElementById('g-recaptcha-response')"
        "||document.getElementById('h-captcha-response')"
        "||document.getElementById('cf-turnstile-response');"
        "if(!f){return 'no-response-field';}"
        "f.innerHTML=t; f.value=t;"
        "f.dispatchEvent(new Event('change',{bubbles:true}));"
        "f.dispatchEvent(new Event('input',{bubbles:true}));"
        "return 'injected';})()"
    )


def _http_post_json(url: str, data: dict, timeout: int = 30) -> dict:
    """POST form-encoded data, parse a JSON (or `OK|...`) response.
    The API key is never included in any error message."""
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        raise SolverError(f"2Captcha HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001 - network failure
        raise SolverError(f"2Captcha request failed: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


def solve_via_service(page, challenge: str,
                      timeout_s: int = _SERVICE_TIMEOUT_S,
                      _http=None) -> bool:
    """Solve via 2Captcha (real integration).

    Extracts the sitekey, submits the task, polls for the token, and
    injects it into the page. Returns True when the challenge clears
    afterwards. Raises SolverNotConfigured (no key) or SolverError
    (service failure). `_http` is injectable for tests:
    fn(url, data) -> parsed response dict.
    """
    key = solver_key_from_env()
    if not key:
        raise SolverNotConfigured(
            "No external solver configured: export 2CAPTCHA_API_KEY in "
            "this shell to enable it (TWOCAPTCHA_KEY also works). Keys "
            "are never committed; the supervised flow (solve it in the "
            "open window) remains the default."
        )
    if challenge not in _SOLVER_METHODS:
        raise SolverError(
            f"no service solver for challenge type {challenge!r}: use "
            "the supervised flow")
    method, _field = _SOLVER_METHODS[challenge]
    try:
        html = page.content() or ""
        frames = [(f.url or "") for f in page.frames]
        page_url = page.url or ""
    except Exception as exc:  # noqa: BLE001
        raise SolverError(f"could not read page for solving: {exc}") from exc
    sitekey = extract_sitekey(html, challenge, frame_urls=frames)
    if not sitekey:
        raise SolverError("could not find the challenge sitekey on the page")
    http = _http or _http_post_json
    submit = http(_SOLVER_IN_URL, {
        "key": key, "method": method, "googlekey": sitekey,
        "sitekey": sitekey, "pageurl": page_url, "json": 1,
    })
    task_id = parse_in_response(submit)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(_SERVICE_POLL_S)
        result = http(_SOLVER_RES_URL, {
            "key": key, "action": "get", "id": task_id, "json": 1,
        })
        token = parse_result_response(result)
        if token is None:
            continue
        try:
            page.evaluate(injection_js(token, challenge))
            page.wait_for_timeout(2000)
        except Exception:  # noqa: BLE001
            pass
        return detect(page) is None
    raise SolverError("2Captcha did not return a token in time")


def resolve_challenge(page, challenge: str, say=print,
                      timeout_s: int = 600, poll_s: int = 5) -> bool:
    """Solve one detected challenge. Order: when a 2Captcha key is
    configured, the service solver runs first (bounded); otherwise —
    or when the service fails — the supervised wait is the path: the
    user solves it in the headed window while the agent polls every
    5s (up to `timeout_s`). Returns True when the challenge cleared."""
    key = solver_key_from_env()
    if key:
        say("challenge solver: 2Captcha key configured, trying the "
            "service first.")
        try:
            if solve_via_service(page, challenge):
                say("challenge cleared via the solving service.")
                return True
            say("service returned but the challenge is still present — "
                "falling back to supervised solving.")
        except (SolverNotConfigured, SolverError) as exc:
            say(f"service solver failed ({exc}) — falling back to "
                f"supervised solving.")
    return supervised_wait(page, challenge, say=say,
                           timeout_s=timeout_s, poll_s=poll_s)
