"""Fleet coordinator tests: partitioning, arg building, profile
isolation, outcome mapping. No browsers, no subprocesses."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from applybot import coordinator as C


def test_partition_even():
    buckets = C.partition(["a", "b", "c", "d"], 2)
    assert buckets == [["a", "c"], ["b", "d"]], buckets
    print("partition even: OK")


def test_partition_uneven_drops_empty():
    buckets = C.partition(["a", "b", "c"], 5)
    assert buckets == [["a"], ["b"], ["c"]], buckets
    print("partition uneven: OK")


def test_partition_rejects_bad_input():
    try:
        C.partition(["a"], 0)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
    try:
        C.partition([], 2)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
    print("partition validation: OK")


def test_worker_profile_isolation():
    d0 = C.worker_profile_dir("/tmp/base-profile", 0)
    d1 = C.worker_profile_dir("/tmp/base-profile", 1)
    assert d0 == "/tmp/base-profile-fleet-0"
    assert d1 == "/tmp/base-profile-fleet-1"
    assert d0 != d1  # never shared -> no profile lock contention
    assert C.worker_profile_dir(None, 0) is None
    print("profile isolation: OK")


def test_build_worker_args_guards():
    # default: no --submit, no --apply-anyway
    argv = C.build_worker_args("jobs/x.yaml")
    assert "--submit" not in argv and "--apply-anyway" not in argv
    assert "agent" in argv and "jobs/x.yaml" in argv
    # explicit opt-ins pass through only when given
    argv = C.build_worker_args("jobs/x.yaml", profile_dir="/tmp/p",
                               submit=True, apply_anyway=True)
    assert "--submit" in argv and "--apply-anyway" in argv
    assert "--profile" in argv and "/tmp/p" in argv
    print("worker args: OK")


def test_outcome_mapping():
    assert C.outcome_for_state("submitted") == "submitted"
    assert C.outcome_for_state("needs_input") == "parked"
    assert C.outcome_for_state("ready_for_review") == "parked"
    assert C.outcome_for_state("rejected") == "rejected"
    assert C.outcome_for_state("failed") == "failed"
    assert C.outcome_for_state("blocked") == "failed"
    print("outcome mapping: OK")


def test_read_outcome_aggregates_policy_rejection():
    import json
    tmp = tempfile.mkdtemp(prefix="fleet-test-")
    job = Path(tmp) / "job.yaml"
    job.write_text("id: j1\ncompany: Starr\nrole: Quant\n", encoding="utf-8")
    state_dir = Path(tmp) / "state"
    state_dir.mkdir()
    (state_dir / "j1.json").write_text(json.dumps({
        "job_id": "j1", "state": "rejected",
        "history": [{"from": "new", "to": "rejected",
                     "note": "blocklisted: Starr"}],
    }), encoding="utf-8")
    out = C.read_outcome(str(job), cwd=tmp)
    assert out["outcome"] == "rejected", out
    assert "blocklisted" in out["reason"], out
    assert out["company"] == "Starr"
    print("read outcome: OK")


if __name__ == "__main__":
    test_partition_even()
    test_partition_uneven_drops_empty()
    test_partition_rejects_bad_input()
    test_worker_profile_isolation()
    test_build_worker_args_guards()
    test_outcome_mapping()
    test_read_outcome_aggregates_policy_rejection()
    print("FLEET TESTS PASSED")
