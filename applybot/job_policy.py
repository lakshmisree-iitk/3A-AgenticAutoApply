"""Sree's job-application policy, enforced before/during every run.

This module encodes her standing rules so the bot handles the same
nuances the main agent does. Nothing here is per-ATS: every check is
generic text/config logic.

  1. Sponsorship hard gate  - refuse explicit no-sponsorship /
     citizenship-or-PR-only / clearance-required postings.
  2. Compensation rules     - preferred $200K; posted range -> top of
     the range, optional field -> blank, no range -> preferred $200K.
     Comp never parks (Sree, Nov 20, 2026); --apply-anyway is kept for
     compatibility and no longer affects comp.
  3. Standing answers       - her explicit reusable answers; defaults
     fill only keys missing from standing.yaml (never overwritten).
  4. Blocklist              - never Starr; Ramp 100-day re-apply rule.
  5. Resume handling        - base choice by role keywords; verify the
     tailored PDF (1 page + official Prudential title) before upload.
  6. Submit verification    - confirm real submission; up to 3
     controlled verification retries on silent failure, never blind.
  7. Tracker CSV            - append-only local ledger per job event.
"""

from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from applybot import vault

# ------------------------------------------------------------------
# 1. Sponsorship hard gate
# ------------------------------------------------------------------

_NO_SPONSORSHIP = [
    r"no\s+(?:visa\s+)?sponsorship",
    r"unable to sponsor",
    r"unable to provide (?:visa )?sponsorship",
    r"cannot sponsor",
    r"cannot provide (?:visa )?sponsorship",
    r"can\s*not sponsor",
    r"will not sponsor",
    r"will not provide (?:visa )?sponsorship",
    r"do not sponsor",
    r"does not (?:offer|provide) sponsorship",
    r"not (?:able|going) to sponsor",
    r"sponsorship (?:is )?not (?:available|offered|provided)",
    r"no\s+immigration\s+sponsorship",
]

_CITIZENSHIP_ONLY = [
    r"u\.?\s*s\.?\s*citizen",
    r"citizenship\s+required",
    r"citizens?\s+or\s+permanent\s+residents?",
    r"permanent\s+resident",
    r"green\s+card\s+holder",
]

_CLEARANCE = [
    r"security\s+clearance",
    r"clearance\s+required",
    r"\bts/sci\b",
    r"secret\s+clearance",
    r"top\s+secret",
]


def sponsorship_gate(posting_text: str) -> tuple[bool, str]:
    """Hard gate on the posting text.

    Returns (True, "") when the posting is silent or affirmative about
    sponsorship. Returns (False, reason) on explicit no-sponsorship,
    citizenship/PR-only, or clearance-required language — the bot must
    refuse to apply and mark the job rejected.
    """
    text = (posting_text or "").lower()
    for pat in _CLEARANCE:
        if re.search(pat, text):
            return False, f"clearance-required language: '{pat}'"
    for pat in _CITIZENSHIP_ONLY:
        if re.search(pat, text):
            return False, f"citizenship/PR-only language: '{pat}'"
    for pat in _NO_SPONSORSHIP:
        if re.search(pat, text):
            return False, f"explicit no-sponsorship language: '{pat}'"
    return True, ""


# ------------------------------------------------------------------
# 2. Compensation rules
# ------------------------------------------------------------------
# Sree, Nov 20, 2026 — comp NEVER parks. Her words: "compensation is
# the easiest — give any higher end number in range that's ok, it's not
# rocket science, you may also leave blank if there's option." The old
# bands (below-floor park, $250K band, $300K+ park, once-daily batch
# ask) are retired. Rule now:
#   - posted range + comp field REQUIRED -> top of the posted range
#   - comp field OPTIONAL -> leave blank (enforced per question at
#     fill time via compensation_field_value, from the snapshot's
#     required flag)
#   - no posted range -> her preferred $200K
# FLOOR_COMP is kept as a recorded preference, not a gate.

PREFERRED_COMP = 200_000
FLOOR_COMP = 190_000


def compensation_answer(pay_max: int | None,
                        apply_anyway: bool = False) -> tuple[str, int]:
    """Decide the compensation answer from the posting's range max.

    Always returns ("enter", amount): comp never parks (Sree, Nov 20).
    With a posted range, enter the top of the range (the higher end);
    with no posted range, enter her preferred $200K.
    apply_anyway is retained for backward compatibility and no longer
    affects comp — it used to override the below-floor park, which no
    longer exists.
    """
    if pay_max is None:
        return ("enter", PREFERRED_COMP)
    return ("enter", int(pay_max))


