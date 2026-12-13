""".github/workflows/relay.yml (QuantEcon/project-monorepo#81): the relay's
delivery, run by hand, to the test double (dp) and, from the relay's turn-on
at its cutover (the checklist's D12), programming's own repository.

The workflow is read as YAML and checked: its trigger, its allow-list of
targets, its permissions job by job, where the App's secrets and token are,
that no input is written into a script, and its concurrency. Then its
scripts are run as they stand in the file, with stand-ins for gh and uv: the
refusal of a target the list does not pair with the site and of a commit not
on main; the delivery, end to end on a scratch series, staging exactly the
paths it names (a file the target ignores too) and nothing the second time;
the commit as the monorepo commit's author; the merge only onto the commit
the delivery was made on, read back from GitHub; the cleanup of what it did
not merge; and the check, on a fresh checkout of the merged commit."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import GIT_ID, git
from test_relay import pool_head
from test_relay_deliver import commit_delivery, dp_repo, pool_commit_as, series_checkout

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
    full = {**{k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_CONFIG_"))}, **env,
            "GITHUB_OUTPUT": str(out),
            "PATH": os.pathsep.join([*map(str, path_dirs), os.environ.get("PATH", "")])}
    res = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script_file)], env=full,
                         capture_output=True, text=True, cwd=str(cwd or tmp_path))
    outputs = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines() if "=" in line)
    return res, outputs


def run_step(s, env, tmp_path, path_dirs=(), cwd=None):
    """A step's script with its own static ``env:`` (the values that are no
    expression, as the runner sets them) under the test's."""
    static = {k: str(v) for k, v in (s.get("env") or {}).items() if "${{" not in str(v)}
    return run_script(s["run"], {**static, **env}, tmp_path, path_dirs, cwd)


def evaluate(expression, context, cancelled=False, failed=False):
    """A step's ``if:``, as GitHub evaluates this grammar: ``always()``,
    ``cancelled()``, ``success()``, ``failure()``, ``!``, ``&&``, ``||``,
    ``==``, ``!=``, quoted strings and ``steps.<id>.outputs.<name>`` or
    ``steps.<id>.outcome`` (an unset one is the empty string); with no status
    function, GitHub reads it as ``success() && (...)``. ``failed``: an
    earlier step failed; ``cancelled``: the run was cancelled."""
    assert re.fullmatch(r"[\w\s()'!=&|.-]*", expression), f"not this grammar: {expression}"
    implicit = not re.search(r"\b(?:always|cancelled|success|failure)\(\)", expression)
    py = expression.replace("!cancelled()", "(not CANCELLED)").replace("cancelled()", "(CANCELLED)")
    py = py.replace("always()", "(True)").replace("success()", "(not CANCELLED and not FAILED)")
    py = py.replace("failure()", "(FAILED)").replace("&&", " and ").replace("||", " or ")
    py = re.sub(r"steps\.[\w-]+\.(?:outputs\.[\w-]+|outcome)", lambda m: repr(context.get(m.group(0), "")), py)
    value = bool(eval(py, {"__builtins__": {}}, {"CANCELLED": cancelled, "FAILED": failed, "True": True}))
    return value and (not implicit or not (cancelled or failed))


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


def pairs():
    """TARGETS as the target job's loop reads it: its pairs, in order."""
    return workflow()["env"]["TARGETS"].split()


def keys():
    return [pair.split("=", 1)[0] for pair in pairs()]


def test_the_targets_are_the_test_double_and_programming_from_the_relay_on():
    """The exact list, one pair per site: dp's is the test double, and
    programming, the first live series, joins when the relay is turned on
    for it (the cutover checklist's D12, QuantEcon/project-monorepo#86). The
    loop accepts a site and target that match any pair, so a second pair for
    a site would be a second repository it may be delivered to. Each site
    offered is one TARGETS pairs, offered once, and one site.yml builds."""
    assert pairs() == ["dp=QuantEcon/test-lecture-dp", "programming=QuantEcon/lecture-python-programming"]
    assert len(keys()) == len(set(keys())), keys()
    options = workflow()[True]["workflow_dispatch"]["inputs"]["site"]["options"]
    assert len(options) == len(set(options)), options
    assert set(options) == set(keys())
    for site in keys():
        assert (ROOT / "sites" / site / "site.yml").is_file(), site


def check(env, tmp_path):
    script = step("target", "Refuse a run off main")["run"]
    base = {"GITHUB_REF": "refs/heads/main", "TARGETS": workflow()["env"]["TARGETS"], "SITE": "dp",
            "TARGET": "QuantEcon/test-lecture-dp", "COMMIT": SHA}
    return run_script(script, {**base, **env}, tmp_path)


