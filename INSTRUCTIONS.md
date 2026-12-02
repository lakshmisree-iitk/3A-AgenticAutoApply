# Applybot Instructions (MacBook)

Supervised job-application automation: it works the way Pachu does —
it verifies the posting is the exact role and genuinely open, gets
past sign-in walls itself, fills what's safe, answers recurring
questions from your standing answers, parks ONLY what only you can
supply, and submits only when the form is clean and verified.

## 1. One-time setup

Unzip the bot folder, open Terminal inside it, and run:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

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
# portal and creates an account with it when none exists. Never written
# to a file, a log, or the repo, and never asked for in chat.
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

Create `profile.yaml` in the bot folder (contact details only — this file
is git-ignored and never committed):

```yaml
first_name: "Lakshmisree"
last_name: "Iyengar"
full_name: "Lakshmisree Iyengar"
email: "lakshmisreeiyengar@gmail.com"
phone: "470-923-7530"
address: "330 Angelo Cifelli Dr Apt 488"
city: "Harrison"
state: "NJ"
zip: "07029"
country: "USA"
location: "Harrison, New Jersey, USA"
linkedin: "https://www.linkedin.com/in/lakshmisree-iyengar"
website: ""
github: "https://github.com/lakshmisree-iitk"
```

Create `standing.yaml` in the bot folder (your explicit reusable answers
to recurring questions — also git-ignored, never committed):

```yaml
how_heard: "LinkedIn"
us_work_authorized: "Yes"
authorized_without_sponsorship: "No"
requires_sponsorship: "Yes"
open_to_relocate: "Yes"
work_arrangement: "I am comfortable with in-office, hybrid, or remote work arrangements"
in_office_ok: "Yes"
non_compete: "No"
highest_degree: "Master's Degree — M.S. in Analytics, Georgia Institute of Technology"
compensation_strategy: "midpoint_of_posted_range"
```

What the bot does with these, automatically:
- Checks your "how did you hear about us" source (LinkedIn).
- Answers the THREE work-authorization questions separately, never
  confused: "authorized to work in the US?" → Yes; "authorized
  WITHOUT sponsorship?" → No; "will you require sponsorship?" →
  Yes — H-1B transfer.
- Answers relocation Yes, in-office comfort Yes (or the text version).
- Answers non-compete No; highest degree = Master's, M.S. in Analytics,
  Georgia Tech.
- Fills compensation per the policy below (not the old midpoint rule).
- Leaves referrer/employee-name boxes blank (you have no referrer).
- Skips optional EEO, or answers "Prefer not to specify".

Missing keys are filled from her standing defaults (her explicit words);
keys you set are never overwritten. Free-text answers come only from
your tailored resume's text. Standard legal attestations are authorized
by your instruction to apply and are answered only when the attested
statement is true for you from your standing answers; attestations not
covered by them still park. The bot parks ONLY what only you can
supply — own-words answers, an attestation not covered by your standing
answers, a password or key, anything needing fabrication. Everything
else it decides and proceeds; it does not keep asking you.
Compensation never parks: a required comp field gets the top of the
posted range (or your preferred $200K with no range), and an optional
comp field is left blank.

Also copy the blocklist example (git-ignored, never committed):

```bash
cp blocklist.example.yaml blocklist.yaml
```

## 2. The job policy (enforced before/during every run)

Every `agent` run follows Sree's standing rules, in this order —
verification steps come before any form filling:

1. **Blocklist.** Never apply to Starr while that process is live;
   respect re-application cooldowns (e.g. Ramp's 100-day rule, counted
   from `last_applied` in `blocklist.yaml`). Violations mark the job
   `rejected` — the browser never opens.
2. **Sign-in.** Login walls are handled, not parked: Google careers →
   "Sign in with Google", then wait for your iPhone approval (tap Yes,
   then the number). Other portals → the default credentials first.
   No account → create one with the same default credentials and
   continue. An emailed verification code → fetched from Gmail and
   filled in automatically (or you type it in the headed window when
   Gmail OTP is not configured). `--no-auto-signin` parks at the wall
   instead. The bot never touches your Google password — if Google
   asks for one, type it in the headed window yourself.
