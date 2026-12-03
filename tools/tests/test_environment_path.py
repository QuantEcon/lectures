"""The one environment's list, _base/update/environment.yml: every workflow that
reads it names the file that exists. Dependabot's conda support finds only a
file called environment.yml or environment.yaml (QuantEcon/project-monorepo#134),
so the list lives in its own folder; a workflow left on another path would
fail at run time, or, for pool-check's path filter, silently never run on the
monthly pull request that raises the pins."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
LIST = "_base/update/environment.yml"


def text(path):
    return (ROOT / path).read_text(encoding="utf-8")


def code_lines(path):
    """A file's lines without its comment lines."""
    return [line for line in text(path).splitlines() if not line.lstrip().startswith("#")]


def test_the_list_is_where_dependabot_looks():
    assert (ROOT / LIST).is_file()
    config = yaml.safe_load(text(".github/dependabot.yml"))
    conda = [u for u in config["updates"] if u["package-ecosystem"] == "conda"]
    assert [u["directory"] for u in conda] == ["/" + str(Path(LIST).parent)]


def test_pool_check_runs_on_a_pull_request_that_changes_the_list():
    workflow = yaml.safe_load(text(".github/workflows/pool-check.yml"))
    # PyYAML reads the `on:` key as True.
    paths = workflow[True]["pull_request"]["paths"]
    assert LIST in paths


def test_every_environment_file_a_workflow_names_exists():
    named = set()
    for path in (".github/workflows/site-build.yml", ".github/workflows/pool-check.yml"):
        for line in code_lines(path):
            named.update(re.findall(r"_base/[\w./-]*environment[\w.-]*\.ya?ml", line))
    assert LIST in named
    missing = sorted(p for p in named if not (ROOT / p).is_file())
    assert not missing, f"workflows name environment files that do not exist: {missing}"
