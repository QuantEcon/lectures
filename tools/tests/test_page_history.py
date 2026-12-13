"""A page's history from two repositories (QuantEcon/project-monorepo#84):
the options ``tools/stage-site`` stages for a cut-over series, the build of a
switch pull request before its mark is on main, and the snapshot
``tools/promote --switch`` writes.

For a series marked ``cutover:`` in ``sync/manifest.yml``, the staged
``_config.yml`` gains quantecon-book-theme's ``history_since`` (the commit
that added the mark, ``tools/sync --boundary``), ``history_snapshot``
(``sync/history/<key>.json``) and ``history_path_map`` (the site's own
pages); without the boundary or the snapshot it gets the path map alone, so
the theme has nothing to warn about in a strict build. The switch writes
the snapshot from a full clone of the series' repository with the theme's
own generator, which these tests stand in for: a fake ``uv`` that checks
what it is given and writes the snapshot's format from git, offline."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import GIT_ID, git, lecture_text
from test_cutover_mark import consumer_repo
from test_sites import config, make_site, pool_repo, site_yml, stage_site_module, write

REAL = Path(__file__).resolve().parent.parent.parent
OPTIONS = ("history_since", "history_snapshot", "history_path_map")
SNAPSHOT = {"version": 1, "repository_url": "https://github.com/test/dp", "pin": "0" * 40, "max_entries": 50,
            "paths": {"lectures/intro.md": [{"hash": "1" * 40, "author": "A", "timestamp": 1, "subject": "s"}]}}


def theme_options(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))["sphinx"]["config"]["html_theme_options"]


def dp_site_repo(make_repo, mark=True, snapshot=True):
    """intro and dp, a consumer, with dp's site (two pages of its own) and,
    with ``mark``, dp's ``cutover:`` mark; with ``snapshot``, its
    sync/history/dp.json. Not yet a git repository."""
    repo = pool_repo(make_repo, series=("intro", "dp"), consumers=("dp",))
    make_site(repo, key="dp", toc=("intro", "solow", "status"), pages=("intro", "status"),
              cfg=config("dp", mapping={"intro": ["https://intro.quantecon.org/", None]}),
              meta=site_yml(local_links=True))
    if mark:
        repo.write_manifest(consumers=("dp",), marks={"dp": {"date": "2026-12-07", "pin": repo.pin("dp")}})
    if snapshot:
        write(repo.root / "sync" / "history" / "dp.json", json.dumps(SNAPSHOT))
    return repo


def commit_all(root, message="a commit"):
    git(root, "add", "-A")
    git(root, *GIT_ID, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD").strip()


def init(root):
    git(root, "init", "-q", "-b", "main")
    # The staging leaves its record and copies here; the repository ignores them.
    write(root / ".gitignore", "_build/\nmirror/\n")


def without_added(text):
    """``text``'s lines less those staging adds: its comment and the options."""
    return [line for line in text.splitlines()
            if "# staged by tools/stage-site" not in line and not line.strip().startswith(OPTIONS)]


def resolves(root, sha):
    """Whether ``sha`` is a commit in the repository at ``root``: what the
    theme checks of history_since before it warns."""
    return subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"],
                          capture_output=True).returncode == 0


# --------------------------------------------------------------------------- #
# tools/stage-site                                                            #
# --------------------------------------------------------------------------- #
def test_a_cut_over_series_stages_both_histories_and_the_map(make_repo):
    repo = dp_site_repo(make_repo, mark=False)
    init(repo.root)
    commit_all(repo.root, "before the cutover")
    repo.write_manifest(consumers=("dp",), marks={"dp": {"date": "2026-12-07", "pin": repo.pin("dp")}})
    boundary = commit_all(repo.root, "dp cuts over")
    write(repo.pool("solow.md"), lecture_text("Solow, after the cutover"))
    commit_all(repo.root, "an edit after the cutover")
    site_config = (repo.root / "sites/dp/_config.yml").read_text(encoding="utf-8")

    res = repo.stage_site("--local-links", "dp")

    assert res.returncode == 0, res.stdout + res.stderr
    staged = repo.pool("_config.yml")
    assert theme_options(staged) == {
        **theme_options(repo.root / "sites/dp/_config.yml"),
        "history_since": boundary,
        "history_snapshot": "../sync/history/dp.json",
        "history_path_map": {"intro.md": "sites/dp/intro.md", "status.md": "sites/dp/status.md"},
    }
    # Everything else as the site's own: the options are added, nothing else.
    before, after = yaml.safe_load(site_config), yaml.safe_load(staged.read_text(encoding="utf-8"))
    del after["sphinx"]["config"]["html_theme_options"], before["sphinx"]["config"]["html_theme_options"]
    assert after == before
    assert without_added(staged.read_text(encoding="utf-8")) == site_config.splitlines()
    # The snapshot path is read against lectures/, where the staged file sits.
    assert (repo.pool("") / "../sync/history/dp.json").resolve() == (repo.root / "sync/history/dp.json").resolve()
    assert resolves(repo.root, boundary)
    assert res.stdout.splitlines()[1] == (
        f"stage-site dp: page history from two repositories (dp is marked cut over): this repository's commits since "
        f"{boundary[:12]}, then the series' from sync/history/dp.json; 2 site page(s) mapped to sites/dp/")
    # The site's own file is untouched, and the record holds the bytes staged,
    # so --clean removes the copy.
    assert (repo.root / "sites/dp/_config.yml").read_text(encoding="utf-8") == site_config
    assert repo.stage_site("--clean", "dp").returncode == 0
    assert not staged.exists()
    assert git(repo.root, "status", "--porcelain") == ""


