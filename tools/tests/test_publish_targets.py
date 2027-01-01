""".github/workflows/publish.yml's targets (QuantEcon/project-monorepo#78):
where each site is released. dp's is QuantEcon/lecture-dp from its cutover
(QuantEcon/project-monorepo#85), and programming's
QuantEcon/lecture-python-programming from its cutover
(QuantEcon/project-monorepo#86).

The list is read as the workflow holds it, pair by pair, in order, so a
second pair for one site cannot hide behind the first; it is checked against
the dispatch's options, the sites site-build.yml builds and the series' own
repositories. Then the target job's script is run as it stands in the file:
each listed site names its repository, and a site with no entry, or a run
off main, is refused before anything is built."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def workflow(name="publish.yml"):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def pairs():
    """TARGETS as the target job's loop reads it: its pairs, in order."""
    return workflow()["env"]["TARGETS"].split()


def keys():
    return [pair.split("=", 1)[0] for pair in pairs()]


def run_script(script, env, tmp_path):
    """A step's script, run as GitHub runs it (``shell: bash``), with its
    ``GITHUB_OUTPUT``. Returns (result, the outputs)."""
    out = tmp_path / "github-output"
    out.write_text("", encoding="utf-8")
    script_file = tmp_path / "step.sh"
    script_file.write_text(script, encoding="utf-8")
    full = {**{k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_CONFIG_"))}, **env,
            "GITHUB_OUTPUT": str(out)}
    res = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script_file)], env=full,
                         capture_output=True, text=True, cwd=str(tmp_path))
    outputs = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines() if "=" in line)
    return res, outputs


def test_the_targets_are_dp_and_programming_each_once_and_its_series_repository():
    """The exact list: one pair per site. The loop takes the last pair a site
    has, so a second one would decide where that site is released."""
    assert pairs() == ["dp=QuantEcon/lecture-dp", "programming=QuantEcon/lecture-python-programming"]
    assert len(keys()) == len(set(keys())), keys()
    manifest = yaml.safe_load((ROOT / "sync" / "manifest.yml").read_text(encoding="utf-8"))
    for pair in pairs():
        site, repository = pair.split("=", 1)
        assert manifest["series"][site]["repo"] == repository, site


def test_the_sites_offered_are_the_ones_listed_each_once_and_each_one_site_build_builds():
    options = workflow()[True]["workflow_dispatch"]["inputs"]["site"]["options"]
    assert len(options) == len(set(options)), options
    assert set(options) == set(keys())
    built = workflow("site-build.yml")["env"]["SITES"].split()
    for site in options:
        assert site in built, site
        assert (ROOT / "sites" / site / "site.yml").is_file(), site


def find_target(env, tmp_path):
    step = next(s for s in workflow()["jobs"]["target"]["steps"] if s.get("id") == "target")
    base = {"GITHUB_REF": "refs/heads/main", "TARGETS": workflow()["env"]["TARGETS"], "SITE": "dp"}
    return run_script(step["run"], {**base, **env}, tmp_path)


@pytest.mark.parametrize("site, owner, name", [
    ("dp", "QuantEcon", "lecture-dp"),
    ("programming", "QuantEcon", "lecture-python-programming"),
])
def test_a_listed_site_names_its_repository(tmp_path, site, owner, name):
    res, outputs = find_target({"SITE": site}, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert outputs == {"repository": f"{owner}/{name}", "owner": owner, "name": name}
    assert f"Publishing {site} to {owner}/{name}" in res.stdout


@pytest.mark.parametrize("env, error", [
    ({"SITE": "intro"}, "intro has no target repository in TARGETS"),
    # A key is matched whole: no site reaches another's repository by a prefix.
    ({"SITE": "program"}, "program has no target repository in TARGETS"),
    ({"SITE": "programming", "GITHUB_REF": "refs/heads/a-branch"}, "publish runs from main alone"),
])
def test_a_site_with_no_entry_or_a_run_off_main_is_refused(tmp_path, env, error):
    res, outputs = find_target(env, tmp_path)
    assert res.returncode == 1 and error in res.stdout, res.stdout + res.stderr
    assert outputs == {}
