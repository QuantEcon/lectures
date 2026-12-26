""".github/workflows/relay.yml (QuantEcon/project-monorepo#81): the relay's
delivery, on each push to main and by hand, to the test double (dp) and,
from the relay's turn-on at its cutover (the checklist's D12), programming's
own repository.

The workflow is read as YAML and checked: its trigger, its allow-list of
targets, its permissions job by job, where the App's secrets and token are,
that no input is written into a script, and its concurrency. Then its
scripts are run as they stand in the file, with stand-ins for gh and uv: the
refusal of a target the list does not pair with the site and of a commit not
on main; the delivery, end to end on a scratch series, staging exactly the
paths it names (a file the target ignores too) and nothing the second time;
the commit as the monorepo commit's author; the merge, with the App's bypass
of the target's ruleset and only onto the commit the delivery was made on,
read back from GitHub; the cleanup of what it did not merge; and the check,
on a fresh checkout of the merged commit."""

from __future__ import annotations

import json
import os
import re
import shlex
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
def test_it_runs_on_each_push_to_main_and_by_dispatch_never_for_a_pull_request():
    """A push to main runs main's code alone and is admitted to the
    lectures-app environment; a pull_request run's ref is refs/pull/N/merge,
    which the environment refuses, and pull_request_target would run with
    secrets on a pull request's event."""
    on = workflow()[True]
    assert sorted(on) == ["push", "workflow_dispatch"]
    assert on["push"] == {"branches": ["main"]}
    inputs = on["workflow_dispatch"]["inputs"]
    assert sorted(inputs) == ["commit", "fold-earlier", "overwrite-edits", "release-hold", "site", "target"]
    assert all(inputs[k]["required"] is True for k in ("commit", "site", "target"))
    assert inputs["site"]["type"] == "choice" and inputs["target"]["type"] == inputs["commit"]["type"] == "string"
    for k in ("fold-earlier", "overwrite-edits", "release-hold"):
        assert inputs[k] == {**inputs[k], "required": False, "type": "boolean", "default": False}, k


def pairs():
    """TARGETS as the plan job's target step reads it: its pairs, in order."""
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
    script = step("plan", "Refuse a run off main")["run"]
    base = {"GITHUB_REF": "refs/heads/main", "TARGETS": workflow()["env"]["TARGETS"], "SITE": "dp",
            "TARGET": "QuantEcon/test-lecture-dp", "COMMIT": SHA, "EVENT": "workflow_dispatch"}
    return run_script(script, {**base, **env}, tmp_path)


@pytest.mark.parametrize("env, pair", [
    ({}, "dp=QuantEcon/test-lecture-dp"),
    ({"SITE": "programming", "TARGET": "QuantEcon/lecture-python-programming"},
     "programming=QuantEcon/lecture-python-programming"),
])
def test_the_listed_pair_passes_and_names_the_target(tmp_path, env, pair):
    """A dispatch names one pair, which alone is planned."""
    res, outputs = check(env, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"pairs": pair}


def test_a_push_reaches_every_target_and_no_input_is_read(tmp_path):
    res, outputs = check({"EVENT": "push", "SITE": "", "TARGET": "", "COMMIT": "", "TARGETS": "dp=a/b x=c/d"},
                         tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"pairs": "dp=a/b x=c/d"}
    res, outputs = check({"EVENT": "push", "GITHUB_REF": "refs/heads/other"}, tmp_path)
    assert res.returncode == 1 and "relay runs from main alone" in res.stdout and outputs == {}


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
    plan = yaml.safe_dump(jobs()["plan"])
    assert "secrets." not in plan and "create-github-app-token" not in plan and "environment" not in jobs()["plan"]
    assert jobs()["deliver"]["needs"] == "plan"


# --------------------------------------------------------------------------- #
# Permissions, the token, the secrets                                         #
# --------------------------------------------------------------------------- #
def test_no_permissions_at_the_top_and_each_jobs_least():
    assert workflow()["permissions"] == {}
    assert {name: job.get("permissions") for name, job in jobs().items()} == {
        "plan": {"contents": "read"},
        # issues and pull-requests: write for the notices alone, which only the deliver job posts (a comment on a
        # pull request needs pull-requests: write).
        "deliver": {"contents": "read", "issues": "write", "pull-requests": "write"},
    }
    assert jobs()["deliver"]["environment"] == "lectures-app"