def test_a_series_with_no_mark_stages_its_config_as_it_is(make_repo):
    repo = dp_site_repo(make_repo, mark=False)
    init(repo.root)
    commit_all(repo.root)

    res = repo.stage_site("dp")

    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.pool("_config.yml").read_bytes() == (repo.root / "sites/dp/_config.yml").read_bytes()
    assert res.stdout.splitlines() == ["stage-site dp: 7 file(s) copied into lectures/ (recorded in _build/stage-site.json)"]


def test_a_switch_pull_requests_merge_commit_is_its_own_boundary(make_repo):
    # A pull request's build checks out its merge commit (actions/checkout's
    # default for a pull request), which adds the mark: the boundary is that
    # commit, which resolves there, and nothing comes after it, so the pages
    # show the series' history alone, as they will once it merges. Merged
    # with a merge commit, main's boundary is the merge commit too.
    repo = dp_site_repo(make_repo, mark=False, snapshot=False)
    init(repo.root)
    commit_all(repo.root, "main before the switch")
    git(repo.root, "checkout", "-q", "-b", "switch")
    repo.write_manifest(consumers=("dp",), marks={"dp": {"date": "2026-12-07", "pin": repo.pin("dp")}})
    write(repo.root / "sync" / "history" / "dp.json", json.dumps(SNAPSHOT))
    commit_all(repo.root, "sync: dp cuts over")
    git(repo.root, "checkout", "-q", "main")
    write(repo.pool("other.md"), lecture_text("Other"))
    commit_all(repo.root, "main moves on")
    git(repo.root, *GIT_ID, "merge", "-q", "--no-ff", "-m", "Merge the switch", "switch")
    merge = git(repo.root, "rev-parse", "HEAD").strip()

    res = repo.stage_site("dp")

    assert res.returncode == 0, res.stdout + res.stderr
    options = theme_options(repo.pool("_config.yml"))
    assert options["history_since"] == merge
    assert options["history_snapshot"] == "../sync/history/dp.json"
    assert resolves(repo.root, merge)
    assert git(repo.root, "rev-list", "--count", f"{merge}..HEAD") == "0\n"


