# 3A-AgenticAutoApply

Supervised job-application automation. It works the way Pachu does:
verify the posting is the exact role and genuinely open, get past
sign-in walls itself, fill what's safe, answer recurring questions
from your standing answers, park ONLY what only you can supply, and
submit only on your explicit word — verified, never counted blind.

## Pipeline

```
curated job -> Tailor_Agent resume -> applybot agent -> you answer -> submit
```

## Setup (MacBook, one time)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
python -m applybot init        # creates profile.yaml (git-ignored, never commit it)
cp blocklist.example.yaml blocklist.yaml   # git-ignored, never commit it
```

Fill in `profile.yaml` with contact details only. Sensitive answers
(visa, compensation, EEO, attestations) are never stored there.
Fill in `standing.yaml` from `applybot/standing.example.yaml`
(how heard, work authorization, sponsorship, relocate, in-office,
non-compete, degree).

### Secrets — Bitwarden first (see docs/BITWARDEN.md)

The agent reads every secret from ONE Bitwarden vault (items named
"3A ...") via the Bitwarden CLI. Set that up once on the MacBook
and no shell exports are needed. The exports below still work as a
fallback.

```bash
# Required: the reasoning tier (Gemini). Never stored, never logged.
export GEMINI_API_KEY='your-key-here'

# Required: the default password for company portals — the password you
# saved as your default (the BCG login). The bot tries it first on any
# portal, and creates an account with it when none exists. It is never
# written to a file, a log, or the repo, and never asked for in chat.
export APPLYBOT_DEFAULT_PASSWORD='your-default-password-here'

# Optional: 2Captcha key for automatic challenge solving. Without it,
# the supervised flow is used (you solve it in the open window).
export 2CAPTCHA_API_KEY='your-2captcha-key-here'

# Optional (recommended): Gmail app password so the bot can read email
# verification codes itself. In your Google account: turn on 2-Step
# Verification, then create an App Password at
# myaccount.google.com/apppasswords (choose "Mail"). Google shows a
# 16-character password once — that is the app password, NOT your
# Gmail password.
export GMAIL_IMAP_USER='lakshmisreeiyengar@gmail.com'
export GMAIL_IMAP_APP_PASSWORD='the-16-character-app-password'
```

Check the setup any time (prints presence only, never values):

```bash
python -m applybot check-env
```

## Usage

```bash
# 0. See the rule-based plan for a job (no browser):
python -m applybot agent --job jobs/x.yaml --plan

# 1. Run the agent loop: signs in if needed, verifies the posting is
#    the exact role and still open, fills the form, uploads the
#    tailored resume. Parks at review by default; --submit is the
#    explicit opt-in that lets it click submit (verified, never blind).
python -m applybot agent --job jobs/x.yaml --headed --submit

# 2. See what's waiting on you
python -m applybot status --job-id x

# 3. Answer the open questions explicitly, then re-run
python -m applybot answer --job-id x --answers '{"sponsorship": "Yes"}'
python -m applybot agent --job jobs/x.yaml --headed --submit

