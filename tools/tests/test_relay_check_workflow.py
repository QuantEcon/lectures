""".github/workflows/relay-check.yml: the relay's daily diff and the watch
after a cutover, both read-only (QuantEcon/project-monorepo#81 and #82).

The workflow is read as YAML and checked: it runs after a drift-check that
did not run for a pull request, and by hand; it has no permissions at the
top, and each job reads the repository and keeps its issues (issues: write
is its only write); it holds no secret, pushes nothing and dispatches
nothing. Then its scripts are run as they stand in the file, with a
stand-in for uv: the mirror is rebuilt for the series the tool names and no
other (none when every series has cut over), and issues are kept only on a
run from main."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
SYNC_STEP = "Reconstruct the mirror of each series the relay is checked for"
DIFF_STEP = "Compare the relay of the pool with each series"
WATCH_STEP = "Watch each series inside its watch after its cutover"
PENDING_STEP = "List the pool commits each target is owed, late after the grace period"


def read(name):
    # PyYAML reads the key `on` as True.
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def workflow():
    return read("relay-check.yml")


def step(job, name):
    return next(s for s in workflow()["jobs"][job]["steps"] if s.get("name") == name)


def test_it_runs_after_a_drift_check_on_main_and_by_hand():
    on = workflow()[True]
    assert sorted(on) == ["workflow_dispatch", "workflow_run"]
    assert on["workflow_run"] == {"workflows": ["drift-check"], "types": ["completed"], "branches": ["main"]}
    assert on["workflow_dispatch"] is None
    # workflow_run names the workflow it follows by its name, and that one follows the sync.
    assert read("drift-check.yml")["name"] == "drift-check"
    assert read("drift-check.yml")[True]["workflow_run"]["workflows"] == ["sync"]


def test_never_after_a_drift_check_that_ran_for_a_pull_request():
    for name, job in workflow()["jobs"].items():
        assert job["if"] == ("${{ github.event_name != 'workflow_run' || "
                             "github.event.workflow_run.event != 'pull_request' }}"), name


def test_no_permissions_at_the_top_and_each_job_reads_and_keeps_its_issues():
    assert workflow()["permissions"] == {}
    assert sorted(workflow()["jobs"]) == ["diff", "pending", "watch"]
    for name, job in workflow()["jobs"].items():
        assert job["permissions"] == {"contents": "read", "issues": "write"}, name


def test_it_holds_no_secret_pushes_nothing_and_dispatches_nothing():
    text = (WORKFLOWS / "relay-check.yml").read_text(encoding="utf-8")
    assert "secrets" not in text
    body = yaml.safe_dump(workflow()["jobs"])
    for word in ("lectures-app", "LECTURES_APP", "create-github-app-token", "git push", "gh workflow",
                 "/dispatches", "gh release", "contents: write", "GH_PAT", "PERSONAL"):
        assert word not in body, word
    for name, job in workflow()["jobs"].items():
        assert "environment" not in job, name
        for s in job["steps"]:
            if str(s.get("uses", "")).startswith("actions/checkout@"):
                # The morning check reads the pool's history since each target's last delivery.
                assert s["with"] == {"persist-credentials": False, **({"fetch-depth": 0} if name == "pending" else {})}
    holders = [(job, s["name"]) for job, j in workflow()["jobs"].items() for s in j["steps"]
               if "GH_TOKEN" in (s.get("env") or {})]
    assert holders == [("diff", DIFF_STEP), ("watch", WATCH_STEP), ("pending", PENDING_STEP)]
    for job, name in holders:
        assert step(job, name)["env"] == {"GH_TOKEN": "${{ github.token }}"}


def test_one_run_at_a_time_never_cancelled():
    assert workflow()["concurrency"] == {"group": "relay-check", "cancel-in-progress": False}


def test_no_expression_is_written_into_a_script():
    for job in workflow()["jobs"].values():
        for s in job["steps"]:
            assert "${{" not in s.get("run", ""), s.get("name")


def test_every_action_is_one_this_repository_already_uses_at_the_same_ref():
    used = set()
    for path in WORKFLOWS.glob("*.yml"):
        if path.name != "relay-check.yml":
            used |= set(re.findall(r"uses:\s*(\S+@\S+)", path.read_text(encoding="utf-8")))
    ours = {s["uses"] for job in workflow()["jobs"].values() for s in job["steps"] if "uses" in s}
    assert ours <= used, ours - used


def test_the_comparison_runs_when_a_mirror_could_not_be_rebuilt():
    # The tool reports a series whose mirror lags its pin as an error of its own and checks the others.
    assert step("diff", DIFF_STEP)["if"] == "success() || failure()"
    assert "if" not in step("diff", SYNC_STEP)
    assert step("diff", "Keep the report")["if"] == "success() || failure()"


def test_the_watch_is_kept_on_only_by_an_edit_here():
    assert workflow()["env"] == {"WATCH_THROUGH": "", "PENDING_GRACE_HOURS": "6"}
    assert '--through="$WATCH_THROUGH"' in step("watch", WATCH_STEP)["run"]


# --------------------------------------------------------------------------- #
# The scripts, run as they stand                                               #
# --------------------------------------------------------------------------- #
@pytest.fixture
def fake_uv(tmp_path):
    """A ``uv`` first on PATH that logs its arguments, prints SERIES for
    ``tools/relay-check series`` (or fails when SERIES_RC says so), and
    exits 0 for anything else."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    uv = bin_dir / "uv"
    uv.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(log)!r}, 'a').write(' '.join(args) + '\\n')\n"
        "if args[-2:] == ['tools/relay-check', 'series']:\n"
        "    print(os.environ.get('SERIES', ''))\n"
        "    sys.exit(int(os.environ.get('SERIES_RC', '0')))\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    return bin_dir, log