@pytest.mark.parametrize("env, repository", [
    ({}, "QuantEcon/test-lecture-dp"),
    ({"SITE": "programming", "TARGET": "QuantEcon/lecture-python-programming"}, "QuantEcon/lecture-python-programming"),
])
def test_the_listed_pair_passes_and_names_the_target(tmp_path, env, repository):
    res, outputs = check(env, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"repository": repository, "owner": "QuantEcon", "name": repository.split("/")[1]}


@pytest.mark.parametrize("env, error", [
    ({"TARGET": "QuantEcon/lecture-dp"}, "dp=QuantEcon/lecture-dp is not in TARGETS"),
    ({"TARGET": "QuantEcon/lecture-python.myst"}, "is not in TARGETS"),
    ({"SITE": "intro"}, "intro=QuantEcon/test-lecture-dp is not in TARGETS"),
    # A pair is the site and its target together: neither site reaches the other's repository.
    ({"TARGET": "QuantEcon/lecture-python-programming"}, "dp=QuantEcon/lecture-python-programming is not in TARGETS"),
    ({"SITE": "programming"}, "programming=QuantEcon/test-lecture-dp is not in TARGETS"),
    ({"SITE": "programming", "TARGET": "QuantEcon/lecture-dp"}, "programming=QuantEcon/lecture-dp is not in TARGETS"),
    ({"SITE": "programming", "TARGET": "QuantEcon/lecture-python-programming.notebooks"},
     "programming=QuantEcon/lecture-python-programming.notebooks is not in TARGETS"),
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


def test_the_token_reaches_only_the_steps_that_write_to_the_target():
    holders = {s["name"]: s["env"]["GH_TOKEN"] for job in jobs().values() for s in job.get("steps") or []
               if "GH_TOKEN" in (s.get("env") or {})}
    assert sorted(holders) == sorted(step("deliver", name)["name"] for name in (
        "Commit as the monorepo commit's author", "Merge by rebase", "Close the pull request"))
    assert set(holders.values()) == {"${{ steps.app.outputs.token }}"}
    assert "github.token" not in (WORKFLOWS / "relay.yml").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Only a merged pool state is delivered                                       #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("which, error", [
    ("main", None), ("an ancestor", None),
    ("a side branch", "is not on main (at "), ("no commit", "QuantEcon/lectures has no commit"),
])
def test_a_commit_that_is_not_on_main_is_refused(tmp_path, which, error):
    pool = tmp_path / "pool"
    pool.mkdir()
    git(pool, "init", "-q", "-b", "main")
    for name in ("first", "second"):
        git(pool, *GIT_ID, "commit", "-q", "--allow-empty", "-m", name)
    first = git(pool, "rev-parse", "HEAD~1").strip()
    git(pool, "switch", "-q", "-c", "side", first)
    git(pool, *GIT_ID, "commit", "-q", "--allow-empty", "-m", "a pull request not merged")
    side = git(pool, "rev-parse", "HEAD").strip()
    git(pool, "switch", "-q", "main")
    commit = {"main": git(pool, "rev-parse", "HEAD").strip(), "an ancestor": first, "a side branch": side,
              "no commit": "0" * 40}[which]

    res, _ = run_script(step("deliver", "Refuse a commit that is not on main")["run"],
                        {"COMMIT": commit, "GITHUB_SHA": "main's"}, tmp_path, cwd=pool)

    if error is None:
        assert res.returncode == 0, res.stdout + res.stderr
    else:
        assert res.returncode == 1 and error in res.stdout, res.stdout + res.stderr


# --------------------------------------------------------------------------- #
# A stand-in for gh                                                           #
# --------------------------------------------------------------------------- #
FAKE_GH = '''#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_LOG"], "a", encoding="utf-8") as log:
    log.write(" ".join(args) + "\\n")
path = os.environ["FAKE_GH"]
scenario = json.load(open(path, encoding="utf-8"))


def take(key):
    """The next answer to a read, the last one repeating; None is a read that fails."""
    answers = scenario[key]
    value = answers.pop(0) if len(answers) > 1 else answers[0]
    json.dump(scenario, open(path, "w", encoding="utf-8"))
    if value is None:
        sys.exit(1)
    print(value)


fields = args[args.index("--json") + 1] if "--json" in args else ""
if args[:2] == ["pr", "view"] and fields == "mergeable":
    take("mergeable")
elif args[:2] == ["pr", "view"] and fields == "state,mergeCommit":
    take("views")
elif args[:2] == ["pr", "view"] and fields == "state":
    take("states")
elif args[:2] == ["pr", "merge"]:
    sys.exit(scenario["merge_rc"])
elif args[:2] == ["pr", "close"]:
    sys.exit(scenario["close_rc"])
elif args[:2] == ["pr", "create"]:
    body = open(args[args.index("--body-file") + 1], encoding="utf-8").read()
    with open(os.environ["GH_LOG"], "a", encoding="utf-8") as log:
        log.write("BODY " + json.dumps(body) + "\\n")
    print(scenario["url"])
elif args[:3] == ["api", "-X", "DELETE"]:
    sys.exit(scenario["delete_rc"])
elif args[0] == "api" and args[1].startswith("users/"):
    print(scenario["user_id"])
elif args[0] == "api" and args[1].endswith("/git/ref/heads/main"):
    print(scenario["main"])
elif args[0] == "api" and "/commits/" in args[1]:
    print(scenario["parents"])
else:
    sys.exit(9)
'''
MERGED_VIEW = json.dumps({"state": "MERGED", "mergeCommit": {"oid": "a" * 40}})
NULL_VIEW = json.dumps({"state": "MERGED", "mergeCommit": None})
OPEN_VIEW = json.dumps({"state": "OPEN", "mergeCommit": None})