# 4. Run many jobs across parallel workers (isolated browser profiles):
python -m applybot fleet jobs/*.yaml --workers 3 --headed --submit
#    summary -> runs/fleet-<timestamp>/summary.json

# 5. Sign in yourself first (the old manual route — the bot never
#    touches passwords here; the sign-in survives in the profile):
python -m applybot signin --job jobs/x.yaml --profile profiles/x
python -m applybot agent --job jobs/x.yaml --headed --profile profiles/x --submit
```

`--headed` is recommended: Google sign-in needs your iPhone approval
(tap Yes, then the number), challenges need solving in the window,
and email codes fall back to you typing them in the window when
Gmail OTP is not configured. `--no-auto-signin` turns off automatic
sign-in (the bot parks at login walls instead).

## What the bot does by itself now

- **Sign-in, without asking.** Google careers → "Sign in with
  Google", then waits for your iPhone approval. Other portals → the
  default credentials first. No account → creates one with the same
  default credentials and continues. Email verification code →
  fetched from Gmail and filled in automatically.
- **Challenge solving, human-like.** Supervised wait is the default
  (polls every 5s, up to 600s, you solve it in the window). With a
  2Captcha key configured, the service solver runs first (bounded),
  then falls back to supervised. Nothing is ever submitted through
  an active challenge.
- **Pachu-style reasoning.** The Gemini tier answers from your
  standing answers and the tailored resume's text: the three work-
  authorization questions are kept separate (authorized to work in
  the US = Yes; authorized WITHOUT sponsorship = No; sponsorship
  required = Yes, H-1B transfer), compensation comes from the posted
  range (preferred $200K, floor $190K), and free-text answers are
  grounded in resume facts only — never invented.
- **Big-tech execution quality.** The posting must be genuinely open
  (no "closed/expired" language) and the exact role named (its
  specialty words must appear on the page) before anything is
  submitted. A submission only counts when confirmation text (or a
  URL change) is actually seen; on a silent submit failure it
  verifies nothing went through, retries up to 3 times with small
  variations, then parks. "Already applied" is detected and never
  retried or counted as a new submission.

## What still parks (only you can supply these)

- "In your own words" / personal-statement / essay answers.
- Attestations NOT covered by your standing answers (background-check
  authorization, arbitration agreement, drug-test consent, anything
  false or unknown). Standard attestations — work authorization,
  application truthfulness, standard application terms, EEO self-ID —
  are authorized by your instruction to apply and are answered from
  your standing answers.
- A password or key that is not exported (the bot never invents one).
- Anything that would require inventing a fact, a tool, or a number.
- A Google password, if Google asks for one (type it in the headed
  window yourself; the bot never touches your Google password).

Everything else the bot decides and proceeds — it does not keep
asking you. Compensation never parks: a required comp field gets the
top of the posted range (or your preferred $200K with no range), and
an optional comp field is left blank.

## Job policy (enforced before/during every run)

1. **Blocklist** — never apply to Starr; respect re-apply cooldowns
   (e.g. Ramp's 100-day rule). Violations mark the job `rejected`.
2. **Sponsorship hard gate** — the posting text is scanned for explicit
   no-sponsorship, citizenship/PR-only, or clearance-required language.
   Any hit → `rejected`. Silent or affirmative postings pass.
3. **Compensation** — preferred $200K. Posted range + required field →
   enter the top of the posted range (the higher end); optional comp
   field → leave it blank; no posted range → enter her preferred
   $200K. Comp never parks (Sree, Nov 20, 2026 — "compensation is the
   easiest"); the old below-floor park, $250K band, and $300K+ park
   are retired, and so is the once-daily batch ask for a comp number.
4. **Standing answers** — her explicit words (LinkedIn source, US work
   auth Yes, authorized-without-sponsorship No, H-1B transfer
   sponsorship, relocate Yes, in-office/hybrid/remote OK, non-compete
   No, referrer blank, EEO prefer-not-to-specify, M.S. Analytics
   Georgia Tech, application truthfulness Yes, standard application
   terms Yes). Missing keys default to these; her explicit values
   are never overwritten; nothing is guessed.
5. **Resume verification** — before upload, the tailored PDF must be
   exactly 1 page with the official Prudential title (quant base for
   quant/trading/risk/finance roles, DS/AI base otherwise). A bad
   resume fails loudly instead of shipping.
6. **Posting + role verification** — the page must not say the role is
   closed/expired, and the role's specialty words must appear on the
   page. A mismatch parks the job instead of applying to the wrong role.
7. **Submit verification** — confirmation markers (and URL change)
   required; on silent failure, up to 3 controlled verification
   retries, never a blind re-click. Duplicates are detected and never
   retried.
8. **Tracker** — every outcome appended to `runs/tracker.csv`.

## Bot challenges

reCAPTCHA / hCaptcha / Cloudflare Turnstile / "verify you are human"
walls are handled by `resolve_challenge`: with `2CAPTCHA_API_KEY`
exported (legacy `TWOCAPTCHA_KEY` also works), the service solver
runs first — sitekey extraction, 2Captcha in.php submission, res.php
polling, token injection — bounded to ~180s. Otherwise, or when the
service fails, the supervised wait runs: with `--headed`, solve the
challenge in the open window and the bot resumes automatically and
re-snapshots before acting. Nothing is ever submitted through an
active challenge. Keys live in environment variables at runtime only.

## Safety rules (enforced in code)

- Only fields classified **safe** are auto-filled, from `profile.yaml` only.
- **Sensitive** fields (work authorization, citizenship, compensation,
  EEO/demographics, background, attestations) are filled only from
  standing or past answers — never guessed. Standard legal
  attestations are authorized by her instruction to apply and are
  answered only when the attested statement is true for her from her
  standing answers; attestations not covered by them (background
  check, arbitration, drug-test consent, anything false or unknown)
  still park.
- **Unknown** fields are never guessed; free-text answers come only
  from the tailored resume's text.
- The hard-park list (own-words answers, uncovered attestations,
  passwords/keys, anything needing fabrication) always becomes
  `needs_input` items for you to answer explicitly; submission waits
  until they are answered. Compensation is never on that list.
- Password fields are never filled by the reasoner loop; only the
  sign-in module fills credential inputs, from environment variables.
- Submission is verified against confirmation markers and screenshotted;
  every run is logged under `runs/<job>/<timestamp>/` for audit.
- Login walls are handled by the sign-in flow (or park when
  `--no-auto-signin` is given); challenges pause for supervised
  solving in a headed run.
- State lives in `state/<job>.json`, outside the model; the rule-based
  plan lives under its `plan` key.
- Every `fleet` worker runs the same `agent` loop with the same guards.

## Never commit

`profile.yaml`, `standing.yaml`, `blocklist.yaml`, `state/`, `runs/` — personal data. They are git-ignored.
No secret (password, API key, app password) ever goes in a file, a
log, the repo, or git history — environment variables only.
