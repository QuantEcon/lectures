"""tools/affected-sites: which sites a change reaches (QuantEcon/project-monorepo#77)."""

import importlib.machinery
import importlib.util
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
KEYS = ["dp", "intro", "intermediate"]
EMAIL = ["-c", "user.name=t", "-c", "user.email=t@example.org"]


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def toc(root, *chapters):
    return "format: jb-book\nroot: " + root + "\nchapters:\n" + "".join(f"- file: {c}\n" for c in chapters)


@pytest.fixture
def repo(make_repo):
    """Three sites: dp lists `shared` and `dp_only`; intro lists `shared` and
    `intro_only`; intermediate lists `int_only` in a part, with `int_nested`
    a section under it. The ledger records one `_shared` asset used by
    `dp_only` and `int_only`. dp builds in the series environment (its
    site.yml leaves it to the default), the others in base."""
    r = make_repo(["intro", "intermediate", "dp"])
    write(r.root / "sites/dp/_toc.yml", toc("intro", "shared", "dp_only"))
    write(r.root / "sites/intro/_toc.yml", toc("intro", "shared", "intro_only"))
    write(r.root / "sites/intermediate/_toc.yml",
          "format: jb-book\nroot: intro\nparts:\n- caption: One\n  chapters:\n  - file: int_only\n"
          "    sections:\n    - file: int_nested\n")
    write(r.root / "sites/dp/site.yml", "runner: ubuntu-latest\n")
    write(r.root / "sites/intro/site.yml", "runner: ubuntu-latest\nenvironment: base\n")
    write(r.root / "sites/intermediate/site.yml", "runner: gpu\nenvironment: base\n")
    for slug in ("intro", "shared", "dp_only", "intro_only", "int_only", "int_nested"):
        write(r.root / f"lectures/{slug}.md", f"# {slug}\n")
    write(r.root / "sync/ledger.yml", yaml.safe_dump({
        "lectures/dp_only.md": {"canonical": "dp", "assets": ["_static/_shared/two/fig.png"]},
        "lectures/int_only.md": {"canonical": "intermediate", "assets": ["_static/_shared/two/fig.png"]},
        "lectures/shared.md": {"canonical": "intro"},
    }))
    return r


def sites(repo, *paths, base=None):
    args = (["--base", base] if base else []) + KEYS
    res = repo.run("affected-sites", *args, input="".join(p + "\n" for p in paths))
    assert res.returncode == 0, res.stderr
    return res.stdout.split()


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo.root), *args], capture_output=True, text=True, check=True)


