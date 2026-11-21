"""Job-policy tests: sponsorship gate, compensation bands, base
selection, blocklist, standing defaults, tracker CSV, resume
verification. No browsers."""

import csv
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import job_policy as P


# -- 1. sponsorship hard gate -----------------------------------------

def test_gate_no_sponsorship():
    ok, reason = P.sponsorship_gate(
        "We are unable to provide visa sponsorship now or in the future.")
    assert not ok and "no-sponsorship" in reason, (ok, reason)
    print("gate no-sponsorship: OK")


def test_gate_citizenship_only():
    ok, reason = P.sponsorship_gate(
        "Applicants must be U.S. citizens or permanent residents.")
    assert not ok and ("citizenship" in reason or "PR" in reason), (ok, reason)
    print("gate citizenship-only: OK")


def test_gate_clearance():
    ok, reason = P.sponsorship_gate(
        "Active security clearance required for this role.")
    assert not ok and "clearance" in reason, (ok, reason)
    print("gate clearance: OK")


def test_gate_silent_passes():
    ok, reason = P.sponsorship_gate(
        "We welcome all qualified applicants. Must be authorized to work "
        "in the US.")
    assert ok, (ok, reason)
    print("gate silent passes: OK")


def test_gate_affirmative_passes():
    ok, reason = P.sponsorship_gate(
        "We sponsor H-1B transfers for exceptional candidates.")
    assert ok, (ok, reason)
    print("gate affirmative passes: OK")


# -- 2. compensation ---------------------------------------------------
# Sree, Nov 20, 2026: comp NEVER parks. Posted range -> top of the
# range; no range -> her preferred $200K; optional field -> blank
# (compensation_field_value). The old bands (below-floor park, $250K
# band, $300K+ park) are retired.

def test_comp_low_max_enters_max():
    assert P.compensation_answer(120_000) == ("enter", 120_000)
    print("comp low max: OK")


def test_comp_below_floor_enters_max():
    # The floor is a recorded preference, not a gate: no park.
    assert P.compensation_answer(150_000) == ("enter", 150_000)
    print("comp below floor enters max: OK")


def test_comp_apply_anyway_accepted_but_noop():
    assert P.compensation_answer(150_000, apply_anyway=True) == (
        "enter", 150_000)
    print("comp apply-anyway accepted: OK")


def test_comp_mid_band_enters_top_of_range():
    assert P.compensation_answer(220_000) == ("enter", 220_000)
    assert P.compensation_answer(195_000) == ("enter", 195_000)
    print("comp mid band top of range: OK")


def test_comp_250k_band_enters_top_of_range():
    assert P.compensation_answer(280_000) == ("enter", 280_000)
    print("comp 250k band top of range: OK")


def test_comp_300k_plus_enters_max():
    # The $300K+ park is retired: enter the top of the range.
    assert P.compensation_answer(480_000) == ("enter", 480_000)
    print("comp 300k+ enters max: OK")


def test_comp_no_range_enters_preferred():
    assert P.compensation_answer(None) == ("enter", 200_000)
    print("comp no range preferred: OK")


def test_comp_never_parks():
    for mx in (None, 90_000, 150_000, 220_000, 280_000, 480_000):
        action, _ = P.compensation_answer(mx)
        assert action == "enter", mx
    print("comp never parks: OK")


def test_comp_field_value_optional_blank():
    assert P.compensation_field_value(False, "250000") is None
    assert P.compensation_field_value(True, "250000") == "250000"
    assert P.compensation_field_value(True, None) is None
    print("comp field value optional blank: OK")


# -- 3. standing answers ------------------------------------------------

def test_standing_defaults_never_overwrite():
    merged, defaulted = P.standing_with_defaults(
        {"how_heard": "Referral", "us_work_authorized": "Yes"})
    assert merged["how_heard"] == "Referral"  # her word kept
    assert "how_heard" not in defaulted
    assert merged["requires_sponsorship"] == "Yes — H-1B transfer"
    assert merged["open_to_relocate"] == "Yes"
    assert merged["in_office_ok"] == "Yes"
    assert merged["non_compete"] == "No"
    assert merged["referrer"] == ""  # blank, never parked
    assert "Georgia Institute of Technology" in merged["highest_degree"]
    # Standard attestations are authorized by her instruction to apply
    # (Sree, Nov 20) and ground in standing answers.
    assert merged["certify_truthful"] == "Yes"
    assert merged["agree_application_terms"] == "Yes"
    print("standing defaults: OK")


# -- 4. blocklist ---------------------------------------------------------

def test_blocklist_starr():
    bl = {"companies": [{"name": "Starr", "reason": "live process"}],
          "reapply_rules": []}
    ok, reason = P.check_blocklist("Starr Companies", bl)
    assert not ok and "blocklisted" in reason, (ok, reason)
    ok, _ = P.check_blocklist("Acme", bl)
    assert ok
    print("blocklist starr: OK")