def compensation_field_value(required: bool,
                             compensation_value: str | None) -> str | None:
    """Value for one compensation field: None (leave blank) when the
    field is optional, otherwise the runner-computed figure. The
    snapshot marks each question required or not; when it cannot be
    told, callers pass required=True (fill it)."""
    if not required:
        return None
    return compensation_value


# ------------------------------------------------------------------
# 3. Standing answers (her explicit words; never guessed)
# ------------------------------------------------------------------

STANDING_DEFAULTS = {
    "how_heard": "LinkedIn",
    "us_work_authorized": "Yes",
    "requires_sponsorship": "Yes — H-1B transfer",
    "open_to_relocate": "Yes",
    "work_arrangement": ("I am comfortable with in-office, hybrid, "
                         "or remote work arrangements"),
    "in_office_ok": "Yes",
    "non_compete": "No",
    # Referrer fields stay blank: never filled, never parked.
    "referrer": "",
    # Split work-authorization answers (Pachu-style reasoning):
    # "Are you authorized to work in the US?" -> Yes.
    # "Are you authorized to work in the US WITHOUT sponsorship?" -> No.
    # "Will you require sponsorship?" -> Yes (H-1B transfer).
    # The three are different questions and must never be confused.
    "authorized_without_sponsorship": "No",
    # Optional EEO: skip, or "Prefer not to specify".
    "eeo": "Prefer not to specify",
    # Standard legal attestations (Sree, Nov 20, 2026): her instruction
    # to apply IS the authorization. The bot may answer ONLY
    # attestations that are true for her from these standing answers —
    # application truthfulness (Yes), standard application terms (Yes).
    # Anything false, unknown, or not covered here (background-check
    # authorization, arbitration agreement, drug-test consent, consent
    # to contact her current employer, ...) still parks.
    "certify_truthful": "Yes",
    "agree_application_terms": "Yes",
    "highest_degree": ("Master's Degree — M.S. in Analytics, "
                       "Georgia Institute of Technology"),
}


def standing_with_defaults(standing: dict) -> tuple[dict, list[str]]:
    """Merge standing.yaml with her standing defaults. Keys she set
    explicitly are never overwritten; missing keys are filled from
    STANDING_DEFAULTS. Returns (merged, defaulted_keys)."""
    merged = dict(standing or {})
    defaulted = []
    for key, value in STANDING_DEFAULTS.items():
        if not merged.get(key):
            merged[key] = value
            defaulted.append(key)
    return merged, defaulted


# ------------------------------------------------------------------
# 4. Blocklist: never Starr; Ramp 100-day re-application rule
# ------------------------------------------------------------------

BLOCKLIST_EXAMPLE = """\
# Blocklist: companies the bot must never apply to, and re-application
# cooldowns. Copy to blocklist.yaml and edit. blocklist.yaml is
# git-ignored: never commit it.
companies:
  - name: "Starr"
    reason: "active interview process — never apply while it is live"
reapply_rules:
  - company: "Ramp"
    last_applied: "2026-06-30"   # YYYY-MM-DD of her last application
    cooldown_days: 100
    reason: "Ramp 100-day re-application rule"
"""


def load_blocklist(path: str | Path = "blocklist.yaml") -> dict:
    """Load the blocklist; returns empty lists when the file is absent."""
    p = Path(path)
    if not p.exists():
        return {"companies": [], "reapply_rules": []}
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return {
        "companies": data.get("companies") or [],
        "reapply_rules": data.get("reapply_rules") or [],
    }


def _company_match(company: str, name: str) -> bool:
    return (name or "").strip().lower() in (company or "").lower()


def check_blocklist(company: str, blocklist: dict,
                    today: date | None = None) -> tuple[bool, str]:
    """Returns (True, "") when the company may be applied to, else
    (False, reason)."""
    today = today or date.today()
    for entry in blocklist.get("companies", []):
        if _company_match(company, entry.get("name", "")):
            return False, f"blocklisted: {entry.get('reason', entry['name'])}"
    for rule in blocklist.get("reapply_rules", []):
        if not _company_match(company, rule.get("company", "")):
            continue
        try:
            last = date.fromisoformat(str(rule.get("last_applied")))
        except (ValueError, TypeError):
            continue
        cooldown = int(rule.get("cooldown_days", 0))
        elapsed = (today - last).days
        if elapsed < cooldown:
            return False, (f"re-apply cooldown: {rule.get('company')} "
                           f"({elapsed}d of {cooldown}d; "
                           f"{rule.get('reason', '')})")
    return True, ""