3. **Posting live + exact role.** The run stops if the page shows no
   application form (posting removed/closed), if the page text says
   the role is closed/expired, or if the role's specialty words do
   not appear on the page (the link drifted to a different role).
4. **Sponsorship hard gate.** The posting text is scanned for explicit
   no-sponsorship language ("unable to sponsor", "no visa sponsorship"),
   citizenship/PR-only language, and clearance-required language.
   Any hit → job `rejected` with the reason. Silent or affirmative
   postings pass.
5. **Compensation.** From the job file's `pay_range` (Sree, Nov 20,
   2026 — comp never parks, and there is no batch ask for a comp
   number anymore):
   - posted range + comp field required → enter the top of the range
     (the higher end).
   - comp field optional → leave it blank.
   - no posted range → enter her preferred $200K.
   The old bands (below-floor park, $250K band, $300K+ park) are
   retired. `--apply-anyway` is kept for compatibility but no longer
   does anything for comp.
6. **Resume verification.** Before uploading, the bot checks the tailored
   PDF is exactly 1 page and its Prudential title line is the official
   base title (never the target role). A bad resume fails the run loudly
   instead of shipping. Quant/trading/risk/finance roles use the quant
   base title; everything else the DS/AI base title.
7. **Submit verification.** A submit click is verified against
   confirmation markers (and a URL change); on a silent failure the bot
   verifies nothing went through, then retries the verification up to
   3 times with small variations — never a blind re-click. If the site
   says you already applied, that is recorded as `duplicate`, never
   retried and never counted as a new submission.
8. **Tracker.** Every outcome (rejected / parked / submitted /
   duplicate / failed) is appended to `runs/tracker.csv` with a
   timestamp.

See the plan for any job without opening a browser:

```bash
python -m applybot agent --job jobs/x.yaml --plan
```

Per-run override of the compensation floor only (her explicit call for
that job — nothing else changes):

```bash
python -m applybot agent --job jobs/x.yaml --apply-anyway [--submit]
```

## 3. Bot challenges (CAPTCHA / Cloudflare)

If the page shows a reCAPTCHA, hCaptcha, Cloudflare check, or any
"verify you are human" wall, the agent pauses and keeps a **headed**
browser open:

```bash
python -m applybot agent --job jobs/x.yaml --headed
# BOT CHALLENGE: recaptcha detected. The agent is paused.
# Solve it in the open window; the bot resumes automatically once it
# clears, then re-snapshots before acting.
```

- In a headless run the bot can't show you the window, so it parks and
  tells you to re-run with `--headed`.
- Nothing is ever submitted through an active challenge — the submit
  click is refused while one is present.
- Optional: with `2CAPTCHA_API_KEY` exported (legacy `TWOCAPTCHA_KEY`
  also works), the 2Captcha service solver runs first — sitekey
  extraction, in.php submission, res.php polling, token injection —
  bounded to ~180s, then falls back to supervised solving. The key
  lives in the environment at runtime only; without it, supervised
  solving is the only path.

## 4. Applying to one job

For each job Sree picks:

```bash
# a. Tailor the resume first with Tailor_Agent (always).
# b. Add a job file under jobs/, e.g. jobs/eliseai-junior-research-scientist.yaml:
```

```yaml
id: eliseai-junior-research-scientist
company: EliseAI
role: Junior Research Scientist
url: https://jobs.ashbyhq.com/EliseAI/54f71abf-9184-4b4a-8d41-43ebf1600eba
resume_pdf: ~/Downloads/EliseAI_Junior_Research_Scientist_Resume.pdf
ats: generic
pay_range: [150000, 230000]   # from the posting; bot fills the midpoint
```

