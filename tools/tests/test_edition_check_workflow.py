""".github/workflows/edition-check.yml (QuantEcon/project-monorepo#81): the
relay's lint, its edition prefixes among its rules (QuantEcon/lectures#183),
run on a pull request for each delivery the change reaches.

The workflow is read as YAML and checked: its trigger and path filter (every
input of the lint), its permissions and concurrency, no secret and no
expression in a script. Then its two scripts are run as they stand in the
file, with a stand-in for uv: the choice of deliveries (relay.yml's TARGETS,
read in its form today, fail; every other series that owns lectures
reports; the series a pull request reaches, by tools/affected-sites against
the merge commit's first parent, or every one when it touches the lint or
what it reads), and the lint of each, end to end on a scratch series whose
editions are local repositories: a refusal fails the run for a TARGETS site
unless the base was refused the same way (the owner's "Fail only new
refusals"), and is reported for any other; an edition or a target it cannot
read fails closed; and the pull request's text can start no workflow
command and reaches the summary escaped. A stand-in for tools/relay covers
what the real one cannot be made to do: a base it cannot lint, and an
edition's name that HTML would read."""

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

from conftest import GIT_ID, git
from test_relay import pool_head
from test_relay_editions import delivery_repo, edition_config

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
NAME = "edition-check.yml"


def workflow():
    return yaml.safe_load((WORKFLOWS / NAME).read_text(encoding="utf-8"))


def steps():
    return workflow()["jobs"]["lint"]["steps"]


def step(name_start):
    found = [s for s in steps() if s.get("name", "").startswith(name_start)]
    assert len(found) == 1, name_start
    return found[0]


def lint_inputs():
    return workflow()["env"]["LINT_INPUTS"].split()


@pytest.fixture
def edition(upstreams):
    """``edition(name, prefixes)``: an edition repository ``test/<name>``
    whose ``lectures/_config.yml`` maps ``prefixes`` (test_relay_editions'
    fixture); returns its commit."""
    def make(name, prefixes):
        sha = upstreams.commit(name, {"lectures/_config.yml": edition_config(prefixes),
                                      "lectures/intro.md": "# An edition\n"})
        git(upstreams.root / "test" / f"{name}.git", "config", "uploadpack.allowFilter", "true")
        return sha
    return make


@pytest.fixture
def uv_bin(tmp_path):
    """A ``uv`` first on PATH, offline: ``uv run --script TOOL ARGS`` runs
    ``python TOOL ARGS`` and ``uv run --no-project --with pyyaml python -``
    runs ``python -``, with this interpreter."""
    bin_dir = tmp_path / "uv-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['run', '--script']:\n"
        "    rest = args[2:]\n"
        "elif args[:4] == ['run', '--no-project', '--with', 'pyyaml'] and args[4] == 'python':\n"
        "    rest = args[5:]\n"
        "else:\n"
        "    sys.exit(f'uv stand-in: unexpected {args}')\n"
        "os.execv(sys.executable, [sys.executable, *rest])\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    return bin_dir


class Run:
    """A step's run: its exit status, its log (stdout and stderr as they
    interleave, every character as written: a carriage return is not a line
    break), its outputs and the summary it wrote."""

    def __init__(self, res, outputs, summary):
        self.returncode, self.log, self.outputs, self.summary = (
            res.returncode, res.stdout.decode("utf-8", "replace"), outputs, summary)


def run_step(name_start, env, cwd, uv_bin, tmp_path):
    """The step's script as GitHub runs it (``shell: bash``), with the
    workflow's and the step's static ``env:`` (the values that are no
    expression) under the test's, and its own ``RUNNER_TEMP``,
    ``GITHUB_OUTPUT`` and ``GITHUB_STEP_SUMMARY``."""
    s = step(name_start)
    where = run_dir(tmp_path)
    (where / "temp").mkdir()
    static = {k: str(v) for src in (workflow().get("env") or {}, s.get("env") or {}) for k, v in src.items()
              if "${{" not in str(v)}
    full = {**{k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_CONFIG_"))},
            **static, **env, "RUNNER_TEMP": str(where / "temp"), "GITHUB_OUTPUT": str(where / "output"),
            "GITHUB_STEP_SUMMARY": str(where / "summary.md"),
            "PATH": os.pathsep.join([str(uv_bin), os.environ.get("PATH", "")])}
    (where / "output").write_text("", encoding="utf-8")
    (where / "summary.md").write_text("", encoding="utf-8")
    script = where / "step.sh"
    script.write_text(s["run"], encoding="utf-8")
    res = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], env=full,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(cwd))
    outputs = dict(line.split("=", 1) for line in (where / "output").read_text(encoding="utf-8").splitlines()
                   if "=" in line)
    return Run(res, outputs, (where / "summary.md").read_bytes().decode("utf-8"))


def run_dir(tmp_path):
    n = 0
    while (tmp_path / f"run-{n}").exists():
        n += 1
    (tmp_path / f"run-{n}").mkdir()
    return tmp_path / f"run-{n}"


# --------------------------------------------------------------------------- #
# The workflow's shape                                                        #
# --------------------------------------------------------------------------- #
def test_it_runs_on_pull_requests_and_by_hand_never_with_the_base_s_secrets():
    on = workflow()[True]
    assert sorted(on) == ["pull_request", "workflow_dispatch"]


def test_the_path_filter_holds_every_input_of_the_lint():
    """What a delivery's text and lint are made from: the pool, the sites,
    the manifest and the ledger, the relay and every tool it loads, the
    selection's rule, relay.yml's TARGETS and the workflow itself."""
    paths = workflow()[True]["pull_request"]["paths"]
    assert len(paths) == len(set(paths))
    for path in ("lectures/**", "sites/**", "sync/manifest.yml", "sync/ledger.yml"):
        assert path in paths, path
    loaded = re.findall(r'load_tool\("([\w-]+)"', (ROOT / "tools" / "relay").read_text(encoding="utf-8"))
    assert sorted(set(loaded)) == ["pool-check", "promote", "stage-site"]
    for name in ["relay", *loaded, "affected-sites"]:
        assert f"tools/{name}" in lint_inputs(), name
    for path in (".github/workflows/relay.yml", f".github/workflows/{NAME}", "sync/ledger.yml"):
        assert path in lint_inputs(), path
    # A change to any of them runs the workflow, and each is a file that exists.
    for path in lint_inputs():
        assert path in paths and (ROOT / path).is_file(), path


