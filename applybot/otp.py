"""Verification-code (OTP) retrieval from her Gmail.

Why this exists: application portals (Greenhouse, Workday, Taleo, and
others) increasingly email a verification code before letting an
application through. Pachu handles those by reading the code from her
inbox; the bot does the same here so a code step no longer parks a run.

Backend: IMAP with a Gmail app password — stdlib only, no new
dependencies, no OAuth dance. One-time setup on her MacBook:
  1. Turn on 2-Step Verification for the Google account, then create
     an App Password at myaccount.google.com/apppasswords (choose
     "Mail", macOS). Google shows a 16-character password once.
  2. Put it in the Bitwarden item "3A Gmail" (username + password
     field; see docs/BITWARDEN.md), or export it in the shell before
     running the bot:
       export GMAIL_IMAP_USER="lakshmisreeiyengar@gmail.com"
       export GMAIL_IMAP_APP_PASSWORD="<the 16-character app password>"
     (The app password is NOT her Gmail password and is never written
     to a file, a log, or the repo.)

The code itself is never printed or logged — only "code retrieved
(N chars)" is reported. Codes are short-lived; the fetcher only
accepts messages that arrived after the run started.
"""

from __future__ import annotations

import datetime as _dt
import email
import email.policy
import imaplib
import os
import re
import time

from applybot import vault

IMAP_HOST_DEFAULT = "imap.gmail.com"
IMAP_PORT_DEFAULT = 993
SEARCH_WINDOW_DAYS = 1        # only look at mail from the last day
FETCH_NEWEST = 25             # newest messages scanned per poll

_KEYWORD_RE = re.compile(r"code|verif|otp|one-time|one time", re.I)
_SIX_DIGIT_RE = re.compile(r"(?<![\d])(\d{6})(?![\d])")
_FOUR_DIGIT_RE = re.compile(r"(?<![\d])(\d{4})(?![\d])")
# Greenhouse-style: exactly 8 alphanumerics, at least one letter and
# one digit (checked in extract_code, not in the regex).
_EIGHT_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]{8})(?![A-Za-z0-9])")


class OTPError(Exception):
    """OTP retrieval is not configured or failed (setup guidance inside)."""


def extract_code(text: str) -> str | None:
    """Best verification code found in an email body/subject, or None.

    Only codes on (or just after) a line mentioning "code" /
    "verification" / "OTP" are considered, so dates, phone numbers,
    and order numbers elsewhere in the mail are never picked up.
    Preference: 6-digit numeric first, then 8-char alphanumeric
    (Greenhouse style), then 4-digit.
    """
    if not text:
        return None
    # Collapse "123-456" / "123 456" into "123456" before scanning.
    text = re.sub(r"(?<=\d)[- ](?=\d)", "", text)
    lines = text.splitlines()
    keyword_lines: list[str] = []
    for i, line in enumerate(lines):
        if _KEYWORD_RE.search(line):
            keyword_lines.append(line)
            if i + 1 < len(lines):
                keyword_lines.append(lines[i + 1])
    hay = "\n".join(keyword_lines) if keyword_lines else ""
    if not hay:
        return None
    m = _SIX_DIGIT_RE.search(hay)
    if m:
        return m.group(1)
    for tok in _EIGHT_TOKEN_RE.finditer(hay):
        word = tok.group(1)
        if (any(c.isalpha() for c in word)
                and any(c.isdigit() for c in word)):
            return word
    m = _FOUR_DIGIT_RE.search(hay)
    if m:
        return m.group(1)
    return None


def imap_config_from_env() -> dict:
    """IMAP settings: credentials from the Bitwarden vault first (item
    "3A Gmail": username + password field), then the GMAIL_IMAP_USER /
    GMAIL_IMAP_APP_PASSWORD env vars. Raises OTPError with the
    one-time setup steps when the app password is missing from both."""
    user = vault.get_secret("GMAIL_IMAP_USER")
    password = vault.get_secret("GMAIL_IMAP_APP_PASSWORD")
    if not password:
        raise OTPError(
            "Gmail OTP is not configured: add the app password to the "
            "Bitwarden item '3A Gmail' or export "
            "GMAIL_IMAP_APP_PASSWORD (a Gmail App Password from "
            "myaccount.google.com/apppasswords, not the Gmail "
            "password) and GMAIL_IMAP_USER in this shell. Without it "
            "the bot waits for you to type the code in the browser "
            "window instead."
        )
    return {
        "host": os.environ.get("GMAIL_IMAP_HOST", IMAP_HOST_DEFAULT),
        "port": int(os.environ.get("GMAIL_IMAP_PORT",
                                   IMAP_PORT_DEFAULT)),
        "user": user or "lakshmisreeiyengar@gmail.com",
        "password": password,  # never logged; passed straight to IMAP
        "folder": os.environ.get("GMAIL_IMAP_FOLDER", "INBOX"),
    }


