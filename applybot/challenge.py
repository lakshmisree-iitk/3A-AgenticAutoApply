"""Bot-challenge handling: detection + supervised solving.

Detection is site-agnostic (no per-ATS branches): it looks for
reCAPTCHA / hCaptcha iframe sources, Cloudflare markers ("Just a
moment" title, cf- tokens), and generic "verify you are human" text.

The DEFAULT solver is "supervised": the agent pauses, keeps a HEADED
browser open, and prints clear instructions for the user to solve the
challenge in the window. It polls until the challenge clears, then the
agent re-snapshots before acting. Nothing is submitted through an
active challenge — the agent loop re-checks before any submit click.

An external solving-service hook is stubbed: it reads its key from the
TWOCAPTCHA_KEY environment variable at runtime only. Sree adds her own
key; keys are never written to disk, logs, or the repo.
"""

from __future__ import annotations

import os
import time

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


def detect_challenge_html(html: str = "", title: str = "",
                          frame_urls: tuple | list = ()) -> str | None:
    """Pure detection over page text. Returns the challenge type or None.

    frame_urls: the src of every iframe on the page (most reliable for
    reCAPTCHA / hCaptcha). html: page.content(). title: page.title().
    """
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


def solve_via_service(page, challenge: str) -> bool:
    """Stub: external solving-service hook.

    Reads TWOCAPTCHA_KEY from the environment at runtime only. Sree adds
    her own key with `export TWOCAPTCHA_KEY=...`; the key is never
    written to disk, logs, or the repo, and the interface stays stubbed
    until a real provider integration is built and reviewed.
    """
    key = os.environ.get("TWOCAPTCHA_KEY", "").strip()
    if not key:
        raise SolverNotConfigured(
            "No external solver configured: export TWOCAPTCHA_KEY in this "
            "shell to enable one. Keys are never committed; the supervised "
            "flow (solve it in the open window) remains the default."
        )
    raise NotImplementedError(
        "External solver integration is stubbed: a TWOCAPTCHA_KEY is set, "
        "but no provider client is implemented yet. Use the supervised "
        "flow (agent --headed) for now."
    )