def test_it_reads_this_repository_and_holds_no_secret_and_no_token():
    text = (WORKFLOWS / NAME).read_text(encoding="utf-8")
    assert workflow()["permissions"] == {"contents": "read"}
    assert workflow()["jobs"]["lint"]["permissions"] == {"contents": "read"}
    for word in ("secrets.", "github.token", "GH_TOKEN", "GITHUB_TOKEN", "environment:"):
        assert word not in text, word


def test_one_run_per_pull_request_a_newer_push_cancelling_the_last():
    assert workflow()["concurrency"] == {
        "group": "edition-check-${{ github.event.pull_request.number || github.ref }}", "cancel-in-progress": True}


def test_the_checkout_holds_the_base_keeps_no_credential_and_every_action_is_one_already_used():
    used = set()
    for path in WORKFLOWS.glob("*.yml"):
        if path.name != NAME:
            used |= set(re.findall(r"uses:\s*(\S+@\S+)", path.read_text(encoding="utf-8")))
    ours = {s["uses"] for s in steps() if "uses" in s}
    assert ours <= used, ours - used
    assert step("Checkout")["with"] == {"fetch-depth": 2, "persist-credentials": False}


def test_no_expression_is_written_into_a_script():
    for s in steps():
        assert "${{" not in s.get("run", ""), s.get("name")


def test_the_lint_runs_only_for_the_deliveries_chosen_and_learns_the_base_from_the_choice():
    assert step("Lint each")["if"] == "steps.select.outputs.checks != ''"
    assert step("Lint each")["env"] == {"CHECKS": "${{ steps.select.outputs.checks }}",
                                        "BASE": "${{ steps.select.outputs.base }}",
                                        "BASE_TARGETS": "${{ steps.select.outputs.base_targets }}"}
    assert step("Choose")["env"] == {"EVENT": "${{ github.event_name }}"}


def test_a_clone_that_stalls_is_stopped_well_inside_the_job_s_limit():
    script = step("Lint each")["run"]
    assert 'timeout 300 git clone --quiet --depth 1 --no-tags --branch "$branch"' in script
    assert workflow()["jobs"]["lint"]["timeout-minutes"] == 20


# --------------------------------------------------------------------------- #
# Which deliveries: TARGETS fail, every other owner reports                   #
# --------------------------------------------------------------------------- #
MANIFEST = """\
defaults:
  branch: main
series:
  intro:
    repo: QuantEcon/lecture-python-intro
  programming:
    repo: QuantEcon/lecture-python-programming
  advanced:
    repo: QuantEcon/lecture-python-advanced.myst
  dp:
    repo: QuantEcon/lecture-dp
    class: consumer
  jax:
    repo: QuantEcon/lecture-jax
    branch: develop
"""
# advanced has no site, so nothing builds it or delivers it.
SITES = {"intro": ["a"], "programming": ["b", "c"], "dp": ["c"], "jax": ["d"]}
TODAY = "dp=QuantEcon/test-lecture-dp"


def scratch_pool(tmp_path, targets=TODAY, relay_yml=None, manifest=MANIFEST):
    """A pool the selection reads: relay.yml's TARGETS, the manifest, the
    sites' contents, their lectures, the ledger, tools/affected-sites and a
    stand-in for each other lint input, committed. Returns (root, the
    commit)."""
    root = tmp_path / "pool"
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".github" / "workflows" / "relay.yml").write_text(
        relay_yml if relay_yml is not None else f"name: relay\nenv:\n  TARGETS: {targets}\n", encoding="utf-8")
    shutil.copy(WORKFLOWS / NAME, root / ".github" / "workflows" / NAME)
    (root / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "affected-sites", root / "tools" / "affected-sites")
    for name in ("relay", "promote", "pool-check", "stage-site"):
        (root / "tools" / name).write_text("# a stand-in\n", encoding="utf-8")
    (root / "sync").mkdir()
    (root / "sync" / "manifest.yml").write_text(manifest, encoding="utf-8")
    (root / "sync" / "ledger.yml").write_text("{}\n", encoding="utf-8")
    (root / "lectures").mkdir()
    for key, slugs in SITES.items():
        folder = root / "sites" / key
        folder.mkdir(parents=True)
        (folder / "_toc.yml").write_text("format: jb-book\nroot: intro\nchapters:\n"
                                         + "".join(f"- file: {slug}\n" for slug in slugs), encoding="utf-8")
        (folder / "site.yml").write_text("type: series\nenvironment: base\n", encoding="utf-8")
        for slug in slugs:
            (root / "lectures" / f"{slug}.md").write_text(f"# {slug}\n", encoding="utf-8")
    (root / "README.md").write_text("# The pool\n", encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, *GIT_ID, "commit", "-q", "-m", "the base")
    return root, git(root, "rev-parse", "HEAD").strip()


def choose(root, uv_bin, tmp_path, **env):
    return run_step("Choose", {"EVENT": "workflow_dispatch", **env}, root, uv_bin, tmp_path)


def chosen(run):
    """The deliveries chosen, as (site, on a refusal, repository, branch)."""
    return [tuple(item.split(":")) for item in run.outputs["checks"].split()]