def test_blocklist_ramp_cooldown():
    bl = {"companies": [], "reapply_rules": [{
        "company": "Ramp", "last_applied": "2026-09-01",
        "cooldown_days": 100, "reason": "100-day rule"}]}
    ok, reason = P.check_blocklist("Ramp", bl, today=date(2026, 10, 13))
    assert not ok and "cooldown" in reason, (ok, reason)
    # after the cooldown expires it passes
    ok, _ = P.check_blocklist("Ramp", bl, today=date(2027, 3, 1))
    assert ok
    print("blocklist ramp cooldown: OK")


def test_blocklist_missing_file_is_empty():
    bl = P.load_blocklist("/nonexistent/blocklist.yaml")
    assert bl == {"companies": [], "reapply_rules": []}
    ok, _ = P.check_blocklist("Anyone", bl)
    assert ok
    print("blocklist missing file: OK")


# -- 5. resume base selection ---------------------------------------------

def test_choose_base():
    assert P.choose_base("Quantitative Strategist") == "quant"
    assert P.choose_base("Senior Risk Analyst") == "quant"
    assert P.choose_base("Financial Analyst, Trading") == "quant"
    assert P.choose_base("Machine Learning Engineer") == "ds"
    assert P.choose_base("Senior Data Scientist, AI") == "ds"
    print("choose base: OK")