def commit(repo, message):
    git(repo, "add", "-A")
    git(repo, *EMAIL, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def changed_sites(repo, base):
    """The sites the workflow's own command reaches: git's NUL-separated
    diff of the base and the working tree, with no rename detection."""
    head = commit(repo, "head")
    diff = subprocess.run(["git", "-C", str(repo.root), "diff", "--no-renames", "--name-only", "-z", base, head],
                          capture_output=True, check=True).stdout.decode("utf-8")
    res = repo.run("affected-sites", "-z", "--base", base, *KEYS, input=diff)
    assert res.returncode == 0, res.stderr
    return res.stdout.split()


@pytest.fixture
def history(repo):
    git(repo, "init", "-q")
    return repo, commit(repo, "base")


@pytest.mark.parametrize("paths, expected", [
    # A lecture: every site that lists it, in the order given.
    (["lectures/shared.md"], ["dp", "intro"]),
    (["lectures/int_only.md"], ["intermediate"]),
    (["lectures/listed_nowhere.md"], []),
    # A section nested under a chapter, inside a part.
    (["lectures/int_nested.md"], ["intermediate"]),
    # A lecture's own assets, as its page; a _static folder that is no
    # lecture's: every site.
    (["lectures/_static/intro_only/fig.png"], ["intro"]),
    (["lectures/_static/lecture_specific/troubleshooting/launch.png"], KEYS),
    # A shared asset: the sites of the lectures the ledger says use it, or
    # every site when it records none.
    (["lectures/_static/_shared/two/fig.png"], ["dp", "intermediate"]),
    (["lectures/_static/_shared/unrecorded.png"], KEYS),
    # The bibliography with no base to compare it with, and any other pool
    # file: every site.
    (["lectures/_static/quant-econ.bib"], KEYS),
    (["lectures/odd-file.txt"], KEYS),
    # A site's own files: that site; sites/README.md, or a site not given: none.
    (["sites/intro/_config.yml"], ["intro"]),
    (["sites/README.md"], []),
    # The comparison's expected lists: read after a build, by no build.
    (["sites/intro/compare-expected.yml"], []),
    (["sites/compare-expected.yml"], []),
    (["sites/jax/_toc.yml"], []),
    # Every other input of the build: every site.
    (["tools/stage-site"], KEYS),
    (["_base/update/environment.yml"], KEYS),
    ([".github/workflows/site-build.yml"], KEYS),
    (["sync/manifest.yml"], KEYS),
    # tools/sync and the pins it reads: the sites in the series environment.
    (["sync/state.yml"], ["dp"]),
    (["tools/sync"], ["dp"]),
    # Anything else: none.
    (["README.md", "tools/tests/test_sites.py", ".github/workflows/tests.yml", "sync/ledger.yml"], []),
    ([], []),
    # Several paths: the union, in the order given.
    (["lectures/int_only.md", "sites/dp/intro.md"], ["dp", "intermediate"]),
])
def test_affected_sites_places_each_path(repo, paths, expected):
    assert sites(repo, *paths) == expected


def test_a_lecture_dropped_from_a_contents_list_still_builds_the_site_that_listed_it(history):
    repo, base = history
    # The change deletes intro_only and takes it out of intro's contents.
    (repo.root / "lectures/intro_only.md").unlink()
    write(repo.root / "sites/intro/_toc.yml", toc("intro", "shared"))

    assert sites(repo, "lectures/intro_only.md") == []
    assert sites(repo, "lectures/intro_only.md", base=base) == ["intro"]


def test_a_shared_asset_dropped_from_the_ledger_still_builds_the_sites_of_its_old_users(history):
    repo, base = history
    # The change stops dp_only using the asset, and the ledger with it.
    write(repo.root / "sync/ledger.yml", yaml.safe_dump({
        "lectures/dp_only.md": {"canonical": "dp"},
        "lectures/int_only.md": {"canonical": "intermediate", "assets": ["_static/_shared/two/fig.png"]},
    }))

    assert sites(repo, "lectures/_static/_shared/two/fig.png") == ["intermediate"]
    assert sites(repo, "lectures/_static/_shared/two/fig.png", base=base) == ["dp", "intermediate"]


def test_a_shared_asset_reaches_the_sites_of_the_lectures_whose_text_uses_it(history):
    # A lecture the pool owns is edited by hand, and the nightly refresh
    # records what its text uses, so its record can lag its text for a day:
    # the text is read too, here and at the base, so a lagging record never
    # builds fewer sites.
    repo, _ = history
    write(repo.root / "lectures/intro_only.md", "# intro_only\n\n![the figure](_static/_shared/two/fig.png)\n")
    assert sites(repo, "lectures/_static/_shared/two/fig.png") == KEYS
    # A file the ledger records for no lecture reaches the sites of the
    # lectures whose text uses it; one no lecture uses still reaches every site.
    write(repo.root / "lectures/shared.md", "# shared\n\n```{include} _static/_shared/three/note.md\n```\n")
    assert sites(repo, "lectures/_static/_shared/three/note.md") == ["dp", "intro"]
    assert sites(repo, "lectures/_static/_shared/unused.png") == KEYS
    # A change that drops the reference still builds the site that used it.
    base = commit(repo, "intro_only uses two/fig.png")
    write(repo.root / "lectures/intro_only.md", "# intro_only\n")
    assert sites(repo, "lectures/_static/_shared/two/fig.png") == ["dp", "intermediate"]
    assert sites(repo, "lectures/_static/_shared/two/fig.png", base=base) == KEYS


def test_a_pin_refresh_still_builds_a_site_the_change_moves_out_of_the_series_environment(history):
    repo, base = history
    write(repo.root / "sites/dp/site.yml", "runner: ubuntu-latest\nenvironment: base\n")

    assert sites(repo, "sync/state.yml") == []
    assert sites(repo, "sync/state.yml", base=base) == ["dp"]


def test_cutover_only_manifest_change(history):
    # A cutover pull request adds one `cutover:` line to sync/manifest.yml.
    # The build reads the manifest only for series keys and classes, so the
    # change reaches the cut-over series' own site, not every site.
    repo, base = history
    manifest = repo.root / "sync/manifest.yml"
    plain = manifest.read_text(encoding="utf-8")
    mark = "    cutover: {date: '2026-12-10', pin: " + "a" * 40 + "}\n"
    marked = plain.replace("    repo: test/dp\n", "    repo: test/dp\n" + mark)
    manifest.write_text(marked, encoding="utf-8")

    assert sites(repo, "sync/manifest.yml", base=base) == ["dp"]
    assert sites(repo, "sync/manifest.yml") == KEYS  # without --base, every site
    assert changed_sites(repo, base) == ["dp"]  # the workflow's own command
    head = git(repo, "rev-parse", "HEAD").stdout.strip()

    # A pin accepted later changes the mark alone too.
    manifest.write_text(marked.replace("}\n", ", accepted: {pin: " + "b" * 40 + ", date: '2026-12-11'}}\n"), encoding="utf-8")
    assert sites(repo, "sync/manifest.yml", base=head) == ["dp"]
    # Anything beside the mark is a build input, as it always was: every
    # site, for a change that touches no mark (a comment) too.
    manifest.write_text("# a comment\n" + marked, encoding="utf-8")
    assert sites(repo, "sync/manifest.yml", base=head) == KEYS
    manifest.write_text(marked.replace("    repo: test/intro\n", "    repo: test/intro\n    class: consumer\n"), encoding="utf-8")
    assert sites(repo, "sync/manifest.yml", base=head) == KEYS
    assert sites(repo, "sync/manifest.yml", base=base) == KEYS  # a mark and another change
    manifest.write_text("series: [unparseable\n", encoding="utf-8")
    assert sites(repo, "sync/manifest.yml", base=head) == KEYS


def test_a_site_with_no_site_yml_counts_as_series(repo):
    (repo.root / "sites/intro/site.yml").unlink()

    assert sites(repo, "sync/state.yml") == ["dp", "intro"]


def test_a_renamed_lecture_builds_the_sites_that_list_its_old_name(history):
    repo, base = history
    # A rename with no contents-list change: git, detecting the rename,
    # would print only the new name, which no site lists.
    git(repo, "mv", "lectures/intro_only.md", "lectures/intro_only_v2.md")

    assert changed_sites(repo, base) == ["intro"]


def test_an_asset_moved_out_of_its_lectures_folder_builds_that_lectures_sites(history):
    repo, base = history
    write(repo.root / "lectures/_static/int_only/fig.png", "png")
    base = commit(repo, "the asset")
    (repo.root / "lectures/_static/dp_only").mkdir()
    git(repo, "mv", "lectures/_static/int_only/fig.png", "lectures/_static/dp_only/fig.png")

    assert changed_sites(repo, base) == ["dp", "intermediate"]


def test_a_name_git_would_quote_reaches_its_site(history):
    repo, base = history
    write(repo.root / "lectures/_static/intro_only/caf\u00e9.png", "png")

    assert changed_sites(repo, base) == ["intro"]


def test_affected_sites_refuses_a_base_that_is_no_commit(history):
    repo, _ = history
    res = repo.run("affected-sites", "--base", "0123456789abcdef0123456789abcdef01234567", *KEYS, input="lectures/shared.md\n")

    assert res.returncode == 2
    assert "is no commit in this repository" in res.stderr


def test_affected_sites_refuses_a_contents_list_it_cannot_parse(repo):
    write(repo.root / "sites/intro/_toc.yml", "root: [unclosed\n")
    res = repo.run("affected-sites", *KEYS, input="lectures/shared.md\n")

    assert res.returncode == 2
    assert "cannot be parsed" in res.stderr
    assert "Traceback" not in res.stderr


def test_affected_sites_refuses_a_key_with_no_site(repo):
    res = repo.run("affected-sites", "dp", "nosuch", input="lectures/shared.md\n")

    assert res.returncode == 2
    assert "no sites/<key>/_toc.yml for nosuch" in res.stderr


def workflow():
    return yaml.safe_load((ROOT / ".github/workflows/site-build.yml").read_text(encoding="utf-8"))


def choose_step():
    steps = workflow()["jobs"]["sites"]["steps"]
    return next(s for s in steps if s.get("name") == "Choose the sites the change reaches")


def test_build_inputs_are_the_workflows_path_filter_outside_the_pool_and_the_sites():
    loader = importlib.machinery.SourceFileLoader("affected_sites", str(ROOT / "tools" / "affected-sites"))
    spec = importlib.util.spec_from_loader("affected_sites", loader)
    tool = importlib.util.module_from_spec(spec)
    loader.exec_module(tool)
    on = workflow().get("on", workflow().get(True))
    for event in ("push", "pull_request"):
        paths = [p for p in on[event]["paths"] if not p.startswith(("lectures/", "sites/"))]
        assert sorted(paths) == sorted(tool.BUILD_INPUTS + tool.SERIES_INPUTS + tool.HISTORY_INPUTS), event


def test_the_workflow_lists_renamed_paths_by_both_names_and_separates_them_with_nul():
    run = choose_step()["run"]

    assert 'git diff --no-renames --name-only -z "$base" HEAD' in run
    assert "tools/affected-sites -z --base" in run


def test_the_workflow_builds_every_site_for_a_change_to_the_rule_itself():
    run = choose_step()["run"]

    assert "grep -qzxF -e tools/affected-sites -e .github/workflows/site-build.yml" in run


@pytest.fixture
def merged(repo):
    """A pull request's checkout, as the workflow's has it: ``opened`` is
    main when the pull request was opened (what the event's base.sha still
    names); main has since changed intro_only; the pull request changes
    dp_only; and HEAD is the merge of the two, main first. The repository is
    its own ``origin``, serving any commit. Returns (repo, opened, main,
    head), ``head`` the pull request's (the event's head.sha)."""
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    git(repo, "remote", "add", "origin", repo.root.as_uri())
    opened = commit(repo, "main, when the pull request opened")
    write(repo.root / "lectures/intro_only.md", "# intro_only\n\nSince.\n")
    main = commit(repo, "main, since")
    git(repo, "checkout", "-q", "-b", "change", opened)
    write(repo.root / "lectures/dp_only.md", "# dp_only\n\nThe pull request's.\n")
    head = commit(repo, "the pull request")
    git(repo, "checkout", "-q", "main")
    git(repo, *EMAIL, "merge", "-q", "--no-ff", "-m", "the merge commit", "change")
    assert git(repo, "rev-parse", "HEAD^1", "HEAD^2").stdout.split() == [main, head]
    return repo, opened, main, head


def pr_env(opened, head):
    """The step's environment on a pull request whose event names ``opened`` as its base and ``head`` as its head."""
    return {"SITES": " ".join(KEYS), "EVENT": "pull_request", "PR_BASE": opened, "PR_HEAD": head, "LAST_GOOD": "",
            "CALLED_SITES": "", "PURPOSE": ""}


def test_a_pull_request_is_compared_with_the_merge_commit_s_first_parent(merged, run_script):
    repo, opened, main, head = merged
    # What a base behind the merge's would give: main's own change since, as the pull request's.
    stale = subprocess.run(["git", "-C", str(repo.root), "diff", "--no-renames", "--name-only", opened, "HEAD"],
                           capture_output=True, text=True, check=True).stdout.split()
    assert sites(repo, *stale, base=opened) == ["dp", "intro"]
    # The step reads the first parent, whatever the event holds, and fetches nothing.
    git(repo, "remote", "remove", "origin")
    res, outputs = run_script(choose_step()["run"], repo.root, pr_env(opened, head))
    assert res.returncode == 0, res.stdout
    assert outputs["keys"] == "dp"
    assert f"dp: the sites the change reaches, from 1 changed path(s) against {main[:7]}" in res.stdout


def test_a_checkout_as_shallow_as_the_workflow_s_holds_the_base(merged, run_script, tmp_path):
    repo, opened, main, head = merged
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "2", "--no-tags", repo.root.as_uri(), str(shallow)], check=True,
                   capture_output=True)
    subprocess.run(["git", "-C", str(shallow), "remote", "remove", "origin"], check=True)
    # The merge commit and its two parents, and no more: the commit the event's base.sha may name is not here.
    assert subprocess.run(["git", "-C", str(shallow), "cat-file", "-e", opened], capture_output=True).returncode != 0
    res, outputs = run_script(choose_step()["run"], shallow, pr_env(opened, head))
    assert res.returncode == 0, res.stdout
    assert outputs["keys"] == "dp" and f"from 1 changed path(s) against {main[:7]}" in res.stdout