def _message_text(raw: bytes) -> str:
    """Subject + plain-text body of one raw RFC822 message."""
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
    except Exception:  # noqa: BLE001 - a bad message never kills the run
        return ""
    parts = [str(msg.get("subject") or "")]
    try:
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    try:
                        parts.append(str(part.get_content()))
                    except Exception:  # noqa: BLE001
                        continue
        else:
            parts.append(str(msg.get_content()))
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(parts)


def _search_recent(imap, since_ts: float,
                   sender_hint: str | None = None) -> list[bytes]:
    """Newest raw messages since `since_ts` (bounded scan). `imap` is an
    already-selected imaplib connection (injectable for tests)."""
    since = _dt.datetime.fromtimestamp(
        since_ts, tz=_dt.timezone.utc).strftime("%d-%b-%Y")
    criteria = [f"SINCE {since}"]
    if sender_hint:
        criteria.append(f'FROM "{sender_hint}"')
    try:
        _typ, data = imap.search(None, *criteria)
    except Exception as exc:  # noqa: BLE001
        raise OTPError(f"IMAP search failed: {exc}") from exc
    uids = (data[0] or b"").split()
    raws: list[bytes] = []
    for uid in uids[-FETCH_NEWEST:]:
        try:
            _typ, msg_data = imap.fetch(uid, "(RFC822)")
            for chunk in msg_data:
                if isinstance(chunk, tuple) and len(chunk) == 2:
                    raws.append(chunk[1])
        except Exception:  # noqa: BLE001 - skip unreadable messages
            continue
    # Newest first: the newest code wins.
    return list(reversed(raws))


def fetch_latest_code(since_ts: float, sender_hint: str | None = None,
                      config: dict | None = None,
                      _imap_factory=None) -> str | None:
    """Newest verification code from Gmail since `since_ts`, or None.

    `_imap_factory` is injectable for tests: fn(host, port) -> an object
    with login/select/search/fetch/close/logout. Defaults to
    imaplib.IMAP4_SSL. Raises OTPError on auth failure (with setup
    guidance) — a wrong app password must fail loudly, not silently.
    """
    cfg = config or imap_config_from_env()
    factory = _imap_factory or imaplib.IMAP4_SSL
    try:
        imap = factory(cfg["host"], cfg["port"])
    except Exception as exc:  # noqa: BLE001
        raise OTPError(f"could not reach Gmail IMAP: {exc}") from exc
    try:
        try:
            imap.login(cfg["user"], cfg["password"])
        except imaplib.IMAP4.error as exc:
            raise OTPError(
                "Gmail IMAP login failed — the app password is wrong or "
                "expired. Create a fresh App Password at "
                "myaccount.google.com/apppasswords (it is NOT the Gmail "
                f"password) and re-export GMAIL_IMAP_APP_PASSWORD. ({exc})"
            ) from exc
        imap.select(cfg["folder"])
        for raw in _search_recent(imap, since_ts, sender_hint):
            code = extract_code(_message_text(raw))
            if code:
                return code
        return None
    finally:
        try:
            imap.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass


def wait_for_code(timeout_s: int = 120, poll_s: int = 10,
                  sender_hint: str | None = None, say=print,
                  _fetch=None) -> str | None:
    """Poll Gmail for a fresh verification code until `timeout_s`.

    `_fetch` is injectable for tests: fn(since_ts, sender_hint) -> code
    or None. Returns the code (never logged) or None on timeout.
    """
    fetch = _fetch or fetch_latest_code
    started = time.time()
    deadline = started + timeout_s
    while time.time() < deadline:
        try:
            code = fetch(started, sender_hint)
        except OTPError as exc:
            say(f"OTP lookup failed: {exc}")
            return None
        if code:
            say(f"verification code retrieved from Gmail "
                f"({len(code)} chars) — filling it in.")
            return code
        time.sleep(poll_s)
    say("no verification code arrived in Gmail within the wait window.")
    return None