def test_the_token_is_for_the_target_alone_with_contents_and_pull_requests_write():
    mint = step("deliver", "Mint the App's token")
    assert mint["uses"] == "actions/create-github-app-token@v3"
    assert mint["with"] == {
        "app-id": "${{ secrets.LECTURES_APP_ID }}",
        "private-key": "${{ secrets.LECTURES_APP_PRIVATE_KEY }}",
        "owner": "${{ matrix.owner }}",
        "repositories": "${{ matrix.name }}",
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
    assert sorted(set(uses)) == ["${{ inputs.commit }}", "${{ inputs.fold-earlier }}", "${{ inputs.overwrite-edits }}",
                                 "${{ inputs.release-hold }}", "${{ inputs.site }}", "${{ inputs.target }}"]
    # Read in the plan alone; each slot reads its matrix.
    assert "inputs." not in yaml.safe_dump(jobs()["deliver"])


# --------------------------------------------------------------------------- #
# Concurrency: deliveries to one target queue in order                        #
# --------------------------------------------------------------------------- #
def test_one_group_for_every_run_never_cancelled_every_waiting_run_kept_and_one_slot_at_a_time():
    """A push run and a dispatch to the same target never deliver at once."""
    assert workflow()["concurrency"] == {"group": "relay", "cancel-in-progress": False, "queue": "max"}
    assert all("concurrency" not in job for job in jobs().values())
    assert jobs()["deliver"]["strategy"] == {"matrix": "${{ fromJSON(needs.plan.outputs.matrix) }}",
                                             "max-parallel": 1, "fail-fast": False}
    assert jobs()["deliver"]["if"] == ("${{ !cancelled() && needs.plan.outputs.count != '' && "
                                       "needs.plan.outputs.count != '0' }}")


def test_the_token_reaches_only_the_steps_that_write_to_the_target():
    holders = {s["name"]: s["env"]["GH_TOKEN"] for job in jobs().values() for s in job.get("steps") or []
               if "steps.app.outputs.token" in str((s.get("env") or {}).get("GH_TOKEN"))}
    assert sorted(holders) == sorted(step("deliver", name)["name"] for name in (
        "Commit as the monorepo commit's author", "Merge by rebase", "Close the pull request"))
    assert set(holders.values()) == {"${{ steps.app.outputs.token }}"}


def test_github_token_reaches_only_the_steps_that_read_the_api_or_post_a_notice():
    holders = {(name, s["name"]) for name, job in jobs().items() for s in job.get("steps") or []
               if "${{ github.token }}" in yaml.safe_dump(s)}
    assert holders == {("plan", step("plan", "Plan the deliveries")["name"]),
                       ("deliver", step("deliver", "Check the target before the delivery")["name"]),
                       ("deliver", step("deliver", "Post the notice")["name"])}
    for _, name in holders:
        assert "steps.app" not in yaml.safe_dump(next(s for j in jobs().values() for s in j["steps"]
                                                      if s.get("name") == name))


# --------------------------------------------------------------------------- #
# Only a merged pool state is delivered                                       #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("which, error", [
    ("main", None), ("an ancestor", None), ("the merge", None),
    ("a side branch", "is not on main's first-parent line (at "),
    ("a merged side branch", "is not on main's first-parent line (at "),
    ("no commit", "QuantEcon/lectures has no commit"),
])
def test_a_commit_that_is_not_on_main_is_refused(tmp_path, which, error):
    """Only main's first-parent line: a commit of a branch merged into main is
    an ancestor of main, but main never held its state."""
    pool = tmp_path / "pool"
    pool.mkdir()
    git(pool, "init", "-q", "-b", "main")
    for name in ("first", "second"):
        git(pool, *GIT_ID, "commit", "-q", "--allow-empty", "-m", name)
    first = git(pool, "rev-parse", "HEAD~1").strip()
    git(pool, "switch", "-q", "-c", "side", first)
    git(pool, *GIT_ID, "commit", "-q", "--allow-empty", "-m", "a pull request not merged")
    side = git(pool, "rev-parse", "HEAD").strip()
    git(pool, "switch", "-q", "-c", "merged", first)
    git(pool, *GIT_ID, "commit", "-q", "--allow-empty", "-m", "a pull request merged with a merge commit")
    merged = git(pool, "rev-parse", "HEAD").strip()
    git(pool, "switch", "-q", "main")
    git(pool, *GIT_ID, "merge", "-q", "--no-ff", "merged", "-m", "Merge pull request #95")
    commit = {"main": git(pool, "rev-parse", "HEAD~1").strip(), "an ancestor": first,
              "the merge": git(pool, "rev-parse", "HEAD").strip(), "a side branch": side,
              "a merged side branch": merged, "no commit": "0" * 40}[which]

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
def merge(tmp_path, by_hand="false", **scenario):
    bin_dir, log, env = fake_gh(tmp_path, **scenario)
    env |= {"NUMBER": "7", "HEAD_SHA": "f" * 40, "BRANCH": "relay/dp-x", "MADE_ON": MADE_ON, "BY_HAND": by_hand}
    res, outputs = run_step(step("deliver", "Merge by rebase"), env, tmp_path, [bin_dir])
    return res, outputs, calls(log)


