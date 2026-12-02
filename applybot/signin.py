"""Sign-in intelligence: get past login walls the way Pachu does.

Common logic, no asking. The bot decides the sign-in method from the
page itself:

  * Google careers (careers.google.com / jobs.google.com) with a
    "Sign in with Google" button -> Google sign-in, then wait for her
    to approve on her iPhone (tap Yes, then the number shown) via the
    supervised-wait pattern. The bot never touches her Google
    password: if Google asks for one in the headed window, she types
    it herself and the bot resumes. The BCG/default password was
    rejected by Google twice, so it is never tried there.
  * Other portals -> try the default credentials first (application
    email + APPLYBOT_DEFAULT_PASSWORD from the environment).
  * No account exists -> CREATE one with the same default credentials
    and continue to the application. Never stop to ask whether to
    create an account.
  * A verification code is emailed -> fetch it from Gmail (otp.py)
    and fill it in; if Gmail is not configured, wait in the headed
    window for her to type the code herself.

Passwords are never logged, never written to disk, and never passed
through the reasoner: only this module fills credential inputs (the
agent loop's fill guard still refuses password fields everywhere
else). One login attempt and one create-account attempt per run: a
rejected password parks the job with a clear message instead of
looping and risking a lockout.
"""

from __future__ import annotations

import re
import time

from applybot import challenge as CH
from applybot import job_policy as policy

GOOGLE_CAREERS_HOSTS = ("careers.google.com", "jobs.google.com")
GOOGLE_CAREERS_PATHS = ("google.com/about/careers", "google.com/careers")

_GOOGLE_BUTTON_RES = ("sign in with google", "accounts.google.com")
_CREATE_ACCOUNT_RES = (
    "create an account", "create account", "sign up", "register now",
    "create your account",
)
_INVALID_CREDENTIALS_RES = (
    "incorrect password", "invalid email or password",
    "wrong email or password", "invalid credentials",
    "password is incorrect", "couldn't sign you in",
    "could not sign you in", "authentication failed",
    "email or password is incorrect", "login failed",
)
_NO_ACCOUNT_RES = (
    "couldn't find your account", "could not find your account",
    "no account found", "account does not exist", "user not found",
    "we couldn't find an account", "no account with that email",
    "email address not found", "account not found",
    "we can't find an account",
)
_CODE_REQUIRED_RES = (
    "verification code", "enter the code", "we sent a code",
    "check your email", "enter verification code",
    "6-digit code", "8-character code", "enter the 6-digit code",
)

_EMAIL_SELECTORS = (
    "input[type='email']",
    "input[name*='email' i]",
    "input[name*='user' i]",
    "input[id*='email' i]",
)
_PASSWORD_SELECTORS = ("input[type='password']",)
_CODE_SELECTORS = (
    "input[name*='code' i]",
    "input[placeholder*='code' i]",
    "input[placeholder*='verification' i]",
    "input[inputmode='numeric']",
)
_SUBMIT_SELECTORS = (
    "button[type='submit']",
    "button:has-text('Sign in')",
    "button:has-text('Log in')",
    "button:has-text('Continue')",
    "button:has-text('Verify')",
)
_GOOGLE_BUTTON_SELECTORS = (
    "text=Sign in with Google",
    "button:has-text('Sign in with Google')",
    "a[href*='accounts.google.com']",
)
_CREATE_ACCOUNT_SELECTORS = (
    "text=Create account",
    "a:has-text('Create account')",
    "button:has-text('Create account')",
    "a:has-text('Sign up')",
    "button:has-text('Sign up')",
)
_FIRST_NAME_SELECTORS = ("input[name*='first' i]", "input[id*='first' i]")
_LAST_NAME_SELECTORS = ("input[name*='last' i]", "input[id*='last' i]")


class SignInParked(Exception):
    """Sign-in could not complete; the job must park with this reason."""


# ------------------------------------------------------------------
# Pure decision logic (unit-testable, no browser)
# ------------------------------------------------------------------

def is_google_careers_url(url: str) -> bool:
    """True for Google's own careers pages (where Google sign-in is
    the only sign-in that works for her)."""
    low = (url or "").lower()
    return (any(h in low for h in GOOGLE_CAREERS_HOSTS)
            or any(p in low for p in GOOGLE_CAREERS_PATHS))