def test_targets_is_read_in_its_form_today(uv_bin, tmp_path):
    """The real relay.yml and manifest: each site TARGETS pairs (today dp,
    with the test double) fails, against its target's main, and every other
    series that owns lectures reports, against its own branch. The expected
    list is made from the TARGETS read here, so a pair added there (as
    programming's is at its cutover, QuantEcon/lectures#185) needs no edit
    in this test; a change to the form of TARGETS does, as the selection
    then does."""
    targets = yaml.safe_load((WORKFLOWS / "relay.yml").read_text(encoding="utf-8"))["env"]["TARGETS"]
    pairs = [pair.split("=", 1) for pair in targets.split()]
    assert pairs and all(re.fullmatch(r"[\w-]+=[\w.-]+/[\w.-]+", pair) for pair in targets.split()), targets
    assert ["dp", "QuantEcon/test-lecture-dp"] in pairs
    manifest = yaml.safe_load((ROOT / "sync" / "manifest.yml").read_text(encoding="utf-8"))
    expected = []
    for key, series in manifest["series"].items():
        if not (ROOT / "sites" / key).is_dir():
            continue
        mine = [repo for site, repo in pairs if site == key]
        expected += [(key, "fails", repo, "main") for repo in mine]
        if not mine and series.get("class") != "consumer":
            expected.append((key, "reports", series["repo"], series.get("branch", "main")))
    assert [e[0] for e in expected] == ["intro", "programming", "intermediate", "advanced", "dp", "jax"]

    run = choose(ROOT, uv_bin, tmp_path)

    assert run.returncode == 0, run.log
    assert chosen(run) == expected
    assert "Deliveries checked: every delivery (workflow_dispatch)." in run.summary


def test_a_site_targets_pairs_fails_against_its_target_and_every_other_owner_reports(uv_bin, tmp_path):
    """Programming joins TARGETS at its cutover (QuantEcon/lectures#185): it
    then fails, checked against the repository the relay delivers to, on its
    main. A series with no site is not checked; one that names a branch is
    checked on it."""
    root, _ = scratch_pool(tmp_path, targets=f"{TODAY} programming=QuantEcon/lecture-python-programming")
    run = choose(root, uv_bin, tmp_path)
    assert run.returncode == 0, run.log
    assert chosen(run) == [
        ("intro", "reports", "QuantEcon/lecture-python-intro", "main"),
        ("programming", "fails", "QuantEcon/lecture-python-programming", "main"),
        ("dp", "fails", "QuantEcon/test-lecture-dp", "main"),
        ("jax", "reports", "QuantEcon/lecture-jax", "develop"),
    ]


def test_a_site_with_two_targets_is_checked_against_each(uv_bin, tmp_path):
    root, _ = scratch_pool(tmp_path, targets=f"{TODAY} dp=QuantEcon/lecture-dp")
    run = choose(root, uv_bin, tmp_path)
    assert [c for c in chosen(run) if c[0] == "dp"] == [("dp", "fails", "QuantEcon/test-lecture-dp", "main"),
                                                         ("dp", "fails", "QuantEcon/lecture-dp", "main")]


def test_a_consumer_targets_does_not_list_is_not_checked(uv_bin, tmp_path):
    root, _ = scratch_pool(tmp_path, targets="''")
    run = choose(root, uv_bin, tmp_path)
    assert run.returncode == 0, run.log
    assert [c[0] for c in chosen(run)] == ["intro", "programming", "jax"]
    assert all(c[1] == "reports" for c in chosen(run))


@pytest.mark.parametrize("relay_yml", [
    "name: relay\nenv:\n  TARGETS: dp=QuantEcon/test-lecture-dp:auto\n",
    "name: relay\nenv:\n  TARGETS: dp\n",
    "name: relay\nenv:\n  TARGETS: dp=QuantEcon\n",
    "name: relay\nenv:\n  TARGETS: dp=../test-lecture-dp\n",
    "name: relay\nenv:\n  TARGETS: dp=QuantEcon/..\n",
    "name: relay\nenv:\n  TARGETS: dp=QuantEcon/test-lecture-dp,programming=QuantEcon/x\n",
    "name: relay\nenv:\n  TARGETS: [dp=QuantEcon/test-lecture-dp]\n",
    "name: relay\nenv:\n  OTHER: x\n",
    "name: relay\n",
])
def test_a_targets_it_cannot_read_stops_the_run(uv_bin, tmp_path, relay_yml):
    """Any other form of TARGETS stops the run, before any delivery is
    chosen: a site it could not read would otherwise only report."""
    root, _ = scratch_pool(tmp_path, relay_yml=relay_yml)
    run = choose(root, uv_bin, tmp_path)
    assert run.returncode != 0, run.log
    assert "::error::relay.yml" in run.log and "checks" not in run.outputs


@pytest.mark.parametrize("pair, named", [
    ("programing=QuantEcon/lecture-python-programming", "programing"),  # a misspelt key
    ("advanced=QuantEcon/lecture-python-advanced.myst", "advanced"),    # a series with no site folder
    ("intermediate=QuantEcon/lecture-python.myst", "intermediate"),     # no series at all
])
def test_a_targets_site_that_is_no_series_with_a_site_stops_the_run(uv_bin, tmp_path, pair, named):
    """A pair whose site matches nothing would check nothing, and pass:
    it fails the run instead, as a TARGETS it cannot read does."""
    root, _ = scratch_pool(tmp_path, targets=f"{TODAY} {pair}")
    run = choose(root, uv_bin, tmp_path)
    assert run.returncode != 0, run.log
    assert f"::error::relay.yml's TARGETS names {named}, which is no series in sync/manifest.yml" in run.log
    assert "checks" not in run.outputs