@pytest.mark.parametrize("case", ["uncommitted", "shallow", "no-git", "no-snapshot"])
def test_without_its_boundary_or_snapshot_the_series_history_is_left_out(make_repo, tmp_path, case):
    # The theme warns, failing a strict build, on a history_since that does
    # not resolve and on a shallow clone with a snapshot; and either option
    # alone would show a page's history wrongly. So the staged config takes
    # neither, only the map, and staging says why and goes on.
    repo = dp_site_repo(make_repo, mark=False, snapshot=case != "no-snapshot")
    root = repo.root
    if case != "no-git":
        init(root)
        commit_all(root, "before the cutover")
    if case == "shallow":
        repo.write_manifest(consumers=("dp",), marks={"dp": {"date": "2026-12-07", "pin": repo.pin("dp")}})
        commit_all(root, "dp cuts over")
        write(repo.pool("solow.md"), lecture_text("Solow, later"))
        commit_all(root, "later")
        clone = tmp_path / "shallow"
        git(tmp_path, "clone", "-q", "--depth", "1", root.as_uri(), str(clone))
        # The clone holds the tracked files; the snapshot is tracked too.
        root = clone
        reason = "the boundary needs full history, and this clone is shallow"
    else:
        repo.write_manifest(consumers=("dp",), marks={"dp": {"date": "2026-12-07", "pin": repo.pin("dp")}})
        if case == "no-snapshot":
            commit_all(root, "dp cuts over")
        reason = {"uncommitted": "no commit adds the mark", "no-git": "is not a git repository",
                  "no-snapshot": "sync/history/dp.json is not there (`tools/promote --switch dp` writes it)"}[case]
    summary = tmp_path / "summary.md"

    res = subprocess.run([sys.executable, str(root / "tools" / "stage-site"), "dp"], capture_output=True, text=True,
                         env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)})

    assert res.returncode == 0, res.stdout + res.stderr
    staged = root / "lectures" / "_config.yml"
    options = theme_options(staged)
    assert not {"history_since", "history_snapshot"} & set(options)
    assert options["history_path_map"] == {"intro.md": "sites/dp/intro.md", "status.md": "sites/dp/status.md"}
    lines = res.stdout.splitlines()
    assert lines[1] == ("stage-site dp: page history: dp is marked cut over, but the series' history is left out, so "
                        "its lectures show this repository's history alone, as before its cutover; 2 site page(s) "
                        "mapped to sites/dp/")
    notes = [line for line in lines if line.startswith("  [page history] ")]
    assert len(notes) == 1 and reason in notes[0]
    # Under Actions, an annotation and the step's summary say so too.
    assert any(line.startswith("::warning title=Page history (tools/stage-site dp)::") for line in lines)
    assert summary.read_text().startswith("#### Page history (`tools/stage-site dp`)\n\n" + lines[1] + "\n\n- ")


def test_a_config_staging_cannot_place_the_options_in_stops_before_anything_is_copied(make_repo):
    repo = dp_site_repo(make_repo)
    cfg = yaml.safe_load(config("dp", mapping={"intro": ["https://intro.quantecon.org/", None]}))
    del cfg["sphinx"]["config"]["html_theme_options"]
    write(repo.root / "sites/dp/_config.yml", yaml.safe_dump(cfg, sort_keys=False))
    before = sorted(p.relative_to(repo.root).as_posix() for p in repo.pool("").rglob("*"))

    res = repo.stage_site("dp")

    assert res.returncode == 2
    assert "sites/dp/_config.yml: staging adds the page-history options to its html_theme_options block" in res.stderr
    assert sorted(p.relative_to(repo.root).as_posix() for p in repo.pool("").rglob("*")) == before
    assert not (repo.root / "_build" / "stage-site.json").exists()


@pytest.mark.parametrize("key", sorted(p.name for p in (REAL / "sites").iterdir() if (p / "_config.yml").is_file()))
def test_every_real_sites_config_takes_the_options(key):
    # Each site cuts over in turn: its own _config.yml, comments, repeated
    # keys and all, must take the options with nothing else changed.
    tool = stage_site_module()
    path = REAL / "sites" / key / "_config.yml"
    text = path.read_text(encoding="utf-8")
    options = {"history_since": "e925e58062c9dacea54d3ffca69a1213dd9bf16a",
               "history_snapshot": f"../sync/history/{key}.json",
               "history_path_map": {"intro.md": f"sites/{key}/intro.md"}}

    staged = tool.config_with_history(text, options, f"sites/{key}/_config.yml")

    assert without_added(staged) == text.splitlines()
    after, before = yaml.safe_load(staged), yaml.safe_load(text)
    assert after["sphinx"]["config"]["html_theme_options"] == {**before["sphinx"]["config"]["html_theme_options"],
                                                               **options}