def test_a_checkout_of_the_pull_request_s_head_builds_every_site_not_its_last_commit_s(merged, run_script):
    """Were the checkout given ``ref:`` the pull request's head, HEAD^1 would
    exist: the pull request's commit before, so that a second commit alone
    would choose the sites, and the first's would go unbuilt."""
    repo, opened, _, _ = merged
    git(repo, "checkout", "-q", "change")
    write(repo.root / "lectures/int_only.md", "# int_only\n\nThe pull request's second commit.\n")
    head = commit(repo, "the pull request's second commit")
    last = subprocess.run(["git", "-C", str(repo.root), "diff", "--no-renames", "--name-only", "HEAD^1", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.split()
    assert sites(repo, *last, base=git(repo, "rev-parse", "HEAD^1").stdout.strip()) == ["intermediate"]  # dp unbuilt
    for event_head in (head, ""):
        res, outputs = run_script(choose_step()["run"], repo.root, pr_env(opened, event_head))
        assert res.returncode == 0, res.stdout
        assert outputs["keys"] == " ".join(KEYS)
        assert "every site: the checkout is not the pull request's merge commit" in res.stdout
    # Nor a merge commit of some other head.
    git(repo, "checkout", "-q", "main")
    res, outputs = run_script(choose_step()["run"], repo.root, pr_env(opened, head))
    assert outputs["keys"] == " ".join(KEYS) and "is not the pull request's merge commit" in res.stdout


def test_the_checkout_holds_a_pull_request_s_base_and_the_event_s_is_not_read():
    steps = workflow()["jobs"]["sites"]["steps"]
    assert steps[0]["with"] == {"fetch-depth": 2, "persist-credentials": False}
    assert "base.sha" not in str(choose_step())
    assert "base=$(git rev-parse --verify --quiet 'HEAD^1^{commit}')" in choose_step()["run"]
    assert choose_step()["env"]["PR_HEAD"] == "${{ github.event.pull_request.head.sha }}"
    assert "merged=$(git rev-parse --verify --quiet 'HEAD^2^{commit}')" in choose_step()["run"]


def test_a_pull_request_whose_base_is_not_in_the_checkout_builds_every_site(merged, run_script):
    repo, opened, _, head = merged
    git(repo, "checkout", "-q", "--orphan", "alone")
    commit(repo, "no parent")
    res, outputs = run_script(choose_step()["run"], repo.root, pr_env(opened, head))
    assert res.returncode == 0, res.stdout
    assert outputs["keys"] == " ".join(KEYS)
    assert "every site: the checkout is not the pull request's merge commit" in res.stdout


def test_a_push_still_fetches_the_last_green_build_and_a_call_or_a_manual_run_takes_what_it_did(merged, run_script):
    repo, opened, main, head = merged
    env = {"SITES": " ".join(KEYS), "PR_BASE": "", "PR_HEAD": "", "LAST_GOOD": "", "CALLED_SITES": "", "PURPOSE": ""}
    # A push: against the last build that succeeded, fetched from origin.
    res, outputs = run_script(choose_step()["run"], repo.root, {**env, "EVENT": "push", "LAST_GOOD": opened})
    assert res.returncode == 0, res.stdout
    assert outputs["keys"] == "dp intro" and f"from 2 changed path(s) against {opened[:7]}" in res.stdout
    # One that cannot be fetched, or none: every site.
    res, outputs = run_script(choose_step()["run"], repo.root, {**env, "EVENT": "push", "LAST_GOOD": "0" * 40})
    assert outputs["keys"] == " ".join(KEYS) and "every site: the base 0000000 cannot be fetched" in res.stdout
    res, outputs = run_script(choose_step()["run"], repo.root, {**env, "EVENT": "push"})
    assert outputs["keys"] == " ".join(KEYS) and "no build on main that succeeded can be read" in res.stdout
    # A call builds the sites it names, even from a pull request's event; a manual run, every site.
    res, outputs = run_script(choose_step()["run"], repo.root, {**env, "EVENT": "pull_request", "PR_HEAD": head, "CALLED_SITES": "intro",
                                                                "PURPOSE": "shadow"})
    assert outputs["keys"] == "intro" and "the sites the caller names (purpose: shadow)" in res.stdout
    res, outputs = run_script(choose_step()["run"], repo.root, {**env, "EVENT": "workflow_dispatch"})
    assert outputs["keys"] == " ".join(KEYS) and "every site (workflow_dispatch)" in res.stdout


def test_a_push_is_compared_with_the_last_build_on_main_that_succeeded():
    steps = workflow()["jobs"]["sites"]["steps"]
    last = next(s for s in steps if s.get("id") == "last")

    assert last["if"] == "${{ github.event_name == 'push' }}"
    assert "branch=main&status=success" in last["run"]
    assert 'select(.event == "push" or .event == "schedule" or .event == "workflow_dispatch")' in last["run"]
    assert steps.index(last) < steps.index(choose_step())
    assert choose_step()["env"]["LAST_GOOD"] == "${{ steps.last.outputs.sha }}"
    assert "github.event.before" not in str(choose_step())
    assert workflow()["jobs"]["sites"]["permissions"] == {"contents": "read", "actions": "read"}


def test_only_the_query_step_holds_the_token():
    for step in workflow()["jobs"]["sites"]["steps"]:
        if "GH_TOKEN" in (step.get("env") or {}):
            assert step.get("id") == "last", step.get("name")


def test_a_call_from_publish_builds_the_sites_it_names_and_grants_what_the_called_jobs_ask():
    step = choose_step()
    assert step["env"]["CALLED_SITES"] == "${{ inputs.sites }}"
    assert "keys=$CALLED_SITES" in step["run"]
    # A called workflow's jobs get no more than the calling job grants, and
    # GitHub refuses the call if one asks for more.
    publish = yaml.safe_load((ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8"))
    granted = publish["jobs"]["build"]["permissions"]
    for name, job in workflow()["jobs"].items():
        for scope, level in (job.get("permissions") or {}).items():
            assert granted.get(scope) in (level, "write"), (name, scope)


def test_a_page_history_snapshot_reaches_its_own_site_alone(repo):
    # tools/stage-site reads sync/history/<key>.json for site <key> alone
    # (QuantEcon/project-monorepo#84); a snapshot for a series with no site
    # given reaches none.
    assert sites(repo, "sync/history/dp.json") == ["dp"]
    assert sites(repo, "sync/history/intro.json", "sync/history/jax.json") == ["intro"]
    assert sites(repo, "sync/history/README.md") == []


BIB = "lectures/_static/quant-econ.bib"
ENTRIES = {
    "alpha": "@article{alpha,\n  author  = {Ann Alpha},\n  title   = {Alpha},\n  journal = {J},\n  year    = {2001}\n}\n",
    "beta": "@book{beta,\n  author    = {Ben Beta and Bo Beta},\n  title     = {Beta},\n  publisher = {P},\n  year      = {2002}\n}\n",
    "gamma": "@book{gamma,\n  title     = {Gamma},\n  publisher = {P},\n  year      = {2003}\n}\n",
}
HEADER = "% generated by tools/bib-merge \u2014 do not hand-edit\n% body: 0123456789abcdef\n"


def bib(repo, entries=ENTRIES, header=HEADER):
    write(repo.root / BIB, header + "".join("\n" + e for e in entries.values()))


@pytest.fixture
def cited(repo):
    """The pool's bibliography holds alpha, beta and gamma. dp_only cites
    alpha; int_nested (intermediate's) cites beta, with alpha in a list;
    intro_only cites nothing; no page cites gamma."""
    write(repo.root / "lectures/dp_only.md", "# dp_only\n\nAs {cite}`alpha` shows.\n")
    write(repo.root / "lectures/int_nested.md", "# int_nested\n\n{cite:t}`beta` and {cite}`gamma_not, alpha`.\n")
    bib(repo)
    git(repo, "init", "-q")
    return repo, commit(repo, "base")


def test_a_change_to_one_entry_builds_only_the_sites_that_cite_it(cited):
    repo, base = cited
    bib(repo, {**ENTRIES, "beta": ENTRIES["beta"].replace("{Beta}", "{Beta, Second Edition}")})
    assert changed_sites(repo, base) == ["intermediate"]
    git(repo, "reset", "-q", "--hard", base)

    # alpha is cited by a page of dp and by one of intermediate.
    bib(repo, {**ENTRIES, "alpha": ENTRIES["alpha"].replace("{2001}", "{2011}")})
    assert sites(repo, BIB, base=base) == ["dp", "intermediate"]
    # A name the build reads differently is a change to the entry too.
    bib(repo, {**ENTRIES, "beta": ENTRIES["beta"].replace("Bo Beta", "Bo Betta")})
    assert sites(repo, BIB, base=base) == ["intermediate"]
    # An entry removed, or one added, that no page cites: no site.
    bib(repo, {k: v for k, v in ENTRIES.items() if k != "gamma"})
    assert sites(repo, BIB, base=base) == []
    bib(repo, {**ENTRIES, "delta": "@misc{delta,\n  title = {Delta},\n  year = {2004}\n}\n"})
    assert sites(repo, BIB, base=base) == []
    # An entry removed that a page cites: the sites that cite it.
    bib(repo, {k: v for k, v in ENTRIES.items() if k != "alpha"})
    assert sites(repo, BIB, base=base) == ["dp", "intermediate"]


def test_a_change_that_touches_no_entry_builds_no_site(cited):
    repo, base = cited
    # The header alone.
    bib(repo, header="% The pool's bibliography: edit it by pull request (README, \"The bibliography\").\n")
    assert changed_sites(repo, base) == []
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    # The layout: another indent, the fields in another order, another
    # delimiter, a value wrapped onto two lines, the entries in another order.
    relaid = {
        "gamma": "@BOOK{gamma, publisher = \"P\", title = {Gamma}, year = 2003}\n",
        "beta": ENTRIES["beta"].replace("  title     = {Beta},\n", "").replace("@book{beta,\n", "@book{beta,\n    title = {Beta},\n"),
        "alpha": ENTRIES["alpha"].replace("{Ann Alpha}", "{Ann\n             Alpha}"),
    }
    bib(repo, relaid)
    assert sites(repo, BIB, base=base) == []
    # A comment between the entries.
    write(repo.root / BIB, (repo.root / BIB).read_text(encoding="utf-8") + "\n% a note on gamma\n")
    assert sites(repo, BIB, base=base) == []


def test_a_citation_is_matched_without_case_and_on_a_sites_own_page(cited):
    repo, base = cited
    write(repo.root / "lectures/intro_only.md", "# intro_only\n\n{cite:p}`Gamma`\n")
    write(repo.root / "sites/dp/intro.md", "# dp\n\nSee {cite}`beta`.\n")
    base = commit(repo, "intro_only cites Gamma, dp's own page beta")
    bib(repo, {**ENTRIES, "gamma": ENTRIES["gamma"].replace("{P}", "{Q}")})
    assert sites(repo, BIB, base=base) == ["intro"]
    bib(repo, {**ENTRIES, "beta": ENTRIES["beta"].replace("{P}", "{Q}")})
    assert sites(repo, BIB, base=base) == ["dp", "intermediate"]


def test_a_citation_the_change_drops_still_builds_the_site_that_made_it(cited):
    repo, base = cited
    # The change drops beta and intermediate's citation of it.
    write(repo.root / "lectures/int_nested.md", "# int_nested\n")
    bib(repo, {k: v for k, v in ENTRIES.items() if k != "beta"})
    assert sites(repo, BIB, base=base) == ["intermediate"]
    # A page the change takes out of a contents list, too.
    git(repo, "checkout", "-q", "--", ".")
    write(repo.root / "sites/intermediate/_toc.yml", "format: jb-book\nroot: intro\nchapters:\n- file: int_only\n")
    bib(repo, {k: v for k, v in ENTRIES.items() if k != "beta"})
    assert sites(repo, BIB, base=base) == ["intermediate"]


def test_an_entry_that_crossrefs_a_changed_one_is_changed_too(cited):
    repo, _ = cited
    entries = {
        **ENTRIES,
        "volume": "@book{volume,\n  title = {The Volume},\n  publisher = {P},\n  year = {2005}\n}\n",
        "chapter": "@incollection{chapter,\n  title = {A Chapter},\n  crossref = {Volume}\n}\n",
    }
    bib(repo, entries)
    write(repo.root / "lectures/intro_only.md", "# intro_only\n\n{cite}`chapter`\n")
    base = commit(repo, "a chapter in a volume")
    bib(repo, {**entries, "volume": entries["volume"].replace("{P}", "{Q}")})
    assert sites(repo, BIB, base=base) == ["intro"]


@pytest.mark.parametrize("options", [
    ":all:\n",
    ":notcited:\n",  # sphinxcontrib-bibtex lists the entries no page cites
    ":filter: author % \"Alpha\"\n",
    "---\nall:\n---\n",  # MyST's YAML block of options
    ":style: plain\n:filter: False\n",
])
def test_a_bibliography_that_lists_more_than_its_citations_makes_its_site_cite_every_key(cited, options):
    repo, _ = cited
    write(repo.root / "sites/intro/zreferences.md", "# References\n\n```{bibliography} _static/quant-econ.bib\n" + options + "```\n")
    write(repo.root / "sites/intro/_toc.yml", toc("intro", "shared", "intro_only", "zreferences"))
    base = commit(repo, "intro lists every entry")
    bib(repo, {**ENTRIES, "gamma": ENTRIES["gamma"].replace("{P}", "{Q}")})
    assert sites(repo, BIB, base=base) == ["intro"]
    write(repo.root / "sites/intro/zreferences.md", "# References\n\n```{bibliography} _static/quant-econ.bib\n```\n")
    base = commit(repo, "intro lists its citations")
    bib(repo, {**ENTRIES, "gamma": ENTRIES["gamma"].replace("{P}", "{R}")})
    assert sites(repo, BIB, base=base) == []


@pytest.mark.parametrize("head", [
    "@book{gamma,\n  title = {Gamma}\n",  # a syntax error
    "@book{beta, title = {B}}\n@book{BETA, title = {C}}\n",  # a key twice, but for case
    "@book{beta, author = {One, Two, Three, Four}}\n",  # a name pybtex cannot split
    "@book{beta, publisher = Pub}\n",  # an undefined macro
    "@preamble{\"\\newcommand{\\x}{y}\"}\n",  # the preamble
    None,  # the file removed
])
def test_a_bibliography_that_cannot_be_compared_builds_every_site(cited, head):
    repo, base = cited
    if head is None:
        (repo.root / BIB).unlink()
    else:
        write(repo.root / BIB, (repo.root / BIB).read_text(encoding="utf-8") + "\n" + head)
    assert changed_sites(repo, base) == KEYS


def test_a_bibliography_added_or_with_no_base_builds_every_site(cited):
    repo, base = cited
    (repo.root / BIB).unlink()
    base = commit(repo, "no bibliography")
    bib(repo)
    assert sites(repo, BIB, base=base) == KEYS
    assert sites(repo, BIB) == KEYS


def test_with_no_pybtex_to_read_it_the_bibliography_builds_every_site(cited, tmp_path):
    # tools/relay-check runs this tool with its own interpreter, which has no
    # pybtex: the change then reaches every site, as before.
    repo, base = cited
    write(tmp_path / "shadow/pybtex/__init__.py", "raise ImportError('no pybtex here')\n")
    bib(repo, {**ENTRIES, "beta": ENTRIES["beta"].replace("{Beta}", "{Beta, Second Edition}")})
    res = repo.run("affected-sites", "--base", base, *KEYS, input=BIB + "\n", env={"PYTHONPATH": str(tmp_path / "shadow")})
    assert res.returncode == 0, res.stderr
    assert res.stdout.split() == KEYS
    assert "pybtex cannot be imported" in res.stderr


def test_a_bibliography_that_is_not_utf8_builds_every_site(cited):
    # Every site, as before, not a stop: the build of every site then names the problem.
    repo, base = cited
    write(repo.root / BIB, "")
    (repo.root / BIB).write_bytes(ENTRIES["gamma"].replace("Gamma", "Caf\u00e9").encode("latin-1"))
    res = repo.run("affected-sites", "--base", base, *KEYS, input=BIB + "\n")
    assert res.returncode == 0, res.stderr
    assert res.stdout.split() == KEYS
    assert "cannot be read strictly" in res.stderr


def test_a_name_is_compared_part_by_part(cited):
    # "Alpha, Jr, " is a last name and a suffix; "Alpha, Jr" a last name and
    # a first name. pybtex prints both as "Alpha, Jr".
    repo, _ = cited
    bib(repo, {**ENTRIES, "alpha": ENTRIES["alpha"].replace("{Ann Alpha}", "{Alpha, Jr, }")})
    base = commit(repo, "alpha's author with a suffix")
    bib(repo, {**ENTRIES, "alpha": ENTRIES["alpha"].replace("{Ann Alpha}", "{Alpha, Jr}")})
    assert sites(repo, BIB, base=base) == ["dp", "intermediate"]
