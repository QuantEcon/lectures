"""all-checks.yml, the one check branch protection on main requires (the
author kit, QuantEcon/project-monorepo#83). It must run on every pull
request, so it has no path filter; it holds no secret and runs no code from
the pull request; and it passes only when every other workflow run on the
commit passed. The step's script is run here as the runner runs it (`bash
-e` on the script as a file, the default shell, with the step's own env),
against a stand-in for `gh` that serves canned workflow runs, one listing
per call, and one for `sleep` that records each wait, so the waiting and
the verdict are tested with no network. What a run of the script cannot
see (where the commit, event and head come from, and nothing that would
let the job pass whatever the script does) is held by the shape tests."""

import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "all-checks.yml"
OWN = 999  # the workflow_id the stand-in gives this workflow's own run
WORKFLOW_IDS = {"pool-check": 1, "tests": 2, "site-build": 3, "drift-check": 4, "Running Copilot Code Review": 5}
# A run's head, (repository, branch): the pull request's in these tests, and
# main for a push.
PR_HEAD = ("QuantEcon/lectures", "author-kit")
PUSH_HEAD = ("QuantEcon/lectures", "main")
FORK_HEAD = ("someone/lectures", "patch-1")
PR = 167  # this pull request's number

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


def test_it_reads_the_pull_requests_head_not_the_merge_commit():
    # On a pull request github.sha is the test merge commit, which no run
    # has as its head: reading it would find no run and pass every time.
    # The head's repository and branch select this pull request's runs
    # (WHICH RUNS in the header); for a push, this repository's main.
    expressions = {k: v for k, v in step()["env"].items() if "${{" in v}
    assert expressions == {
        "GH_TOKEN": "${{ github.token }}",
        "EVENT": "${{ github.event_name }}",
        "HEAD_SHA": "${{ github.event.pull_request.head.sha || github.sha }}",
        "HEAD_REPO": "${{ github.event.pull_request.head.repo.full_name || github.repository }}",
        "HEAD_BRANCH": "${{ github.event.pull_request.head.ref || github.ref_name }}",
        "PR_NUMBER": "${{ github.event.pull_request.number }}",
    }


def test_nothing_lets_the_job_pass_whatever_the_script_does():
    # continue-on-error passes a failed step or job, and a job skipped by
    # `if:` counts as passed for a required check; a shell or defaults
    # would run the script other than as these tests run it. So the
    # workflow, the job and the step have these keys and no others.
    assert set(workflow()) == {"name", True, "permissions", "concurrency", "jobs"}
    assert set(workflow()["jobs"]["all-checks"]) == {"name", "runs-on", "timeout-minutes", "steps"}
    assert set(step()) == {"name", "env", "run"}


def test_the_script_sets_its_own_strict_mode_and_the_jobs_limit():
    # The runner's default is `bash -e` alone: without pipefail and -u the
    # script must set them, and it does so first.
    assert step()["run"].splitlines()[0] == "set -euo pipefail"
    assert int(step()["env"]["TIMEOUT_MINUTES"]) == workflow()["jobs"]["all-checks"]["timeout-minutes"]


# --------------------------------------------------------------------------- #
# The behaviour                                                                #
# --------------------------------------------------------------------------- #
def run(n, name, status="completed", conclusion="success", workflow_id=None, path=None, head=PR_HEAD, prs=()):
    return {
        "id": n,
        "workflow_id": workflow_id if workflow_id is not None else WORKFLOW_IDS[name],
        "name": name,
        "status": status,
        "conclusion": conclusion if status == "completed" else None,
        "html_url": f"https://github.com/QuantEcon/lectures/actions/runs/{n}",
        "path": path or f".github/workflows/{name}.yml",
        "head_repository": {"full_name": head[0]},
        "head_branch": head[1],
        "pull_requests": list(prs),
    }


