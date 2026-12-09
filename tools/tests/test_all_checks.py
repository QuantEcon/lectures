"""all-checks.yml, the one check branch protection on main requires (the
author kit, QuantEcon/project-monorepo#83). It must run on every pull
request, so it has no path filter; it holds no secret and runs no code from
the pull request; and it passes only when every other workflow run on the
commit passed. The step's script is run here as the workflow runs it, with
bash, against a stand-in for `gh` that serves canned workflow runs, one
listing per call, so the waiting and the verdict are tested with no
network."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "all-checks.yml"
OWN = 999  # the workflow_id the stand-in gives this workflow's own run
WORKFLOW_IDS = {"pool-check": 1, "tests": 2, "site-build": 3, "drift-check": 4, "Running Copilot Code Review": 5}

pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="the step's script needs jq, as the runner has")


def workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def step():
    (only,) = workflow()["jobs"]["all-checks"]["steps"]
    return only


# --------------------------------------------------------------------------- #
# The shape                                                                    #
# --------------------------------------------------------------------------- #
def test_it_runs_on_every_pull_request_and_every_push_to_main():
    on = workflow()[True]
    assert on == {"pull_request": None, "push": {"branches": ["main"]}}


def test_the_job_is_named_as_branch_protection_requires_it():
    assert list(workflow()["jobs"]) == ["all-checks"]
    job = workflow()["jobs"]["all-checks"]
    assert job["name"] == "all-checks"
    assert job["timeout-minutes"] == 360  # a GitHub-hosted job's longest


def test_it_reads_workflow_runs_and_nothing_else():
    assert workflow()["permissions"] == {"actions": "read"}
    assert "permissions" not in workflow()["jobs"]["all-checks"]
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "secrets" not in text
    assert "uses:" not in text  # no checkout, no action: no code from the pull request
    assert "${{" not in step()["run"]  # what it reads comes in through env


# --------------------------------------------------------------------------- #
# The behaviour                                                                #
# --------------------------------------------------------------------------- #
def run(n, name, status="completed", conclusion="success", workflow_id=None, path=None):
    return {
        "id": n,
        "workflow_id": workflow_id if workflow_id is not None else WORKFLOW_IDS[name],
        "name": name,
        "status": status,
        "conclusion": conclusion if status == "completed" else None,
        "html_url": f"https://github.com/QuantEcon/lectures/actions/runs/{n}",
        "path": path or f".github/workflows/{name}.yml",
    }


FAKE_GH = """#!/usr/bin/env bash
# gh api PATH [--jq EXPR]: this run's own record, or the next listing.
echo "$2" >> "$FAKE/calls"
case "$2" in
  */actions/runs/*) echo 999; exit 0 ;;
esac
n=$(cat "$FAKE/count" 2>/dev/null || echo 0)
f="$FAKE/list-$n.json"
[ -f "$f" ] || f="$FAKE/list-last.json"
echo $((n + 1)) > "$FAKE/count"
cat "$f"
"""


def check(tmp_path, *listings, event="pull_request"):
    """Run the step's script; each listing is what one read of the runs
    returns, the last one repeated. Returns (exit status, output, summary,
    the API paths called)."""
    fake = tmp_path / "fake"
    fake.mkdir()
    gh = fake / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    for i, runs in enumerate(listings):
        (fake / f"list-{i}.json").write_text(json.dumps({"workflow_runs": runs}), encoding="utf-8")
    shutil.copy(fake / f"list-{len(listings) - 1}.json", fake / "list-last.json")
    summary = tmp_path / "summary.md"
    env = {
        **os.environ,
        "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
        "FAKE": str(fake),
        "GITHUB_REPOSITORY": "QuantEcon/lectures",
        "GITHUB_RUN_ID": "1",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_STEP_SUMMARY": str(summary),
        "EVENT": event,
        "HEAD_SHA": "abc123",
        "SETTLE_SECONDS": "0",
        "POLL_SECONDS": "0",
    }
    done = subprocess.run(["bash", "-eo", "pipefail", "-c", step()["run"]], env=env,
                          capture_output=True, text=True, timeout=60)
    calls = (fake / "calls").read_text(encoding="utf-8").split()
    return done.returncode, done.stdout + done.stderr, summary.read_text(encoding="utf-8"), calls


def test_a_pull_request_no_other_workflow_runs_on_passes(tmp_path):
    status, out, summary, calls = check(tmp_path, [])
    assert status == 0, out
    assert "nothing to fail" in summary
    assert "head_sha=abc123&event=pull_request" in calls[-1]


def test_it_passes_when_every_run_passed_and_ignores_its_own_and_copilots(tmp_path):
    runs = [
        run(10, "pool-check"),
        run(11, "site-build", conclusion="skipped"),
        run(12, "drift-check", conclusion="neutral"),
        run(13, "all-checks", conclusion="failure", workflow_id=OWN),  # an older run of this check
        run(14, "Running Copilot Code Review", status="in_progress", path="dynamic/agents/copilot-pull-request-reviewer"),
    ]
    status, out, summary, _ = check(tmp_path, runs)
    assert status == 0, out
    assert "pool-check" in summary and "site-build" in summary and "drift-check" in summary
    assert "all-checks" not in summary.replace("### all-checks", "") and "Copilot" not in summary


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out", "action_required", "startup_failure"])
def test_any_run_that_did_not_pass_fails_it(tmp_path, conclusion):
    status, out, summary, _ = check(tmp_path, [run(10, "pool-check"), run(11, "drift-check", conclusion=conclusion)])
    assert status == 1
    assert f"::error::drift-check: {conclusion}, https://github.com/QuantEcon/lectures/actions/runs/11" in out
    assert "::error::pool-check" not in out
    assert f"| {conclusion} |" in summary


def test_it_waits_for_a_run_in_progress(tmp_path):
    status, out, _, calls = check(
        tmp_path,
        [run(10, "pool-check"), run(11, "site-build", status="in_progress")],
        [run(10, "pool-check"), run(11, "site-build", conclusion="failure")],
    )
    assert status == 1
    assert "Still running: site-build" in out
    assert "::error::site-build: failure" in out
    assert len([c for c in calls if "head_sha=" in c]) >= 3  # waited, then read twice in agreement


def test_a_run_created_late_is_still_counted(tmp_path):
    status, out, summary, _ = check(
        tmp_path,
        [run(10, "pool-check")],
        [run(10, "pool-check"), run(11, "tests", status="queued")],
        [run(10, "pool-check"), run(11, "tests", conclusion="failure")],
    )
    assert status == 1, out
    assert "::error::tests: failure" in out and "[tests]" in summary


def test_the_newest_run_of_each_workflow_is_the_one_read(tmp_path):
    # A pull request closed and reopened starts new runs on the same commit.
    older_red = [run(10, "tests", conclusion="failure"), run(20, "tests")]
    status, out, _, _ = check(tmp_path, older_red)
    assert status == 0, out
    newer_red = [run(10, "tests"), run(20, "tests", conclusion="failure")]
    again = tmp_path / "again"
    again.mkdir()
    status, out, _, _ = check(again, newer_red)
    assert status == 1, out


def test_a_push_reads_the_push_runs(tmp_path):
    status, out, _, calls = check(tmp_path, [run(10, "site-build")], event="push")
    assert status == 0, out
    assert "head_sha=abc123&event=push" in calls[-1]