def detect_auth_options(html: str) -> dict:
    """What sign-in options the page offers. Pure text detection."""
    low = (html or "").lower()
    return {
        "google_button": any(m in low for m in _GOOGLE_BUTTON_RES),
        "password_form": 'type="password"' in low or "type='password'" in low,
        "create_account": any(m in low for m in _CREATE_ACCOUNT_RES),
        "code_input": any(m in low for m in _CODE_REQUIRED_RES),
        "signin_link": "sign in" in low or "log in" in low,
    }


def classify_login_result(html: str) -> str:
    """Classify a page shown after a login submit.

    Returns one of: "invalid-credentials" | "no-account" |
    "code-required" | "unknown". "unknown" means no error text was
    found — the caller checks whether sign-in actually succeeded.
    """
    low = (html or "").lower()
    if any(m in low for m in _CODE_REQUIRED_RES):
        return "code-required"
    if any(m in low for m in _NO_ACCOUNT_RES):
        return "no-account"
    if any(m in low for m in _INVALID_CREDENTIALS_RES):
        return "invalid-credentials"
    return "unknown"


def choose_auth_method(url: str, options: dict,
                       has_default_password: bool) -> tuple[str, str]:
    """Pick the sign-in method. Returns (method, reason).

    method is one of: "google" | "default-password" |
    "create-account" | "park".
    """
    if is_google_careers_url(url) and options.get("google_button"):
        return ("google",
                "Google careers: Google sign-in (default password does "
                "not work on Google)")
    if options.get("password_form"):
        if has_default_password:
            return ("default-password",
                    "email/password form: try the default credentials")
        return ("park",
                "email/password form but APPLYBOT_DEFAULT_PASSWORD is not "
                "set — add it to the Bitwarden item '3A Default Password' "
                "or export it and re-run (the bot never invents a "
                "password)")
    if options.get("google_button"):
        # Non-Google portal offering Google SSO: default credentials
        # are the standing route, so this is not the first choice.
        if has_default_password:
            return ("create-account",
                    "no password form; create an account with the "
                    "default credentials")
        return ("park",
                "no password form and APPLYBOT_DEFAULT_PASSWORD is not "
                "exported — export it and re-run")
    if options.get("create_account") and has_default_password:
        return ("create-account",
                "no existing account form; create one with the default "
                "credentials")
    return ("park", "no sign-in method detected on this page")


# ------------------------------------------------------------------
# Small Playwright helpers (duck-typed page: easy to fake in tests)
# ------------------------------------------------------------------

def _page_text(page) -> str:
    try:
        return page.content() or ""
    except Exception:  # noqa: BLE001
        return ""


def _first_visible(page, selectors) -> object | None:
    """First locator with at least one match, or None."""
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                return loc.first
        except Exception:  # noqa: BLE001
            continue
    return None


def _has_password_field(page) -> bool:
    try:
        return page.locator("input[type='password']").count() > 0
    except Exception:  # noqa: BLE001
        return 'type="password"' in _page_text(page).lower()


def _fill(page, selectors, value: str) -> bool:
    el = _first_visible(page, selectors)
    if el is None:
        return False
    try:
        el.fill(value)
        return True
    except Exception:  # noqa: BLE001
        return False


def _click(page, selectors) -> bool:
    el = _first_visible(page, selectors)
    if el is None:
        return False
    try:
        el.click()
        return True
    except Exception:  # noqa: BLE001
        return False


def _default_form_ready(page) -> bool:
    """Heuristic: no password field and the page is not a login wall."""
    if _has_password_field(page):
        return False
    text = _page_text(page).lower()
    return ("sign out" in text or "log out" in text
            or "my applications" in text or "apply" in text)


# ------------------------------------------------------------------
# Supervised waits
# ------------------------------------------------------------------