```bash
# c. Test run: fills everything, STOPS at the review screen, never submits.
source .venv/bin/activate
python -m applybot apply --job jobs/eliseai-junior-research-scientist.yaml --park

# d. See what's waiting (if anything parked):
python -m applybot status --job-id eliseai-junior-research-scientist

# e. Answer open questions explicitly, then re-run:
python -m applybot answer --job-id eliseai-junior-research-scientist \
  --answers '{"field_id": "Your answer"}'
python -m applybot resume --job-id eliseai-junior-research-scientist \
  --job jobs/eliseai-junior-research-scientist.yaml --park

# f. Real run: when the form is clean it submits automatically and verifies.
python -m applybot apply --job jobs/eliseai-junior-research-scientist.yaml
```

Every run is logged with screenshots under `runs/<job-id>/<timestamp>/`.

## 5. Agent loop with explicit submit (Sree's call, 2026-09-26)

The generic agent loop (`agent` command) reasons over each page with the
LLM and acts. By default it always parks at review and never submits.
`--submit` is the explicit per-run opt-in that lets it click
submit/apply as its final action — the click is verified against
confirmation markers ("thank you for applying", etc.).

For sites with a login wall, the agent signs in itself by default
(Google sign-in for Google careers — approve on your iPhone; default
credentials elsewhere; account created when none exists; emailed
codes fetched from Gmail). The manual `signin` route below still
works when you want to sign in yourself first — the bot never fills
password fields there:

```bash
source .venv/bin/activate
export GEMINI_API_KEY="..."   # runtime only; never stored or committed
export APPLYBOT_DEFAULT_PASSWORD="..."  # runtime only

# a. You sign in under a persistent profile (headed browser opens):
python -m applybot signin --job jobs/apple-aiml-data-scientist-evaluation.yaml \
  --profile ~/.applybot/apple
#    -> sign in with your own account in the window, then press Enter here.

# b. Dry run: fills everything, parks at review, never submits:
python -m applybot agent --job jobs/apple-aiml-data-scientist-evaluation.yaml \
  --headed --profile ~/.applybot/apple

# c. Real run: --submit lets the agent click submit as its final action:
python -m applybot agent --job jobs/apple-aiml-data-scientist-evaluation.yaml \
  --headed --profile ~/.applybot/apple --submit
```

Rules that always hold:
- Without `--submit`, the agent refuses every submit click (hard guard in
  code, not just the prompt).
- The `signin` profile dir keeps your login between runs on that machine.
- `--no-auto-signin` parks at login walls instead of signing in.

## 6. Scaling to many jobs: the fleet

```bash
# Run jobs/*.yaml across 3 parallel worker agents, each with an
# isolated browser profile (never shared, so no profile-lock fights):
source .venv/bin/activate
export GEMINI_API_KEY="..."   # runtime only; never stored or committed
python -m applybot fleet jobs/*.yaml --workers 3
```

- Workers default to park-at-review; add `--submit` to let them submit
  (explicit opt-in, same hard guards as a single run).
- Add `--profile ~/.applybot/base` to give each worker an isolated
  `<base>-fleet-<i>` persistent profile.
- The supervisor streams per-worker status and writes
  `runs/fleet-<timestamp>/summary.json` with per-job outcomes
  (`submitted` / `duplicate` / `parked` / `rejected` / `failed` + reason),
  including policy rejections (sponsorship gate, blocklist).
- Every worker keeps the hard guards: no submit without `--submit`,
  sensitive fields never guessed, password fields never filled by the
  reasoner loop.

Rules that always hold:
- Only jobs Sree names get a YAML. No auto-discovery, no broad applying.
- Tailor the resume with Tailor_Agent before every application.
- Never invent experience, dates, metrics, skills, or credentials.
- The bot parks ONLY what only she can supply — own-words answers,
  an attestation not covered by her standing answers, a password or
  key, anything needing fabrication. Everything else it decides
  itself. Compensation never parks.