def test_it_merges_by_rebase_while_main_is_still_the_commit_it_was_made_on(tmp_path):
    res, outputs, made = merge(tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert f"pr merge 7 -R QuantEcon/test-lecture-dp --rebase --admin --match-head-commit {'f' * 40}" in made
    assert outputs == {"merged": "a" * 40} and "sleep" not in made


def merge_command():
    """The merge step's ``gh pr merge`` line, as shell words, and the step."""
    s = step("deliver", "Merge by rebase")
    [line] = [ln for ln in s["run"].splitlines() if ln.strip().startswith("gh pr merge ")]
    return shlex.split(line), s


def test_the_merge_asks_for_the_apps_bypass_by_rebase_and_only_of_the_pushed_head():
    """The target's ruleset freezes main for all but its bypass actors (the
    App and the admins, through a pull request), and gh refuses a merge the
    base branch policy blocks unless asked to bypass it: the first end-to-end
    test's delivery, QuantEcon/test-lecture-dp#17, read MERGEABLE and was
    still not merged ("the base branch policy prohibits the merge"). So the
    merge asks for the bypass, still by rebase, only of the commit the step
    pushed, and never as auto-merge or with another method."""
    words, _ = merge_command()
    assert words[:6] == ["gh", "pr", "merge", "$NUMBER", "-R", "$REPOSITORY"]
    assert "--admin" in words and "--rebase" in words
    assert words[words.index("--match-head-commit") + 1] == "$HEAD_SHA"
    assert not {"--auto", "--squash", "-s", "--merge", "-m", "--delete-branch", "-d"} & set(words)


def test_the_bypass_is_asked_for_once_on_the_apps_own_delivery_pull_request():
    """The admin flag is in the repository's workflows exactly once, in
    relay.yml: on the merge of the pull request the step before opened with
    the App's token, for the target alone, with --rebase and
    --match-head-commit "$HEAD_SHA" on the same call. A second use anywhere
    (another call, a comment, an input, or another workflow, several of
    which mint the App's token too) fails."""
    files = sorted(p for p in WORKFLOWS.iterdir() if p.is_file())
    assert WORKFLOWS / "relay.yml" in files
    uses = [(p.name, ln.strip()) for p in files for ln in p.read_text(encoding="utf-8").splitlines() if "--admin" in ln]
    assert [(name, ln.count("--admin")) for name, ln in uses] == [("relay.yml", 1)], uses
    words, s = merge_command()
    assert "--admin" in words and "--rebase" in words
    assert words[words.index("--match-head-commit") + 1] == "$HEAD_SHA"
    assert s["env"]["GH_TOKEN"] == "${{ steps.app.outputs.token }}"
    assert s["env"]["NUMBER"] == "${{ steps.pr.outputs.number }}"
    assert s["env"]["HEAD_SHA"] == "${{ steps.pr.outputs.head }}"
    assert s["env"]["REPOSITORY"] == "${{ matrix.target }}"


@pytest.mark.parametrize("by_hand, returncode", [("false", 0), ("true", 1)])
def test_it_does_not_merge_once_main_has_moved(tmp_path, by_hand, returncode):
    """A designed refusal (A12): a push's slot stays green and says why, a
    dispatch's fails; neither merges, and the refusal is kept for the notice."""
    res, outputs, made = merge(tmp_path, by_hand, main="b" * 40)
    assert res.returncode == returncode, res.stdout + res.stderr
    said = f"main moved from {MADE_ON} to {'b' * 40} after the delivery was made, so it is not merged"
    assert said in res.stdout
    assert ("::error::not delivered (moved)" if by_hand == "true" else "::warning::not delivered (moved)") in res.stdout
    assert not any(c.startswith("pr merge") for c in made) and outputs == {"refused": "moved"}
    refusal = json.loads((tmp_path / "refusal.json").read_text(encoding="utf-8"))
    assert refusal["kind"] == "moved" and said in refusal["why"]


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
    env = {"SITE": "dp", "COMMIT": at, "MADE_ON": made_on, "HOLD_OVER": workflow()["env"]["HOLD_OVER"],
           "BY_HAND": "false", **env}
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


@pytest.mark.parametrize("by_hand, returncode, said", [("false", 0, "::warning::not delivered (lint)"),
                                                       ("true", 1, "::error::not delivered (lint)")])
def test_the_delivery_step_refuses_on_a_lint_refusal(make_repo, tmp_path, fake_uv_script, by_hand, returncode, said):
    """E8, as the workflow meets it: nothing is written, no token is minted
    (no `changed`), and the refusal is kept for the failure notice (E10); a
    push's slot stays green, a dispatch's fails."""
    repo = dp_repo(make_repo)
    lecture = repo.pool("kalman.md")
    lecture.write_text(lecture.read_text(encoding="utf-8") + "\nSee {doc}`nowhere:kalman`.\n", encoding="utf-8")
    series, _ = series_checkout(repo, "dp")
    target, made_on = target_of(repo, series)

    res, outputs = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path, BY_HAND=by_hand)

    assert res.returncode == returncode and said in res.stdout, res.stdout + res.stderr
    assert "the lint refused the delivery, so nothing is delivered: [prefix] lectures/kalman.md" in res.stdout
    assert outputs == {"refused": "lint"} and git(target, "status", "--porcelain") == ""
    assert json.loads((repo.root / "refusal.json").read_text(encoding="utf-8"))["kind"] == "lint"