def wait_for_signed_in(page, say=print, form_ready=None,
                       timeout_s: int = 600, poll_s: int = 5,
                       headed: bool = True,
                       guidance: str = "") -> bool:
    """Wait until the application form is reachable again.

    Polls every `poll_s` seconds for up to `timeout_s`. Returns True
    when `form_ready(page)` passes, False on timeout. While waiting,
    prints `guidance` once (e.g. the iPhone-approval instructions) and
    warns if a password field or a bot challenge appears: in a headed
    run she can complete those in the window and the wait continues;
    headless, it gives up immediately.
    """
    ready = form_ready or _default_form_ready
    if guidance:
        say(guidance)
    warned_password = False
    warned_challenge = False
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if ready(page):
                return True
        except Exception:  # noqa: BLE001 - keep polling through blips
            pass
        try:
            ctype = CH.detect(page)
        except Exception:  # noqa: BLE001
            ctype = None
        if ctype and not warned_challenge:
            warned_challenge = True
            if not headed:
                say(f"a {ctype} challenge appeared during sign-in "
                    f"(headless run) — parking.")
                return False
            say(f"A {ctype} challenge appeared during sign-in — solve it "
                f"in the browser window and the wait continues.")
        if _has_password_field(page) and not warned_password:
            warned_password = True
            if not headed:
                say("a password field appeared during sign-in "
                    "(headless run) — parking.")
                return False
            say("The site is asking for a password in the browser window "
                "— type it in yourself; the bot never touches passwords. "
                "The wait continues once you submit it.")
        try:
            page.wait_for_timeout(poll_s * 1000)
        except Exception:  # noqa: BLE001
            time.sleep(poll_s)
    say("sign-in did not complete within the wait window.")
    return False


# ------------------------------------------------------------------
# The flows
# ------------------------------------------------------------------

def _handle_code_step(page, say=print, headed: bool = True,
                      otp_fetcher=None, timeout_s: int = 120) -> bool:
    """A verification-code box is showing. Fill it from Gmail when
    possible; otherwise (headed) wait for her to type it in the
    window. Returns True when the code step appears cleared."""
    if _first_visible(page, _CODE_SELECTORS) is None:
        return True  # no code box after all
    code = None
    if otp_fetcher is not None:
        try:
            code = otp_fetcher()
        except Exception as exc:  # noqa: BLE001
            say(f"OTP lookup failed: {exc}")
    if code:
        if _fill(page, _CODE_SELECTORS, code):
            _click(page, _SUBMIT_SELECTORS)
            try:
                page.wait_for_timeout(3000)
            except Exception:  # noqa: BLE001
                time.sleep(3)
            return _first_visible(page, _CODE_SELECTORS) is None
        say("could not fill the verification-code box.")
        return False
    if not headed:
        say("a verification code was requested (headless run, Gmail OTP "
            "not configured) — parking.")
        return False
    say("A verification code was sent to your email. Type it into the "
        "code box in the browser window — the bot will continue once "
        "the box clears. (If Gmail OTP is configured, the bot fills "
        "it automatically next time.)")
    deadline = time.time() + 300
    while time.time() < deadline:
        try:
            page.wait_for_timeout(5000)
        except Exception:  # noqa: BLE001
            time.sleep(5)
        if _first_visible(page, _CODE_SELECTORS) is None:
            return True
    say("the verification code was not entered in time.")
    return False


def _password_signin(page, email: str, password: str, say) -> str:
    """One email/password submit. Returns classify_login_result() of
    the page afterwards, or "signed-in" when the form is reachable."""
    if not _fill(page, _EMAIL_SELECTORS, email):
        return "unknown"
    if not _fill(page, _PASSWORD_SELECTORS, password):
        return "unknown"
    if not _click(page, _SUBMIT_SELECTORS):
        return "unknown"
    try:
        page.wait_for_timeout(3000)
    except Exception:  # noqa: BLE001
        time.sleep(3)
    # Classify first: a code step also removes the password field, so
    # "no password field" alone must not read as signed-in.
    result = classify_login_result(_page_text(page))
    if result == "code-required":
        return "code-required"
    if not _has_password_field(page):
        return "signed-in"
    return result


def _create_account(page, profile, email: str, password: str, say) -> str:
    """One account-creation attempt. Returns classify_login_result()
    of the page afterwards, or "signed-in"."""
    if not _click(page, _CREATE_ACCOUNT_SELECTORS):
        return "unknown"
    try:
        page.wait_for_timeout(2000)
    except Exception:  # noqa: BLE001
        time.sleep(2)
    first = getattr(profile, "first_name", "") or ""
    last = getattr(profile, "last_name", "") or ""
    if first:
        _fill(page, _FIRST_NAME_SELECTORS, first)
    if last:
        _fill(page, _LAST_NAME_SELECTORS, last)
    _fill(page, _EMAIL_SELECTORS, email)
    filled = _fill(page, _PASSWORD_SELECTORS, password)
    if not filled:
        return "unknown"
    # A confirm-password box, when present, is the second password field.
    try:
        pw_fields = page.locator("input[type='password']")
        if pw_fields.count() > 1:
            pw_fields.nth(1).fill(password)
    except Exception:  # noqa: BLE001
        pass
    if not _click(page, _SUBMIT_SELECTORS + (
            "button:has-text('Create account')",
            "button:has-text('Sign up')",
            "button:has-text('Register')")):
        return "unknown"
    try:
        page.wait_for_timeout(3000)
    except Exception:  # noqa: BLE001
        time.sleep(3)
    # Classify first: a code step also removes the password field.
    result = classify_login_result(_page_text(page))
    if result == "code-required":
        return "code-required"
    if not _has_password_field(page):
        return "signed-in"
    return result