def run_step(script, bin_dir, tmp_path, **env):
    base = {"PATH": f"{bin_dir}:/usr/bin:/bin", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
            "WATCH_THROUGH": "", **env}
    return subprocess.run(["bash", "-eo", "pipefail", "-c", script], capture_output=True, text=True, env=base,
                          cwd=tmp_path)


@pytest.mark.parametrize("series, synced", [
    ("intro programming intermediate advanced jax", "run --script tools/sync intro programming intermediate advanced jax"),
    ("programming", "run --script tools/sync programming"),
])
def test_the_mirror_is_rebuilt_for_the_series_the_tool_names(fake_uv, tmp_path, series, synced):
    bin_dir, log = fake_uv
    res = run_step(step("diff", SYNC_STEP)["run"], bin_dir, tmp_path, SERIES=series)
    assert res.returncode == 0, res.stderr
    assert log.read_text().splitlines() == ["run --script tools/relay-check series", synced]


def test_no_mirror_when_every_series_has_cut_over(fake_uv, tmp_path):
    # tools/sync with no series would rebuild every mirror.
    bin_dir, log = fake_uv
    res = run_step(step("diff", SYNC_STEP)["run"], bin_dir, tmp_path, SERIES="")
    assert res.returncode == 0, res.stderr
    assert log.read_text().splitlines() == ["run --script tools/relay-check series"]
    assert "no mirror to reconstruct" in res.stdout


def test_a_series_list_that_cannot_be_read_fails_the_step(fake_uv, tmp_path):
    bin_dir, log = fake_uv
    res = run_step(step("diff", SYNC_STEP)["run"], bin_dir, tmp_path, SERIES="intro", SERIES_RC="2")
    assert res.returncode != 0
    assert log.read_text().splitlines() == ["run --script tools/relay-check series"]


@pytest.mark.parametrize("ref, how", [("refs/heads/main", "--issues"), ("refs/heads/a-branch", "--print-issues"),
                                      ("refs/heads/main-x", "--print-issues")])
@pytest.mark.parametrize("job, name, command", [
    ("diff", DIFF_STEP, "run --script tools/relay-check diff --summary {summary} --json relay-check-diff.json"),
    ("watch", WATCH_STEP, "run --script tools/relay-check watch --through= --summary {summary} --json "
                          "relay-check-watch.json"),
])
def test_issues_are_kept_only_on_a_run_from_main(fake_uv, tmp_path, ref, how, job, name, command):
    bin_dir, log = fake_uv
    res = run_step(step(job, name)["run"], bin_dir, tmp_path, GITHUB_REF=ref)
    assert res.returncode == 0, res.stderr
    assert log.read_text().splitlines() == [command.format(summary=tmp_path / "summary.md") + f" {how}"]


# --------------------------------------------------------------------------- #
# The morning check (QuantEcon/project-monorepo#81)                           #
# --------------------------------------------------------------------------- #
def test_the_morning_check_reads_relays_targets_and_keeps_its_issues_only_from_main(fake_uv, tmp_path):
    run = step("pending", PENDING_STEP)["run"]
    assert '--grace "$PENDING_GRACE_HOURS"' in run and "--summary" in run
    assert "TARGETS" not in yaml.safe_dump(workflow())  # read from relay.yml by the tool, so a new target needs no edit here
    assert step("pending", "Keep the report")["if"] == "success() || failure()"
    bin_dir, log = fake_uv
    for ref, how in (("refs/heads/main", "--issues"), ("refs/heads/relay-auto", "--print-issues")):
        log.write_text("", encoding="utf-8")
        res = subprocess.run(["bash", "-eo", "pipefail", "-c", run], capture_output=True, text=True,
                             env={"PATH": f"{bin_dir}:/usr/bin:/bin", "GITHUB_REF": ref, "PENDING_GRACE_HOURS": "6",
                                  "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md")})
        assert res.returncode == 0, res.stderr
        assert log.read_text(encoding="utf-8").split()[-1] == how