# ------------------------------------------------------------------
# 5. Resume handling: base choice + pre-upload verification
# ------------------------------------------------------------------

QUANT_KEYWORDS = (
    "quant", "quantitative", "trading", "trader", "risk", "finance",
    "financial", "portfolio", "hedge", "derivatives", "pricing",
    "investment", "banking",
)

OFFICIAL_TITLES = {
    "quant": "Senior Data Scientist - Quantitative Analytics/AI",
    "ds": "Senior Data Scientist - AI/ML Engineer",
}


def choose_base(role: str, quant_base: str = "quant",
                ds_base: str = "ds") -> str:
    """Pick the resume base from role keywords: quant/trading/risk/
    finance roles use the quant base, everything else the DS/AI base."""
    text = (role or "").lower()
    for kw in QUANT_KEYWORDS:
        if re.search(r"\b" + re.escape(kw) + r"\b", text):
            return quant_base
    return ds_base


class ResumeVerificationError(Exception):
    """The tailored resume failed pre-upload verification. Loud, so the
    run stops instead of shipping a bad resume."""


def _pdf_text_and_pages(path: str) -> tuple[str, int]:
    """Extract (first-page text, page count). Prefers pypdf; falls back
    to poppler (pdftotext/pdfinfo). Raises ResumeVerificationError when
    neither is available."""
    try:
        from pypdf import PdfReader  # local import: optional dependency
        reader = PdfReader(path)
        text = (reader.pages[0].extract_text() or "") if reader.pages else ""
        return text, len(reader.pages)
    except ImportError:
        pass
    if shutil.which("pdftotext") and shutil.which("pdfinfo"):
        out = subprocess.run(
            ["pdftotext", "-f", "1", "-l", "1", "-layout", path, "-"],
            capture_output=True, text=True, timeout=30)
        info = subprocess.run(["pdfinfo", path], capture_output=True,
                              text=True, timeout=30)
        pages = 0
        m = re.search(r"Pages:\s+(\d+)", info.stdout)
        if m:
            pages = int(m.group(1))
        return out.stdout or "", pages
    raise ResumeVerificationError(
        "cannot verify resume PDF: install pypdf "
        "(`pip install pypdf`) or poppler (pdftotext/pdfinfo)")


def verify_resume_pdf(path: str, base: str = "ds") -> tuple[bool, str]:
    """Pre-upload verification of the tailored resume.

    Checks: the PDF is exactly 1 page, and the Prudential title line is
    the official base title — never the target role title. Returns
    (True, "") or (False, reason); the caller fails loudly on False.
    """
    expected = OFFICIAL_TITLES.get(base, OFFICIAL_TITLES["ds"])
    p = Path(path)
    if not p.exists():
        return False, f"resume PDF not found: {path}"
    text, pages = _pdf_text_and_pages(str(p))
    if pages != 1:
        return False, f"resume is {pages} pages, must be exactly 1"
    title_lines = [ln.strip() for ln in text.splitlines()
                   if "Senior Data Scientist" in ln]
    if not title_lines:
        return False, "no Prudential title line found in resume"
    if not any(expected == ln for ln in title_lines):
        return False, (f"Prudential title line is not the official base "
                       f"title (expected {expected!r}; "
                       f"found {title_lines[0]!r})")
    return True, ""


# ------------------------------------------------------------------
# 6. Submit verification: confirm real submission, bounded retries
# ------------------------------------------------------------------

SUBMIT_MAX_RETRIES = 3

RETRY_VARIATIONS = [
    "wait 5s and re-check for confirmation markers (slow confirmation)",
    "scroll, re-snapshot the page, and re-check markers",
    "final check: look for duplicate-submission indicators, then park",
]


def verify_submit_markers(page_text: str, markers) -> bool:
    """True when the page text contains a submission confirmation."""
    text = (page_text or "").lower()
    return any(m in text for m in markers)


# ------------------------------------------------------------------
# 7. Tracker CSV: append-only local ledger
# ------------------------------------------------------------------

TRACKER_COLUMNS = ["timestamp", "job_id", "company", "role",
                   "status", "detail"]

TRACKER_DEFAULT = "runs/tracker.csv"


def record_tracker_event(csv_path: str | Path, job_id: str, company: str,
                         role: str, status: str,
                         detail: str = "") -> Path:
    """Append one event row to the tracker CSV (header written once).
    Append-only: history is never rewritten."""
    p = Path(csv_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with p.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=TRACKER_COLUMNS)
        if new:
            writer.writeheader()
        writer.writerow({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "job_id": job_id,
            "company": company,
            "role": role,
            "status": status,
            "detail": detail[:300],
        })
    return p