def ensure_signed_in(page, job, profile, say=print, headed: bool = True,
                     form_ready=None, otp_fetcher=None) -> tuple[str, str]:
    """Get past the login wall on `page` and return
    ("signed-in", detail) or ("parked", reason).

    `job` needs .url/.company/.role; `profile` needs .email (and
    .first_name/.last_name for account creation). `otp_fetcher` is a
    zero-arg callable returning a Gmail verification code or None
    (the agent passes otp.wait_for_code); when None, a code step
    falls back to her typing it in the headed window.
    """
    url = getattr(job, "url", "") or ""
    try:
        current_url = page.url or url
    except Exception:  # noqa: BLE001
        current_url = url
    options = detect_auth_options(_page_text(page))
    try:
        has_password = bool(policy.default_password_from_env())
    except policy.MissingDefaultPassword:
        has_password = False
    method, why = choose_auth_method(current_url, options, has_password)
    say(f"sign-in: {why}")
    if method == "park":
        return "parked", why

    if method == "google":
        if not _click(page, _GOOGLE_BUTTON_SELECTORS):
            return "parked", ("Google sign-in button not clickable on "
                              "this page")
        guidance = (
            "Google sign-in started. If your iPhone shows a prompt, tap "
            "Yes, then the number shown on screen. If Google asks for "
            "your password in this window, type it in yourself — the "
            "bot never touches your Google password."
        )
        ok = wait_for_signed_in(page, say=say, form_ready=form_ready,
                                headed=headed, guidance=guidance)
        return (("signed-in", "Google sign-in completed")
                if ok else ("parked", "Google sign-in did not complete "
                            "within the wait window"))

    # Password-based paths: the default password is read lazily here,
    # only when it is actually needed.
    try:
        password = policy.default_password_from_env()
    except policy.MissingDefaultPassword as exc:
        return "parked", str(exc)
    email = getattr(profile, "email", "") or ""

    if method == "default-password":
        outcome = _password_signin(page, email, password, say)
        if outcome == "signed-in":
            return "signed-in", "signed in with the default credentials"
        if outcome == "code-required":
            if _handle_code_step(page, say=say, headed=headed,
                                 otp_fetcher=otp_fetcher):
                return "signed-in", ("signed in with the default "
                                     "credentials + email code")
            return "parked", "verification-code step did not complete"
        if outcome == "no-account":
            say("no account exists under this email — creating one with "
                "the default credentials.")
            outcome = _create_account(page, profile, email, password, say)
            if outcome == "signed-in":
                return "signed-in", "account created with the default credentials"
            if outcome == "code-required":
                if _handle_code_step(page, say=say, headed=headed,
                                     otp_fetcher=otp_fetcher):
                    return "signed-in", ("account created + email code "
                                         "verified")
                return "parked", "verification-code step did not complete"
            return "parked", (f"account creation did not complete "
                              f"({outcome})")
        if outcome == "invalid-credentials":
            return "parked", ("the default password was rejected by this "
                              "site — update APPLYBOT_DEFAULT_PASSWORD or "
                              "sign in yourself with --profile")
        return "parked", (f"sign-in did not complete ({outcome}) — the "
                          "form is still not reachable")

    # method == "create-account"
    outcome = _create_account(page, profile, email, password, say)
    if outcome == "signed-in":
        return "signed-in", "account created with the default credentials"
    if outcome == "code-required":
        if _handle_code_step(page, say=say, headed=headed,
                             otp_fetcher=otp_fetcher):
            return "signed-in", "account created + email code verified"
        return "parked", "verification-code step did not complete"
    return "parked", f"account creation did not complete ({outcome})"