def fake_gh(tmp_path, **scenario):
    """``(bin dir, log, env)``: gh, sleep and base64 stand-ins first on PATH.
    gh answers each read from ``scenario`` and logs every call (sleep too)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "gh.log"
    log.write_text("", encoding="utf-8")
    for name, text in (("gh", FAKE_GH.replace("{python}", sys.executable)),
                       ("sleep", f'#!/bin/bash\necho sleep >> "{log}"\n'),
                       ("base64", "#!/bin/sh\ncat > /dev/null\necho ZmFrZQ==\n")):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    answers = {"mergeable": ["MERGEABLE"], "main": MADE_ON, "merge_rc": 0, "views": [MERGED_VIEW],
               "states": [json.dumps({"state": "OPEN"})], "parents": MADE_ON, "close_rc": 0, "delete_rc": 0,
               "user_id": "1234", "url": "https://github.com/QuantEcon/test-lecture-dp/pull/7", **scenario}
    (tmp_path / "gh.json").write_text(json.dumps(answers), encoding="utf-8")
    return bin_dir, log, {"FAKE_GH": str(tmp_path / "gh.json"), "GH_LOG": str(log), "GH_TOKEN": "t",
                          "REPOSITORY": "QuantEcon/test-lecture-dp"}


def calls(log):
    return log.read_text(encoding="utf-8").splitlines()


# --------------------------------------------------------------------------- #
# The merge: by rebase, only onto the commit the delivery was made on (A12),  #
# and read back from GitHub                                                   #
# --------------------------------------------------------------------------- #
def merge(tmp_path, **scenario):
    bin_dir, log, env = fake_gh(tmp_path, **scenario)
    env |= {"NUMBER": "7", "HEAD_SHA": "f" * 40, "BRANCH": "relay/dp-x", "MADE_ON": MADE_ON}
    res, outputs = run_step(step("deliver", "Merge by rebase"), env, tmp_path, [bin_dir])
    return res, outputs, calls(log)


def test_it_merges_by_rebase_while_main_is_still_the_commit_it_was_made_on(tmp_path):
    res, outputs, made = merge(tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert f"pr merge 7 -R QuantEcon/test-lecture-dp --rebase --match-head-commit {'f' * 40}" in made
    assert outputs == {"merged": "a" * 40} and "sleep" not in made


def test_it_does_not_merge_once_main_has_moved(tmp_path):
    res, outputs, made = merge(tmp_path, main="b" * 40)
    assert res.returncode == 1
    assert f"main moved from {MADE_ON} to {'b' * 40} after the delivery was made, so it is not merged" in res.stdout
    assert not any(c.startswith("pr merge") for c in made) and outputs == {}


def test_it_does_not_merge_what_is_not_mergeable_and_does_not_wait_for_it(tmp_path):
    res, outputs, made = merge(tmp_path, mergeable=["CONFLICTING"])
    assert res.returncode == 1 and "is not mergeable (CONFLICTING)" in res.stdout
    assert not any(c.startswith("pr merge") for c in made) and outputs == {}
    assert "sleep" not in made and sum("mergeable" in c for c in made) == 1


def test_it_waits_while_github_has_not_decided_whether_it_is_mergeable(tmp_path):
    res, outputs, made = merge(tmp_path, mergeable=["UNKNOWN", "UNKNOWN", "MERGEABLE"])
    assert res.returncode == 0 and outputs == {"merged": "a" * 40}
    assert made.count("sleep") == 2


def test_a_merge_onto_another_commit_fails_and_still_reports_the_merge(tmp_path):
    """Main moved between the check and the merge: the run fails, and the
    merge is recorded so the check after it runs and the close step skips."""
    res, outputs, _ = merge(tmp_path, parents="b" * 40)
    assert res.returncode == 1 and f"parents are {'b' * 40}, not {MADE_ON}" in res.stdout
    assert outputs == {"merged": "a" * 40}


@pytest.mark.parametrize("merge_rc, views, reads", [
    # The merge call fails after GitHub merged.
    (1, [MERGED_VIEW], 1),
    # A read fails, then GitHub has no merge commit yet (gh's empty line), then it has.
    (0, [None, NULL_VIEW, MERGED_VIEW], 3),
    (0, [OPEN_VIEW, MERGED_VIEW], 2),
])
def test_a_merged_delivery_is_read_back_as_merged(tmp_path, merge_rc, views, reads):
    res, outputs, made = merge(tmp_path, merge_rc=merge_rc, views=views)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"merged": "a" * 40}
    assert sum("state,mergeCommit" in c for c in made) == reads and made.count("sleep") == reads - 1
    assert ("gh pr merge exited 1, and GitHub reads" in res.stdout) == (merge_rc == 1)


@pytest.mark.parametrize("merge_rc, views", [(1, [OPEN_VIEW]), (0, [NULL_VIEW]), (0, [None])])
def test_a_delivery_not_read_as_merged_with_its_commit_fails_and_names_no_merge(tmp_path, merge_rc, views):
    res, outputs, made = merge(tmp_path, merge_rc=merge_rc, views=views)
    assert res.returncode == 1 and "is not read as merged, with its merge commit" in res.stdout
    assert outputs == {} and sum("state,mergeCommit" in c for c in made) == 12


def close(tmp_path, number="7", **scenario):
    bin_dir, log, env = fake_gh(tmp_path, **scenario)
    env |= {"NUMBER": number, "BRANCH": "relay/dp-x", "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "QuantEcon/lectures", "GITHUB_RUN_ID": "1"}
    res, outputs = run_step(step("deliver", "Close the pull request"), env, tmp_path, [bin_dir])
    assert res.returncode == 0, res.stdout + res.stderr
    return res, outputs, [c for c in calls(log) if c != "sleep" and not c.startswith("pr view")]


OPEN_STATE, MERGED_STATE = json.dumps({"state": "OPEN"}), json.dumps({"state": "MERGED"})
CLOSED_STATE = json.dumps({"state": "CLOSED"})


@pytest.mark.parametrize("number, scenario, closing, outcome", [
    ("7", {}, "pr close 7 -R QuantEcon/test-lecture-dp --delete-branch --comment", "closed"),
    ("7", {"states": [None, OPEN_STATE]}, "pr close 7 -R QuantEcon/test-lecture-dp --delete-branch --comment",
     "closed"),
    ("7", {"close_rc": 1}, "pr close 7 -R QuantEcon/test-lecture-dp --delete-branch --comment", "open"),
    ("", {}, "api -X DELETE repos/QuantEcon/test-lecture-dp/git/refs/heads/relay/dp-x", "deleted"),
    ("", {"delete_rc": 1}, "api -X DELETE repos/QuantEcon/test-lecture-dp/git/refs/heads/relay/dp-x", "left"),
])
def test_a_delivery_not_merged_leaves_no_pull_request_open_and_no_branch(tmp_path, number, scenario, closing,
                                                                         outcome):
    _, outputs, made = close(tmp_path, number, **scenario)
    assert len(made) == 1 and made[0].startswith(closing)
    assert outputs == {"outcome": outcome}


@pytest.mark.parametrize("states, outcome, said", [
    # Merged, though its merge commit could not be read: never closed, and its branch is named.
    ([None, MERGED_STATE], "merged", "is merged, though this run could not read its merge commit: it is left as it "
     "is, with its branch relay/dp-x"),
    # Closed already: gh would return 0 and leave the branch, so it is not called, and the branch is named.
    ([CLOSED_STATE], "already-closed", "was closed already, unmerged: its branch relay/dp-x is left"),
    # Never read: nothing is said to be unmerged, and nothing is closed.
    ([None], "unknown", "the state of QuantEcon/test-lecture-dp#7 could not be read: it is left as it is, with its "
     "branch relay/dp-x, so check by hand whether it merged"),
])
def test_a_pull_request_is_closed_only_when_a_read_says_it_is_open(tmp_path, states, outcome, said):
    res, outputs, made = close(tmp_path, states=states)
    assert made == [] and outputs == {"outcome": outcome}
    assert said in res.stdout


def summary(tmp_path, **env):
    out = tmp_path / "summary.md"
    base = {"SITE": "dp", "COMMIT": SHA, "REPOSITORY": "QuantEcon/test-lecture-dp", "MADE_ON": MADE_ON,
            "GITHUB_STEP_SUMMARY": str(out)}
    res, _ = run_step(step("deliver", "Write the summary"), {**base, **env}, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    return out.read_text(encoding="utf-8").splitlines()


PR = {"URL": "https://github.com/QuantEcon/test-lecture-dp/pull/7", "BRANCH": "relay/dp-x", "MERGE": "failure"}


@pytest.mark.parametrize("env, line", [
    ({**PR, "MERGED": "a" * 40, "MERGE": "success"}, f"- Merged by rebase as {'a' * 40}"),
    ({**PR, "CLOSE": "merged"}, "- Merged, but its merge commit could not be read: not checked, so check it by hand; "
     "its branch relay/dp-x is left in QuantEcon/test-lecture-dp"),
    ({**PR, "CLOSE": "closed"}, "- Not merged (failure), and closed, with its branch"),
    ({**PR, "CLOSE": "already-closed"}, "- Not merged: it was closed already, and its branch relay/dp-x is left in "
     "QuantEcon/test-lecture-dp"),
    ({**PR, "CLOSE": "open"}, "- Not merged (failure), and not closed: close it by hand, and delete its branch "
     "relay/dp-x"),
    ({**PR, "CLOSE": "unknown"}, "- Its state could not be read: check by hand whether it merged; its branch "
     "relay/dp-x is left in QuantEcon/test-lecture-dp"),
    ({"BRANCH": "relay/dp-x", "CLOSE": "deleted"}, "- No pull request was opened, and its branch relay/dp-x was "
     "deleted"),
    ({"BRANCH": "relay/dp-x", "CLOSE": "left"}, "- No pull request was opened, and its branch relay/dp-x is left in "
     "QuantEcon/test-lecture-dp: delete it by hand"),
    ({**PR, "MERGE": "cancelled"}, "- Not merged (cancelled), and the cleanup did not run: check "
     "https://github.com/QuantEcon/test-lecture-dp/pull/7 by hand"),
])
def test_the_summary_says_what_became_of_the_pull_request(tmp_path, env, line):
    lines = summary(tmp_path, **env)
    assert line in lines, lines
    assert sum(l.startswith(("- Merged", "- Not merged", "- Its state", "- No pull request")) for l in lines) == 1


def test_the_summary_of_nothing_to_deliver_names_no_pull_request(tmp_path):
    lines = summary(tmp_path, CHANGED="false", DELIVER="success")
    assert "- Nothing to deliver: no pull request" in lines
    assert not any(l.startswith(("- Merged", "- Not merged", "- Its state", "- No pull request was")) for l in lines)


MERGED_OUT = "a" * 40


@pytest.mark.parametrize("context, cancelled, failed, runs", [
    # A merge that landed and then failed its parent check (A12's race): the check still runs.
    ({"steps.deliver.outputs.changed": "true", "steps.merge.outputs.merged": MERGED_OUT,
      "steps.merge.outcome": "failure"}, False, True, True),
    ({"steps.deliver.outputs.changed": "true", "steps.merge.outputs.merged": MERGED_OUT,
      "steps.merge.outcome": "success"}, False, False, True),
    ({"steps.deliver.outputs.changed": "false", "steps.deliver.outcome": "success"}, False, False, True),
    ({"steps.deliver.outputs.changed": "true", "steps.merge.outcome": "failure"}, False, True, False),
    ({"steps.deliver.outcome": "failure"}, False, True, False),
    ({"steps.deliver.outputs.changed": "true", "steps.merge.outputs.merged": MERGED_OUT}, True, False, False),
])
def test_the_check_runs_after_every_merge_that_landed_and_after_nothing_to_deliver(context, cancelled, failed,
                                                                                  runs):
    assert evaluate(step("deliver", "Check the series")["if"], context, cancelled, failed) is runs


@pytest.mark.parametrize("context, cancelled, failed, runs", [
    # The merge step failed, or the run was cancelled, with a branch pushed and nothing merged.
    ({"steps.pr.outputs.branch": "relay/dp-x", "steps.merge.outcome": "failure"}, False, True, True),
    ({"steps.pr.outputs.branch": "relay/dp-x"}, True, False, True),
    ({"steps.pr.outputs.branch": "relay/dp-x", "steps.merge.outputs.merged": MERGED_OUT}, False, True, False),
    ({}, False, True, False),
])
def test_the_cleanup_runs_for_a_pushed_branch_not_merged(context, cancelled, failed, runs):
    assert evaluate(step("deliver", "Close the pull request")["if"], context, cancelled, failed) is runs


def test_the_close_and_the_check_follow_the_merge():
    check = step("deliver", "Check the series")
    assert ('tools/relay diff "$SITE" --at "$COMMIT" --against checked --delivered "$MADE_ON" --strict'
            in check["run"])


def test_every_step_that_holds_the_token_runs_no_hook():
    for name in ("Commit as the monorepo commit's author", "Merge by rebase", "Close the pull request"):
        env = step("deliver", name)["env"]
        assert (env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]) == (
            "1", "core.hooksPath", "/dev/null"), name


# --------------------------------------------------------------------------- #
# The delivery step, end to end on a scratch series (E1, E5)                  #
# --------------------------------------------------------------------------- #
@pytest.fixture
def fake_uv_script(tmp_path):
    """A ``uv`` first on PATH that runs ``uv run --script TOOL ARGS`` with this
    interpreter, offline, and then, as a tool that wrote more than it should
    would, writes the file ``STRAY`` and adds the paths ``NAME`` (a JSON
    list) to the plan's."""
    bin_dir = tmp_path / "uv-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(
        f"#!{sys.executable}\n"
        "import json, os, subprocess, sys\n"
        "args = sys.argv[1:]\n"
        "assert args[:2] == ['run', '--script'], args\n"
        "rc = subprocess.call([sys.executable, *args[2:]])\n"
        "if os.environ.get('STRAY'):\n"
        "    open(os.environ['STRAY'], 'w').write('stray\\n')\n"
        "if os.environ.get('NAME'):\n"
        "    plan = json.load(open('plan.json'))\n"
        "    plan['paths'] = sorted(plan['paths'] + json.loads(os.environ['NAME']))\n"
        "    json.dump(plan, open('plan.json', 'w'))\n"
        "sys.exit(rc)\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    return bin_dir


