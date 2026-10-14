"""Challenge detection tests on fixture HTML. No browsers."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import challenge as CH


def test_recaptcha_frame():
    html = "<html><body><form>apply</form></body></html>"
    frames = ["https://www.google.com/recaptcha/api2/anchor?k=abc"]
    assert CH.detect_challenge_html(html, frame_urls=frames) == "recaptcha"
    print("recaptcha frame: OK")


def test_hcaptcha_frame():
    frames = ["https://js.hcaptcha.com/1/api.js"]
    assert CH.detect_challenge_html("", frame_urls=frames) == "hcaptcha"
    print("hcaptcha frame: OK")


def test_cloudflare_title():
    assert CH.detect_challenge_html(
        "<html>checking</html>", title="Just a moment...") == "cloudflare"
    print("cloudflare title: OK")


def test_cloudflare_turnstile():
    html = '<div class="cf-turnstile" data-sitekey="x"></div>'
    assert CH.detect_challenge_html(html) == "cloudflare"
    print("cloudflare turnstile: OK")


def test_human_verification_text():
    html = "<html><body><p>Please verify you are human to continue</p></body></html>"
    assert CH.detect_challenge_html(html) == "human-verification"
    print("human verification: OK")


def test_clean_page_is_none():
    html = ("<html><head><title>Apply - TestCo</title></head>"
            "<body><form><input name='q'></form></body></html>")
    assert CH.detect_challenge_html(html, title="Apply - TestCo",
                                    frame_urls=[]) is None
    print("clean page: OK")


def test_detect_never_raises():
    class BrokenPage:
        @property
        def frames(self):
            raise RuntimeError("boom")

        def title(self):
            raise RuntimeError("boom")

        def content(self):
            raise RuntimeError("boom")

    assert CH.detect(BrokenPage()) is None
    print("detect never raises: OK")


def test_solver_stub_needs_key():
    import os
    os.environ.pop("TWOCAPTCHA_KEY", None)
    try:
        CH.solve_via_service(None, "recaptcha")
        raise AssertionError("expected SolverNotConfigured")
    except CH.SolverNotConfigured:
        pass
    print("solver stub: OK")


if __name__ == "__main__":
    test_recaptcha_frame()
    test_hcaptcha_frame()
    test_cloudflare_title()
    test_cloudflare_turnstile()
    test_human_verification_text()
    test_clean_page_is_none()
    test_detect_never_raises()
    test_solver_stub_needs_key()
    print("CHALLENGE TESTS PASSED")