def pr(number, base="main", head=PR_HEAD):
    """One of a run's pull_requests, as GitHub gives it: a pull request open
    from the run's head, whichever pull request started the run. GitHub
    lists none on a fork's runs."""
    repo = {"id": 1, "name": head[0].split("/")[1], "url": f"https://api.github.com/repos/{head[0]}"}
    return {
        "id": 5000 + number,
        "number": number,
        "url": f"https://api.github.com/repos/QuantEcon/lectures/pulls/{number}",
        "head": {"ref": head[1], "sha": "abc123", "repo": repo},
        "base": {"ref": base, "sha": "def456", "repo": repo},
    }


class Pages(list):
    """A listing that the API gives in several pages, each a list of runs."""


class Fail(str):
    """A reply that is a failure, given as gh's message for it."""


# gh prints a failed call's body on stdout and its message on stderr, and
# exits 1 (gh 2.106: "gh: Not Found (HTTP 404)"); a network failure has no
# HTTP status.
FAKE_GH = """#!/usr/bin/env bash
# gh api [--paginate] PATH [--jq EXPR]: the rate limit, or the next reply
# for a listing, the last one repeated; one page of it (a line) unless
# --paginate asks for every page, as gh prints them, one after another.
path=""
every=""
while [ $# -gt 0 ]; do
  case "$1" in
    --jq) shift ;;
    --paginate) every=1 ;;
    api|-*) ;;
    *) [ -n "$path" ] || path=$1 ;;
  esac
  shift
done
echo "$path" >> "$FAKE/calls"
case "$path" in
  rate_limit) cat "$FAKE/rate"; exit 0 ;;
esac
n=$(cat "$FAKE/count" 2>/dev/null || echo 0)
echo $((n + 1)) > "$FAKE/count"
f="$FAKE/list-$n"
[ -f "$f.json" ] || [ -f "$f.err" ] || f="$FAKE/list-last"
if [ -f "$f.err" ]; then
  echo '{"message": "a failure"}'
  echo "gh: $(cat "$f.err")" >&2
  exit 1
fi
if [ -n "$every" ]; then cat "$f.json"; else head -n 1 "$f.json"; fi
"""

# The script's waits are recorded, not slept, so it runs with the
# workflow's own timings.
FAKE_SLEEP = """#!/usr/bin/env bash
echo "$1" >> "$FAKE/sleeps"
"""


