""".github/workflows/relay.yml (QuantEcon/project-monorepo#81): the relay's
delivery, run by hand, to the test double alone.

The workflow is read as YAML and checked: its trigger, its allow-list of
targets, its permissions job by job, where the App's secrets and token are,
that no input is written into a script, and its concurrency. Then its
scripts are run as they stand in the file: the refusal of a target the list
does not pair with the site, the merge only onto the commit the delivery was
made on (with a stand-in for gh), and the delivery itself, end to end on a
scratch series, with nothing to deliver the second time."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import git
from test_relay import pool_head
from test_relay_deliver import commit_delivery, dp_repo, series_checkout

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
SHA = "c614e6cd99d8054f1e0a4a17c988d99e7b181c27"
MADE_ON = "be408d19303f96d1cdc0c83d7c7fa5457c8747fe"


def workflow():
    return yaml.safe_load((WORKFLOWS / "relay.yml").read_text(encoding="utf-8"))


def jobs():
    return workflow()["jobs"]


def step(job, name_start):
    found = [s for s in jobs()[job]["steps"] if s.get("name", "").startswith(name_start)]
    assert len(found) == 1, name_start
    return found[0]


def run_script(script, env, tmp_path, path_dirs=(), cwd=None):
    """A step's script, run as GitHub runs it (``shell: bash``), with its
    ``GITHUB_OUTPUT``. Returns (result, the outputs)."""
    out = tmp_path / "github-output"
    out.write_text("", encoding="utf-8")
    script_file = tmp_path / "step.sh"
    script_file.write_text(script, encoding="utf-8")
    full = {**{k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}, **env,
            "GITHUB_OUTPUT": str(out),
            "PATH": os.pathsep.join([*map(str, path_dirs), os.environ.get("PATH", "")])}
    res = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script_file)], env=full,
                         capture_output=True, text=True, cwd=str(cwd or tmp_path))
    outputs = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines() if "=" in line)
    return res, outputs


# --------------------------------------------------------------------------- #
# Trigger and targets (A10)                                                   #
# --------------------------------------------------------------------------- #
def test_it_runs_only_when_a_person_dispatches_it():
    """The trigger on a merged pool pull request waits for the test double's
    run (the design's E1 to E11), so dispatch is the only one."""
    on = workflow()[True]
    assert list(on) == ["workflow_dispatch"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert sorted(inputs) == ["commit", "site", "target"]
    assert all(i["required"] is True for i in inputs.values())
    assert inputs["site"]["type"] == "choice" and inputs["target"]["type"] == inputs["commit"]["type"] == "string"
    assert "#   pull_request:\n#     types: [closed]" in (WORKFLOWS / "relay.yml").read_text(encoding="utf-8")


def targets():
    return dict(pair.split("=", 1) for pair in workflow()["env"]["TARGETS"].split())


def test_the_only_target_is_the_test_double():
    assert targets() == {"dp": "QuantEcon/test-lecture-dp"}
    assert workflow()[True]["workflow_dispatch"]["inputs"]["site"]["options"] == sorted(targets())


def check(env, tmp_path):
    script = step("target", "Refuse a run off main")["run"]
    base = {"GITHUB_REF": "refs/heads/main", "TARGETS": workflow()["env"]["TARGETS"], "SITE": "dp",
            "TARGET": "QuantEcon/test-lecture-dp", "COMMIT": SHA}
    return run_script(script, {**base, **env}, tmp_path)


def test_the_listed_pair_passes_and_names_the_target(tmp_path):
    res, outputs = check({}, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"repository": "QuantEcon/test-lecture-dp", "owner": "QuantEcon", "name": "test-lecture-dp"}


@pytest.mark.parametrize("env, error", [
    ({"TARGET": "QuantEcon/lecture-dp"}, "dp=QuantEcon/lecture-dp is not in TARGETS"),
    ({"TARGET": "QuantEcon/lecture-python.myst"}, "is not in TARGETS"),
    ({"SITE": "intro"}, "intro=QuantEcon/test-lecture-dp is not in TARGETS"),
    ({"TARGET": "QuantEcon/test-lecture-dp extra"}, "target must be a repository, as owner/name"),
    ({"TARGET": "QuantEcon/test-lecture-dp\n::warning::x"}, "target must be a repository, as owner/name"),
    ({"TARGET": "dp=QuantEcon/test-lecture-dp"}, "target must be a repository, as owner/name"),
    ({"COMMIT": SHA[:7]}, "commit must be a full 40-character SHA"),
    ({"COMMIT": f"{SHA} --help"}, "commit must be a full 40-character SHA"),
    ({"GITHUB_REF": "refs/heads/relay-deliver"}, "relay runs from main alone"),
])
def test_a_target_the_list_does_not_pair_with_the_site_is_refused_before_any_token(tmp_path, env, error):
    res, outputs = check(env, tmp_path)
    assert res.returncode == 1 and error in res.stdout, res.stdout + res.stderr
    assert outputs == {}


def test_no_token_and_no_secret_before_the_target_is_checked():
    target = yaml.safe_dump(jobs()["target"])
    assert "secrets." not in target and "create-github-app-token" not in target and "environment" not in jobs()["target"]
    assert jobs()["deliver"]["needs"] == "target"


# --------------------------------------------------------------------------- #
# Permissions, the token, the secrets                                         #
# --------------------------------------------------------------------------- #
def test_no_permissions_at_the_top_and_each_jobs_least():
    assert workflow()["permissions"] == {}
    assert {name: job.get("permissions") for name, job in jobs().items()} == {
        "target": {},
        "deliver": {"contents": "read"},
    }
    assert jobs()["deliver"]["environment"] == "lectures-app"


def test_the_token_is_for_the_target_alone_with_contents_and_pull_requests_write():
    mint = step("deliver", "Mint the App's token")
    assert mint["uses"] == "actions/create-github-app-token@v3"
    assert mint["with"] == {
        "app-id": "${{ secrets.LECTURES_APP_ID }}",
        "private-key": "${{ secrets.LECTURES_APP_PRIVATE_KEY }}",
        "owner": "${{ needs.target.outputs.owner }}",
        "repositories": "${{ needs.target.outputs.name }}",
        "permission-contents": "write",
        "permission-pull-requests": "write",
    }
    steps = jobs()["deliver"]["steps"]
    holders = [s["name"] for s in steps if "secrets." in yaml.safe_dump(s)]
    assert holders == [mint["name"]]
    # Minted only once there is something to deliver, after the delivery is made.
    names = [s["name"] for s in steps]
    assert names.index(mint["name"]) > names.index(step("deliver", "Transform, lint and overlay")["name"])
    for s in steps[:names.index(mint["name"])]:
        assert "steps.app" not in yaml.safe_dump(s), s["name"]


def test_nothing_to_deliver_mints_no_token_and_opens_no_pull_request():
    for name in ("Mint the App's token", "Commit as the monorepo commit's author", "Merge by rebase"):
        assert step("deliver", name)["if"] == "steps.deliver.outputs.changed == 'true'", name
    assert "steps.deliver.outputs.changed == 'false'" in step("deliver", "Check the series")["if"]


def test_every_checkout_leaves_no_credential_and_every_action_is_one_already_used():
    used = set()
    for path in WORKFLOWS.glob("*.yml"):
        if path.name != "relay.yml":
            used |= set(re.findall(r"uses:\s*(\S+@\S+)", path.read_text(encoding="utf-8")))
    ours = {s["uses"] for job in jobs().values() for s in job.get("steps") or [] if "uses" in s}
    assert ours <= used, ours - used
    checkout = step("deliver", "Checkout")
    assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}


# --------------------------------------------------------------------------- #
# Inputs reach a script only through env:                                      #
# --------------------------------------------------------------------------- #
def test_no_expression_is_written_into_a_script():
    for name, job in jobs().items():
        for s in job.get("steps") or []:
            assert "${{" not in s.get("run", ""), (name, s.get("name"))


def test_every_input_reaches_a_step_through_its_env():
    for name, job in jobs().items():
        assert "inputs." not in yaml.safe_dump({k: v for k, v in job.items() if k != "steps"}), name
        for s in job.get("steps") or []:
            rest = {k: v for k, v in s.items() if k != "env"}
            assert "inputs." not in yaml.safe_dump(rest), (name, s.get("name"))
    uses = [v for job in jobs().values() for s in job.get("steps") or [] for v in (s.get("env") or {}).values()
            if "inputs." in str(v)]
    assert sorted(set(uses)) == ["${{ inputs.commit }}", "${{ inputs.site }}", "${{ inputs.target }}"]


# --------------------------------------------------------------------------- #
# Concurrency: deliveries to one target queue in order                        #
# --------------------------------------------------------------------------- #
def test_one_group_per_target_never_cancelled_every_waiting_run_kept():
    assert workflow()["concurrency"] == {"group": "relay-${{ inputs.target }}", "cancel-in-progress": False,
                                         "queue": "max"}
    assert all("concurrency" not in job for job in jobs().values())


# --------------------------------------------------------------------------- #
# The merge: by rebase, only onto the commit the delivery was made on (A12)   #
# --------------------------------------------------------------------------- #
FAKE_GH = """#!/bin/bash
printf '%s\\n' "$*" >> "$GH_LOG"
case "$*" in
  "pr view "*"--json mergeable "*) echo "$FAKE_MERGEABLE" ;;
  "pr view "*"--json mergeCommit "*) echo "$FAKE_MERGED" ;;
  "pr merge "*) ;;
  "pr close "*) ;;
  "api -X DELETE "*) ;;
  "api repos/"*"/git/ref/heads/main "*) echo "$FAKE_MAIN" ;;
  "api repos/"*"/commits/"*) echo "$FAKE_PARENTS" ;;
  *) echo "unexpected: $*" >&2; exit 9 ;;
esac
"""


def fake_gh(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, text in (("gh", FAKE_GH), ("sleep", "#!/bin/bash\n")):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    log = tmp_path / "gh.log"
    log.write_text("", encoding="utf-8")
    return bin_dir, log


def merge(tmp_path, main=MADE_ON, parents=MADE_ON, mergeable="MERGEABLE"):
    bin_dir, log = fake_gh(tmp_path)
    env = {"GH_TOKEN": "t", "REPOSITORY": "QuantEcon/test-lecture-dp", "NUMBER": "7", "HEAD_SHA": "f" * 40,
           "BRANCH": "relay/dp-x", "MADE_ON": MADE_ON, "GH_LOG": str(log), "FAKE_MAIN": main,
           "FAKE_PARENTS": parents, "FAKE_MERGED": "a" * 40, "FAKE_MERGEABLE": mergeable}
    res, outputs = run_script(step("deliver", "Merge by rebase")["run"], env, tmp_path, [bin_dir])
    return res, outputs, log.read_text(encoding="utf-8").splitlines()


def test_it_merges_by_rebase_while_main_is_still_the_commit_it_was_made_on(tmp_path):
    res, outputs, calls = merge(tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert f"pr merge 7 -R QuantEcon/test-lecture-dp --rebase --match-head-commit {'f' * 40}" in calls
    assert outputs == {"merged": "a" * 40}


def test_it_does_not_merge_once_main_has_moved(tmp_path):
    res, outputs, calls = merge(tmp_path, main="b" * 40)
    assert res.returncode == 1
    assert f"main moved from {MADE_ON} to {'b' * 40} after the delivery was made, so it is not merged" in res.stdout
    assert not any(c.startswith("pr merge") for c in calls) and outputs == {}


def test_it_does_not_merge_what_is_not_mergeable(tmp_path):
    res, outputs, calls = merge(tmp_path, mergeable="CONFLICTING")
    assert res.returncode == 1 and "is not mergeable (CONFLICTING)" in res.stdout
    assert not any(c.startswith("pr merge") for c in calls) and outputs == {}


def test_a_merge_onto_another_commit_fails_and_still_reports_the_merge(tmp_path):
    """Main moved between the check and the merge: the run fails, and the
    merge is recorded so the check after it runs and the close step skips."""
    res, outputs, _ = merge(tmp_path, parents="b" * 40)
    assert res.returncode == 1 and f"parents are {'b' * 40}, not {MADE_ON}" in res.stdout
    assert outputs == {"merged": "a" * 40}


@pytest.mark.parametrize("number, call", [
    ("7", "pr close 7 -R QuantEcon/test-lecture-dp --delete-branch --comment"),
    ("", "api -X DELETE repos/QuantEcon/test-lecture-dp/git/refs/heads/relay/dp-x"),
])
def test_a_delivery_not_merged_leaves_no_pull_request_open_and_no_branch(tmp_path, number, call):
    bin_dir, log = fake_gh(tmp_path)
    env = {"GH_TOKEN": "t", "REPOSITORY": "QuantEcon/test-lecture-dp", "NUMBER": number, "BRANCH": "relay/dp-x",
           "GH_LOG": str(log), "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "QuantEcon/lectures",
           "GITHUB_RUN_ID": "1"}
    res, _ = run_script(step("deliver", "Close the pull request")["run"], env, tmp_path, [bin_dir])
    assert res.returncode == 0, res.stdout + res.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert len(calls) == 1 and calls[0].startswith(call)


def test_the_close_and_the_check_follow_the_merge():
    assert step("deliver", "Close the pull request")["if"] == (
        "always() && steps.pr.outputs.branch != '' && steps.merge.outputs.merged == ''")
    check = step("deliver", "Check the series")
    assert check["if"].startswith("!cancelled() && ")
    assert ('tools/relay diff "$SITE" --at "$COMMIT" --against target --delivered "$MADE_ON" --strict'
            in check["run"])
    assert 'git -C target checkout -q --detach "$MERGED"' in check["run"]


# --------------------------------------------------------------------------- #
# The delivery step, end to end on a scratch series (E1, E5)                  #
# --------------------------------------------------------------------------- #
@pytest.fixture
def fake_uv_script(tmp_path):
    """A ``uv`` first on PATH that runs ``uv run --script TOOL ARGS`` with this
    interpreter, offline."""
    bin_dir = tmp_path / "uv-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(
        f'#!/bin/bash\n[ "$1 $2" = "run --script" ] || exit 9\nshift 2\nexec {sys.executable} "$@"\n',
        encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    return bin_dir


def deliver_step(repo, at, made_on, bin_dir, tmp_path):
    env = {"SITE": "dp", "COMMIT": at, "MADE_ON": made_on}
    return run_script(step("deliver", "Transform, lint and overlay")["run"], env, tmp_path, [bin_dir], cwd=repo.root)


def test_the_delivery_step_delivers_then_finds_nothing_to_deliver(make_repo, tmp_path, fake_uv_script):
    repo = dp_repo(make_repo)
    series, _ = series_checkout(repo, "dp")
    git(repo.root, "clone", "-q", str(series), str(repo.root / "target"))
    target = repo.root / "target"
    made_on = git(target, "rev-parse", "HEAD").strip()
    at = pool_head(repo)

    res, outputs = deliver_step(repo, at, made_on, fake_uv_script, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"changed": "true"}
    staged = git(target, "diff", "--cached", "--name-only").split()
    assert ".relay/delivered.json" in staged and "lectures/lqcontrol.md" in staged
    assert all(p.startswith(("lectures/", ".relay/")) for p in staged)

    made_on = commit_delivery(target, json.loads((repo.root / "plan.json").read_text(encoding="utf-8")))
    res, outputs = deliver_step(repo, at, made_on, fake_uv_script, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"changed": "false"} and "Nothing to deliver" in res.stdout


def test_the_delivery_step_fails_on_a_lint_refusal(make_repo, tmp_path, fake_uv_script):
    repo = dp_repo(make_repo)
    lecture = repo.pool("kalman.md")
    lecture.write_text(lecture.read_text(encoding="utf-8") + "\nSee {doc}`nowhere:kalman`.\n", encoding="utf-8")
    series, _ = series_checkout(repo, "dp")
    git(repo.root, "clone", "-q", str(series), str(repo.root / "target"))
    made_on = git(repo.root / "target", "rev-parse", "HEAD").strip()

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path)

    assert res.returncode == 1 and "::error::the lint refused the delivery" in res.stdout
    assert outputs == {} and git(repo.root / "target", "status", "--porcelain") == ""