@pytest.mark.parametrize("by_hand, release, returncode, outputs", [
    ("false", "false", 0, {"refused": "hold"}),
    ("true", "false", 1, {"refused": "hold"}),
    ("true", "true", 0, {"changed": "true"}),
])
def test_the_volume_hold_refuses_a_large_delivery_unless_a_dispatch_releases_it(make_repo, tmp_path, fake_uv_script,
                                                                                by_hand, release, returncode, outputs):
    """The first delivery to dp's repository writes its pages: over a limit
    of 0, it is held, before any token, unless released by hand."""
    repo = dp_repo(make_repo)
    series, _ = series_checkout(repo, "dp")
    target, made_on = target_of(repo, series)

    res, got = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path, HOLD_OVER="0", BY_HAND=by_hand,
                            RELEASE=release)

    assert res.returncode == returncode, res.stdout + res.stderr
    assert got == outputs
    assert "the volume hold" in res.stdout and "more than 0" in res.stdout
    assert ("refusal.json" in os.listdir(repo.root)) == ("refused" in outputs)
    if outputs == {"changed": "true"}:
        assert (repo.root / "overrides.txt").read_text(encoding="utf-8").startswith("release-hold: it writes ")


@pytest.mark.parametrize("ready, line", [
    ({"kind": "fold", "why": "aaaaaaa comes first: folded", "edited": None}, "fold-earlier: aaaaaaa comes first: folded"),
    ({"kind": "rewritten", "why": "main was rewritten", "edited": None}, "fold-earlier: main was rewritten"),
    ({"kind": "head", "why": "x", "edited": {"files": ["lectures/kalman.md"], "commits": []}},
     "overwrite-edits: delivered over the series' edits to lectures/kalman.md"),
    ({"kind": "head", "why": "x", "edited": None}, None),
])
def test_each_override_the_dispatch_used_is_recorded_for_the_pull_request_and_the_notice(make_repo, tmp_path,
                                                                                       fake_uv_script, ready, line):
    repo = dp_repo(make_repo)
    series, _ = series_checkout(repo, "dp")
    target, made_on = target_of(repo, series)
    (repo.root / "ready.json").write_text(json.dumps({"decision": "deliver", **ready}), encoding="utf-8")

    res, got = deliver_step(repo, pool_head(repo), made_on, fake_uv_script, tmp_path, BY_HAND="true")

    assert res.returncode == 0 and got == {"changed": "true"}, res.stdout + res.stderr
    assert (repo.root / "overrides.txt").read_text(encoding="utf-8") == (f"{line}\n" if line else "")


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


