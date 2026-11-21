"""Agent loop (Phase 2): perceive -> reason -> act -> verify.

One generic engine, no per-site cases. Each step: snapshot the page,
ask the reasoner (Gemini) for the next actions, validate every decision
against hard local guards, execute, re-snapshot, verify. Repeats until
the form is done, blocked, or parked.

Hard guards (in code, not in the prompt — the LLM cannot override):
- No click on anything labeled submit/apply/send, UNLESS the run was
  started with the explicit --submit opt-in (allow_submit=True). The
  executor refuses otherwise and logs it.
- A fill the local classifier rates sensitive/unknown only executes
  when its evidence source is a standing or past answer. Otherwise the
  decision is downgraded to park, even if the LLM said fill.
- Password/hidden inputs are never filled.
- A fill with no value or no evidence source becomes park.
- The loop ends parked at review unless --submit was given AND the
  reasoner clicked submit as its final action; the click is then
  verified against confirmation markers.

Pachu-style upgrades:
- planner: a rule-based plan (verification before any form filling)
  persisted in the job state under "plan"; replanned on step failure.
- challenge: bot challenges (reCAPTCHA/hCaptcha/Cloudflare/human
  checks) pause the agent for supervised solving — or the 2Captcha
  service when a key is configured; nothing is ever submitted
  through an active challenge.
- job_policy: Sree's standing rules — sponsorship hard gate,
  compensation rule (top of the posted range, or her preferred $200K
  with no range; optional comp fields left blank; comp never parks),
  standing answers, blocklist, resume verification, bounded submit
  retries, tracker CSV. Standard legal attestations are authorized by
  her instruction to apply and are answered only from standing
  answers; attestations not covered by them still park.
- signin: login walls are handled, not parked — Google sign-in for
  Google careers (iPhone approval), default credentials elsewhere,
  account created when none exists, email verification codes fetched
  from Gmail.
- reason: the Gemini tier reasons from her standing answers and the
  tailored resume's text (Pachu-style: split work-authorization
  answers, comp bands, resume-grounded free text), and parks ONLY
  what only she can supply.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict

from applybot import browser as B
from applybot import challenge as CH
from applybot import job_policy as policy
from applybot import otp as OTP
from applybot import planner
from applybot import signin as SI
from applybot.adapters import pick
from applybot.config import JobSpec, load_profile, load_standing
from applybot.perceive import (
    GROUP_CTX_JS,
    OPT_TEXT_JS,
    VISIBLE_JS,
    snapshot_form,
)
from applybot.sensitive import classify as _classify
from applybot.reason import ReasonError, decide
from applybot.runner import SUCCESS_MARKERS
from applybot.sensitive import classify
from applybot.state import Store

SUBMIT_RE = re.compile(r"submit|apply now|send application|complete application", re.I)
PASSWORD_TYPES = {"password", "hidden"}
SAFE_SOURCES_FOR_SENSITIVE = {"standing", "past_answer"}
MAX_STEPS = 12


class GuardRefusal(Exception):
    """A decision the executor refused to carry out."""


def _profile_dict(profile) -> dict:
    fields = ["first_name", "last_name", "full_name", "email", "phone",
              "address", "city", "state", "zip", "country", "location",
              "linkedin", "website", "github"]
    return {f: getattr(profile, f) for f in fields if getattr(profile, f)}


def _find_el(page, control_id: str):
    """Locate a control by the control_id the snapshot assigned."""
    if not control_id or control_id.startswith("field_"):
        return None
    try:
        el = page.query_selector(f'[name="{control_id}"]')
        if el:
            return el
        return page.query_selector(f'#{control_id}')
    except Exception:  # noqa: BLE001 - bad selector never kills it
        return None


def _find_option_el(page, question: dict, option: str):
    """Within a question's choice controls, the element whose option text
    matches. Matches the way the snapshot collected the options."""
    want = (option or "").lower()
    for c in question["controls"]:
        el = _find_el(page, c["control_id"])
        if not el:
            continue
        try:
            text = (el.evaluate(OPT_TEXT_JS) or "").lower()
            label = (c["label"] or "").lower()
            if want and (want in text or want in label or text in want):
                return el
        except Exception:  # noqa: BLE001
            continue
    return None


def _guard_fill(question_text: str, source: str | None,
                value: str | None) -> str | None:
    """Returns a park reason when the fill must not execute, else None."""
    if not value:
        return "no value supplied"
    if not source:
        return "no evidence source cited"
    verdict, _ = classify(question_text or "")
    if verdict != "safe" and source not in SAFE_SOURCES_FOR_SENSITIVE:
        return (f"classifier rates this {verdict} and the source is "
                f"'{source}', not a standing or past answer")
    return None


def _execute_fill(page, question: dict, control: dict,
                  decision: dict) -> str:
    """Fill one control per the decision. Returns a result string."""
    el = _find_el(page, control["control_id"])
    kind = control["kind"]
    if kind in ("radio", "checkbox", "button"):
        el = _find_option_el(page, question, decision.get("option"))
        if not el:
            raise GuardRefusal(
                f"option '{decision.get('option')}' not found on page")
    if not el:
        raise GuardRefusal(f"control '{control['control_id']}' not found")
    try:
        if (el.get_attribute("type") or "").lower() in PASSWORD_TYPES:
            raise GuardRefusal("password/credential field: never filled")
        if not el.evaluate(VISIBLE_JS):
            raise GuardRefusal("control not visible")
    except GuardRefusal:
        raise
    except Exception as exc:  # noqa: BLE001
        raise GuardRefusal(f"control unreadable: {exc}") from exc

    value = decision["value"]
    if kind in ("text", "textarea"):
        el.fill(str(value))
        page.wait_for_timeout(300)
        if el.input_value() != str(value):
            return f"filled but read-back mismatch on '{control['control_id']}'"
        return f"filled '{control['control_id']}'"
    if kind == "select":
        el.select_option(label=str(value))
        page.wait_for_timeout(300)
        return f"selected '{value}'"
    if kind in ("radio", "checkbox", "button"):
        el.evaluate("(b) => { const t = (b.labels && b.labels[0]) || b; t.click(); }")
        page.wait_for_timeout(400)
        try:
            if kind in ("radio", "checkbox") and not el.is_checked():
                return f"clicked option '{decision.get('option')}' (unchecked read-back)"
        except Exception:  # noqa: BLE001
            pass
        return f"clicked option '{decision.get('option')}'"
    if kind == "file":
        return "file input: resume upload handled by Tier 1"
    return f"unsupported kind '{kind}'"


def _execute_click(page, action: dict, allow_submit: bool = False) -> str:
    """Click a page action. Submit-labeled clicks execute only under the
    explicit --submit opt-in; otherwise they are refused."""
    label = action.get("label", "")
    is_submit = bool(SUBMIT_RE.search(label))
    if is_submit and not allow_submit:
        raise GuardRefusal(f"refused click on '{label}': submit is never clicked")
    if is_submit and CH.detect(page):
        raise GuardRefusal(
            f"refused click on '{label}': bot challenge active — "
            "never auto-submit through a challenge")
    control_id = action.get("control_id") or ""
    el = None
    if control_id:
        try:
            el = page.query_selector(f"#{control_id}")
        except Exception:  # noqa: BLE001
            el = None
    if not el and label:
        try:
            if action.get("kind") == "link":
                el = page.get_by_role("link", name=label).first
            else:
                el = page.get_by_role("button", name=label).first
            if el.count() == 0:
                el = None
        except Exception:  # noqa: BLE001
            el = None
    if not el:
        raise GuardRefusal(f"action '{label}' not found")
    el.scroll_into_view_if_needed()
    el.click()
    page.wait_for_timeout(2000)
    return "SUBMIT CLICKED" if is_submit else f"clicked '{label}'"


def _snapshot_sig(snapshot: dict) -> str:
    return json.dumps([
        (q["question"][:60], sorted(c["kind"] for c in q["controls"]))
        for q in snapshot["questions"]
    ] + [a["label"] for a in snapshot["actions"]], sort_keys=True)


def run_agent(job_path: str, headless: bool = True,
              reason_fn=None, max_steps: int = MAX_STEPS,
              allow_submit: bool = False,
              user_data_dir: str | None = None,
              show_plan: bool = False,
              apply_anyway: bool = False,
              auto_signin: bool = True) -> dict:
    """Run the generic agent loop. Ends parked at review, unless
    allow_submit=True (explicit --submit opt-in) and the reasoner clicks
    submit as its final action — the click is then verified against
    confirmation markers.

    reason_fn is injectable for tests: fn(snapshot, profile, standing,
    job, past_answers, step, allow_submit=...) -> decision dict. Defaults
    to the Gemini reasoner.

    show_plan prints the rule-based plan and exits without launching a
    browser. apply_anyway is retained for backward compatibility and
    no longer does anything: it used to override the compensation-floor
    park, and comp never parks now (Sree, Nov 20). auto_signin
    (default on) lets the agent get past login walls itself — Google
    sign-in for Google careers, default credentials elsewhere, account
    created when none exists; --no-auto-signin turns it off and parks
    at the wall instead.
    """
    job = JobSpec.load(job_path)
    profile = load_profile()
    standing, defaulted = policy.standing_with_defaults(load_standing())
    store = Store()
    run_dir = store.run_dir(job.id)
    log = (run_dir / "agent.log").open("w", encoding="utf-8")
    reason_fn = reason_fn or decide

    def say(msg: str) -> None:
        print(msg)
        log.write(msg + "\n")
        log.flush()

    # -- planner: rule-based plan, verification before any form filling --
    plan = planner.load_or_create(store, job.id)

    def _plan(step_id: str, status: str, note: str = "") -> None:
        try:
            planner.set_status(plan, step_id, status, note)
            planner.save(store, job.id, plan)
        except Exception:
            pass  # planning must never kill a run

    def _track(status: str, detail: str = "") -> None:
        try:
            policy.record_tracker_event(
                policy.TRACKER_DEFAULT, job.id, job.company,
                job.role, status, detail)
            _plan("tracker-update", "done", f"{status}: {detail[:80]}")
        except Exception as exc:  # noqa: BLE001 - tracker never kills a run
            say(f"tracker warning: {exc}")

    if show_plan:
        print(planner.summary(plan))
        say("plan printed (--plan); exiting without launching a browser.")
        log.close()
        return store.load(job.id)

    if defaulted:
        say(f"standing defaults applied for: {', '.join(defaulted)} "
            f"(her explicit words; standing.yaml values were kept)")

    # -- policy: blocklist check (config-only, before the browser) --
    ok, reason = policy.check_blocklist(
        job.company, policy.load_blocklist())
    if not ok:
        _plan("blocklist-check", "failed", reason)
        say(f"REJECTED: {reason}")
        store.transition(job.id, "rejected", reason)
        _track("rejected", reason)
        log.close()
        return store.load(job.id)
    _plan("blocklist-check", "done")

    data = store.transition(job.id, "filling", f"agent run for {job.url}")
    data["job"] = {"company": job.company, "role": job.role,
                   "url": job.url, "ats": job.ats}
    past_answers = data.get("answers", {}) or {}
    parked: list[dict] = []
    parked_ids: set[str] = set()

    def park_field(control_id: str, question: str, reason: str) -> None:
        if control_id in parked_ids:
            return
        parked_ids.add(control_id)
        parked.append({"field_id": control_id, "label": question[:200],
                       "kind": f"parked: {reason[:120]}"})
        say(f"  PARKED [{control_id}]: {reason}")

    def _resolve_challenge(page, step_id: str) -> bool:
        """Typed challenge handling. Returns True when the agent may
        continue, False when it must park (caller raises _Parked).

        Order: 2Captcha service when a key is configured, otherwise
        the supervised wait (she solves it in the headed window).
        Nothing is ever submitted through an active challenge."""
        ctype = CH.detect(page)
        if not ctype:
            return True
        say(f"CHALLENGE detected ({ctype}). "
            f"Nothing is submitted through a challenge.")
        if headless:
            _plan(step_id, "blocked",
                  f"{ctype}: headless run, needs supervised solve")
            park_field(
                "challenge", f"{ctype} bot challenge",
                "solve it yourself, then re-run with --headed so you "
                "can solve it in the open window")
            return False
        _plan(step_id, "blocked", f"{ctype}: resolving")
        if CH.resolve_challenge(page, ctype, say=say):
            _plan(step_id, "in_progress", f"{ctype} cleared")
            return True
        _plan(step_id, "blocked", f"{ctype} not cleared in time")
        park_field("challenge", f"{ctype} bot challenge",
                   "not cleared within the wait window")
        return False

    def _form_ready(page) -> bool:
        """The application form is reachable: no login wall and a
        form snapshot with questions or actions."""
        try:
            if B.detect_blockers(page):
                return False
            probe = snapshot_form(page)
            return bool(probe["questions"] or probe["actions"])
        except Exception:  # noqa: BLE001
            return False

    def _do_signin(page) -> tuple[str, str]:
        """One sign-in attempt (Google SSO for Google careers,
        default credentials elsewhere, account created when none
        exists, Gmail OTP for emailed codes). Returns
        ("signed-in"|"parked", detail)."""
        otp_fetcher = lambda: OTP.wait_for_code(  # noqa: E731
            timeout_s=120, say=say)
        return SI.ensure_signed_in(
            page, job, profile, say=say, headed=not headless,
            form_ready=_form_ready, otp_fetcher=otp_fetcher)

    try:
        with B.launch(headless=headless,
                     user_data_dir=user_data_dir) as page:
            page.goto(job.url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            _plan("load-page", "done")
            if not _resolve_challenge(page, "load-page"):
                raise _Parked()

            # -- sign-in: login walls are handled, not parked --
            # Google SSO for Google careers (iPhone approval), default
            # credentials elsewhere, account created when none exists.
            blocker = B.detect_blockers(page)
            if blocker and B.is_login_wall(blocker):
                if not auto_signin:
                    _plan("sign-in", "blocked",
                          "login wall; auto-sign-in is off (--no-auto-signin)")
                    park_field("sign-in", blocker,
                               "sign in yourself (signin command) or "
                               "re-run without --no-auto-signin")
                    raise _Parked()
                _plan("sign-in", "in_progress")
                outcome, why = _do_signin(page)
                if outcome == "signed-in":
                    _plan("sign-in", "done", why)
                    say(f"signed in: {why}")
                    blocker = B.detect_blockers(page)
                else:
                    _plan("sign-in", "blocked", why)
                    park_field("sign-in", blocker or "login wall", why)
                    raise _Parked()
            if blocker:
                say(f"BLOCKED: {blocker}")
                park_field("blocked", blocker, "page blocker detected")
                raise _Parked()
            _plan("sign-in", "done", "no sign-in needed")

            adapter = pick(page, job.ats)
            adapter.prepare(page)
            _plan("dismiss-banners", "done")

            # -- policy: verify the posting is live and the exact role --
            probe = snapshot_form(page)
            if not probe["questions"] and not probe["actions"]:
                _plan("verify-posting", "failed",
                      "no form found; posting may be removed")
                park_field("posting", "no application form on page",
                           "posting may be removed or closed")
                raise _Parked()
            page_text = page.content() or ""
            if not policy.posting_is_open(page_text):
                _plan("verify-posting", "failed",
                      "posting text says the role is closed/expired")
                park_field("posting", "posting appears closed",
                           "the page says this role is no longer open")
                raise _Parked()
            try:
                heading = page.locator("h1").first.inner_text(timeout=3000)
            except Exception:  # noqa: BLE001
                heading = ""
            ok, why = policy.verify_role_match(
                heading, page_text, job.role, job.company)
            if not ok:
                _plan("verify-posting", "failed", f"role mismatch: {why}")
                park_field("posting", "role mismatch",
                           f"the page is not the exact role named: {why}")
                raise _Parked()
            _plan("verify-posting", "done",
                  f"{len(probe['questions'])} questions, "
                  f"{len(probe['actions'])} actions; role verified")

            # -- policy: sponsorship hard gate on the posting text --
            ok, reason = policy.sponsorship_gate(page.content() or "")
            if not ok:
                _plan("sponsorship-gate", "failed", reason)
                say(f"REJECTED: {reason}")
                store.transition(job.id, "rejected", reason)
                _track("rejected", reason)
                log.close()
                return store.load(job.id)
            _plan("sponsorship-gate", "done", "silent or affirmative")

            # -- policy: compensation answer from the posted range --
            # Sree, Nov 20: comp never parks. Posted range -> top of the
            # range; no range -> her preferred $200K. Optional comp
            # fields are left blank at fill time (the reason loop
            # enforces that per question from the snapshot's required
            # flag, and the prompt tells the reasoner the same).
            pay_max = job.pay_range[1] if job.pay_range else None
            comp_action, comp_val = policy.compensation_answer(pay_max)
            assert comp_action == "enter"  # comp never parks now
            standing = {**standing, "compensation_value": str(comp_val)}
            _plan("comp-check", "done",
                  f"answer ${int(comp_val):,}"
                  + (" (top of posted range)"
                     if pay_max is not None else " (preferred, no range)"))
            say(f"compensation answer: ${int(comp_val):,}")

            # -- policy: verify the tailored resume BEFORE upload --
            base = policy.choose_base(job.role)
            ok, reason = policy.verify_resume_pdf(job.resume_pdf, base)
            _plan("verify-resume", "done" if ok else "failed",
                  f"{base} base" + ("" if ok else f": {reason}"))
            if not ok:
                # Loud: never ship a bad resume.
                raise policy.ResumeVerificationError(
                    f"resume failed pre-upload verification: {reason}")
            say(f"resume verified ({base} base): 1 page, official title OK")

            # Resume text grounds the reasoner's free-text answers in
            # her real work (Pachu-style); "" on any read failure.
            try:
                resume_text = policy.extract_resume_text(job.resume_pdf)
            except Exception:  # noqa: BLE001
                resume_text = ""

            # Tier 1 fast path: safe fields + standing answers + resume
            # upload, deterministic and free. The loop reasons over the rest.
            say("Tier 1: safe fills + resume upload...")
            t1 = adapter.fill(page, profile, job.resume_pdf, past_answers,
                              standing, job.pay_range)
            say(f"Tier 1: filled={len(t1.filled)} "
                f"resume_uploaded={t1.resume_uploaded}")
            _plan("fill-identity", "done", f"{len(t1.filled)} fields")
            if t1.resume_uploaded:
                _plan("upload-resume", "done", "Tier 1")

            last_sig = ""
            idle_steps = 0
            submit_clicked = False
            signin_attempted = False
            _plan("answer-questions", "in_progress")
            for step in range(1, max_steps + 1):
                say(f"\n--- step {step} ---")
                snapshot = snapshot_form(page)
                page.screenshot(path=str(run_dir / f"step{step}.png"))
                (run_dir / f"step{step}.json").write_text(
                    json.dumps(snapshot, indent=2), encoding="utf-8")
                say(f"snapshot: {len(snapshot['questions'])} questions, "
                    f"{len(snapshot['actions'])} actions")
                if not _resolve_challenge(page, "answer-questions"):
                    raise _Parked()

                sig = _snapshot_sig(snapshot)
                if sig == last_sig:
                    idle_steps += 1
                else:
                    idle_steps = 0
                last_sig = sig
                if idle_steps >= 2:
                    say("no page change for 2 steps: stopping.")
                    break

                try:
                    decision = reason_fn(
                        snapshot, _profile_dict(profile), standing,
                        {"company": job.company, "role": job.role,
                         "pay_range": job.pay_range},
                        past_answers, step, allow_submit=allow_submit,
                        resume_text=resume_text)
                except ReasonError as exc:
                    say(f"reasoner error: {exc}")
                    park_field("reasoner", "reasoner error", str(exc)[:200])
                    break

                thinking = (decision.get("thinking") or "").strip()
                if thinking:
                    say(f"thinking: {thinking[:600]}")
                if decision.get("notes"):
                    say(f"notes: {decision['notes'][:300]}")
                if decision.get("blocked"):
                    blocked = str(decision["blocked"])
                    # A login wall mid-flow: one sign-in attempt, then
                    # re-snapshot and continue the loop.
                    if (auto_signin and not signin_attempted
                            and ("login" in blocked.lower()
                                 or "sign in" in blocked.lower())):
                        signin_attempted = True
                        say("login wall mid-flow — attempting sign-in once.")
                        outcome, why = _do_signin(page)
                        if outcome == "signed-in":
                            say(f"signed in: {why}")
                            continue
                        say(f"sign-in failed: {why}")
                        park_field("sign-in", blocked[:200], why)
                        break
                    say(f"BLOCKED: {blocked}")
                    park_field("blocked", blocked[:200],
                               "reasoner reported blocked")
                    break

                acted = False
                # -- fields --
                for f in decision.get("fields") or []:
                    cid = f.get("control_id") or ""
                    dec = f.get("decision")
                    question = next(
                        (q for q in snapshot["questions"]
                         if any(c["control_id"] == cid
                                for c in q["controls"])),
                        None)
                    qtext = question["question"] if question else ""
                    if dec == "blank":
                        say(f"  blank (referrer-type): {qtext[:80]}")
                        continue
                    if dec != "fill":
                        park_field(cid, qtext or cid,
                                   f.get("reason") or "parked by reasoner")
                        continue
                    if not question:
                        park_field(cid, cid, "control not in snapshot")
                        continue
                    control = next(c for c in question["controls"]
                                   if c["control_id"] == cid)
                    # Compensation is policy-determined, never invented:
                    # optional fields stay blank, required fields get the
                    # runner-computed figure (top of range / $200K).
                    # This is the local enforcement of the prompt rule —
                    # the LLM cannot override it.
                    verdict, detail = _classify(qtext)
                    if (verdict, detail) == ("sensitive", "compensation"):
                        comp_val = policy.compensation_field_value(
                            question.get("required", True),
                            standing.get("compensation_value"))
                        if comp_val is None:
                            say(f"  blank (compensation optional): "
                                f"{qtext[:80]}")
                            continue
                        f = {**f, "value": comp_val}
                    refusal = _guard_fill(qtext,
                                          f.get("source"), f.get("value"))
                    if refusal:
                        say(f"  GUARD override [{cid}]: {refusal}")
                        park_field(cid, qtext, refusal)
                        continue
                    try:
                        result = _execute_fill(page, question, control, f)
                        say(f"  {result}")
                        acted = True
                        if "mismatch" in result or "unchecked" in result:
                            park_field(cid, qtext,
                                       f"verification issue: {result}")
                    except GuardRefusal as exc:
                        say(f"  GUARD refusal [{cid}]: {exc}")
                        park_field(cid, qtext, str(exc))

                # -- resume upload on request --
                if decision.get("upload_resume"):
                    try:
                        file_els = page.query_selector_all(
                            'input[type="file"]')
                        if file_els and job.resume_pdf:
                            file_els[0].set_input_files(job.resume_pdf)
                            page.wait_for_timeout(2000)
                            say("  resume uploaded on reasoner request")
                            acted = True
                    except Exception as exc:  # noqa: BLE001
                        say(f"  resume upload failed: {exc}")

                # -- clicks (submit only under the explicit opt-in) --
                page_changed = False
                for c in decision.get("clicks") or []:
                    try:
                        result = _execute_click(page, c,
                                                allow_submit=allow_submit)
                        say(f"  {result}")
                        acted = True
                        page_changed = True
                        if result == "SUBMIT CLICKED":
                            submit_clicked = True
                            break  # nothing sensible to do after a submit
                    except GuardRefusal as exc:
                        say(f"  GUARD refusal: {exc}")
                if page_changed:
                    page.wait_for_timeout(1500)

                if submit_clicked:
                    break  # go verify the submission below

                if decision.get("page_done") and not acted:
                    say("reasoner reports the page is done.")
                    break
                if not acted and not decision.get("page_done"):
                    say("no actions taken this step.")
                    idle_steps += 1
                    if idle_steps >= 2:
                        say("nothing left to do: stopping.")
                        break

            # -- explicit submit opt-in: verify the click --
            # Policy: confirm actual submission. On a silent failure,
            # verify nothing went through, then up to 3 controlled
            # verification retries with small variations — never a
            # blind re-click (a duplicate is worse than a miss).
            if submit_clicked:
                say("\nSubmit clicked (--submit): verifying confirmation...")
                confirmed = False
                duplicate = False
                for attempt in range(1, policy.SUBMIT_MAX_RETRIES + 1):
                    if attempt > 1:
                        say(f"retry {attempt}/{policy.SUBMIT_MAX_RETRIES}: "
                            f"{policy.RETRY_VARIATIONS[attempt - 2]}")
                        page.wait_for_timeout(5000)
                        try:
                            page.evaluate(
                                "window.scrollTo(0, document.body.scrollHeight)")
                            page.wait_for_timeout(1500)
                        except Exception:  # noqa: BLE001
                            pass
                    else:
                        page.wait_for_timeout(5000)
                    page.screenshot(
                        path=str(run_dir / f"submitted-attempt{attempt}.png"),
                        full_page=True)
                    content = page.content() or ""
                    if policy.is_duplicate_application(content):
                        duplicate = True
                        break
                    if policy.verify_submit_markers(
                            content, SUCCESS_MARKERS):
                        confirmed = True
                        break
                    say(f"attempt {attempt}: no confirmation marker yet")
                try:
                    after_url = page.url or ""
                except Exception:  # noqa: BLE001
                    after_url = ""
                if after_url and after_url != job.url:
                    say(f"navigated after submit: {after_url[:120]}")
                if duplicate:
                    store.transition(
                        job.id, "duplicate",
                        "site says already applied — not a new submission")
                    say(f"{job.id}: ALREADY APPLIED (the site says so) — "
                        f"not counted as a new submission, not retried.")
                    _plan("review", "done")
                    _plan("submit-or-park", "done",
                          "duplicate — already applied")
                    _track("duplicate", "site says already applied")
                elif confirmed:
                    store.transition(job.id, "submitted",
                                     "confirmation detected (--submit)")
                    say(f"{job.id}: SUBMITTED and confirmed.")
                    _plan("review", "done")
                    _plan("submit-or-park", "done", "submitted + confirmed")
                    _track("submitted", "confirmation marker detected")
                else:
                    reason = ("submit clicked but no confirmation marker "
                              "after 3 verification checks; "
                              f"check {run_dir}")
                    planner.replan(plan, "submit-or-park", reason)
                    planner.save(store, job.id, plan)
                    store.transition(job.id, "failed", reason)
                    say(f"{job.id}: submit clicked but NOT confirmed "
                        f"- check screenshots.")
                    _track("failed", reason)
            # -- end of loop: park unless the submit above ran --
            elif parked:
                _plan("answer-questions", "done",
                      f"parked {len(parked)} question(s)")
                labels = " ".join(n["label"] for n in parked).lower()
                if any(k in labels for k in
                       ("sponsor", "work auth", "citizen", "visa")):
                    _plan("work-auth", "blocked",
                          "parked: needs her answer")
                else:
                    _plan("work-auth", "done")
                say(f"\nPARKED: {len(parked)} question(s) need input.")
                data["needs"] = parked
                store.save(job.id, data)
                store.transition(job.id, "needs_input",
                                 f"agent parked {len(parked)} question(s)")
                _plan("review", "done", "parked at review")
                _plan("submit-or-park", "done", "parked for her review")
                _track("parked", f"{len(parked)} question(s) need input")
            else:
                _plan("answer-questions", "done")
                _plan("work-auth", "done")
                say("\nPARKED at review: form complete, awaiting your review.")
                store.transition(job.id, "ready_for_review",
                                 "agent loop complete; parked at review")
                _plan("review", "done", "form complete")
                _plan("submit-or-park", "done", "parked at review")
                _track("parked", "ready for review")
    except _Parked:
        data["needs"] = parked
        store.save(job.id, data)
        store.transition(job.id, "needs_input", "agent parked")
        _plan("review", "done", "parked")
        _plan("submit-or-park", "done", "parked for her")
        try:
            policy.record_tracker_event(
                policy.TRACKER_DEFAULT, job.id, job.company,
                job.role, "parked",
                f"{len(parked)} open item(s)")
            _plan("tracker-update", "done", "parked")
        except Exception:
            pass
    except Exception as exc:  # noqa: BLE001
        say(f"FAILED: {exc}")
        cur = planner.current(plan)
        if cur and cur["status"] not in ("done",):
            try:
                planner.replan(plan, cur["id"], str(exc)[:200])
                planner.save(store, job.id, plan)
            except Exception:
                pass
        store.transition(job.id, "failed", str(exc)[:500])
        _track("failed", str(exc)[:200])
    finally:
        log.close()
    return store.load(job.id)


class _Parked(Exception):
    """Internal: stop the loop, record parked needs."""
