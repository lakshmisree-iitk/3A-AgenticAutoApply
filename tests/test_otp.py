"""OTP (Gmail verification code) tests. No network, no browsers:
IMAP is faked through an injectable factory."""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import otp


def test_extract_six_digit():
    body = ("Subject: Your verification code\n\n"
            "Your verification code is 482913. It expires in 10 minutes.")
    assert otp.extract_code(body) == "482913"
    print("extract 6-digit: OK")


def test_extract_dashed_code():
    body = "Your code is 123-456. Enter it to continue."
    assert otp.extract_code(body) == "123456"
    print("extract dashed code: OK")


def test_extract_greenhouse_eight_char():
    body = ("Subject: Verify your email\n\n"
            "Your verification code is A7K9Q2M4. Enter it to verify.")
    assert otp.extract_code(body) == "A7K9Q2M4"
    print("extract 8-char Greenhouse code: OK")


def test_extract_ignores_unrelated_numbers():
    body = ("Subject: Your order\n\nOrder 8473921 shipped. "
            "Tracking 1Z999AA10123456784.\n"
            "Your verification code is 739201.")
    assert otp.extract_code(body) == "739201"
    print("extract ignores unrelated numbers: OK")


def test_extract_no_keyword_no_code():
    body = "Your order total is $42.00. Thanks for shopping with us."
    assert otp.extract_code(body) is None
    print("extract no keyword: OK")


def test_extract_prefers_six_digit_over_eight():
    body = ("Verification code: 582914\n"
            "Reference A1B2C3D4 for your records.")
    assert otp.extract_code(body) == "582914"
    print("extract prefers 6-digit: OK")


class FakeIMAP:
    """Minimal imaplib stand-in: login/select/search/fetch/close/logout."""

    def __init__(self, messages, login_ok=True):
        # messages: list of raw RFC822 bytes, oldest first
        self.messages = list(messages)
        self.login_ok = login_ok
        self.searched = []

    def login(self, user, password):
        if not self.login_ok:
            import imaplib
            raise imaplib.IMAP4.error("invalid credentials")
        return "OK", [b"logged in"]

    def select(self, folder):
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        self.searched.append(criteria)
        uids = b" ".join(str(i + 1).encode()
                         for i in range(len(self.messages)))
        return "OK", [uids]

    def fetch(self, uid, _parts):
        idx = int(uid) - 1
        return "OK", [(b"1 (RFC822)", self.messages[idx])]

    def close(self):
        return "OK", []

    def logout(self):
        return "OK", []


def _msg(subject, body):
    return (f"Subject: {subject}\r\nContent-Type: text/plain\r\n\r\n"
            f"{body}").encode()


def test_fetch_latest_code():
    cfg = {"host": "imap.test", "port": 993, "user": "u@test",
           "password": "x", "folder": "INBOX"}
    messages = [
        _msg("Welcome", "Thanks for joining."),
        _msg("Your verification code",
             "Your verification code is 111222."),
        _msg("Your verification code",
             "Your verification code is 333444."),
    ]
    fake = FakeIMAP(messages)
    code = otp.fetch_latest_code(time.time() - 3600,
                                 config=cfg,
                                 _imap_factory=lambda h, p: fake)
    assert code == "333444", code  # newest wins
    print("fetch latest code: OK")


def test_fetch_no_code_returns_none():
    cfg = {"host": "imap.test", "port": 993, "user": "u@test",
           "password": "x", "folder": "INBOX"}
    fake = FakeIMAP([_msg("Newsletter", "Hello there.")])
    assert otp.fetch_latest_code(time.time() - 3600, config=cfg,
                                 _imap_factory=lambda h, p: fake) is None
    print("fetch no code: OK")


def test_fetch_bad_login_raises_otp_error():
    cfg = {"host": "imap.test", "port": 993, "user": "u@test",
           "password": "wrong", "folder": "INBOX"}
    fake = FakeIMAP([], login_ok=False)
    try:
        otp.fetch_latest_code(time.time() - 3600, config=cfg,
                              _imap_factory=lambda h, p: fake)
        raise AssertionError("expected OTPError")
    except otp.OTPError as exc:
        assert "App Password" in str(exc), str(exc)
    print("fetch bad login: OK")


def test_imap_config_missing_password():
    os.environ.pop("GMAIL_IMAP_APP_PASSWORD", None)
    try:
        otp.imap_config_from_env()
        raise AssertionError("expected OTPError")
    except otp.OTPError as exc:
        assert "GMAIL_IMAP_APP_PASSWORD" in str(exc)
    print("imap config missing password: OK")


def test_wait_for_code_polls_then_returns():
    calls = {"n": 0}

    def fake_fetch(since_ts, sender_hint=None):
        calls["n"] += 1
        return "582914" if calls["n"] >= 2 else None

    code = otp.wait_for_code(timeout_s=30, poll_s=0,
                             _fetch=fake_fetch, say=lambda m: None)
    assert code == "582914" and calls["n"] == 2
    print("wait_for_code polls: OK")


def test_wait_for_code_timeout_returns_none():
    code = otp.wait_for_code(timeout_s=0, poll_s=0,
                             _fetch=lambda *a: None, say=lambda m: None)
    assert code is None
    print("wait_for_code timeout: OK")


if __name__ == "__main__":
    test_extract_six_digit()
    test_extract_dashed_code()
    test_extract_greenhouse_eight_char()
    test_extract_ignores_unrelated_numbers()
    test_extract_no_keyword_no_code()
    test_extract_prefers_six_digit_over_eight()
    test_fetch_latest_code()
    test_fetch_no_code_returns_none()
    test_fetch_bad_login_raises_otp_error()
    test_imap_config_missing_password()
    test_wait_for_code_polls_then_returns()
    test_wait_for_code_timeout_returns_none()
    print("OTP TESTS PASSED")