def deliver_step(repo, at, made_on, bin_dir, tmp_path, **env):
    env = {"SITE": "dp", "COMMIT": at, "MADE_ON": made_on, **env}
    return run_step(step("deliver", "Transform, lint and overlay"), env, tmp_path, [bin_dir], cwd=repo.root)


def target_of(repo, series):
    """The workflow's clone of the target, at its main."""
    target = repo.root / "target"
    git(repo.root, "clone", "-q", str(series), str(target))
    return target, git(target, "rev-parse", "HEAD").strip()


def plan_of(repo):
    return json.loads((repo.root / "plan.json").read_text(encoding="utf-8"))


def staged(target):
    return sorted(git(target, "diff", "--cached", "--name-only", "--no-renames").split())


def test_the_delivery_step_delivers_then_finds_nothing_to_deliver(make_repo, tmp_path, fake_uv_script):
    repo = dp_repo(make_repo)
    series, _ = series_checkout(repo, "dp")
    target, made_on = target_of(repo, series)
    at = pool_head(repo)

    res, outputs = deliver_step(repo, at, made_on, fake_uv_script, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"changed": "true"}
    assert staged(target) == plan_of(repo)["paths"]
    assert ".relay/delivered.json" in staged(target) and "lectures/lqcontrol.md" in staged(target)

    made_on = commit_delivery(target, plan_of(repo))
    res, outputs = deliver_step(repo, at, made_on, fake_uv_script, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"changed": "false"} and "Nothing to deliver" in res.stdout and plan_of(repo)["paths"] == []