# --------------------------------------------------------------------------- #
# tools/promote --switch writes the snapshot                                  #
# --------------------------------------------------------------------------- #
FAKE_UV = r'''#!{python}
"""A stand-in for `uv run --quiet --no-project --with quantecon-book-theme==X
python -m quantecon_book_theme.history_snapshot snapshot ...`: it logs its
arguments, refuses a shallow clone as the generator does, and writes the
snapshot's format from git."""
import fnmatch, json, os, subprocess, sys
args = sys.argv[1:]
with open({log!r}, "a") as out:
    out.write(json.dumps(args) + "\n")
if os.environ.get("FAKE_GENERATOR_FAILS"):
    sys.exit("generator: it failed")
head = ["run", "--quiet", "--no-project", "--with"]
assert args[:4] == head and args[5:10] == ["python", "-m", "quantecon_book_theme.history_snapshot", "snapshot", "--repo"], args
opts = dict(zip(args[9::2], args[10::2]))
repo, pin = opts["--repo"], opts["--pin"]
def git(*a):
    return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, check=True).stdout
if git("rev-parse", "--is-shallow-repository").strip() == "true":
    sys.exit(f"{{repo}} is a shallow clone, so its history is incomplete")
full = git("rev-parse", pin + "^{{commit}}").strip()
paths = {{}}
for path in git("ls-tree", "-r", "--name-only", full).splitlines():
    if fnmatch.fnmatchcase(path, opts["--paths"]):
        log = git("log", "--format=%H%x1f%an%x1f%ct%x1f%s", "--follow", full, "--", path)
        paths[path] = [dict(zip(("hash", "author", "timestamp", "subject"), line.split("\x1f"))) for line in log.splitlines()]
data = {{"version": 1, "repository_url": opts["--repository-url"], "pin": full, "max_entries": 50, "paths": paths}}
open(opts["--out"], "w").write(json.dumps(data, indent=1) + "\n")
'''


@pytest.fixture
def switch_env(tmp_path, upstreams):
    """``(env, log)``: the fake generator first on PATH, and git reaching the
    local upstreams for https://github.com/."""
    bin_dir = tmp_path / "fake-uv"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    uv = bin_dir / "uv"
    uv.write_text(FAKE_UV.format(python=sys.executable, log=str(log)), encoding="utf-8")
    uv.chmod(0o755)
    return {**upstreams.env, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}, log


def dp_upstream(repo, upstreams):
    """dp's repository: two commits to its lectures, then one that moves
    past the pin. dp's pin (in sync/state.yml and its mirror's .pin) is the
    second, as at a switch; returns it."""
    upstreams.commit("dp", {"lectures/mccall.md": "one\n", "lectures/_toc.yml": "root: intro\n"}, "dp: first")
    pin = upstreams.commit("dp", {"lectures/mccall.md": "two\n", "lectures/lake.md": "lake\n"}, "dp: second")
    upstreams.commit("dp", {"lectures/mccall.md": "three\n"}, "dp: after the pin")
    pins = {key: repo.pin(key) for key in repo.order}
    repo.write_state({**pins, "dp": pin})
    (repo.root / "_base" / "update").mkdir(parents=True)
    shutil.copy(REAL / "_base" / "update" / "environment.yml", repo.root / "_base" / "update" / "environment.yml")
    return pin


def theme_pin():
    text = (REAL / "_base" / "update" / "environment.yml").read_text(encoding="utf-8")
    return next(line.split("- ", 1)[1].strip() for line in text.splitlines() if "- quantecon-book-theme==" in line)


def sync_files(repo):
    return {p.relative_to(repo.root).as_posix(): p.read_bytes() for p in (repo.root / "sync").rglob("*") if p.is_file()}


def test_the_switch_writes_the_snapshot_from_a_full_clone_at_the_pin(make_repo, upstreams, switch_env):
    env, log = switch_env
    repo = consumer_repo(make_repo)
    pin = dp_upstream(repo, upstreams)

    res = repo.promote("--switch", "dp", history=True, env=env)

    assert res.returncode == 0, res.stdout + res.stderr
    assert yaml.safe_load((repo.root / "sync/manifest.yml").read_text())["series"]["dp"]["cutover"]["pin"] == pin
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(calls) == 1
    args = calls[0]
    assert args[:5] == ["run", "--quiet", "--no-project", "--with", theme_pin()]
    opts = dict(zip(args[9::2], args[10::2]))
    assert (opts["--pin"], opts["--repository-url"], opts["--paths"]) == (pin, "https://github.com/test/dp", "lectures/*.md")
    snapshot = json.loads((repo.root / "sync/history/dp.json").read_text())
    # The full history up to the pin, and nothing after it.
    assert snapshot["pin"] == pin
    assert {k: [e["subject"] for e in v] for k, v in snapshot["paths"].items()} == {
        "lectures/lake.md": ["dp: second"], "lectures/mccall.md": ["dp: second", "dp: first"]}
    assert res.stdout.splitlines()[-1] == (
        f"dp: page history: sync/history/dp.json written, the history of 2 pages in test/dp up to {pin[:12]} "
        "(2 commits), for tools/stage-site")
    # The clone was temporary.
    assert not Path(opts["--repo"]).exists()

    # Run again, the snapshot is kept, and nothing is cloned.
    again = repo.promote("--switch", "dp", history=True, env=env)
    assert again.returncode == 0, again.stdout + again.stderr
    assert "dp: page history: sync/history/dp.json is there, and is kept" in again.stdout
    assert len(log.read_text().splitlines()) == 1


