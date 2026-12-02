"""Secrets-loader tests. No browsers, no real Bitwarden CLI: `bw` is
faked by monkeypatching subprocess.run. No secret VALUES are ever
printed here — only labels and lengths."""

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import vault


class _FakeProc:
    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout


def _patch_run(fake):
    orig = subprocess.run
    subprocess.run = fake
    return orig


def _set_env(name, value):
    orig = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    return orig


def _restore_env(name, orig):
    if orig is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = orig


def test_vault_preferred_over_env():
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return _FakeProc(0, "vault-value\n")

    orig_run = _patch_run(fake_run)
    orig_env = _set_env("GEMINI_API_KEY", "env-value")
    try:
        assert vault.get_secret("GEMINI_API_KEY") == "vault-value"
        assert calls[0] == ["bw", "get", "password", "3A Gemini API Key"]
    finally:
        subprocess.run = orig_run
        _restore_env("GEMINI_API_KEY", orig_env)
    print("vault preferred over env: OK")


def test_username_item_for_gmail_user():
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return _FakeProc(0, "vault-user\n")

    orig_run = _patch_run(fake_run)
    orig_env = _set_env("GMAIL_IMAP_USER", "env-user")
    try:
        assert vault.get_secret("GMAIL_IMAP_USER") == "vault-user"
        assert calls[0] == ["bw", "get", "username", "3A Gmail"]
    finally:
        subprocess.run = orig_run
        _restore_env("GMAIL_IMAP_USER", orig_env)
    print("username item for gmail user: OK")


def test_env_fallback_when_bw_missing():
    def fake_run(argv, **kwargs):
        raise FileNotFoundError("no bw binary")

    orig_run = _patch_run(fake_run)
    orig_env = _set_env("GEMINI_API_KEY", "env-value")
    try:
        assert vault.get_secret("GEMINI_API_KEY") == "env-value"
    finally:
        subprocess.run = orig_run
        _restore_env("GEMINI_API_KEY", orig_env)
    print("env fallback when bw missing: OK")


def test_env_fallback_when_bw_fails():
    def fake_run(argv, **kwargs):
        return _FakeProc(1, "")

    orig_run = _patch_run(fake_run)
    orig_env = _set_env("APPLYBOT_DEFAULT_PASSWORD", "env-value")
    try:
        assert vault.get_secret("APPLYBOT_DEFAULT_PASSWORD") == "env-value"
    finally:
        subprocess.run = orig_run
        _restore_env("APPLYBOT_DEFAULT_PASSWORD", orig_env)
    print("env fallback when bw fails: OK")


def test_env_fallback_on_timeout():
    def fake_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=15)

    orig_run = _patch_run(fake_run)
    orig_env = _set_env("GMAIL_IMAP_APP_PASSWORD", "env-value")
    try:
        assert vault.get_secret("GMAIL_IMAP_APP_PASSWORD") == "env-value"
    finally:
        subprocess.run = orig_run
        _restore_env("GMAIL_IMAP_APP_PASSWORD", orig_env)
    print("env fallback on bw timeout: OK")


def test_empty_when_neither_source_has_it():
    def fake_run(argv, **kwargs):
        return _FakeProc(1, "")

    orig_run = _patch_run(fake_run)
    orig_env = _set_env("2CAPTCHA_API_KEY", None)
    orig_alias = _set_env("TWOCAPTCHA_KEY", None)
    try:
        assert vault.get_secret("2CAPTCHA_API_KEY") == ""
        assert not vault.secret_present("2CAPTCHA_API_KEY")
    finally:
        subprocess.run = orig_run
        _restore_env("2CAPTCHA_API_KEY", orig_env)
        _restore_env("TWOCAPTCHA_KEY", orig_alias)
    print("empty when neither source has it: OK")


def test_env_only_escape_hatch():
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return _FakeProc(0, "vault-value\n")

    orig_run = _patch_run(fake_run)
    orig_env = _set_env("GEMINI_API_KEY", "env-value")
    orig_hatch = _set_env("APPLYBOT_SECRETS_SOURCE", "env")
    try:
        assert vault.get_secret("GEMINI_API_KEY") == "env-value"
        assert calls == [], "vault must not be consulted with the hatch on"
    finally:
        subprocess.run = orig_run
        _restore_env("GEMINI_API_KEY", orig_env)
        _restore_env("APPLYBOT_SECRETS_SOURCE", orig_hatch)
    print("env-only escape hatch: OK")


def test_bw_command_mapping():
    assert vault.bw_command("GEMINI_API_KEY") == [
        "bw", "get", "password", "3A Gemini API Key"]
    assert vault.bw_command("APPLYBOT_DEFAULT_PASSWORD") == [
        "bw", "get", "password", "3A Default Password"]
    assert vault.bw_command("2CAPTCHA_API_KEY") == [
        "bw", "get", "password", "3A 2Captcha API Key"]
    assert vault.bw_command("TWOCAPTCHA_KEY") == [
        "bw", "get", "password", "3A 2Captcha API Key"]
    assert vault.bw_command("GMAIL_IMAP_APP_PASSWORD") == [
        "bw", "get", "password", "3A Gmail"]
    assert vault.bw_command("GMAIL_IMAP_USER") == [
        "bw", "get", "username", "3A Gmail"]
    assert vault.bw_command("NOT_A_SECRET") is None
    print("bw command mapping: OK")