def solver_key_from_env() -> str:
    """External challenge-solver key: Bitwarden vault first (item
    "3A 2Captcha API Key"), then 2CAPTCHA_API_KEY, then the legacy
    TWOCAPTCHA_KEY alias. Never committed, never written to disk by
    this module."""
    return (vault.get_secret("2CAPTCHA_API_KEY")
            or vault.get_secret("TWOCAPTCHA_KEY"))


# ------------------------------------------------------------------
# 8. Default credentials (sign-in intelligence)
# ------------------------------------------------------------------

class MissingDefaultPassword(Exception):
    """APPLYBOT_DEFAULT_PASSWORD is not exported."""


def default_password_from_env() -> str:
    """The default password for new/existing company portals: Bitwarden
    vault first (item "3A Default Password"), then the
    APPLYBOT_DEFAULT_PASSWORD env var. This is the password Sree saved
    as her default (the BCG login); the value is never logged, never
    written to disk, and never committed. Raises MissingDefaultPassword
    with setup guidance when neither source has it."""
    password = vault.get_secret("APPLYBOT_DEFAULT_PASSWORD")
    if not password:
        raise MissingDefaultPassword(
            "APPLYBOT_DEFAULT_PASSWORD is not set. Add it to the "
            "Bitwarden item '3A Default Password' or export "
            "APPLYBOT_DEFAULT_PASSWORD in the MacBook shell before "
            "running the bot. The bot never invents a password and "
            "never asks for one in chat; without it, password sign-ins "
            "park."
        )
    return password


# ------------------------------------------------------------------
# 9. Posting freshness + exact-role verification (big-tech quality)
# ------------------------------------------------------------------

CLOSED_MARKERS = (
    "no longer available",
    "job is closed",
    "position has been filled",
    "this position is no longer accepting",
    "job posting has expired",
    "no longer accepting applications",
    "this job has expired",
    "this job posting is no longer active",
    "applications are now closed",
)

DUPLICATE_MARKERS = (
    "you have already applied",
    "already submitted an application",
    "application already received",
    "you've already applied",
    "you already applied",
)


def posting_is_open(page_text: str) -> bool:
    """False when the page says the posting is closed/expired/filled —
    the bot must not apply to a dead posting."""
    text = (page_text or "").lower()
    return not any(m in text for m in CLOSED_MARKERS)


def is_duplicate_application(page_text: str) -> bool:
    """True when the site says she already applied. A duplicate is
    NOT a new submission and must never be retried."""
    text = (page_text or "").lower()
    return any(m in text for m in DUPLICATE_MARKERS)


_GENERIC_ROLE_WORDS = {
    "senior", "staff", "principal", "lead", "junior", "i", "ii", "iii",
    "iv", "data", "scientist", "engineer", "manager", "analyst",
    "developer", "research", "product", "applied", "machine",
    "learning", "ml", "ai", "remote", "hybrid", "onsite", "on-site",
}


def verify_role_match(heading: str, page_text: str, role: str,
                      company: str) -> tuple[bool, str]:
    """Check the page is the EXACT role named (not a neighbouring
    posting the link drifted to).

    The role's discriminator words — the specialty words once generic
    title words are stripped (e.g. "Sports", "Search", "Vertical" for
    "Senior Data Scientist, Sports Search Vertical") — must all
    appear in the page heading or body. When the role has no
    discriminators, the company name must appear instead. Returns
    (True, "") or (False, reason).
    """
    hay = f"{heading or ''}\n{page_text or ''}".lower()
    words = re.findall(r"[a-z0-9]+", (role or "").lower())
    discriminators = [w for w in words if w not in _GENERIC_ROLE_WORDS]
    missing = [w for w in discriminators if w not in hay]
    if discriminators and not missing:
        return True, ""
    if discriminators and missing:
        return False, (f"role words not found on the page: "
                       f"{', '.join(missing)} (role: {role!r})")
    company_name = (company or "").strip().lower()
    if company_name and company_name in hay:
        return True, ""
    return False, (f"neither the role ({role!r}) nor the company "
                   f"({company!r}) appears on the page")


def extract_resume_text(path: str) -> str:
    """First-page text of the tailored resume (1-page resumes), for
    grounding the reasoner's free-text answers in resume facts.
    Returns "" when the PDF cannot be read."""
    try:
        text, _pages = _pdf_text_and_pages(path)
        return text or ""
    except (ResumeVerificationError, OSError):
        return ""
