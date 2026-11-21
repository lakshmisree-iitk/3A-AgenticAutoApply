"""Sign-in intelligence tests. No browsers: Playwright pages are
faked with a small duck-typed stand-in (url/content/locator/
wait_for_timeout). The default password is a fake test value."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import signin as SI

os.environ["APPLYBOT_DEFAULT_PASSWORD"] = "test-default-password"


# ------------------------------------------------------------------
# Fake Playwright page
# ------------------------------------------------------------------

class FakeEl:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector

    def fill(self, value):
        self.page.filled[self.selector] = value

    def click(self):
        self.page.clicked.append(self.selector)
        fn = self.page.on_click.get(self.selector)
        if fn:
            fn(self.page)


class FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector

    def count(self):
        return 1 if self.selector in self.page.elements else 0

    @property
    def first(self):
        return FakeEl(self.page, self.selector)

    def nth(self, i):
        return FakeEl(self.page, self.selector)


class FakePage:
    """elements: selectors that exist. on_click: selector -> fn(page)
    run when that element is clicked."""

    def __init__(self, url, html, elements, on_click=None):
        self.url = url
        self.html = html
        self.elements = set(elements)
        self.on_click = on_click or {}
        self.filled = {}
        self.clicked = []

    def content(self):
        return self.html

    def locator(self, sel):
        return FakeLocator(self, sel)

    def wait_for_timeout(self, ms):
        pass


class FakeJob:
    def __init__(self, url, company="TestCo", role="Data Scientist"):
        self.url = url
        self.company = company
        self.role = role


class FakeProfile:
    def __init__(self):
        self.email = "lakshmisreeiyengar@gmail.com"
        self.first_name = "Lakshmisree"
        self.last_name = "Iyengar"


LOGIN_HTML = """<html><body><form>
<input type="email" name="email">
<input type="password" name="password">
<button type="submit">Sign in</button>
<a href="/signup">Create account</a>
</form></body></html>"""

FORM_HTML = """<html><body><h1>Apply — Data Scientist</h1>
<form><input name="q1"><button>Submit application</button></form>
<a href="/logout">Sign out</a></body></html>"""


def _form_ready(page):
    return "Apply — Data Scientist" in page.content()


# ------------------------------------------------------------------
# Pure decision logic
# ------------------------------------------------------------------

def test_google_careers_url():
    assert SI.is_google_careers_url(
        "https://careers.google.com/jobs/results/123")
    assert SI.is_google_careers_url(
        "https://www.google.com/about/careers/applications/jobs/results")
    assert not SI.is_google_careers_url(
        "https://job-boards.greenhouse.io/testco/jobs/1")
    print("google careers url: OK")


def test_detect_auth_options():
    html = ('<button>Sign in with Google</button>'
            '<input type="password"><a>Create account</a>')
    opts = SI.detect_auth_options(html)
    assert opts["google_button"] and opts["password_form"]
    assert opts["create_account"] and not opts["code_input"]
    assert SI.detect_auth_options("<p>hello</p>")["google_button"] is False
    print("detect auth options: OK")


def test_classify_login_result():
    assert SI.classify_login_result(
        "<p>Incorrect password. Try again.</p>") == "invalid-credentials"
    assert SI.classify_login_result(
        "<p>We couldn't find your account.</p>") == "no-account"
    assert SI.classify_login_result(
        "<p>Enter the verification code we sent you.</p>") == "code-required"
    assert SI.classify_login_result("<p>Welcome back!</p>") == "unknown"
    print("classify login result: OK")


def test_choose_auth_method():
    google = {"google_button": True, "password_form": False,
              "create_account": False}
    assert SI.choose_auth_method(
        "https://careers.google.com/jobs/1", google, True)[0] == "google"
    pw = {"google_button": False, "password_form": True,
          "create_account": True}
    assert SI.choose_auth_method(
        "https://example.com/apply", pw, True)[0] == "default-password"
    assert SI.choose_auth_method(
        "https://example.com/apply", pw, False)[0] == "park"
    # Non-Google portal with a Google button still prefers default creds.
    mixed = {"google_button": True, "password_form": True,
             "create_account": True}
    assert SI.choose_auth_method(
        "https://example.com/apply", mixed, True)[0] == "default-password"
    assert SI.choose_auth_method(
        "https://example.com/apply",
        {"google_button": False, "password_form": False,
         "create_account": False}, True)[0] == "park"
    print("choose auth method: OK")


# ------------------------------------------------------------------
# Flows (fake pages)
# ------------------------------------------------------------------

def _login_page(on_submit):
    return FakePage("https://example.com/login", LOGIN_HTML, [
        "input[type='email']", "input[type='password']",
        "button[type='submit']", "text=Create account",
    ], on_click={"button[type='submit']": on_submit})


def test_password_signin_success():
    def submit(page):
        page.html = FORM_HTML
        page.elements = set()

    page = _login_page(submit)
    outcome, why = SI.ensure_signed_in(
        page, FakeJob("https://example.com/apply"), FakeProfile(),
        say=lambda m: None, headed=True, form_ready=_form_ready)
    assert outcome == "signed-in", (outcome, why)
    assert page.filled["input[type='email']"] == \
        "lakshmisreeiyengar@gmail.com"
    print("password sign-in success: OK")


def test_password_signin_invalid_parks():
    def submit(page):
        page.html = ("<html><body><p>Incorrect password. Try again.</p>"
                     + LOGIN_HTML + "</body></html>")

    page = _login_page(submit)
    outcome, why = SI.ensure_signed_in(
        page, FakeJob("https://example.com/apply"), FakeProfile(),
        say=lambda m: None, headed=True, form_ready=_form_ready)
    assert outcome == "parked" and "rejected" in why, (outcome, why)
    print("password sign-in invalid parks: OK")


def test_no_account_creates_account():
    def submit(page):
        page.html = ("<html><body><p>We couldn't find your account.</p>"
                     + LOGIN_HTML + "</body></html>")

    def create_click(page):
        page.html = """<html><body><form>
        <input name="first_name"><input name="last_name">
        <input type="email" name="email">
        <input type="password" name="password">
        <button type="submit">Create account</button>
        </form></body></html>"""
        page.elements = {"input[name*='first' i]", "input[name*='last' i]",
                         "input[type='email']", "input[type='password']",
                         "button[type='submit']"}

    def create_submit(page):
        page.html = FORM_HTML
        page.elements = set()

    page = _login_page(submit)
    page.on_click["text=Create account"] = create_click
    page.on_click["button[type='submit']"] = (
        lambda p: create_submit(p) if "Create account" in p.html
        else submit(p))
    outcome, why = SI.ensure_signed_in(
        page, FakeJob("https://example.com/apply"), FakeProfile(),
        say=lambda m: None, headed=True, form_ready=_form_ready)
    assert outcome == "signed-in", (outcome, why)
    print("no account creates account: OK")


def test_google_signin_waits_for_approval():
    state = {"approved": False}

    def google_click(page):
        state["approved"] = True

    page = FakePage(
        "https://careers.google.com/jobs/1",
        "<html><body><button>Sign in with Google</button></body></html>",
        ["text=Sign in with Google"],
        on_click={"text=Sign in with Google": google_click})
    outcome, why = SI.ensure_signed_in(
        page, FakeJob("https://careers.google.com/jobs/1"),
        FakeProfile(), say=lambda m: None, headed=True,
        form_ready=lambda p: state["approved"])
    assert outcome == "signed-in", (outcome, why)
    assert "text=Sign in with Google" in page.clicked
    print("google sign-in waits for approval: OK")


def test_code_step_fills_from_gmail():
    code_html = """<html><body><p>Enter the verification code.</p>
    <input name="code"><button type="submit">Verify</button>
    </body></html>"""

    def submit(page):
        page.html = code_html
        page.elements = {"input[name*='code' i]",
                         "button[type='submit']"}

    def verify(page):
        page.html = FORM_HTML
        page.elements = set()

    page = _login_page(submit)
    page.on_click["button[type='submit']"] = (
        lambda p: verify(p) if "verification code" in p.html.lower()
        else submit(p))
    outcome, why = SI.ensure_signed_in(
        page, FakeJob("https://example.com/apply"), FakeProfile(),
        say=lambda m: None, headed=True, form_ready=_form_ready,
        otp_fetcher=lambda: "582914")
    assert outcome == "signed-in", (outcome, why)
    assert page.filled.get("input[name*='code' i]") == "582914"
    print("code step fills from Gmail: OK")


def test_wait_for_signed_in_timeout():
    page = FakePage("https://example.com/login", LOGIN_HTML,
                    ["input[type='password']"])
    ok = SI.wait_for_signed_in(page, say=lambda m: None,
                               form_ready=lambda p: False,
                               timeout_s=0, poll_s=0, headed=True)
    assert ok is False
    print("wait_for_signed_in timeout: OK")


if __name__ == "__main__":
    test_google_careers_url()
    test_detect_auth_options()
    test_classify_login_result()
    test_choose_auth_method()
    test_password_signin_success()
    test_password_signin_invalid_parks()
    test_no_account_creates_account()
    test_google_signin_waits_for_approval()
    test_code_step_fills_from_gmail()
    test_wait_for_signed_in_timeout()
    print("SIGNIN TESTS PASSED")
