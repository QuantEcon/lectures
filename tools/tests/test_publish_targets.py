""".github/workflows/publish.yml's targets (QuantEcon/project-monorepo#78):
where each site is released. dp's is QuantEcon/lecture-dp from its cutover
(QuantEcon/project-monorepo#85), and programming's
QuantEcon/lecture-python-programming from its cutover
(QuantEcon/project-monorepo#86).

The list is read as YAML and checked against the dispatch's options, the
sites site-build.yml builds and the series' own repositories; then the
target job's script is run as it stands in the file: each listed site names
its repository, and a site with no entry, or a run off main, is refused
before anything is built."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from test_relay_workflow import run_script

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def workflow(name="publish.yml"):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def targets():
    return dict(pair.split("=", 1) for pair in workflow()["env"]["TARGETS"].split())


def test_the_targets_are_dp_and_programming_each_its_series_repository():
    assert targets() == {"dp": "QuantEcon/lecture-dp", "programming": "QuantEcon/lecture-python-programming"}
    manifest = yaml.safe_load((ROOT / "sync" / "manifest.yml").read_text(encoding="utf-8"))
    for site, repository in targets().items():
        assert manifest["series"][site]["repo"] == repository, site


def test_the_sites_offered_are_the_ones_listed_and_each_one_site_build_builds():
    options = workflow()[True]["workflow_dispatch"]["inputs"]["site"]["options"]
    assert options == sorted(targets())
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
