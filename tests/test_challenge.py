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


def test_solved_challenge_is_none():
    # A filled response field means solved — even with the iframe
    # still on the page (it stays after solving).
    html = ('<div class="g-recaptcha" data-sitekey="abc"></div>'
            '<textarea id="g-recaptcha-response" '
            'name="g-recaptcha-response">03AGdBq25-token-value</textarea>')
    frames = ["https://www.google.com/recaptcha/api2/anchor?k=abc"]
    assert CH.detect_challenge_html(html, frame_urls=frames) is None
    html_empty = ('<div class="g-recaptcha" data-sitekey="abc"></div>'
                  '<textarea id="g-recaptcha-response" '
                  'name="g-recaptcha-response"></textarea>')
    assert CH.detect_challenge_html(html_empty,
                                    frame_urls=frames) == "recaptcha"
    print("solved challenge is none: OK")


def test_extract_sitekey():
    html = '<div class="g-recaptcha" data-sitekey="6LeAbc123"></div>'
    assert CH.extract_sitekey(html, "recaptcha") == "6LeAbc123"
    frames = ["https://www.google.com/recaptcha/api2/anchor?k=6LeXyz78901&co=x"]
    assert CH.extract_sitekey("", "recaptcha",
                              frame_urls=frames) == "6LeXyz78901"
    assert CH.extract_sitekey("<p>none</p>", "recaptcha") is None
    print("extract sitekey: OK")


def test_parse_in_response():
    assert CH.parse_in_response({"status": 1, "request": "12345"}) == "12345"
    assert CH.parse_in_response("OK|678") == "678"
    try:
        CH.parse_in_response({"status": 0, "request": "ERROR_WRONG_KEY"})
        raise AssertionError("expected SolverError")
    except CH.SolverError:
        pass
    print("parse in response: OK")


def test_parse_result_response():
    assert CH.parse_result_response(
        {"status": 1, "request": "TOKEN"}) == "TOKEN"
    assert CH.parse_result_response("OK|TOKEN") == "TOKEN"
    assert CH.parse_result_response("CAPCHA_NOT_READY") is None
    assert CH.parse_result_response(
        {"status": 0, "request": "CAPCHA_NOT_READY"}) is None
    try:
        CH.parse_result_response("ERROR_CAPTCHA_UNSOLVABLE")
        raise AssertionError("expected SolverError")
    except CH.SolverError:
        pass
    print("parse result response: OK")


def test_injection_js_has_token_and_field():
    js = CH.injection_js("TOKEN-abc", "recaptcha")
    assert "TOKEN-abc" in js and "g-recaptcha-response" in js
    js_h = CH.injection_js("TOKEN-abc", "hcaptcha")
    assert "h-captcha-response" in js_h
    # A quote in the token must not break out of the JS string.
    js_q = CH.injection_js('a"b', "recaptcha")
    assert 'a\\"b' in js_q
    print("injection js: OK")


def test_solver_key_precedence():
    import os
    os.environ["2CAPTCHA_API_KEY"] = "key-new"
    os.environ["TWOCAPTCHA_KEY"] = "key-old"
    try:
        assert CH.solver_key_from_env() == "key-new"
        os.environ.pop("2CAPTCHA_API_KEY")
        assert CH.solver_key_from_env() == "key-old"
        os.environ.pop("TWOCAPTCHA_KEY")
        assert CH.solver_key_from_env() == ""
    finally:
        os.environ.pop("2CAPTCHA_API_KEY", None)
        os.environ.pop("TWOCAPTCHA_KEY", None)
    print("solver key precedence: OK")


class _FakeFrame:
    def __init__(self, url):
        self.url = url


class _FakeChallengePage:
    def __init__(self, html, frames=()):
        self._html = html
        self._frames = [_FakeFrame(u) for u in frames]
        self.url = "https://example.com/apply"
        self.evaluated = []

    def title(self):
        return "Apply"

    def content(self):
        return self._html

    @property
    def frames(self):
        return self._frames

    def evaluate(self, js):
        self.evaluated.append(js)
        # Simulate the token landing in the response field.
        self._html = self._html.replace(
            'name="g-recaptcha-response"></textarea>',
            'name="g-recaptcha-response">03AGdBq25-token-value</textarea>')
        return "injected"

    def wait_for_timeout(self, ms):
        pass


def test_solve_via_service_real_flow():
    import os
    os.environ["2CAPTCHA_API_KEY"] = "fake-service-key"
    CH._SERVICE_POLL_S = 0
    try:
        html = ('<div class="g-recaptcha" data-sitekey="6LeAbc"></div>'
                '<textarea id="g-recaptcha-response" '
                'name="g-recaptcha-response"></textarea>')
        page = _FakeChallengePage(
            html, frames=["https://www.google.com/recaptcha/api2/"
                          "anchor?k=6LeAbc"])
        calls = []

        def fake_http(url, data):
            calls.append((url, data))
            if "in.php" in url:
                return {"status": 1, "request": "12345"}
            return {"status": 1, "request": "03AGdBq25-token-value"}

        assert CH.solve_via_service(page, "recaptcha", _http=fake_http)
        assert len(page.evaluated) == 1
        assert "03AGdBq25-token-value" in page.evaluated[0]
        assert any("in.php" in u for u, _ in calls)
        assert any("res.php" in u for u, _ in calls)
    finally:
        os.environ.pop("2CAPTCHA_API_KEY", None)
        CH._SERVICE_POLL_S = 5
    print("solve via service real flow: OK")


def test_solve_via_service_needs_key():
    import os
    os.environ.pop("2CAPTCHA_API_KEY", None)
    os.environ.pop("TWOCAPTCHA_KEY", None)
    try:
        CH.solve_via_service(None, "recaptcha")
        raise AssertionError("expected SolverNotConfigured")
    except CH.SolverNotConfigured:
        pass
    print("solve via service needs key: OK")


def test_resolve_challenge_falls_back_to_supervised():
    # No key configured: resolve_challenge goes straight to the
    # supervised wait, which returns True once the page clears.
    import os
    os.environ.pop("2CAPTCHA_API_KEY", None)
    os.environ.pop("TWOCAPTCHA_KEY", None)
    html = ("<html><body><p>Please verify you are human</p></body></html>")

    class ClearingPage(_FakeChallengePage):
        def __init__(self):
            super().__init__(html)
            self.polls = 0

        def content(self):
            self.polls += 1
            return "<html><body><form>apply</form></body></html>"

    assert CH.resolve_challenge(ClearingPage(), "human-verification",
                                say=lambda m: None, timeout_s=5, poll_s=0)
    print("resolve challenge fallback: OK")


if __name__ == "__main__":
    test_recaptcha_frame()
    test_hcaptcha_frame()
    test_cloudflare_title()
    test_cloudflare_turnstile()
    test_human_verification_text()
    test_clean_page_is_none()
    test_detect_never_raises()
    test_solver_stub_needs_key()
    test_solved_challenge_is_none()
    test_extract_sitekey()
    test_parse_in_response()
    test_parse_result_response()
    test_injection_js_has_token_and_field()
    test_solver_key_precedence()
    test_solve_via_service_real_flow()
    test_solve_via_service_needs_key()
    test_resolve_challenge_falls_back_to_supervised()
    print("CHALLENGE TESTS PASSED")