def ignoring_series(repo, ignore, attributes=None):
    """dp's repository with ``.gitignore`` (and ``.gitattributes``) lines, and
    without the lecture ``gone`` (when the site has it), which the delivery
    then adds."""
    series, _ = series_checkout(repo, "dp")
    (series / ".gitignore").write_text(ignore, encoding="utf-8")
    if attributes:
        (series / ".gitattributes").write_text(attributes, encoding="utf-8")
    (series / "lectures" / "gone.md").unlink(missing_ok=True)
    git(series, "add", "-A")
    if attributes:
        git(series, "add", "--renormalize", ".")
    git(series, *GIT_ID, "commit", "-q", "-m", "the series ignores some paths")
    return series


def test_a_delivered_file_the_target_ignores_is_committed(make_repo, tmp_path, fake_uv_script):
    """S1: `git add -A` would leave a new file the target's .gitignore matches
    out of the commit; the delivery stages every path it names."""
    repo = dp_repo(make_repo, extra=("gone",))
    series = ignoring_series(repo, "lectures/gone.md\n.relay/\n")
    target, made_on = target_of(repo, series)

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path)

    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"changed": "true"}
    assert {"lectures/gone.md", ".relay/delivered.json"} <= set(staged(target))
    assert staged(target) == plan_of(repo)["paths"]