def test_a_dry_run_and_no_history_write_no_snapshot(make_repo, upstreams, switch_env):
    env, log = switch_env
    repo = consumer_repo(make_repo)
    pin = dp_upstream(repo, upstreams)
    before = sync_files(repo)

    res = repo.promote("--switch", "dp", "--dry-run", history=True, env=env)

    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.splitlines()[-1] == (f"dp: page history: would write sync/history/dp.json from a full clone of "
                                           f"test/dp at {pin[:12]} (dry run: nothing cloned or written)")
    assert sync_files(repo) == before and not log.exists()

    res = repo.promote("--switch", "dp", "--no-history", history=True, env=env)

    assert res.returncode == 0, res.stdout + res.stderr
    assert "page history" not in res.stdout
    assert not (repo.root / "sync/history").exists() and not log.exists()
    assert repo.promote("--toc", "jax", "--no-history").returncode == 2


@pytest.mark.parametrize("failure", ["generator", "no repository"])
def test_a_snapshot_that_cannot_be_read_stops_the_switch_before_it_writes(make_repo, upstreams, switch_env, failure):
    env, _ = switch_env
    repo = consumer_repo(make_repo)
    dp_upstream(repo, upstreams)
    if failure == "generator":
        env = {**env, "FAKE_GENERATOR_FAILS": "1"}
        said = "generator: it failed"
    else:
        shutil.rmtree(upstreams.root / "test" / "dp.git")
        said = "cloning test/dp"
    before = sync_files(repo)

    res = repo.promote("--switch", "dp", history=True, env=env)

    assert res.returncode == 1
    assert res.stderr.startswith("error: dp's page-history snapshot could not be read, so nothing was written: ")
    assert said in res.stderr and "--no-history" in res.stderr
    assert sync_files(repo) == before


def test_a_switch_that_refuses_writes_no_snapshot(make_repo, upstreams, switch_env):
    # The snapshot is read first, and written only once the switch has
    # succeeded: a refused switch leaves no snapshot beside no mark. Here a
    # mark written by hand names another pin than dp's while dp's records
    # remain, which the switch refuses as most likely mistyped.
    env, log = switch_env
    repo = consumer_repo(make_repo)
    dp_upstream(repo, upstreams)
    first = git(upstreams.work / "dp", "rev-list", "--max-parents=0", "HEAD").strip()
    text = (repo.root / "sync/manifest.yml").read_text(encoding="utf-8")
    text = text.replace("    class: consumer\n", f"    class: consumer\n    cutover: {{date: '2026-12-07', pin: {first}}}\n")
    (repo.root / "sync/manifest.yml").write_text(text, encoding="utf-8")
    before = sync_files(repo)

    res = repo.promote("--switch", "dp", history=True, env=env)

    assert res.returncode == 1, res.stdout + res.stderr
    assert "most likely" in res.stderr
    assert len(log.read_text().splitlines()) == 1  # read, at the mark's pin
    assert sync_files(repo) == before


def test_every_build_that_stages_a_site_checks_out_full_history():
    # The boundary (tools/sync --boundary) and the theme's history read the
    # whole history, and the theme warns on a shallow clone, which fails the
    # strict build. Only site-build.yml's build job stages a site, and the
    # publish and the shadow build through it, so its checkout is the one.
    workflows = REAL / ".github" / "workflows"
    staging = sorted(p.name for p in workflows.glob("*.yml") if "tools/stage-site" in "\n".join(
        line for line in p.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#")))
    assert staging == ["site-build.yml"]
    build = yaml.safe_load((workflows / "site-build.yml").read_text(encoding="utf-8"))["jobs"]["build"]
    steps = build["steps"]
    checkouts = [i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("actions/checkout")]
    stage = next(i for i, s in enumerate(steps) if "tools/stage-site" in str(s.get("run", "")))
    assert len(checkouts) == 1 and checkouts[0] < stage
    assert steps[checkouts[0]]["with"]["fetch-depth"] == 0
    for caller in ("publish.yml", "shadow.yml"):
        jobs = yaml.safe_load((workflows / caller).read_text(encoding="utf-8"))["jobs"]
        assert any(j.get("uses") == "./.github/workflows/site-build.yml" for j in jobs.values()), caller
