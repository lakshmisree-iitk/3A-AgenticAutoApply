"""Planner tests: transitions, replan recovery insertion, save/load.
No browsers."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import planner
from applybot.state import Store


def test_initial_plan_verification_first():
    plan = planner.initial_plan()
    ids = [s["id"] for s in plan["steps"]]
    # verification steps come before any form filling
    assert ids.index("blocklist-check") < ids.index("load-page")
    assert ids.index("verify-posting") < ids.index("fill-identity")
    assert ids.index("sponsorship-gate") < ids.index("fill-identity")
    assert ids.index("comp-check") < ids.index("fill-identity")
    assert ids.index("verify-resume") < ids.index("upload-resume")
    assert all(s["status"] == "pending" for s in plan["steps"])
    print("initial plan order: OK")


def test_transitions():
    plan = planner.initial_plan()
    planner.set_status(plan, "load-page", "in_progress")
    assert planner.current(plan)["id"] == "load-page"
    planner.set_status(plan, "load-page", "done", "loaded")
    cur = planner.current(plan)
    assert cur["id"] == "verify-posting" or cur["status"] == "pending"
    assert cur["status"] == "pending"
    try:
        planner.set_status(plan, "load-page", "bogus")
        raise AssertionError("bad status accepted")
    except ValueError:
        pass
    print("transitions: OK")


def test_replan_inserts_recovery():
    plan = planner.initial_plan()
    planner.set_status(plan, "load-page", "in_progress")
    planner.replan(plan, "load-page", "timeout")
    ids = [s["id"] for s in plan["steps"]]
    i = ids.index("load-page")
    assert plan["steps"][i]["status"] == "failed"
    assert ids[i + 1] == "load-page-retry"
    assert ids[i + 2] == "load-page-refresh"
    assert ids[i + 3] == "load-page-escalate"
    assert plan["steps"][i + 3]["description"].startswith("Escalate")
    print("replan recovery: OK")


def test_replan_with_gemini_default_off():
    plan = planner.initial_plan()
    same = planner.replan_with_gemini(plan, "boom")
    assert same is plan  # unchanged, no LLM called
    try:
        planner.replan_with_gemini(plan, "boom", enabled=True)
        raise AssertionError("expected NotImplementedError")
    except NotImplementedError:
        pass
    print("gemini replan hook: OK")


def test_save_load_roundtrip():
    tmp = tempfile.mkdtemp(prefix="planner-test-")
    store = Store(root=Path(tmp) / "state")
    plan = planner.initial_plan()
    planner.set_status(plan, "blocklist-check", "done")
    planner.save(store, "job1", plan)
    loaded = planner.load(store, "job1")
    assert loaded["steps"][0]["status"] == "done"
    assert planner.load(store, "nope") is None
    # load_or_create reuses the saved plan
    again = planner.load_or_create(store, "job1")
    assert again["steps"][0]["status"] == "done"
    fresh = planner.load_or_create(store, "job2")
    assert fresh["steps"][0]["status"] == "pending"
    print("save/load: OK")


def test_summary_prints():
    plan = planner.initial_plan()
    planner.set_status(plan, "blocklist-check", "done")
    out = planner.summary(plan)
    assert "[x] blocklist-check" in out
    assert "[ ] load-page" in out
    print("summary: OK")


if __name__ == "__main__":
    test_initial_plan_verification_first()
    test_transitions()
    test_replan_inserts_recovery()
    test_replan_with_gemini_default_off()
    test_save_load_roundtrip()
    test_summary_prints()
    print("PLANNER TESTS PASSED")