def check(tmp_path, *listings, event="pull_request", missing=0, rate=None, head=None, own_prs=()):
    """Run the step's script; each listing is what one read of the runs
    returns (a list of runs, Pages, or a Fail), the last one repeated. This
    run itself (id 1) is added to the last page of each, except the first
    `missing` reads, listing `own_prs` as its pull_requests. `rate` is what
    the rate_limit endpoint gives: (remaining, seconds to the reset). `head`
    is the pull request's head, or main's for a push. Returns (exit status, output,
    summary, the API paths called); `slept(tmp_path)` gives the waits."""
    head = head or (PR_HEAD if event == "pull_request" else PUSH_HEAD)
    fake = tmp_path / "fake"
    fake.mkdir()
    for name, text in (("gh", FAKE_GH), ("sleep", FAKE_SLEEP)):
        tool = fake / name
        tool.write_text(text, encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    for i, listing in enumerate([*listings, listings[-1]]):
        name = f"list-{i if i < len(listings) else 'last'}"
        if isinstance(listing, Fail):
            (fake / f"{name}.err").write_text(listing, encoding="utf-8")
            continue
        pages = [list(page) for page in listing] if isinstance(listing, Pages) else [list(listing)]
        if i >= missing:
            pages[-1].append(run(1, "all-checks", status="in_progress", workflow_id=OWN, head=head, prs=own_prs))
        text = "".join(json.dumps({"workflow_runs": page}) + "\n" for page in pages)
        (fake / f"{name}.json").write_text(text, encoding="utf-8")
    remaining, reset_in = rate or (5000, 3600)
    (fake / "rate").write_text(f"{remaining} {int(time.time()) + reset_in}\n", encoding="utf-8")
    summary = tmp_path / "summary.md"
    summary.touch()
    timings = {k: v for k, v in step()["env"].items() if "${{" not in v}
    env = {
        **os.environ,
        **timings,
        "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
        "FAKE": str(fake),
        "GITHUB_REPOSITORY": "QuantEcon/lectures",
        "GITHUB_RUN_ID": "1",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_STEP_SUMMARY": str(summary),
        "EVENT": event,
        "HEAD_SHA": "abc123",
        "HEAD_REPO": head[0],
        "HEAD_BRANCH": head[1],
        "PR_NUMBER": str(PR) if event == "pull_request" else "",  # as the expression gives it on a push
    }
    # As the runner runs a `run:` with no shell: the script in a file, `bash -e {0}`.
    script = tmp_path / "step.sh"
    script.write_text(step()["run"], encoding="utf-8")
    done = subprocess.run(["bash", "-e", str(script)], env=env, capture_output=True, text=True, timeout=60)
    calls = (fake / "calls").read_text(encoding="utf-8").split()
    return done.returncode, done.stdout + done.stderr, summary.read_text(encoding="utf-8"), calls


def slept(tmp_path):
    waits = tmp_path / "fake" / "sleeps"
    return [int(s) for s in waits.read_text(encoding="utf-8").split()] if waits.exists() else []


def reads(calls):
    return [c for c in calls if "head_sha=" in c]


def test_a_pull_request_no_other_workflow_runs_on_passes(tmp_path):
    status, out, summary, calls = check(tmp_path, [])
    assert status == 0, out
    assert "nothing to fail" in summary
    assert "head_sha=abc123&event=pull_request" in calls[-1]
    assert "exclude_pull_requests" not in calls[-1]  # each run's pull_requests are read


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


@pytest.mark.parametrize("status", ["queued", "waiting", "pending", "requested", "in_progress"])
def test_a_run_that_has_not_completed_is_waited_for(tmp_path, status):
    status_, out, summary, calls = check(
        tmp_path,
        [run(10, "pool-check"), run(11, "tests", status=status)],
        [run(10, "pool-check"), run(11, "tests", status=status)],
        [run(10, "pool-check"), run(11, "tests")],
    )
    assert status_ == 0, out
    assert out.count("Still running: tests") == 2
    assert "| success |" in summary and "None" not in summary
    assert len(reads(calls)) == 4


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
    status, out, _, calls = check(tmp_path, [run(10, "site-build", head=PUSH_HEAD)], event="push")
    assert status == 0, out
    assert "head_sha=abc123&event=push" in calls[-1]


# --------------------------------------------------------------------------- #
# An API failure: tried again while it may pass, and never a pass             #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("failure", [
    "Server Error (HTTP 502)",
    "You have exceeded a secondary rate limit. Please wait a few minutes before you try again. (HTTP 403)",
    "API rate limit exceeded (HTTP 429)",
    'Get "https://api.github.com/repos/QuantEcon/lectures/actions/runs": read: connection reset by peer',
])
def test_a_failed_read_that_may_pass_is_tried_again_after_a_minute(tmp_path, failure):
    status, out, _, calls = check(tmp_path, Fail(failure), [run(10, "tests")])
    assert status == 0, out
    assert failure in out and "Trying again in 60s (try 2 of 5)" in out
    assert slept(tmp_path)[:2] == [30, 60]  # the settle, then the retry
    assert len(reads(calls)) == 3  # failed, then two reads in agreement


def test_a_read_that_keeps_failing_fails_it_after_five_tries(tmp_path):
    status, out, summary, calls = check(tmp_path, Fail("Server Error (HTTP 503)"))
    assert status == 1
    assert "::error::Could not read the workflow runs from the API." in out
    assert "Passed" not in out and summary == ""
    assert len(reads(calls)) == 5
    assert slept(tmp_path) == [30, 60, 120, 240, 480]  # the settle, then each retry twice as long