@pytest.mark.parametrize("field, value, error", [
    ("branch", "'a b'", "jax has a branch that is not a plain name"),
    ("branch", "'a:b'", "jax has a branch that is not a plain name"),
    ("branch", "'a..b'", "jax has a branch that is not a plain name"),
    ("branch", "'$(id)'", "jax has a branch that is not a plain name"),
    ("repo", "QuantEcon", "jax has no repository, as owner/name"),
    ("repo", "'Quant Econ/lecture-jax'", "jax has no repository, as owner/name"),
])
def test_a_series_repository_or_branch_that_is_not_plain_stops_the_run(uv_bin, tmp_path, field, value, error):
    """Each goes into a clone's command line and into the list of
    deliveries, whose fields a space or a colon would split."""
    stanza = "    repo: QuantEcon/lecture-jax\n    branch: develop\n"
    fields = {"repo": "QuantEcon/lecture-jax", "branch": "develop", field: value}
    manifest = MANIFEST.replace(stanza, f"    repo: {fields['repo']}\n    branch: {fields['branch']}\n")
    assert manifest != MANIFEST
    root, _ = scratch_pool(tmp_path, manifest=manifest)
    run = choose(root, uv_bin, tmp_path)
    assert run.returncode != 0, run.log
    assert f"::error::sync/manifest.yml's {error}" in run.log and "checks" not in run.outputs


# --------------------------------------------------------------------------- #
# Which deliveries a pull request reaches                                     #
# --------------------------------------------------------------------------- #
def pull_request(root, uv_bin, tmp_path, change):
    """``change(root)``, committed on the base, as a pull request's merge
    commit (whose first parent is the base)."""
    change(root)
    git(root, "add", "-A")
    git(root, *GIT_ID, "commit", "-q", "-m", "the change")
    return choose(root, uv_bin, tmp_path, EVENT="pull_request")


def append(rel):
    def change(root):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write("\n# changed\n")
    return change


def test_a_lecture_reaches_the_deliveries_of_the_sites_that_list_it(uv_bin, tmp_path):
    root, base = scratch_pool(tmp_path)
    run = pull_request(root, uv_bin, tmp_path, append("lectures/c.md"))
    assert run.returncode == 0, run.log
    assert chosen(run) == [("programming", "reports", "QuantEcon/lecture-python-programming", "main"),
                           ("dp", "fails", "QuantEcon/test-lecture-dp", "main")]
    assert run.outputs["base"] == base
    assert f"Deliveries checked: the series the change reaches, from 1 changed path(s) against {base[:7]}" \
        in run.summary


def test_a_site_s_own_file_reaches_that_site_alone(uv_bin, tmp_path):
    root, _ = scratch_pool(tmp_path)
    run = pull_request(root, uv_bin, tmp_path, append("sites/intro/_toc.yml"))
    assert [c[0] for c in chosen(run)] == ["intro"]


@pytest.mark.parametrize("path", [
    "tools/relay", "tools/promote", "tools/pool-check", "tools/stage-site", "tools/affected-sites",
    "sync/ledger.yml", ".github/workflows/relay.yml", f".github/workflows/{NAME}",
])
def test_a_change_to_the_lint_or_what_it_reads_reaches_every_delivery(uv_bin, tmp_path, path):
    """tools/affected-sites places none of these as reaching a site (or is
    the rule itself), and each can change what a delivery carries or how it
    is linted."""
    assert path in lint_inputs()
    root, _ = scratch_pool(tmp_path)
    run = pull_request(root, uv_bin, tmp_path, append(path))
    assert run.returncode == 0, run.log
    assert [c[0] for c in chosen(run)] == ["intro", "programming", "dp", "jax"]
    assert "every delivery: the change, 1 path(s) against" in run.summary


def test_a_change_that_reaches_no_site_checks_nothing(uv_bin, tmp_path):
    root, _ = scratch_pool(tmp_path)
    run = pull_request(root, uv_bin, tmp_path, append("README.md"))
    assert run.returncode == 0, run.log
    assert run.outputs["checks"] == ""
    assert "No delivery checked: the series the change reaches" in run.summary


def test_a_checkout_with_no_base_reaches_every_delivery(uv_bin, tmp_path):
    """Were the merge commit's first parent missing, what the change reaches
    could not be told: every delivery is checked, with no base to lint."""
    root, _ = scratch_pool(tmp_path)
    git(root, "checkout", "-q", "--orphan", "alone")
    run = pull_request(root, uv_bin, tmp_path, append("README.md"))
    assert run.returncode == 0, run.log
    assert [c[0] for c in chosen(run)] == ["intro", "programming", "dp", "jax"]
    assert run.outputs["base"] == "" and run.outputs["base_targets"] == ""
    assert "every delivery: the checkout holds no base (the merge commit's first parent)" in run.summary


def test_a_manual_run_has_no_base(uv_bin, tmp_path):
    root, _ = scratch_pool(tmp_path)
    run = choose(root, uv_bin, tmp_path)
    assert run.outputs["base"] == "" and run.outputs["base_targets"] == "" and len(chosen(run)) == 4


def set_targets(value):
    def change(root):
        (root / ".github" / "workflows" / "relay.yml").write_text(f"name: relay\nenv:\n  TARGETS: {value}\n",
                                                                  encoding="utf-8")
    return change


def test_the_base_s_targets_are_read_from_the_base(uv_bin, tmp_path):
    """A pull request that adds programming to TARGETS (QuantEcon/lectures#185): programming fails from
    this pull request on, but the base's TARGETS, which the lint at the base goes by, does not hold it."""
    root, base = scratch_pool(tmp_path)
    run = pull_request(root, uv_bin, tmp_path, set_targets(f"{TODAY} programming=QuantEcon/lecture-python-programming"))
    assert run.returncode == 0, run.log
    assert ("programming", "fails", "QuantEcon/lecture-python-programming", "main") in chosen(run)
    assert run.outputs["base"] == base and run.outputs["base_targets"] == TODAY


def test_a_base_targets_it_cannot_read_gives_no_result_at_the_base(uv_bin, tmp_path):
    """Read leniently: the run goes on, and no delivery has a result at the base."""
    root, _ = scratch_pool(tmp_path, relay_yml="name: relay\nenv:\n  TARGETS: dp=QuantEcon/test-lecture-dp:auto\n")
    run = pull_request(root, uv_bin, tmp_path, set_targets(TODAY))
    assert run.returncode == 0, run.log
    assert run.outputs["base_targets"] == "" and len(chosen(run)) == 4


