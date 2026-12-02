# Bitwarden — the single vault for the 3A agent

The agent reads every secret from ONE Bitwarden vault via the
Bitwarden CLI (`bw get`). Environment variables still work as a
fallback, but once the vault items below exist, no shell exports are
needed at all. Values are never printed, logged, or written to disk
by the agent — `check-env` reports presence only.

Bitwarden is free (free tier) and open source — no paid plan needed.

## Vault layout (exact item names)

Create four login items in Bitwarden on the MacBook:

| Bitwarden item | Field | Used as | Required? |
|---|---|---|---|
| `3A Gemini API Key` | password | `GEMINI_API_KEY` (reasoning tier) | yes |
| `3A Default Password` | password | `APPLYBOT_DEFAULT_PASSWORD` (portal sign-in / account creation — the BCG login) | yes |
| `3A 2Captcha API Key` | password | `2CAPTCHA_API_KEY` (legacy alias `TWOCAPTCHA_KEY` reads the same item) | optional |
| `3A Gmail` | username + password | `GMAIL_IMAP_USER` + `GMAIL_IMAP_APP_PASSWORD` (Gmail App Password, not the Gmail password) | optional, recommended |

## One-time setup on the MacBook

```bash
# 1. Install the Bitwarden CLI
brew install bitwarden-cli

# 2. Log in (once; use the Bitwarden account email + master password)
bw login

# 3. Before each run session, unlock the vault and export the session:
export BW_SESSION=$(bw unlock --raw)
```

4. In the Bitwarden app (or at vault.bitwarden.com), create the four
   login items above with the exact names shown. Field values:
   - `3A Gemini API Key` — password: the Gemini API key.
   - `3A Default Password` — password: the default portal password
     (the BCG login she reuses on application sites).
   - `3A 2Captcha API Key` — password: the 2Captcha API key
     (skip if unused).
   - `3A Gmail` — username: `lakshmisreeiyengar@gmail.com`;
     password: a Gmail App Password from
     myaccount.google.com/apppasswords (choose "Mail"); Google shows
     the 16-character password once. This is NOT the Gmail password.

## Verify (presence only — values are never printed)

```bash
export BW_SESSION=$(bw unlock --raw)
python -m applybot check-env
```

All required items should show `OK`. If a secret shows `MISSING`,
either the item name is misspelled, the vault is locked (run the
`export BW_SESSION=...` line again — sessions expire), or `bw` is
not logged in (run `bw login`); the env-var fallback still works
meanwhile.

## Notes

- Loader: `applybot/vault.py` — `get_secret(env_name)` runs
  `bw get password|username <item>` first (15s timeout, failures
  fall through silently), then the env var. `bw` reads the session
  from the `BW_SESSION` env var.
- Escape hatch for tests/CI: `APPLYBOT_SECRETS_SOURCE=env` forces
  env-only lookups, ignoring the vault.
- Never put a secret value in `.env`, a yaml file, or the repo.
  `.gitignore` blocks `.env*`, `credentials*`, `*secret*`, `*.pem`,
  `*.key`, and other credential-shaped files — but the vault is the
  only place a secret should live.