@pytest.mark.parametrize("live", [False, True])
def test_the_commit_step_records_the_monorepo_commits_author_and_the_trailer(make_repo, tmp_path, fake_uv_script, live):
    """The commit is the same whatever the target. A target not named live
    (the test double) names the pool pull request as code in its pull
    request's title and body, so GitHub records no mention of it there;
    the overrides a dispatch used are named in the body."""
    repo, series, target, at, made_on = staged_delivery(make_repo, tmp_path, fake_uv_script)
    # A fold's why quotes a pool commit's subject, which must link and close nothing in the series' repository.
    (repo.root / "overrides.txt").write_text("release-hold: it writes 12 pages, more than 10\n"
                                             "fold-earlier: 0b27fb4 (Fixes #12: kalman (#91) by @ada) comes first\n",
                                             encoding="utf-8")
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

    # Not live: the workflow's own list, which never names the test double.
    env["NOTICE_POOL_PRS"] = "QuantEcon/test-lecture-dp" if live else workflow()["env"]["NOTICE_POOL_PRS"]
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
    title = plan["title"] if live else "`QuantEcon/lectures#12`, tidy kalman (`QuantEcon/lectures#34`)"
    assert plan["title"] == "QuantEcon/lectures#12, tidy kalman (QuantEcon/lectures#34)"
    assert create.startswith(f"pr create -R QuantEcon/test-lecture-dp --base main --head {branch} --title "
                             f"{title} --body-file")
    body = json.loads(next(c for c in made if c.startswith("BODY "))[len("BODY "):])
    ref = "QuantEcon/lectures#34" if live else "`QuantEcon/lectures#34`"
    assert f"QuantEcon/lectures@{at} ({ref})" in body
    assert "Made by hand, with overrides:\n- release-hold: it writes 12 pages, more than 10\n" in body
    assert "- fold-earlier: 0b27fb4 (Fixes #\u206012: kalman (#\u206091) by @\u2060ada) comes first\n" in body
    assert "project-monorepo" not in body and not re.search(r"(?<![\w/.-])#\d", body)
    assert not re.search(r"(?<![\w/.-])@\w", body)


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


# --------------------------------------------------------------------------- #
# The plan: one slot per pool commit owed, oldest first (E9)                  #
# --------------------------------------------------------------------------- #
def plan_step(tmp_path, env, queues=None):
    """The plan step with a ``uv`` that answers ``tools/relay-check queue``
    with ``queues`` (target -> its slots) and logs its call, and each target
    cloned from a local repository through git's insteadOf."""
    bin_dir = tmp_path / "plan-bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    (bin_dir / "uv").write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(log)!r}, 'a').write(' '.join(args) + '\\n')\n"
        "queues = json.loads(os.environ['QUEUES'])\n"
        "target = args[5]\n"
        "if target not in queues:\n"
        "    sys.exit(2)\n"
        "json.dump({'slots': queues[target]}, open(args[args.index('--json') + 1], 'w'))\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    github = tmp_path / "github"
    for target in (queues or {}):
        bare = github / f"{target}.git"
        bare.parent.mkdir(parents=True, exist_ok=True)
        git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
        work = tmp_path / f"work-{target.replace('/', '-')}"
        git(tmp_path, "init", "-q", "-b", "main", str(work))
        git(work, *GIT_ID, "commit", "-q", "--allow-empty", "-m", "main")
        git(work, "push", "-q", str(bare), "main")
    base = {"GITHUB_SHA": "e" * 40, "HOLD_OVER": "10", "QUEUES": json.dumps(queues or {}), "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.{github.as_uri()}/.insteadOf", "GIT_CONFIG_VALUE_0": "https://github.com/"}
    work_dir = tmp_path / "run"
    work_dir.mkdir()
    res, outputs = run_step(step("plan", "Plan the deliveries"), {**base, **env}, tmp_path, [bin_dir], cwd=work_dir)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return res, outputs, calls


