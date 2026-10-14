"""Sree's job-application policy, enforced before/during every run.

This module encodes her standing rules so the bot handles the same
nuances the main agent does. Nothing here is per-ATS: every check is
generic text/config logic.

  1. Sponsorship hard gate  - refuse explicit no-sponsorship /
     citizenship-or-PR-only / clearance-required postings.
  2. Compensation rules     - preferred $200K, floor $190K; banded
     enter/park answers; --apply-anyway overrides the floor park.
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

PREFERRED_COMP = 200_000
FLOOR_COMP = 190_000
_LOW_MAX = 130_000      # range max at/below this -> enter the max
_MID_MAX = 250_000      # max $250K+ but under $300K -> enter ~$250K
_HIGH_MAX = 300_000     # max $300K+ -> park and ask her


def compensation_answer(pay_max: int | None,
                        apply_anyway: bool = False) -> tuple[str, int | str]:
    """Decide the compensation answer from the posting's range max.

    Returns ("enter", amount) or ("park", reason-for-her).
    --apply-anyway overrides only the below-floor park.
    """
    if pay_max is None:
        return ("park", "no posted pay range: ask Sree for the figure")
    pay_max = int(pay_max)
    if pay_max <= _LOW_MAX:
        return ("enter", pay_max)
    if pay_max < FLOOR_COMP:
        if apply_anyway:
            return ("enter", pay_max)
        return ("park",
                f"range max ${pay_max:,} is below her "
                f"${FLOOR_COMP:,} floor")
    if pay_max < _MID_MAX:
        return ("enter", min(PREFERRED_COMP, pay_max))
    if pay_max < _HIGH_MAX:
        return ("enter", _MID_MAX)
    return ("park",
            f"range max ${pay_max:,} is $300K+: ask Sree for the figure")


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
    # Optional EEO: skip, or "Prefer not to specify".
    "eeo": "Prefer not to specify",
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
    """External challenge-solver key, env var only. Never committed,
    never written to disk by this module."""
    return os.environ.get("TWOCAPTCHA_KEY", "").strip()
