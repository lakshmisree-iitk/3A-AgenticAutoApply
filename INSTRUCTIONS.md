# Applybot Instructions (MacBook)

Supervised job-application automation: it fills what's safe, answers
recurring questions from your standing answers, parks anything it isn't
sure about, and submits only when the form is clean.

## 1. One-time setup

Unzip the bot folder, open Terminal inside it, and run:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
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
requires_sponsorship: "Yes"
open_to_relocate: "Yes"
work_arrangement: "I am comfortable with in-office, hybrid, or remote work arrangements"
in_office_ok: "Yes"
compensation_strategy: "midpoint_of_posted_range"
```

What the bot does with these, automatically:
- Checks your "how did you hear about us" source (LinkedIn).
- Answers work-authorization Yes/No with Yes (sponsorship questions use
  your sponsorship answer, never confused with each other).
- Answers relocation Yes, in-office comfort Yes (or the text version).
- Answers "do you require sponsorship" with Yes — H-1B transfer.
- Answers non-compete No; highest degree = Master's, M.S. in Analytics,
  Georgia Tech.
- Fills compensation per the policy below (not the old midpoint rule).
- Leaves referrer/employee-name boxes blank (you have no referrer).
- Skips optional EEO, or answers "Prefer not to specify".

Missing keys are filled from her standing defaults (her explicit words);
keys you set are never overwritten. Anything else sensitive or
unfamiliar parks as a question for you — nothing is ever guessed.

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
2. **Posting live.** The run stops if the page shows no application
   form (posting removed/closed).
3. **Sponsorship hard gate.** The posting text is scanned for explicit
   no-sponsorship language ("unable to sponsor", "no visa sponsorship"),
   citizenship/PR-only language, and clearance-required language.
   Any hit → job `rejected` with the reason. Silent or affirmative
   postings pass.
4. **Compensation.** From the job file's `pay_range` max:
   - max ≤ ~$130K → enter the max.
   - max below her $190K floor → park and ask her (unless you passed
     `--apply-anyway` for that run).
   - max $190K–$250K → enter her $200K preferred (capped at the max).
   - max $250K–$300K → enter ~$250K.
   - max $300K+ → park and ask her for the figure.
   - no posted range → the reasoner decides from your standing answers.
5. **Resume verification.** Before uploading, the bot checks the tailored
   PDF is exactly 1 page and its Prudential title line is the official
   base title (never the target role). A bad resume fails the run loudly
   instead of shipping. Quant/trading/risk/finance roles use the quant
   base title; everything else the DS/AI base title.
6. **Submit verification.** A submit click is verified against
   confirmation markers; on a silent failure the bot verifies nothing
   went through, then retries the verification up to 3 times with small
   variations — never a blind re-click.
7. **Tracker.** Every outcome (rejected / parked / submitted / failed)
   is appended to `runs/tracker.csv` with a timestamp.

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
- Optional: an external solving-service hook is stubbed. It reads
  `TWOCAPTCHA_KEY` from the environment at runtime only; the key is
  never written to disk or committed. Supervised solving stays the
  default.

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

For sites with a login wall (e.g. Apple), sign in yourself first — the
bot never fills password fields:

```bash
source .venv/bin/activate
export GEMINI_API_KEY="..."   # runtime only; never stored or committed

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
- Add `--apply-anyway` to pass the compensation-floor override through.
- Add `--profile ~/.applybot/base` to give each worker an isolated
  `<base>-fleet-<i>` persistent profile.
- The supervisor streams per-worker status and writes
  `runs/fleet-<timestamp>/summary.json` with per-job outcomes
  (`submitted` / `parked` / `rejected` / `failed` + reason), including
  policy rejections (sponsorship gate, blocklist, comp floor).
- Every worker keeps the hard guards: no submit without `--submit`,
  sensitive fields never guessed, password fields never filled.

Rules that always hold:
- Only jobs Sree names get a YAML. No auto-discovery, no broad applying.
- Tailor the resume with Tailor_Agent before every application.
- Never invent experience, dates, metrics, skills, or credentials.
- The bot never answers a question it wasn't explicitly given — parked
  items wait for Sree's word via `answer`.
