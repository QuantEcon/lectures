""".github/workflows/shadow-detect.yml (QuantEcon/project-monorepo#80): the
nightly detect that dispatches a shadow build of each series' new release.

The workflow is read as YAML and checked: its triggers (after the sync, on a
refresh's merge, by hand), its permissions (none at the top, and its one job
reads and dispatches: actions: write is its only write, and no other
workflow has it), that it holds no secret and reaches neither the App nor a
release path, that its list of series is shadow.yml's, and that the only
command that dispatches anything is tools/shadow's, which starts shadow.yml
on main alone. Then its scripts are run as they stand in the file: the
refusal off main, and the dispatch step's command line (with a stand-in for
uv)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def read(name):
    # PyYAML reads the key `on` as True.
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def workflow():
    return read("shadow-detect.yml")


def job():
    return workflow()["jobs"]["detect"]


def step(name):
    return next(s for s in job()["steps"] if s.get("name") == name)


def all_jobs():
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        for name, j in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            yield f"{path.name}:{name}", j


def test_it_runs_after_the_sync_on_a_refresh_s_merge_and_by_hand():
    on = workflow()[True]
    assert sorted(on) == ["push", "workflow_dispatch", "workflow_run"]
    assert on["workflow_run"] == {"workflows": ["sync"], "types": ["completed"], "branches": ["main"]}
    assert on["push"] == {"branches": ["main"], "paths": ["sync/ledger.yml"]}
    assert on["workflow_dispatch"] is None
    # workflow_run names the workflow it follows by its name.
    assert read("sync.yml")["name"] == "sync"
    # The refresh pull request is what changes the ledger on main.
    assert "git add lectures sync/ledger.yml" in (WORKFLOWS / "drift-check.yml").read_text(encoding="utf-8")


def test_after_a_sync_only_when_it_succeeded():
    assert job()["if"] == ("${{ github.event_name != 'workflow_run' || "
                           "github.event.workflow_run.conclusion == 'success' }}")


def test_no_permissions_at_the_top_and_the_job_reads_and_dispatches():
    assert workflow()["permissions"] == {}
    assert list(workflow()["jobs"]) == ["detect"]
    assert job()["permissions"] == {"contents": "read", "actions": "write"}
    writes = [scope for scope, level in job()["permissions"].items() if level == "write"]
    assert writes == ["actions"]


def test_only_it_can_dispatch():
    """No other job of any workflow has actions: write (which starts a
    workflow), and no workflow runs `gh workflow run` itself: the one
    dispatch is tools/shadow detect's, which only this job runs."""
    with_actions_write = [name for name, j in all_jobs()
                          if isinstance(j.get("permissions"), dict) and j["permissions"].get("actions") == "write"]
    assert with_actions_write == ["shadow-detect.yml:detect"]
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        text = path.read_text(encoding="utf-8")
        # The command, not the words: all-checks.yml speaks of "every other
        # workflow run" in its comments and log lines.
        assert not re.search(r"\bgh\s+workflow\s+run\b", text) and "/dispatches" not in text, path.name
        assert "write-all" not in text, path.name
        top = yaml.safe_load(text).get("permissions")
        assert not (isinstance(top, dict) and top.get("actions") == "write"), path.name
    detect_users = [name for name, j in all_jobs() for s in j.get("steps") or []
                    if "tools/shadow detect" in s.get("run", "")]
    assert detect_users == ["shadow-detect.yml:detect"]


def test_tools_shadow_dispatches_shadow_yml_on_main_alone():
    text = (ROOT / "tools" / "shadow").read_text(encoding="utf-8")
    assert text.count('"workflow", "run"') == 1
    assert ('cmd = ["gh", "workflow", "run", SHADOW_WORKFLOW, "--repo", this_repository(), "--ref", "main",'
            in text)
    assert 'SHADOW_WORKFLOW = "shadow.yml"' in text
    for path in sorted((ROOT / "tools").iterdir()):
        if path.is_file() and path.name != "shadow":
            assert '"workflow", "run"' not in path.read_text(encoding="utf-8", errors="replace"), path.name


def test_it_holds_no_secret_and_reaches_neither_the_app_nor_a_release_path():
    text = (WORKFLOWS / "shadow-detect.yml").read_text(encoding="utf-8")
    assert "secrets" not in text
    body = yaml.safe_dump(workflow()["jobs"])
    for word in ("lectures-app", "LECTURES_APP", "create-github-app-token", "publish.yml", "publish-gh-pages",
                 "gh release", "git push", "GH_PAT", "PERSONAL", "contents: write", "issues: write"):
        assert word not in body, word
    assert "environment" not in job()
    for s in job()["steps"]:
        if str(s.get("uses", "")).startswith("actions/checkout@"):
            assert s["with"]["persist-credentials"] is False
    holders = [s.get("name") for s in job()["steps"] if "GH_TOKEN" in (s.get("env") or {})]
    assert holders == ["Dispatch a shadow of each release that is due"]
    assert step("Dispatch a shadow of each release that is due")["env"] == {"GH_TOKEN": "${{ github.token }}"}


def test_its_series_are_shadow_yml_s():
    assert workflow()["env"]["SHADOWED"].split() == read("shadow.yml")["env"]["SHADOWED"].split()


def test_one_detect_at_a_time_never_cancelled():
    assert workflow()["concurrency"] == {"group": "shadow-detect", "cancel-in-progress": False}


def test_no_expression_is_written_into_a_script():
    for s in job()["steps"]:
        assert "${{" not in s.get("run", ""), s.get("name")


def test_every_action_is_one_this_repository_already_uses_at_the_same_ref():
    used = set()
    for path in WORKFLOWS.glob("*.yml"):
        if path.name != "shadow-detect.yml":
            used |= set(re.findall(r"uses:\s*(\S+@\S+)", path.read_text(encoding="utf-8")))
    ours = {s["uses"] for s in job()["steps"] if "uses" in s}
    assert ours <= used, ours - used


@pytest.mark.parametrize("ref, rc", [("refs/heads/main", 0), ("refs/heads/shadow-x", 1), ("refs/heads/main-x", 1)])
def test_a_run_off_main_is_refused(tmp_path, ref, rc):
    assert job()["steps"][0]["name"] == "Refuse a run off main"
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", step("Refuse a run off main")["run"]],
                         cwd=tmp_path, capture_output=True, text=True, env={**os.environ, "GITHUB_REF": ref})
    assert res.returncode == rc, res.stdout + res.stderr


@pytest.mark.parametrize("rc", [0, 2])
def test_the_dispatch_step_runs_tools_shadow_detect_and_fails_with_it(tmp_path, rc):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv-args"
    (bin_dir / "uv").write_text(f"#!{sys.executable}\nimport json, sys\nopen({str(log)!r}, 'w').write("
                                f"json.dumps(sys.argv[1:]))\nsys.exit({rc})\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    env = {**os.environ, "SHADOWED": workflow()["env"]["SHADOWED"], "GITHUB_STEP_SUMMARY": str(tmp_path / "s.md"),
           "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", step("Dispatch a shadow of each release that is due")["run"]],
                         cwd=tmp_path, capture_output=True, text=True, env=env)
    assert res.returncode == rc
    assert json.loads(log.read_text()) == ["run", "--script", "tools/shadow", "detect",
                                           "--shadowed=programming intro intermediate advanced jax", "--dispatch",
                                           f"--summary={tmp_path}/s.md"]