# --------------------------------------------------------------------------- #
# The lint of each delivery, end to end on a scratch series                   #
# --------------------------------------------------------------------------- #
def published(repo, upstreams, series):
    """The scratch series' checkout, published as ``test/intermediate``,
    where the workflow clones it from (``https://github.com/test/...``)."""
    bare = upstreams.root / "test" / "intermediate.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    git(repo.root, "clone", "-q", "--bare", str(series), str(bare))
    return "test/intermediate"


def commit(repo):
    """Commit the pool, the sites, the records and the tools (the lint at the base runs the base's own
    tools); return the commit."""
    pool_head(repo)
    git(repo.root, "add", "-A", "tools")
    git(repo.root, *GIT_ID, "commit", "-q", "--allow-empty", "-m", "the tools")
    return git(repo.root, "rev-parse", "HEAD").strip()


def lint(repo, upstreams, uv_bin, tmp_path, mode, target="test/intermediate", base="",
         base_targets="intermediate=test/intermediate"):
    commit(repo)
    return run_step("Lint each", {"CHECKS": f"intermediate:{mode}:{target}:main", "BASE": base,
                                  "BASE_TARGETS": base_targets, **upstreams.env}, repo.root, uv_bin, tmp_path)


def add_to_lecture(repo, text):
    lecture = repo.pool("kalman.md")
    lecture.write_text(lecture.read_text(encoding="utf-8") + text, encoding="utf-8")


def outside_markers(log):
    """The lines of the log a runner reads as workflow commands: those not
    between a ``::stop-commands::M`` and its ``::M::``."""
    out, marker = [], None
    for line in log.split("\n"):
        if marker is None:
            out.append(line)
            m = re.fullmatch(r"::stop-commands::(\w+)", line)
            if m:
                marker = m.group(1)
        elif line == f"::{marker}::":
            marker = None
            out.append(line)
    assert marker is None, "the log ends inside a stop-commands block"
    return out


def annotations(run):
    return [line for line in outside_markers(run.log) if line.startswith(("::error", "::warning"))]


def row(run, key="intermediate"):
    rows = [line for line in run.summary.splitlines() if line.startswith(f"| `{key}`")]
    assert len(rows) == 1, run.summary
    return rows[0]


FA_GAP = ("[prefix] lectures/kalman.md: {{doc}}`intro:{target}` names `intro`, which the live _config.yml of the "
          "edition test/intermediate.fa (it maps none) does not map: the edition's build of the translated page "
          "would not resolve it")


@pytest.mark.parametrize("mode, rc, level, result", [
    ("fails", 1, "error", "**refused (1): fails**"),
    ("reports", 0, "warning", "refused (1): reported"),
])
def test_a_refusal_fails_the_run_for_a_targets_site_and_is_reported_for_another(
        make_repo, edition, upstreams, uv_bin, tmp_path, mode, rc, level, result):
    """The edition gap this check is for: the series' own configuration maps
    `intro`, and so does fr's; fa's maps nothing. With no base (a manual
    run), a refusal of a TARGETS site's delivery fails."""
    repo, series, _ = delivery_repo(make_repo, "See {doc}`intro:lec`.\n")
    fa = edition("intermediate.fa", [])
    fr = edition("intermediate.fr", ["intro", "intermediate"])
    target = published(repo, upstreams, series)

    run = lint(repo, upstreams, uv_bin, tmp_path, mode)

    assert run.returncode == rc, run.log
    assert annotations(run) == [f"::{level}::intermediate, a delivery to {target}: " + FA_GAP.format(target="lec")]
    assert row(run) == (f"| `intermediate` | `{target}` at its `main` | {mode} | test/intermediate.fa at {fa[:7]} "
                        f"(it maps none); test/intermediate.fr at {fr[:7]} (intermediate, intro) | {result} |")
    assert "#### `intermediate`, a delivery to `test/intermediate`: refused by the lint" in run.summary
    assert "At the base" not in run.summary


def test_a_delivery_the_lint_passes_passes(make_repo, edition, upstreams, uv_bin, tmp_path):
    """Today's programming: no page names another site by prefix, and its fa
    edition maps none. The throwaway clone takes the overlay; nothing else
    is written."""
    repo, series, _ = delivery_repo(make_repo)
    edition("intermediate.fa", [])
    edition("intermediate.fr", [])
    published(repo, upstreams, series)
    run = lint(repo, upstreams, uv_bin, tmp_path, "fails")
    assert run.returncode == 0, run.log
    assert annotations(run) == []
    assert "(it maps none) | passes |" in run.summary and "####" not in run.summary
    assert git(series, "status", "--porcelain") == ""


@pytest.mark.parametrize("unreadable", ["edition", "target"])
@pytest.mark.parametrize("mode, rc, level", [("fails", 1, "error"), ("reports", 0, "warning")])
def test_what_it_cannot_read_fails_closed_for_a_targets_site(make_repo, edition, upstreams, uv_bin, tmp_path,
                                                             unreadable, mode, rc, level):
    """An edition (fr's repository is not there) or the target itself it
    cannot read: the delivery would stop, so a TARGETS site fails; another
    reports."""
    repo, series, _ = delivery_repo(make_repo, "See {doc}`intro:lec`.\n")
    edition("intermediate.fa", ["intro"])
    if unreadable == "edition":
        target = published(repo, upstreams, series)
    else:
        edition("intermediate.fr", ["intro"])
        target = "test/nowhere"
    run = lint(repo, upstreams, uv_bin, tmp_path, mode, target=target)
    assert run.returncode == rc, run.log
    assert len(annotations(run)) == 1, run.log
    assert annotations(run)[0].startswith(f"::{level}::intermediate, a delivery to {target}: the lint could not run: ")
    if unreadable == "edition":
        assert "the edition test/intermediate.fr (its sync is sync-translations-fr.yml): cannot read" \
            in annotations(run)[0]
    assert f"| {mode} | - | " + ("**error: fails**" if mode == "fails" else "error: reported") in run.summary
    assert "the lint could not run\n\n<pre>\n" in run.summary