@pytest.mark.parametrize("stray", ["README.md", "notes.txt", "build.log", "lectures/stray.md", "lectures/build.log"])
def test_a_change_the_delivery_does_not_name_stops_it(make_repo, tmp_path, fake_uv_script, stray):
    """Outside lectures/ and .relay/, or inside and not named, ignored or not:
    the checkout must hold nothing but what is staged."""
    repo = dp_repo(make_repo)
    series = ignoring_series(repo, "*.log\n")
    target, made_on = target_of(repo, series)

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path, STRAY=str(target / stray))

    assert res.returncode == 1, res.stdout + res.stderr
    assert "the checkout holds changes the delivery does not commit" in res.stdout and stray in res.stdout
    assert outputs == {} and stray not in staged(target)


@pytest.mark.parametrize("named, stray", [
    # Written and named, as the review's case: the step refuses it before anything is staged.
    ("README.md", "README.md"),
    ("environment.yml", None),
    ("lectures/../README.md", "README.md"),
    ("/etc/hosts", None),
    ("lectures//x.md", None),
    ("lectures/./x.md", None),
    (".relay/other.json", None),
    ("lectures", None),
    ("lectures/a\\b.md", None),
    ("lectures/a\nb.md", None),
])
def test_a_path_the_delivery_names_outside_lectures_and_the_record_stops_it(make_repo, tmp_path, fake_uv_script,
                                                                            named, stray):
    repo = dp_repo(make_repo)
    series, _ = series_checkout(repo, "dp")
    target, made_on = target_of(repo, series)
    env = {"NAME": json.dumps([named])} | ({"STRAY": str(target / stray)} if stray else {})

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path, **env)

    assert res.returncode == 1, res.stdout + res.stderr
    assert "the delivery names a path outside lectures/ and .relay/delivered.json, or one that is not plain" in res.stdout
    assert named in res.stdout.split("or one that is not plain, so nothing is delivered:", 1)[1]
    assert outputs == {} and staged(target) == []


