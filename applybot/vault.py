"""Single-vault secret loading for the 3A agent (Bitwarden).

All secrets come from ONE Bitwarden vault via the Bitwarden CLI
(`bw get`), with the existing environment variables as fallback.
A run works with either source, but the vault is preferred: if the
vault has the value, it wins; if `bw` is missing, the vault is
locked, or the item is absent, the loader falls back to the env var.

Vault layout — one login item per secret (create exactly these in
Bitwarden on the MacBook; item names are exact):
  "3A Gemini API Key"     -> password field -> GEMINI_API_KEY
  "3A Default Password"   -> password field -> APPLYBOT_DEFAULT_PASSWORD
  "3A 2Captcha API Key"   -> password field -> 2CAPTCHA_API_KEY / TWOCAPTCHA_KEY
  "3A Gmail"              -> username       -> GMAIL_IMAP_USER
                             password field -> GMAIL_IMAP_APP_PASSWORD

The vault must be unlocked before a run:
  export BW_SESSION=$(bw unlock --raw)
(see docs/BITWARDEN.md). Without an unlocked vault the loader falls
back to env vars.

No secret value is ever printed, logged, or written to disk by this
module. `bw get` output goes straight to the caller, and failures
are swallowed silently (the env fallback is tried next).

Escape hatch for tests/CI: APPLYBOT_SECRETS_SOURCE=env forces
env-only lookups, ignoring the vault entirely.
"""

from __future__ import annotations

import os
import subprocess

# env var -> (bw get subcommand, Bitwarden item name).
ITEM_FOR_ENV: dict[str, tuple[str, str]] = {
    "GEMINI_API_KEY": ("password", "3A Gemini API Key"),
    "APPLYBOT_DEFAULT_PASSWORD": ("password", "3A Default Password"),
    "2CAPTCHA_API_KEY": ("password", "3A 2Captcha API Key"),
    "TWOCAPTCHA_KEY": ("password", "3A 2Captcha API Key"),
    "GMAIL_IMAP_APP_PASSWORD": ("password", "3A Gmail"),
    "GMAIL_IMAP_USER": ("username", "3A Gmail"),
}

_BW_TIMEOUT_SECONDS = 15


def bw_command(env_name: str) -> list[str] | None:
    """The `bw get ...` argv for an env var, or None if unmapped."""
    spec = ITEM_FOR_ENV.get(env_name)
    if not spec:
        return None
    kind, item = spec
    return ["bw", "get", kind, item]


def _read_from_vault(argv: list[str]) -> str | None:
    """Run a `bw get` command; None on any failure (missing CLI,
    vault locked, item absent, timeout). Never raises, never logs."""
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=_BW_TIMEOUT_SECONDS,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    value = (proc.stdout or "").strip()
    return value or None


def get_secret(env_name: str) -> str:
    """Resolve one secret: Bitwarden vault first, env var fallback.

    Returns "" when neither source has it.
    """
    if os.environ.get("APPLYBOT_SECRETS_SOURCE", "").strip().lower() == "env":
        return os.environ.get(env_name, "").strip()
    argv = bw_command(env_name)
    if argv:
        value = _read_from_vault(argv)
        if value:
            return value
    return os.environ.get(env_name, "").strip()


def secret_present(env_name: str) -> bool:
    """True when get_secret() would return a non-empty value."""
    return bool(get_secret(env_name))