def test_a_dispatch_is_one_slot_exactly_the_commit_it_names(tmp_path):
    res, outputs, calls = plan_step(tmp_path, {"EVENT": "workflow_dispatch", "PAIRS": "dp=QuantEcon/test-lecture-dp",
                                               "COMMIT": SHA, "RELEASE": "true", "FOLD": "false",
                                               "OVERWRITE": "false"})
    assert res.returncode == 0, res.stdout + res.stderr
    assert calls == [] and outputs["count"] == "1"
    assert json.loads(outputs["matrix"]) == {"include": [{
        "site": "dp", "target": "QuantEcon/test-lecture-dp", "owner": "QuantEcon", "name": "test-lecture-dp",
        "commit": SHA, "by_hand": "true", "release": "true", "fold": "false", "overwrite": "false"}]}


def test_a_push_is_each_targets_queue_in_order_and_a_target_that_cannot_be_read_fails_the_plan_alone(tmp_path):
    a, b, c = "a" * 40, "b" * 40, "c" * 40
    queues = {"QuantEcon/test-lecture-dp": [a, b], "QuantEcon/other": [c]}
    res, outputs, calls = plan_step(tmp_path, {"EVENT": "push",
                                               "PAIRS": "dp=QuantEcon/test-lecture-dp x=QuantEcon/other y=QuantEcon/gone",
                                               "COMMIT": "", "RELEASE": "", "FOLD": "", "OVERWRITE": ""}, queues)
    assert res.returncode == 1 and "could not clone QuantEcon/gone" in res.stdout
    include = json.loads(outputs["matrix"])["include"]
    assert [(i["target"], i["commit"], i["by_hand"], i["release"]) for i in include] == [
        ("QuantEcon/test-lecture-dp", a, "false", "false"), ("QuantEcon/test-lecture-dp", b, "false", "false"),
        ("QuantEcon/other", c, "false", "false")]
    assert outputs["count"] == "3"
    assert calls[0] == ("run --script tools/relay-check queue dp QuantEcon/test-lecture-dp --target-dir target-1 "
                        f"--through {'e' * 40} --hold-over 10 --json queue-1.json")


# --------------------------------------------------------------------------- #
# The check before each delivery, as the slot meets it                        #
# --------------------------------------------------------------------------- #
def ready_step(tmp_path, decision, by_hand="false", **flags):
    bin_dir = tmp_path / "ready-bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    (bin_dir / "uv").write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(log)!r}, 'a').write(' '.join(args) + '\\n')\n"
        f"json.dump({json.dumps(decision)}, open(args[args.index('--json') + 1], 'w'))\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    env = {"SITE": "dp", "REPOSITORY": "QuantEcon/test-lecture-dp", "COMMIT": SHA, "BY_HAND": by_hand,
           "FOLD": flags.get("fold", "false"), "OVERWRITE": flags.get("overwrite", "false"), "HOLD_OVER": "10"}
    res, outputs = run_step(step("deliver", "Check the target before the delivery"), env, tmp_path, [bin_dir])
    return res, outputs, log.read_text(encoding="utf-8").strip()


@pytest.mark.parametrize("decision, by_hand, returncode, outputs, said", [
    ({"decision": "deliver", "kind": "head", "why": "the oldest"}, "false", 0, {"go": "true"}, ""),
    ({"decision": "skip", "kind": "waits", "why": "aaaaaaa comes first"}, "false", 0, {"go": "false"},
     "Nothing delivered by this slot (waits): aaaaaaa comes first"),
    ({"decision": "refuse", "kind": "edited", "why": "lectures/ changed\n::error::x"}, "false", 0,
     {"refused": "edited"}, "::warning::not delivered (edited): lectures/ changed ::error::x"),
    ({"decision": "refuse", "kind": "edited", "why": "lectures/ changed"}, "true", 1, {"refused": "edited"},
     "::error::not delivered (edited): lectures/ changed"),
    ({"decision": "nonsense", "kind": "", "why": ""}, "false", 1, {}, "decided nothing"),
])
def test_the_slot_delivers_skips_or_refuses_as_the_check_before_it_decides(tmp_path, decision, by_hand, returncode,
                                                                          outputs, said):
    res, got, call = ready_step(tmp_path, decision, by_hand)
    assert res.returncode == returncode, res.stdout + res.stderr
    assert got == outputs and said in res.stdout
    assert call.startswith(f"run --script tools/relay-check ready dp QuantEcon/test-lecture-dp --target-dir target "
                           f"--commit {SHA} --hold-over 10 --json ready.json")
    if "refused" in outputs:
        assert json.loads((tmp_path / "refusal.json").read_text(encoding="utf-8")) == {"kind": decision["kind"],
                                                                                     "why": decision["why"]}