def test_a_file_committed_with_other_bytes_than_written_stops_the_delivery(make_repo, tmp_path, fake_uv_script):
    """A target whose `*.md text` rule would commit a CRLF page as LF is
    refused before any token: the check after the merge would find it only
    once the delivery had merged."""
    repo = dp_repo(make_repo)
    series = ignoring_series(repo, "", attributes="*.md text\n")
    target, made_on = target_of(repo, series)
    (repo.root / "sites" / "dp" / "intro.md").write_bytes(b"# dp, written with CRLF\r\nA page.\r\n")

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path)

    assert res.returncode == 1, res.stdout + res.stderr
    assert ("lectures/intro.md would be committed with other bytes than the delivery wrote, most likely by a rule in "
            "the target's .gitattributes") in res.stdout
    assert "or by LFS" in res.stdout and outputs == {}


def test_what_is_staged_must_be_what_the_delivery_names(make_repo, tmp_path, fake_uv_script):
    """A target whose line-ending rule makes a written file the same as its
    main stages less than the delivery names: refused, not delivered short."""
    repo = dp_repo(make_repo)
    series = ignoring_series(repo, "", attributes="*.md text eol=crlf\n")
    target, made_on = target_of(repo, series)

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path)

    assert res.returncode == 1, res.stdout + res.stderr
    assert "what is staged is not what the delivery names" in res.stdout and outputs == {}


def test_the_delivery_step_fails_on_a_lint_refusal(make_repo, tmp_path, fake_uv_script):
    repo = dp_repo(make_repo)
    lecture = repo.pool("kalman.md")
    lecture.write_text(lecture.read_text(encoding="utf-8") + "\nSee {doc}`nowhere:kalman`.\n", encoding="utf-8")
    series, _ = series_checkout(repo, "dp")
    target, made_on = target_of(repo, series)

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path)

    assert res.returncode == 1 and "::error::the lint refused the delivery" in res.stdout
    assert outputs == {} and git(target, "status", "--porcelain") == ""


# --------------------------------------------------------------------------- #
# The commit, as the workflow makes it (A11)                                  #
# --------------------------------------------------------------------------- #
def commit_step(repo, at, made_on, tmp_path, bin_dir, env):
    env = env | {"APP_SLUG": "quantecon-lectures", "SITE": "dp", "COMMIT": at, "MADE_ON": made_on,
                 "GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_SERVER_URL": "https://github.com",
                 "GITHUB_REPOSITORY": "QuantEcon/lectures"}
    return run_step(step("deliver", "Commit as the monorepo commit's author"), env, tmp_path, [bin_dir],
                    cwd=repo.root)


def staged_delivery(make_repo, tmp_path, fake_uv_script):
    repo = dp_repo(make_repo)
    series, _ = series_checkout(repo, "dp")
    target, made_on = target_of(repo, series)
    at = pool_commit_as(repo, "Fixes: #12, tidy kalman (#34)")
    res, outputs = deliver_step(repo, at, made_on, fake_uv_script, tmp_path)
    assert res.returncode == 0 and outputs == {"changed": "true"}, res.stdout + res.stderr
    return repo, series, target, at, made_on


