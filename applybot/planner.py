"""Planner: a rule-based plan, persisted per job under state["plan"].

A plan is an ordered list of steps, each with:
  {id, description, status, note}
where status is one of: pending | in_progress | done | failed | blocked.

The initial plan is rule-based and generic (no per-site branches):
verify the blocklist and posting, run the sponsorship hard gate and
compensation check, then load the page, fill, verify the resume, reason
over the remaining questions, stop at review, and submit only with the
explicit --submit opt-in (else park). Verification steps come before
any form filling.

On a step failure the runner calls replan(): the failed step is marked
failed and recovery steps are inserted right after it — retry the step
once, reload the page and re-snapshot, then escalate to needs_input.
replan_with_gemini() is an optional LLM replan hook, off by default.

The plan never authorizes anything by itself: it is a record of intent
and progress. The existing hard guards (park-by-default, no submit
without --submit, sensitive fields never guessed) are unchanged.
"""

from __future__ import annotations

STATUSES = ("pending", "in_progress", "done", "failed", "blocked")

STEP_IDS = [
    "blocklist-check",
    "load-page",
    "sign-in",
    "verify-posting",
    "sponsorship-gate",
    "comp-check",
    "dismiss-banners",
    "fill-identity",
    "work-auth",
    "verify-resume",
    "upload-resume",
    "answer-questions",
    "review",
    "submit-or-park",
    "tracker-update",
]

_DESCRIPTIONS = {
    "blocklist-check": "Blocklist: never Starr, respect re-apply cooldowns",
    "load-page": "Load the job application page",
    "sign-in": "Sign in or create an account: Google sign-in for Google "
               "careers (iPhone approval), default credentials otherwise; "
               "create the account when none exists",
    "verify-posting": "Confirm the posting is live and is the exact role named",
    "sponsorship-gate": "Hard gate: scan posting for no-sponsorship / "
                         "citizenship-only / clearance language",
    "comp-check": "Extract pay range; decide the compensation answer",
    "dismiss-banners": "Dismiss cookie banners and popups",
    "fill-identity": "Fill safe identity/contact fields (Tier 1)",
    "work-auth": "Answer work-authorization / sponsorship questions",
    "verify-resume": "Verify tailored PDF: 1 page + official Prudential title",
    "upload-resume": "Upload the tailored resume",
    "answer-questions": "Reason over remaining questions; park unknowns",
    "review": "Stop at review; verify the form is complete",
    "submit-or-park": "Submit only with explicit --submit opt-in, else park "
                      "(submit verified against confirmation markers)",
    "tracker-update": "Record the outcome in the tracker CSV",
}


def initial_plan() -> dict:
    """The rule-based starting plan: every step pending."""
    return {
        "steps": [
            {
                "id": sid,
                "description": _DESCRIPTIONS[sid],
                "status": "pending",
                "note": "",
            }
            for sid in STEP_IDS
        ]
    }


def _find(plan: dict, step_id: str) -> dict:
    for step in plan["steps"]:
        if step["id"] == step_id:
            return step
    raise KeyError(f"no plan step: {step_id}")


def set_status(plan: dict, step_id: str, status: str, note: str = "") -> dict:
    """Mark a step's status. Returns the plan (mutated in place)."""
    if status not in STATUSES:
        raise ValueError(f"bad plan status: {status}")
    step = _find(plan, step_id)
    step["status"] = status
    if note:
        step["note"] = note
    return plan


def current(plan: dict) -> dict | None:
    """The step the runner should be working on: the first in_progress
    step, else the first pending one, else None."""
    for step in plan["steps"]:
        if step["status"] == "in_progress":
            return step
    for step in plan["steps"]:
        if step["status"] == "pending":
            return step
    return None


def mark_failed(plan: dict, step_id: str, note: str = "") -> dict:
    return set_status(plan, step_id, "failed", note)


def replan(plan: dict, step_id: str, note: str = "") -> dict:
    """Replan after a step failure: mark the step failed and insert
    recovery steps right after it — retry once, reload the page and
    re-snapshot, then escalate to needs_input for the user."""
    mark_failed(plan, step_id, note)
    idx = next(i for i, s in enumerate(plan["steps"])
               if s["id"] == step_id)
    recovery = [
        {
            "id": f"{step_id}-retry",
            "description": f"Retry '{step_id}' once",
            "status": "pending",
            "note": "",
        },
        {
            "id": f"{step_id}-refresh",
            "description": "Reload the page and re-snapshot",
            "status": "pending",
            "note": "",
        },
        {
            "id": f"{step_id}-escalate",
            "description": "Escalate: park as needs_input for the user",
            "status": "pending",
            "note": "",
        },
    ]
    plan["steps"][idx + 1:idx + 1] = recovery
    return plan


def summary(plan: dict) -> str:
    """One line per step, for `agent --plan` output."""
    marks = {"pending": " ", "in_progress": ">", "done": "x",
             "failed": "!", "blocked": "#"}
    lines = []
    for step in plan["steps"]:
        mark = marks.get(step["status"], "?")
        line = f"[{mark}] {step['id']}: {step['description']}"
        if step.get("note"):
            line += f"  ({step['note']})"
        lines.append(line)
    return "\n".join(lines)


def replan_with_gemini(plan: dict, failure_note: str,
                       enabled: bool = False) -> dict:
    """Optional LLM replan hook. OFF by default: returns the plan
    unchanged. Enabling it requires wiring a reasoner with a replan
    prompt; until then the rule-based replan() is the only path."""
    if not enabled:
        return plan
    raise NotImplementedError(
        "LLM replanning is not implemented. Pass enabled=False (default) "
        "and use replan() instead."
    )


def load(store, job_id: str) -> dict | None:
    """Read the persisted plan from state/<job_id>.json, if any."""
    data = store.load(job_id)
    return data.get("plan")


def save(store, job_id: str, plan: dict) -> dict:
    """Persist the plan into state/<job_id>.json under 'plan'."""
    data = store.load(job_id)
    data["plan"] = plan
    store.save(job_id, data)
    return plan


def load_or_create(store, job_id: str) -> dict:
    """Return the persisted plan, creating and saving a fresh one if
    the job has none yet."""
    plan = load(store, job_id)
    if plan is None:
        plan = initial_plan()
        save(store, job_id, plan)
    return plan