def _make_pdf(path: Path, title_line: str, pages: int = 1):
    """Hand-built minimal PDF with a text line per page."""
    objs = []  # (obj_num, bytes)
    kids = []
    n = 3
    for _ in range(pages):
        kids.append(f"{n} 0 R")
        stream = (f"BT /F1 12 Tf 72 720 Td ({title_line}) Tj ET\n").encode()
        page = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Contents {n + 1} 0 R "
                f"/Resources << /Font << /F1 {n + 2} 0 R >> >> >>").encode()
        content = (f"<< /Length {len(stream)} >>\nstream\n".encode()
                   + stream + b"endstream")
        font = (b"<< /Type /Font /Subtype /Type1 "
                b"/BaseFont /Helvetica >>")
        objs += [(n, page), (n + 1, content), (n + 2, font)]
        n += 3
    objs = ([(1, b"<< /Type /Catalog /Pages 2 0 R >>"),
             (2, f"<< /Type /Pages /Kids [{' '.join(kids)}] "
                 f"/Count {pages} >>".encode())] + objs)
    objs.sort()
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for num, data in objs:
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode() + data + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {objs[-1][0] + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {objs[-1][0] + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    path.write_bytes(bytes(out))


def test_verify_resume_ok():
    tmp = Path(tempfile.mkdtemp(prefix="resume-test-"))
    pdf = tmp / "good.pdf"
    _make_pdf(pdf, "Senior Data Scientist - AI/ML Engineer")
    ok, reason = P.verify_resume_pdf(str(pdf), base="ds")
    assert ok, reason
    print("verify resume ok: OK")


def test_verify_resume_wrong_title_fails_loudly():
    tmp = Path(tempfile.mkdtemp(prefix="resume-test-"))
    pdf = tmp / "bad.pdf"
    _make_pdf(pdf, "Senior Data Scientist - Machine Learning")  # not official
    ok, reason = P.verify_resume_pdf(str(pdf), base="ds")
    assert not ok and "official base title" in reason, (ok, reason)
    print("verify resume wrong title: OK")


def test_verify_resume_two_pages_fails():
    tmp = Path(tempfile.mkdtemp(prefix="resume-test-"))
    pdf = tmp / "two.pdf"
    _make_pdf(pdf, "Senior Data Scientist - AI/ML Engineer", pages=2)
    ok, reason = P.verify_resume_pdf(str(pdf), base="ds")
    assert not ok and "2 pages" in reason, (ok, reason)
    print("verify resume two pages: OK")


def test_verify_resume_quant_title():
    tmp = Path(tempfile.mkdtemp(prefix="resume-test-"))
    pdf = tmp / "quant.pdf"
    _make_pdf(pdf, "Senior Data Scientist - Quantitative Analytics/AI")
    ok, reason = P.verify_resume_pdf(str(pdf), base="quant")
    assert ok, reason
    print("verify resume quant: OK")


# -- 7. tracker CSV ---------------------------------------------------------

def test_tracker_appends():
    tmp = Path(tempfile.mkdtemp(prefix="tracker-test-"))
    csv_path = tmp / "tracker.csv"
    P.record_tracker_event(csv_path, "j1", "Acme", "ML Eng",
                           "rejected", "no sponsorship")
    P.record_tracker_event(csv_path, "j1", "Acme", "ML Eng",
                           "submitted", "confirmed")
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert len(rows) == 2  # append-only, history kept
    assert rows[0]["status"] == "rejected"
    assert rows[1]["status"] == "submitted"
    assert rows[0]["timestamp"]  # timestamped
    print("tracker csv: OK")


def test_posting_open_and_closed():
    assert P.posting_is_open("Apply now — we are hiring!")
    assert not P.posting_is_open(
        "This job posting is no longer available.")
    assert not P.posting_is_open("Sorry, this position has been filled.")
    print("posting open/closed: OK")


def test_duplicate_application():
    assert P.is_duplicate_application(
        "You have already applied for this position.")
    assert not P.is_duplicate_application("Thank you for applying!")
    print("duplicate application: OK")


def test_verify_role_match():
    ok, _ = P.verify_role_match(
        "Senior Data Scientist, Sports Search Vertical",
        "Google Search — Sports Search Vertical, New York",
        "Senior Data Scientist, Sports Search Vertical", "Google")
    assert ok
    ok, why = P.verify_role_match(
        "Senior Data Scientist, Web Quality",
        "Google Search — Web Quality and AI Context Engineering",
        "Senior Data Scientist, Sports Search Vertical", "Google")
    assert not ok and "sports" in why and "vertical" in why, why
    # No discriminators: company name on the page is enough.
    ok, _ = P.verify_role_match("", "Careers at TestCo — apply now",
                                "Data Scientist", "TestCo")
    assert ok
    ok, _ = P.verify_role_match("", "Careers — apply now",
                                "Data Scientist", "TestCo")
    assert not ok
    print("verify role match: OK")


def test_default_password_from_env():
    import os
    os.environ["APPLYBOT_DEFAULT_PASSWORD"] = "fake-test-password"
    try:
        assert P.default_password_from_env() == "fake-test-password"
    finally:
        os.environ.pop("APPLYBOT_DEFAULT_PASSWORD", None)
    try:
        P.default_password_from_env()
        raise AssertionError("expected MissingDefaultPassword")
    except P.MissingDefaultPassword as exc:
        assert "APPLYBOT_DEFAULT_PASSWORD" in str(exc)
    print("default password env: OK")


def test_solver_key_precedence():
    import os
    os.environ["2CAPTCHA_API_KEY"] = "key-new"
    os.environ["TWOCAPTCHA_KEY"] = "key-old"
    try:
        assert P.solver_key_from_env() == "key-new"
        os.environ.pop("2CAPTCHA_API_KEY")
        assert P.solver_key_from_env() == "key-old"
        os.environ.pop("TWOCAPTCHA_KEY")
        assert P.solver_key_from_env() == ""
    finally:
        os.environ.pop("2CAPTCHA_API_KEY", None)
        os.environ.pop("TWOCAPTCHA_KEY", None)
    print("solver key precedence: OK")


def test_extract_resume_text():
    tmp = Path(tempfile.mkdtemp(prefix="resume-text-test-"))
    pdf = tmp / "r.pdf"
    _make_pdf(pdf, "Senior Data Scientist - AI/ML Engineer")
    assert "Senior Data Scientist - AI/ML Engineer" in \
        P.extract_resume_text(str(pdf))
    assert P.extract_resume_text(str(tmp / "missing.pdf")) == ""
    print("extract resume text: OK")


def test_standing_split_auth_default():
    merged, _ = P.standing_with_defaults({})
    assert merged["us_work_authorized"] == "Yes"
    assert merged["authorized_without_sponsorship"] == "No"
    assert merged["requires_sponsorship"] == "Yes — H-1B transfer"
    print("standing split auth: OK")


if __name__ == "__main__":
    test_gate_no_sponsorship()
    test_gate_citizenship_only()
    test_gate_clearance()
    test_gate_silent_passes()
    test_gate_affirmative_passes()
    test_comp_low_max_enters_max()
    test_comp_below_floor_enters_max()
    test_comp_apply_anyway_accepted_but_noop()
    test_comp_mid_band_enters_top_of_range()
    test_comp_250k_band_enters_top_of_range()
    test_comp_300k_plus_enters_max()
    test_comp_no_range_enters_preferred()
    test_comp_never_parks()
    test_comp_field_value_optional_blank()
    test_standing_defaults_never_overwrite()
    test_blocklist_starr()
    test_blocklist_ramp_cooldown()
    test_blocklist_missing_file_is_empty()
    test_choose_base()
    test_verify_resume_ok()
    test_verify_resume_wrong_title_fails_loudly()
    test_verify_resume_two_pages_fails()
    test_verify_resume_quant_title()
    test_tracker_appends()
    test_posting_open_and_closed()
    test_duplicate_application()
    test_verify_role_match()
    test_default_password_from_env()
    test_solver_key_precedence()
    test_extract_resume_text()
    test_standing_split_auth_default()
    print("JOB POLICY TESTS PASSED")