def test_the_commit_step_records_the_monorepo_commits_author_and_the_trailer(make_repo, tmp_path, fake_uv_script):
    repo, series, target, at, made_on = staged_delivery(make_repo, tmp_path, fake_uv_script)
    # Hooks an earlier step could have left in the clone: none may run while the token is in the step.
    leaked = tmp_path / "leaked"
    for hook in ("pre-commit", "commit-msg", "pre-push"):
        (target / ".git" / "hooks" / hook).write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    for hook in ("post-checkout", "reference-transaction"):
        (target / ".git" / "hooks" / hook).write_text(
            f'#!/bin/sh\necho "{hook} $GH_TOKEN $GIT_CONFIG_VALUE_1" >> "{leaked}"\n', encoding="utf-8")
    for hook in (target / ".git" / "hooks").iterdir():
        hook.chmod(0o755)
    bin_dir, log, env = fake_gh(tmp_path)
    plan = plan_of(repo)

    res, outputs = commit_step(repo, at, made_on, tmp_path, bin_dir, env)

    assert res.returncode == 0, res.stdout + res.stderr
    assert not leaked.exists(), leaked.read_text(encoding="utf-8")
    head = git(target, "rev-parse", "HEAD").strip()
    branch = f"relay/dp-{at[:12]}-77-2"
    assert outputs == {"head": head, "branch": branch, "url": "https://github.com/QuantEcon/test-lecture-dp/pull/7",
                       "number": "7"}
    shown = git(target, "log", "-1", "--format=%an <%ae>%n%aI%n%cn <%ce>%n%P%n%(trailers:key=Relayed-from,valueonly)")
    assert shown.strip().splitlines() == [
        "Ada Author <ada@example.org>", "2026-12-01T10:00:00+11:00",
        "quantecon-lectures[bot] <1234+quantecon-lectures[bot]@users.noreply.github.com>", made_on,
        f"QuantEcon/lectures@{at} (QuantEcon/lectures#34)"]
    assert git(target, "log", "-1", "--format=%B") == plan["message"] + "\n"
    assert git(series, "rev-parse", f"refs/heads/{branch}").strip() == head
    made = calls(log)
    create = next(c for c in made if c.startswith("pr create"))
    assert create.startswith(f"pr create -R QuantEcon/test-lecture-dp --base main --head {branch} --title "
                             f"{plan['title']} --body-file")
    body = json.loads(next(c for c in made if c.startswith("BODY "))[len("BODY "):])
    assert f"QuantEcon/lectures@{at} (QuantEcon/lectures#34)" in body
    assert "project-monorepo" not in body and not re.search(r"(?<![\w/.-])#\d", body)


def test_a_failed_push_still_names_the_branch_for_the_cleanup(make_repo, tmp_path, fake_uv_script):
    repo, _, target, at, made_on = staged_delivery(make_repo, tmp_path, fake_uv_script)
    git(target, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    bin_dir, log, env = fake_gh(tmp_path)

    res, outputs = commit_step(repo, at, made_on, tmp_path, bin_dir, env)

    assert res.returncode != 0
    assert outputs == {"head": git(target, "rev-parse", "HEAD").strip(), "branch": f"relay/dp-{at[:12]}-77-2"}
    assert not any(c.startswith("pr create") for c in calls(log))


# --------------------------------------------------------------------------- #
# The check after the merge reads GitHub's commit, not the working tree (S1)  #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("merged, returncode", [("every path", 0), ("without the ignored file", 1)])
def test_the_check_reads_a_fresh_checkout_of_the_merged_commit(make_repo, tmp_path, fake_uv_script, merged,
                                                               returncode):
    repo = dp_repo(make_repo, extra=("gone",))
    series = ignoring_series(repo, "lectures/gone.md\n")
    target, made_on = target_of(repo, series)
    at = pool_head(repo)
    res, _ = deliver_step(repo, at, made_on, fake_uv_script, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    # GitHub, as a bare repository the workflow's https://github.com/ addresses reach.
    github = tmp_path / "github"
    bare = github / "QuantEcon" / "test-lecture-dp.git"
    bare.parent.mkdir(parents=True)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(bare, "config", "uploadpack.allowAnySHA1InWant", "true")
    if merged != "every path":  # what `git add -A` made of the delivery, with the file left in the working tree
        git(target, "reset", "-q", "--", "lectures/gone.md")
    git(target, *GIT_ID, "commit", "-q", "-m", "the delivery")
    git(target, "push", "-q", str(bare), "HEAD:refs/heads/main")
    assert (target / "lectures" / "gone.md").is_file()
    env = {"SITE": "dp", "COMMIT": at, "REPOSITORY": "QuantEcon/test-lecture-dp", "MADE_ON": made_on,
           "MERGED": git(target, "rev-parse", "HEAD").strip(), "GIT_CONFIG_COUNT": "1",
           "GIT_CONFIG_KEY_0": f"url.{github.as_uri()}/.insteadOf", "GIT_CONFIG_VALUE_0": "https://github.com/"}

    res, _ = run_script(step("deliver", "Check the series")["run"], env, tmp_path, [fake_uv_script], cwd=repo.root)

    assert res.returncode == returncode, res.stdout + res.stderr
    if returncode:
        assert "lectures/gone.md" in res.stdout
