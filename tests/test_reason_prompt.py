"""Reasoner prompt tests: Pachu-style rules are in the system prompt,
resume text grounds free-text answers, decide() passes it through.
No Gemini calls: _call_gemini is monkeypatched."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import reason


def test_system_prompt_split_auth():
    prompt = reason.system_prompt(False)
    assert "WITHOUT employer sponsorship" in prompt
    assert "authorized_without_sponsorship" in prompt
    assert "H-1B transfer" in prompt
    print("system prompt split auth: OK")


def test_system_prompt_hard_parks():
    prompt = reason.system_prompt(False)
    for phrase in ("In your own words",
                   "Never claim tools or skills"):
        assert phrase in prompt, phrase
    assert "dbt, Snowflake, BigQuery" in prompt
    # Attestations and $300K+ comp are NO LONGER hard parks (Sree, Nov 20):
    # the prompt must not list them as park items.
    assert "$300K+" not in prompt
    assert "Compensation when the posted range" not in prompt
    print("system prompt hard parks: OK")


def test_system_prompt_attestations_allowed_from_standing():
    prompt = reason.system_prompt(False)
    # Her instruction to apply IS the authorization, but only for
    # attestations true for her from standing answers.
    assert "IS the authorization" in prompt
    assert "certify_truthful" in prompt
    assert "agree_application_terms" in prompt
    # Uncovered attestations still park.
    assert "background-check authorization" in prompt
    assert "arbitration agreement" in prompt
    print("system prompt attestations: OK")


def test_system_prompt_comp_optional_blank():
    prompt = reason.system_prompt(False)
    assert "compensation_value" in prompt
    assert "required=false" in prompt
    print("system prompt comp rule: OK")


def test_system_prompt_login_rule():
    prompt = reason.system_prompt(False)
    assert 'blocked with reason "login"' in prompt
    print("system prompt login rule: OK")


def test_build_prompt_includes_resume_text():
    prompt = reason.build_prompt(
        {"questions": [], "actions": []},
        {"email": "a@b.c"}, {"us_work_authorized": "Yes"},
        {"company": "TestCo", "role": "Data Scientist",
         "pay_range": (150000, 220000)},
        {}, 1, resume_text="Prudential Supervisor Agent, 200+ users")
    assert "RESUME FACTS" in prompt
    assert "Supervisor Agent, 200+ users" in prompt
    prompt2 = reason.build_prompt(
        {"questions": [], "actions": []}, {}, {}, {"company": "X",
                                                  "role": "Y"}, {}, 1)
    assert "RESUME FACTS" not in prompt2
    print("build prompt resume text: OK")


def test_decide_passes_resume_text():
    seen = {}

    def fake_call(system, prompt):
        seen["system"] = system
        seen["prompt"] = prompt
        return {"thinking": "test", "fields": [], "clicks": [],
                "upload_resume": False, "blocked": None,
                "page_done": True, "notes": ""}

    orig = reason._call_gemini
    reason._call_gemini = fake_call
    try:
        out = reason.decide(
            {"questions": [], "actions": []}, {}, {}, {"company": "X",
                                                      "role": "Y"},
            {}, 1, resume_text="Veritiv semantic search, LangChain")
        assert out["page_done"] is True
        assert "Veritiv semantic search" in seen["prompt"]
        assert "WITHOUT employer sponsorship" in seen["system"]
    finally:
        reason._call_gemini = orig
    print("decide passes resume text: OK")


def test_submit_rule_switch():
    assert "Never return a click on anything labeled submit" in \
        reason.system_prompt(False)
    assert "ONLY as the final action" in reason.system_prompt(True)
    print("submit rule switch: OK")


if __name__ == "__main__":
    test_system_prompt_split_auth()
    test_system_prompt_hard_parks()
    test_system_prompt_attestations_allowed_from_standing()
    test_system_prompt_comp_optional_blank()
    test_system_prompt_login_rule()
    test_build_prompt_includes_resume_text()
    test_decide_passes_resume_text()
    test_submit_rule_switch()
    print("REASON PROMPT TESTS PASSED")