# --------------------------------------------------------------------------- #
# Only a new refusal fails (the owner's decision of 14 December 2026)         #
# --------------------------------------------------------------------------- #
def refused_at_base(make_repo, edition, upstreams, text_at_base):
    """The scratch series, with ``text_at_base`` added to its lecture at the
    pull request's base; fa maps nothing, fr maps `intro`. Returns (repo,
    the target, the base)."""
    repo, series, _ = delivery_repo(make_repo, text_at_base)
    edition("intermediate.fa", [])
    edition("intermediate.fr", ["intro"])
    return repo, published(repo, upstreams, series), commit(repo)


def test_a_refusal_already_at_the_base_only_warns(make_repo, edition, upstreams, uv_bin, tmp_path):
    """The delivery was already refused before this pull request, which
    changes the lecture but adds no refusal: a warning, and the run is
    green, so an unrelated pull request is not held back."""
    repo, target, base = refused_at_base(make_repo, edition, upstreams, "See {doc}`intro:lec`.\n")
    add_to_lecture(repo, "\nA paragraph more.\n")

    run = lint(repo, upstreams, uv_bin, tmp_path, "fails", base=base)

    assert run.returncode == 0, run.log
    assert annotations(run) == [f"::warning::intermediate, a delivery to {target}: " + FA_GAP.format(target="lec")
                                + f" (already refused at the base, {base[:7]})"]
    assert row(run).endswith("| refused (1), each already refused at the base: reported |")
    assert "(already refused at the base) [prefix] lectures/kalman.md: {doc}`intro:lec` names `intro`" in run.summary
    assert f"At the base, `{base[:7]}`, the same delivery is refused too (1):" in run.summary
    assert f"unless it was already refused at the base (`{base[:7]}`)" in run.summary


def test_a_refusal_the_pull_request_brings_fails(make_repo, edition, upstreams, uv_bin, tmp_path):
    repo, target, base = refused_at_base(make_repo, edition, upstreams, "")
    add_to_lecture(repo, "See {doc}`intro:lec`.\n")

    run = lint(repo, upstreams, uv_bin, tmp_path, "fails", base=base)

    assert run.returncode == 1, run.log
    assert annotations(run) == [f"::error::intermediate, a delivery to {target}: " + FA_GAP.format(target="lec")]
    assert row(run).endswith("| **refused (1), each new (the base passes): fails** |")
    assert f"At the base, `{base[:7]}`, the same delivery passes: each refusal is new." in run.summary


def test_a_new_refusal_beside_one_already_at_the_base_fails(make_repo, edition, upstreams, uv_bin, tmp_path):
    repo, target, base = refused_at_base(make_repo, edition, upstreams, "See {doc}`intro:lec`.\n")
    add_to_lecture(repo, "See {doc}`intro:other`.\n")

    run = lint(repo, upstreams, uv_bin, tmp_path, "fails", base=base)

    assert run.returncode == 1, run.log
    assert annotations(run) == [
        f"::warning::intermediate, a delivery to {target}: " + FA_GAP.format(target="lec")
        + f" (already refused at the base, {base[:7]})",
        f"::error::intermediate, a delivery to {target}: " + FA_GAP.format(target="other"),
    ]
    assert row(run).endswith("| **refused (2), 1 new since the base: fails** |")


def test_a_site_that_only_reports_is_not_linted_at_the_base(make_repo, edition, upstreams, uv_bin, tmp_path):
    repo, target, base = refused_at_base(make_repo, edition, upstreams, "")
    add_to_lecture(repo, "See {doc}`intro:lec`.\n")
    run = lint(repo, upstreams, uv_bin, tmp_path, "reports", base=base)
    assert run.returncode == 0, run.log
    assert "the same delivery at the base" not in run.log and "At the base" not in run.summary
    assert row(run).endswith("| refused (1): reported |")


def test_a_refusal_the_pull_request_s_own_tools_bring_fails(make_repo, edition, upstreams, uv_bin, tmp_path):
    """The lint at the base runs the base's own tools, from a worktree: a pull request that changes the
    relay so it refuses what it did not refuse before fails, though the pool is unchanged. (Run with the
    pull request's tools, the base would be refused the same way, and the refusal read as old.)"""
    repo, target, base = refused_at_base(make_repo, edition, upstreams, "")
    relay = repo.root / "tools" / "relay"
    text = relay.read_text(encoding="utf-8")
    end = "    return sorted(set(out), key=lambda p: (LINT_RULES.index(p[0]), p[1], p[2]))\n"
    assert text.count(end) == 1
    relay.write_text(text.replace(end, "    out.append((\"contents\", \"_toc.yml\", \"planted by the pull request's "
                                       "tools/relay\"))\n" + end), encoding="utf-8")

    run = lint(repo, upstreams, uv_bin, tmp_path, "fails", base=base)

    assert run.returncode == 1, run.log
    assert annotations(run) == [f"::error::intermediate, a delivery to {target}: [contents] lectures/_toc.yml: "
                                "planted by the pull request's tools/relay"]
    assert row(run).endswith("| **refused (1), each new (the base passes): fails** |")


def test_a_site_new_to_targets_whose_delivery_is_refused_fails(make_repo, edition, upstreams, uv_bin, tmp_path):
    """The pull request that adds a site to TARGETS (as QuantEcon/lectures#185 adds programming): the
    base's TARGETS does not pair it, so it has no result at the base and each refusal is new. A turn-on
    whose delivery is already refused fails."""
    repo, target, base = refused_at_base(make_repo, edition, upstreams, "See {doc}`intro:lec`.\n")
    add_to_lecture(repo, "\nA paragraph more.\n")

    run = lint(repo, upstreams, uv_bin, tmp_path, "fails", base=base, base_targets="dp=QuantEcon/test-lecture-dp")

    assert run.returncode == 1, run.log
    assert "the same delivery at the base" not in run.log
    assert annotations(run) == [f"::error::intermediate, a delivery to {target}: " + FA_GAP.format(target="lec")]
    assert row(run).endswith("| **refused (1), each new (the base's TARGETS does not pair intermediate with "
                             "test/intermediate): fails** |")
    assert ("The base's TARGETS does not pair `intermediate` with `test/intermediate`, so there is no result at "
            "the base: each refusal is new.") in run.summary