def test_a_client_error_is_not_tried_again(tmp_path):
    status, out, _, calls = check(tmp_path, Fail("Not Found (HTTP 404)"))
    assert status == 1
    assert "::error::Could not read the workflow runs from the API." in out and "Passed" not in out
    assert len(reads(calls)) == 1 and slept(tmp_path) == [30]


def test_a_spent_rate_limit_is_waited_out_when_it_resets_in_time(tmp_path):
    status, out, _, calls = check(tmp_path, Fail("API rate limit exceeded for installation ID 1. (HTTP 403)"),
                                  [run(10, "tests")], rate=(0, 1800))
    assert status == 0, out
    assert "rate limit is spent" in out
    assert 1795 <= slept(tmp_path)[1] <= 1805  # until the reset, not a minute
    assert "rate_limit" in calls


def test_a_rate_limit_that_resets_after_the_jobs_limit_fails_it_at_once(tmp_path):
    status, out, _, _ = check(tmp_path, Fail("API rate limit exceeded for installation ID 1. (HTTP 403)"),
                              [run(10, "tests")], rate=(0, 7 * 3600))
    assert status == 1
    assert "would run past this job's limit" in out and "Passed" not in out
    assert slept(tmp_path) == [30]


# --------------------------------------------------------------------------- #
# Which runs: this pull request's, not another's on the same commit           #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("other", [
    ("someone/lectures", "author-kit"),  # a fork that pushed this commit to a branch of the same name
    ("someone/lectures", "patch-1"),
    ("QuantEcon/lectures", "another-branch"),  # this commit on another branch here
])
def test_another_pull_requests_runs_on_the_same_commit_are_not_read(tmp_path, other):
    # Newer than this pull request's, and awaiting approval, as a fork's are.
    theirs = [run(20, "tests", conclusion="action_required", head=other),
              run(21, "site-build", status="queued", head=other)]
    status, out, summary, _ = check(tmp_path, [run(10, "tests"), *theirs])
    assert status == 0, out
    assert "[tests]" in summary and "site-build" not in summary and "runs/20" not in summary
    # and a newer green run of theirs does not hide this pull request's red one
    again = tmp_path / "again"
    again.mkdir()
    status, out, _, _ = check(again, [run(10, "tests", conclusion="failure"), run(20, "tests", head=other)])
    assert status == 1, out
    assert "::error::tests: failure, https://github.com/QuantEcon/lectures/actions/runs/10" in out


def test_a_push_reads_mains_runs_alone(tmp_path):
    other = ("QuantEcon/lectures", "another-branch")  # the same commit pushed to another branch
    status, out, summary, _ = check(tmp_path, [run(10, "site-build", head=PUSH_HEAD),
                                               run(20, "site-build", conclusion="failure", head=other)], event="push")
    assert status == 0, out
    assert "runs/10" in summary and "runs/20" not in summary


@pytest.mark.parametrize("listed", ["every pull request open from the head", "only the one that started it"])
def test_a_second_pull_request_from_this_branch_cannot_hide_this_ones_failure(tmp_path, listed):
    # This branch open as this pull request into main and as 168 into
    # another base: a run of each workflow for each, on the same commit,
    # repository, branch and event. GitHub lists on each run every pull
    # request open from its head, so it cannot say which run is whose, and
    # every run is read; were it to list only the one that started the run,
    # the other's would not be read at all.
    both = [pr(PR), pr(168, base="release")]
    shared = listed.startswith("every")
    mine, theirs = (both, both) if shared else ([pr(PR)], [pr(168, base="release")])
    status, out, summary, _ = check(tmp_path, [run(10, "tests", conclusion="failure", prs=mine),
                                               run(20, "tests", prs=theirs)], own_prs=mine)
    assert status == 1, out
    assert "::error::tests: failure, https://github.com/QuantEcon/lectures/actions/runs/10" in out
    assert ("list #168 too" in out and "list #168 too" in summary) == shared
    # and when every run of both passed, so does this check
    again = tmp_path / "again"
    again.mkdir()
    status, out, summary, _ = check(again, [run(10, "tests", prs=mine), run(20, "tests", prs=theirs)], own_prs=mine)
    assert status == 0, out
    assert ("runs/20" in summary) == shared