@pytest.mark.parametrize("by_hand, flags, passed", [
    ("false", {"fold": "true", "overwrite": "true"}, ""),
    ("true", {}, " --by-hand"),
    ("true", {"fold": "true"}, " --by-hand --fold"),
    ("true", {"overwrite": "true"}, " --by-hand --overwrite-edits"),
])
def test_only_a_dispatch_passes_its_overrides(tmp_path, by_hand, flags, passed):
    _, _, call = ready_step(tmp_path, {"decision": "deliver", "kind": "head", "why": "x"}, by_hand, **flags)
    assert call.endswith("--json ready.json" + passed)


def test_every_designed_refusal_is_made_the_same_way():
    bodies = [s["run"][s["run"].index("refuse() {"):s["run"].index("\n}\n")]
              for s in jobs()["deliver"]["steps"] if "refuse() {" in s.get("run", "")]
    assert len(bodies) == 3 and len(set(bodies)) == 1
    names = [s["name"] for s in jobs()["deliver"]["steps"] if "refuse() {" in s.get("run", "")]
    assert names == [step("deliver", n)["name"] for n in ("Check the target before", "Transform, lint and overlay",
                                                          "Merge by rebase")]
    for n in names:
        assert "BY_HAND" in step("deliver", n)["env"], n


def test_a_slot_delivers_only_when_the_check_before_it_says_so():
    assert step("deliver", "Transform, lint and overlay")["if"] == "steps.ready.outputs.go == 'true'"
    for context, runs in (({"steps.ready.outputs.go": "true"}, True), ({"steps.ready.outputs.go": "false"}, False),
                          ({}, False)):
        assert evaluate(step("deliver", "Transform, lint and overlay")["if"], context) is runs


# --------------------------------------------------------------------------- #
# The notices (E6, E10)                                                        #
# --------------------------------------------------------------------------- #
def notice_step(tmp_path, refusal=None, **env):
    bin_dir = tmp_path / "notice-bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    log.write_text("", encoding="utf-8")
    (bin_dir / "uv").write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    if refusal:
        (tmp_path / "refusal.json").write_text(json.dumps(refusal), encoding="utf-8")
    base = {"SITE": "dp", "REPOSITORY": "QuantEcon/test-lecture-dp", "COMMIT": SHA, "STATUS": "success",
            "NOTICE_POOL_PRS": workflow()["env"]["NOTICE_POOL_PRS"]}
    res, _ = run_step(step("deliver", "Post the notice"), {**base, **env}, tmp_path, [bin_dir])
    assert res.returncode == 0, res.stdout + res.stderr
    return res, log.read_text(encoding="utf-8").strip()


NOTICE = f"run --script tools/relay-check notice dp QuantEcon/test-lecture-dp --commit {SHA}"


@pytest.mark.parametrize("refusal, env, call", [
    (None, {"MERGED": "a" * 40, "URL": "https://github.com/QuantEcon/test-lecture-dp/pull/7"},
     f"{NOTICE} --kind delivered --plan plan.json --merged {'a' * 40} --pull-request "
     "https://github.com/QuantEcon/test-lecture-dp/pull/7"),
    ({"kind": "hold", "why": "the volume hold holds it"}, {}, f"{NOTICE} --kind hold --why the volume hold holds it"),
    ({"kind": "edited", "why": "changed"}, {"STATUS": "failure"}, f"{NOTICE} --kind edited --why changed"),
    ({"kind": "lint", "why": "refused"}, {}, f"{NOTICE} --kind lint --why refused"),
    ({"kind": "moved", "why": "moved"}, {}, f"{NOTICE} --kind moved --why moved"),
    (None, {"STATUS": "failure"}, f"{NOTICE} --kind failed --why the slot failed (failed): its log says where"),
    (None, {"STATUS": "failure", "CHECK": "failure", "MERGED": "a" * 40},
     f"{NOTICE} --kind check --why the slot failed (check): its log says where"),
    # A dispatch refused for what it asked: its run says why, to the person who asked.
    ({"kind": "earlier", "why": "x"}, {"STATUS": "failure"}, ""),
    ({"kind": "delivered", "why": "x"}, {"STATUS": "failure"}, ""),
    # Nothing delivered and nothing refused (a slot that waited, or nothing to deliver).
    (None, {}, ""),
])
def test_the_notice_follows_what_the_slot_did(tmp_path, refusal, env, call):
    _, made = notice_step(tmp_path, refusal, **env)
    assert made == call