def test_a_pull_request_that_maps_one_prefix_leaves_the_others_as_they_were(
        make_repo, edition, upstreams, uv_bin, tmp_path):
    """A refusal by the delivered configuration lists every prefix it maps, so mapping one prefix changes
    the text of the others: they are the same refusals (the same link and prefix, by the same
    configuration), so a partial mend stays green."""
    repo, series, _ = delivery_repo(make_repo, "See {doc}`nowhere:a` and {doc}`elsewhere:b`.\n")
    edition("intermediate.fa", ["nowhere"])
    edition("intermediate.fr", ["nowhere"])
    target = published(repo, upstreams, series)
    base = commit(repo)
    config = repo.root / "sites" / "intermediate" / "_config.yml"
    text = config.read_text(encoding="utf-8")
    anchor = "        - https://python.quantecon.org/\n        - null\n"
    assert text.count(anchor) == 1
    config.write_text(text.replace(anchor, anchor + "      nowhere:\n        - https://nowhere.quantecon.org/\n"
                                                    "        - null\n"), encoding="utf-8")

    run = lint(repo, upstreams, uv_bin, tmp_path, "fails", base=base)

    assert run.returncode == 0, run.log
    assert annotations(run) == [
        f"::warning::intermediate, a delivery to {target}: [prefix] lectures/kalman.md: {{doc}}`elsewhere:b` names "
        "`elsewhere`, which the delivered _config.yml does not map (intermediate, intro, nowhere)"
        f" (already refused at the base, {base[:7]})"]
    assert row(run).endswith("| refused (1), each already refused at the base: reported |")
    assert "does not map (intermediate, intro)" in run.summary  # the base's own refusal, as it read there


# --------------------------------------------------------------------------- #
# What the pull request's text can reach                                      #
# --------------------------------------------------------------------------- #
def test_the_pull_request_s_text_starts_no_workflow_command_and_reaches_the_summary_escaped(
        make_repo, edition, upstreams, uv_bin, tmp_path):
    """A {doc} target may run over lines: the tool prints it as it is, so
    its output sits between stop-commands markers; the annotation escapes
    `%`, the carriage return and the line break (a runner decodes `%0A` in
    one), and the summary escapes the HTML."""
    repo, series, _ = delivery_repo(make_repo, "See {doc}`intro:a<b>&%0A\r\n::error::planted`.\n")
    edition("intermediate.fa", [])
    edition("intermediate.fr", ["intro"])
    published(repo, upstreams, series)

    run = lint(repo, upstreams, uv_bin, tmp_path, "fails")

    assert run.returncode == 1, run.log
    assert "\n::error::planted" in run.log, "the planted line is in the tool's output"
    commands = outside_markers(run.log)
    assert not [line for line in commands if "planted" in line and not line.startswith("::error::intermediate")]
    assert len(annotations(run)) == 1
    assert "{doc}`intro:a<b>&%250A%0D%0A::error::planted` names `intro`" in annotations(run)[0]
    assert "\r" not in annotations(run)[0]
    assert "intro:a&lt;b&gt;&amp;%0A\r\n::error::planted" in run.summary and "<b>" not in run.summary


# --------------------------------------------------------------------------- #
# A stand-in for tools/relay: a plan for each commit                          #
# --------------------------------------------------------------------------- #
FAKE_RELAY = """\
import json, os, sys
args = sys.argv[1:]
at, plan = args[args.index("--at") + 1], args[args.index("--plan") + 1]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(at + "\\n")
case = json.loads(os.environ["FAKE_CASES"])[at]
if case.get("plan") is not None:
    with open(plan, "w") as f:
        json.dump(case["plan"], f)
sys.stderr.write(case.get("stderr", ""))
sys.exit(case["rc"])
"""
REFUSAL = {"rule": "prefix", "path": "lectures/a.md", "detail": "{doc}`jax:x` names `jax`, which ..."}


def fake(tmp_path, upstreams, uv_bin, cases, mode="fails", base_targets="dp=test/series", base=None):
    """The lint step on a pool of two commits, the base and the merge
    commit, whose tools/relay is the stand-in, answering ``cases``
    (``{"base"|"head": {rc, plan, stderr}}``). Returns (run, the commits
    the stand-in was asked about, base, head)."""
    root = tmp_path / "fake-pool"
    (root / "tools").mkdir(parents=True)
    (root / "tools" / "relay").write_text(FAKE_RELAY, encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, *GIT_ID, "commit", "-q", "-m", "the base")
    base = base or git(root, "rev-parse", "HEAD").strip()
    git(root, *GIT_ID, "commit", "-q", "--allow-empty", "-m", "the merge commit")
    head = git(root, "rev-parse", "HEAD").strip()
    upstreams.commit("series", {"README.md": "# A series\n"})
    log = tmp_path / "fake.log"
    run = run_step("Lint each", {"CHECKS": f"dp:{mode}:test/series:main", "BASE": base, "BASE_TARGETS": base_targets,
                                 "FAKE_CASES": json.dumps({base: cases.get("base", {}), head: cases["head"]}),
                                 "FAKE_LOG": str(log), **upstreams.env}, root, uv_bin, tmp_path)
    asked = log.read_text(encoding="utf-8").split() if log.is_file() else []
    return run, ["head" if c == head else "base" if c == base else c for c in asked], base, head


