# 3A-AgenticAutoApply

Supervised job-application automation. It does what a careful personal
assistant would do: verify the posting, fill what's safe, stop at what's
sensitive, park at review, and submit only on your explicit word.

## Pipeline

```
curated job -> Tailor_Agent resume -> applybot agent -> you answer -> submit
```

## Setup

```bash
pip install -r requirements.txt
playwright install chromium
python -m applybot init        # creates profile.yaml (git-ignored, never commit it)
cp blocklist.example.yaml blocklist.yaml   # git-ignored, never commit it
```

Fill in `profile.yaml` with contact details only. Sensitive answers
(visa, compensation, EEO, attestations) are never stored there.

## Usage

```bash
# 0. See the rule-based plan for a job (no browser):
python -m applybot agent --job jobs/x.yaml --plan

# 1. Run the agent loop: verifies the posting, fills the form, uploads
#    the tailored resume. Parks at review by default; --submit is the
#    explicit opt-in that lets it click submit (verified, never blind).
python -m applybot agent --job jobs/x.yaml

# 2. See what's waiting on you
python -m applybot status --job-id x

# 3. Answer the open questions explicitly, then re-run
python -m applybot answer --job-id x --answers '{"sponsorship": "Yes"}'
python -m applybot agent --job jobs/x.yaml

# 4. Run many jobs across parallel workers (isolated browser profiles):
python -m applybot fleet jobs/*.yaml --workers 3
#    summary -> runs/fleet-<timestamp>/summary.json
```

## Job policy (enforced before/during every run)

1. **Blocklist** — never apply to Starr; respect re-apply cooldowns
   (e.g. Ramp's 100-day rule). Violations mark the job `rejected`.
2. **Sponsorship hard gate** — the posting text is scanned for explicit
   no-sponsorship, citizenship/PR-only, or clearance-required language.
   Any hit → `rejected`. Silent or affirmative postings pass.
3. **Compensation** — preferred $200K, floor $190K. Range max ≤ ~$130K →
   enter the max; below floor → park and ask her (`--apply-anyway`
   overrides for that run); $190K–$250K → enter $200K preferred;
   $250K–$300K → enter ~$250K; $300K+ → park and ask her.
4. **Standing answers** — her explicit words (LinkedIn source, US work
   auth Yes, H-1B transfer sponsorship, relocate Yes, in-office/hybrid/
   remote OK, non-compete No, referrer blank, EEO prefer-not-to-specify,
   M.S. Analytics Georgia Tech). Missing keys default to these; her
   explicit values are never overwritten; nothing is guessed.
5. **Resume verification** — before upload, the tailored PDF must be
   exactly 1 page with the official Prudential title (quant base for
   quant/trading/risk/finance roles, DS/AI base otherwise). A bad
   resume fails loudly instead of shipping.
6. **Submit verification** — confirmation markers required; on silent
   failure, up to 3 controlled verification retries, never a blind
   re-click.
7. **Tracker** — every outcome appended to `runs/tracker.csv`.

## Bot challenges

reCAPTCHA / hCaptcha / Cloudflare / "verify you are human" walls pause
the agent. Run with `--headed`, solve the challenge in the open window,
and the bot resumes automatically and re-snapshots before acting.
Nothing is ever submitted through an active challenge. An external
solving-service hook is stubbed via the `TWOCAPTCHA_KEY` env var
(runtime only, never committed); supervised solving is the default.

## Safety rules (enforced in code)

- Only fields classified **safe** are auto-filled, from `profile.yaml` only.
- **Sensitive** fields (work authorization, citizenship, compensation,
  EEO/demographics, background, attestations) are never auto-answered.
- **Unknown** fields are never guessed.
- Both become `needs_input` items for you to answer explicitly; submission
  waits until they are answered.
- Submission is verified against confirmation markers and screenshotted;
  every run is logged under `runs/<job>/<timestamp>/` for audit.
- Login walls and CAPTCHAs stop the run as `blocked` — or, with
  `--headed`, pause for you to solve the challenge in the window.
- State lives in `state/<job>.json`, outside the model; the rule-based
  plan lives under its `plan` key.
- Every `fleet` worker runs the same `agent` loop with the same guards.

## Never commit

`profile.yaml`, `standing.yaml`, `blocklist.yaml`, `state/`, `runs/` — personal data. They are git-ignored.