@pytest.mark.parametrize("live, pool_pr", [("", False), ("a/b", False), ("a/b QuantEcon/lecture-python-programming", True)])
def test_only_a_target_named_live_notifies_the_pool_pull_request(tmp_path, live, pool_pr):
    """Opt-in: a target NOTICE_POOL_PRS does not name (the test double, or a
    target renamed) notifies its issue alone."""
    target = "QuantEcon/lecture-python-programming"
    _, made = notice_step(tmp_path, {"kind": "hold", "why": "x"}, REPOSITORY=target, NOTICE_POOL_PRS=live)
    assert made == (f"run --script tools/relay-check notice dp {target} --commit {SHA}" + (" --pool-pr" if pool_pr else "")
                    + " --kind hold --why x")


def test_a_delivery_names_the_overrides_it_was_made_with_in_its_notice(tmp_path):
    (tmp_path / "overrides.txt").write_text("release-hold: it writes 12 pages\nfold-earlier: folded\n", encoding="utf-8")
    _, made = notice_step(tmp_path, None, MERGED="a" * 40, URL="u")
    assert made == (f"{NOTICE} --kind delivered --plan plan.json --merged {'a' * 40} --pull-request u "
                    "--override release-hold: it writes 12 pages --override fold-earlier: folded")


def test_programming_alone_is_live():
    """NOTICE_POOL_PRS names programming's target alone: the first live
    series, from the relay's turn-on at its cutover (the checklist's D12).
    Each name is a target TARGETS pairs with a site, written as the loops
    compare it with the slot's target (owner/name, whitespace-separated);
    the test double is never named, so a test delivery never reaches a pool
    pull request."""
    live = workflow()["env"]["NOTICE_POOL_PRS"].split()
    assert live == ["QuantEcon/lecture-python-programming"]
    assert set(live) <= {pair.split("=", 1)[1] for pair in pairs()}
    assert "QuantEcon/test-lecture-dp" not in live


@pytest.mark.parametrize("site, target, pool_pr", [
    ("dp", "QuantEcon/test-lecture-dp", False),
    ("programming", "QuantEcon/lecture-python-programming", True),
])
def test_with_the_workflows_own_list_programming_notifies_the_pool_pull_request(tmp_path, site, target, pool_pr):
    """The notice step as the workflow sets it: programming's notices go to
    the merged pool pull request too; the test double's to its issue alone."""
    _, made = notice_step(tmp_path, {"kind": "hold", "why": "x"}, SITE=site, REPOSITORY=target)
    assert made == (f"run --script tools/relay-check notice {site} {target} --commit {SHA}"
                    + (" --pool-pr" if pool_pr else "") + " --kind hold --why x")


def test_a_notice_that_cannot_be_posted_is_a_warning(tmp_path):
    bin_dir = tmp_path / "fail-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    env = {"SITE": "dp", "REPOSITORY": "QuantEcon/test-lecture-dp", "COMMIT": SHA, "STATUS": "success",
           "MERGED": "a" * 40, "NOTICE_POOL_PRS": ""}
    res, _ = run_step(step("deliver", "Post the notice"), env, tmp_path, [bin_dir])
    assert res.returncode == 0 and "::warning::the notice could not be posted" in res.stdout


def test_the_notice_runs_after_a_refusal_or_a_failure_never_after_a_cancel():
    expression = step("deliver", "Post the notice")["if"]
    assert expression == "${{ !cancelled() && steps.clone.outcome == 'success' }}"
    assert step("deliver", "Post the notice")["env"]["STATUS"] == "${{ job.status }}"
    names = [s["name"] for s in jobs()["deliver"]["steps"]]
    assert names[-2:] == [step("deliver", "Write the summary")["name"], step("deliver", "Post the notice")["name"]]