def test_a_base_it_cannot_lint_fails_closed(upstreams, uv_bin, tmp_path):
    run, asked, base, _ = fake(tmp_path, upstreams, uv_bin, {
        "head": {"rc": 1, "plan": {"editions": [], "lint": [REFUSAL]}},
        "base": {"rc": 2, "stderr": "relay deliver dp: error: cannot read the pool at <base>\n"}})
    assert run.returncode == 1, run.log
    assert asked == ["head", "base"]
    assert row(run, "dp").endswith("| **refused (1), and the base could not be linted: fails** |")
    assert annotations(run) == ["::error::dp, a delivery to test/series: [prefix] lectures/a.md: "
                                "{doc}`jax:x` names `jax`, which ..."]
    assert (f"At the base, `{base[:7]}`, the lint could not run, so each refusal counts as new:\n\n<pre>\n"
            "relay deliver dp: error: cannot read the pool at &lt;base&gt;\n</pre>") in run.summary


def test_a_base_refused_with_no_plan_fails_closed(upstreams, uv_bin, tmp_path):
    run, asked, _, _ = fake(tmp_path, upstreams, uv_bin, {
        "head": {"rc": 1, "plan": {"editions": [], "lint": [REFUSAL]}}, "base": {"rc": 1}})
    assert run.returncode == 1 and asked == ["head", "base"], run.log
    assert row(run, "dp").endswith("| **refused (1), and the base could not be linted: fails** |")


def test_a_base_it_cannot_make_a_worktree_of_fails_closed(upstreams, uv_bin, tmp_path):
    run, asked, _, _ = fake(tmp_path, upstreams, uv_bin, {
        "head": {"rc": 1, "plan": {"editions": [], "lint": [REFUSAL]}}}, base="0" * 40)
    assert run.returncode == 1 and asked == ["head"], run.log
    assert row(run, "dp").endswith("| **refused (1), and the base could not be linted: fails** |")
    assert "the lint could not run, so each refusal counts as new" in run.summary


def test_a_delivery_that_cannot_run_at_the_merge_commit_is_not_linted_at_the_base(upstreams, uv_bin, tmp_path):
    run, asked, _, _ = fake(tmp_path, upstreams, uv_bin, {"head": {"rc": 2, "stderr": "boom\n"}})
    assert run.returncode == 1 and asked == ["head"], run.log
    assert row(run, "dp").endswith("| **error: fails** |")


def test_an_edition_s_name_reaches_the_summary_escaped(upstreams, uv_bin, tmp_path):
    """The relay keeps only names a prefix or a repository can have, so this
    is the second line: the summary escapes what an edition is read as."""
    editions = [{"repo": "a/<b>&", "commit": "0123456789abcdef", "prefixes": ["<i>", "x"]}]
    run, _, _, _ = fake(tmp_path, upstreams, uv_bin, {"head": {"rc": 0, "plan": {"editions": editions, "lint": []}}})
    assert run.returncode == 0, run.log
    assert "| a/&lt;b&gt;&amp; at 0123456 (&lt;i&gt;, x) | passes |" in row(run, "dp")
    assert "<b>" not in run.summary and "<i>" not in run.summary


# --------------------------------------------------------------------------- #
# What makes a refusal the same at the base (Copilot's review of a3e996c)     #
# --------------------------------------------------------------------------- #
def old_at_base(known, lint):
    """Run the workflow's own jq comparison (`same`, from the lint step) on a
    base's refusals ``known`` and a pull request's ``lint``: whether each
    of the pull request's refusals is old."""
    script = step("Lint each delivery")["run"]
    match = re.search(r"^\s*same='(def same: .*)'$", script, re.M)
    assert match, "the lint step defines no `same`"
    jq = shutil.which("jq")
    assert jq, "jq is needed (GitHub's runners carry it)"
    out = subprocess.run([jq, "-c", "--argjson", "known", json.dumps(known), match.group(1) + " [.lint[] | old($known)]"],
                         input=json.dumps({"lint": lint}), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def live_gap(path, target, editions):
    """A refusal as tools/relay words an edition's gap, for ``editions``, a list of (repo, its prefixes)."""
    listed = ", ".join(f"{repo} ({', '.join(maps) or 'it maps none'})" for repo, maps in editions)
    return {"rule": "prefix", "path": path,
            "detail": f"{{doc}}`{target}` names `{target.partition(':')[0]}`, which the live _config.yml of the "
                      f"edition{'s' if len(editions) > 1 else ''} {listed} does not map: the edition's build of "
                      "the translated page would not resolve it"}


def test_an_edition_newly_refusing_a_link_makes_the_refusal_new():
    """fa refused the link at the base; the pull request makes fr refuse it too: the grouped refusal is new,
    though its link, its prefix and its page are the base's."""
    base = [live_gap("lectures/a.md", "intro:lec", [("test/x.fa", [])])]
    pr = [live_gap("lectures/a.md", "intro:lec", [("test/x.fa", []), ("test/x.fr", ["jax"])]),
          live_gap("lectures/a.md", "intro:lec", [("test/x.fa", ["jax"])])]
    assert old_at_base(base, pr) == [False, True]


def test_an_edition_that_stops_refusing_leaves_the_refusal_old():
    base = [live_gap("lectures/a.md", "intro:lec", [("test/x.fa", []), ("test/x.fr", [])])]
    pr = [live_gap("lectures/a.md", "intro:lec", [("test/x.fa", [])])]
    assert old_at_base(base, pr) == [True]


def test_a_link_over_a_line_break_is_matched_like_any_other():
    """A {doc} target that runs over a line break, refused at the base; the pull request maps another
    prefix, so the list in the detail changes: the refusal is still the base's."""
    detail = "{{doc}}`jax:long\ntarget` names `jax`, which the delivered _config.yml does not map ({})"
    base = [{"rule": "prefix", "path": "lectures/b.md", "detail": detail.format("intro")}]
    pr = [{"rule": "prefix", "path": "lectures/b.md", "detail": detail.format("intro, quantecon")}]
    assert old_at_base(base, pr) == [True]