def test_a_forks_runs_listing_no_pull_request_are_read_by_repository_and_branch(tmp_path):
    # GitHub lists no pull request on a fork's runs: its repository and
    # branch select them, as before (WHICH RUNS: a fork's branch open as two
    # pull requests at once is the case that remains).
    status, out, summary, _ = check(tmp_path, [run(10, "tests", conclusion="failure", head=FORK_HEAD),
                                               run(20, "site-build", head=("someone/lectures", "patch-2"))],
                                    head=FORK_HEAD)
    assert status == 1, out
    assert "::error::tests: failure, https://github.com/QuantEcon/lectures/actions/runs/10" in out
    assert "runs/20" not in summary


@pytest.mark.parametrize("head", [PR_HEAD, FORK_HEAD])
def test_a_run_listing_another_pull_request_and_not_this_one_is_never_read(tmp_path, head):
    # Its pull requests say whose it is, even on a fork's head, where GitHub
    # normally lists none.
    own = [pr(PR)] if head == PR_HEAD else []
    status, out, summary, _ = check(tmp_path, [run(10, "tests", head=head, prs=own),
                                               run(20, "tests", conclusion="failure", head=head, prs=[pr(168, head=head)]),
                                               run(21, "site-build", conclusion="failure", head=head, prs=[pr(169, head=head)])],
                                    head=head, own_prs=own)
    assert status == 0, out
    assert "runs/10" in summary and "runs/20" not in summary and "site-build" not in summary


def test_a_push_reads_its_runs_whatever_pull_requests_they_list(tmp_path):
    # A pull request open from main is listed on main's runs; a push is no
    # pull request's, so the newest run of each workflow is read, as before.
    listed = [pr(170, base="release", head=PUSH_HEAD)]
    status, out, summary, _ = check(tmp_path, [run(10, "site-build", conclusion="failure", head=PUSH_HEAD, prs=listed),
                                               run(20, "site-build", head=PUSH_HEAD, prs=listed)],
                                    event="push", own_prs=listed)
    assert status == 0, out
    assert "runs/20" in summary and "runs/10" not in summary


def test_every_page_of_the_listing_is_read(tmp_path):
    status, out, _, _ = check(tmp_path, Pages([[run(30, "tests")], [run(10, "pool-check", conclusion="failure")]]))
    assert status == 1
    assert "::error::pool-check: failure" in out
    again = tmp_path / "again"
    again.mkdir()
    status, out, summary, _ = check(again, Pages([[run(30, "tests")], [run(10, "pool-check")]]))
    assert status == 0, out
    assert "[tests]" in summary and "[pool-check]" in summary


@pytest.mark.parametrize("listing", [[], [run(10, "tests")]])
def test_it_fails_when_this_run_is_not_among_the_runs_read(tmp_path, listing):
    # A listing cut short, or a selection that matches nothing, is not
    # "no other workflow ran".
    status, out, summary, calls = check(tmp_path, listing, missing=99)
    assert status == 1
    assert "::error::This run is not among the runs read for QuantEcon/lectures, branch author-kit" in out
    assert "Passed" not in out and summary == ""
    assert len(reads(calls)) == 5


def test_this_run_listing_this_pull_request_is_among_the_runs_read(tmp_path):
    # GitHub lists this pull request on this run, as on each of its runs.
    status, out, summary, _ = check(tmp_path, [run(10, "tests", prs=[pr(PR)])], own_prs=[pr(PR)])
    assert status == 0, out
    assert "runs/10" in summary


def test_this_run_appearing_late_in_the_listing_is_waited_for(tmp_path):
    listing = [run(10, "tests")]
    status, out, _, calls = check(tmp_path, listing, listing, listing, missing=2)
    assert status == 0, out
    assert "This run is not among the runs read yet." in out
    assert len(reads(calls)) == 4  # twice without it, then two reads in agreement
