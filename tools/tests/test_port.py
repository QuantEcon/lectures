"""tools/port: a series' pull request ported into the pool, with the forward
rewrites (QuantEcon/project-monorepo#82, step 1 and acceptance criterion 2).

The unit tests hold the pieces: the diff's parsing, where each series path
goes, and the rewrites of a lecture's lines. The others build a scratch pool
with the real ``tools/promote``, make a series pull request's diff with git,
and run ``tools/port`` on it as the operator would, offline (``--diff`` and
``--base-dir``)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import GIT_ID, TOOLS_DIR, git

LOADER = importlib.machinery.SourceFileLoader("port_under_test", str(TOOLS_DIR / "port"))
SPEC = importlib.util.spec_from_loader("port_under_test", LOADER)
PORT = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(PORT)

KEY = "programming"
FIG = "/_static/lecture_specific/a/fig.png"
LECTURE = (
    "---\n"
    "jupytext:\n"
    "  text_representation:\n"
    "    extension: .md\n"
    "---\n"
    "\n"
    "# A\n"
    "\n"
    f"```{{figure}} {FIG}\n"
    "A caption\n"
    "```\n"
    "\n"
    "Some prose 1.\n"
    "Some prose 2.\n"
    "Some prose 3.\n"
    "Some prose 4.\n"
    "Some prose 5.\n"
    "Some prose 6.\n"
    "\n"
    "The end.\n"
)
ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
}


# --------------------------------------------------------------------------- #
# The diff                                                                    #
# --------------------------------------------------------------------------- #
DIFF = (
    "diff --git a/lectures/a.md b/lectures/a.md\n"
    "index 1111111..2222222 100644\n"
    "--- a/lectures/a.md\n"
    "+++ b/lectures/a.md\n"
    "@@ -1,3 +1,3 @@\n"
    " one\n"
    "-two\n"
    "+TWO\n"
    " three\n"
    "@@ -9,2 +9,2 @@ a heading\n"
    " nine\n"
    "-ten\n"
    "\\ No newline at end of file\n"
    "+ten\n"
    "diff --git a/lectures/b.md b/lectures/b.md\n"
    "new file mode 100644\n"
    "index 0000000..3333333\n"
    "--- /dev/null\n"
    "+++ b/lectures/b.md\n"
    "@@ -0,0 +1,2 @@\n"
    "+# B\n"
    "+\n"
    "diff --git a/lectures/c.md b/lectures/c.md\n"
    "deleted file mode 100644\n"
    "index 4444444..0000000\n"
    "--- a/lectures/c.md\n"
    "+++ /dev/null\n"
    "@@ -1 +0,0 @@\n"
    "-# C\n"
    "diff --git a/lectures/d.md b/lectures/e.md\n"
    "similarity index 90%\n"
    "rename from lectures/d.md\n"
    "rename to lectures/e.md\n"
    "index 5555555..6666666 100644\n"
    "--- a/lectures/d.md\n"
    "+++ b/lectures/e.md\n"
    "@@ -1 +1 @@\n"
    "-# D\n"
    "+# E\n"
    "diff --git a/lectures/_static/lecture_specific/a/fig.png b/lectures/_static/lecture_specific/a/fig.png\n"
    "index 7777777..8888888 100644\n"
    "Binary files a/lectures/_static/lecture_specific/a/fig.png and b/lectures/_static/lecture_specific/a/fig.png differ\n"
)


def test_the_diff_is_read_section_by_section_and_written_back_as_it_was():
    patches = PORT.parse_diff(DIFF)
    assert [(p.old, p.new) for p in patches] == [
        ("lectures/a.md", "lectures/a.md"),
        (None, "lectures/b.md"),
        ("lectures/c.md", None),
        ("lectures/d.md", "lectures/e.md"),
        ("lectures/_static/lecture_specific/a/fig.png", "lectures/_static/lecture_specific/a/fig.png"),
    ]
    assert [p.problem for p in patches] == [""] * 5
    assert [p.binary for p in patches] == [False, False, False, False, True]
    a = patches[0]
    assert (a.old_id, a.new_id, a.index_tail) == ("1111111", "2222222", " 100644")
    # "\ No newline at end of file" belongs to the line before it.
    assert a.hunks[1].lines == [[" ", "nine\n"], ["-", "ten"], ["+", "ten\n"]]
    # Unchanged paths and index lines give each section back byte for byte.
    text = "".join(
        PORT.header_with(p, p.old, p.new, f"index {p.old_id}..{p.new_id}{p.index_tail}\n") + PORT.hunk_text(p.hunks)
        for p in patches
    )
    assert text == DIFF
    # A blank line after the last hunk's counts (the end of the output) is no
    # line of the hunk.
    assert PORT.parse_diff(DIFF.split("diff --git a/lectures/b.md")[0] + "\n")[0].problem == ""


def test_a_quoted_path_or_a_broken_hunk_is_reported_not_guessed():
    quoted = 'diff --git "a/lectures/x y.md" "b/lectures/x y.md"\n--- "a/lectures/x y.md"\n+++ "b/lectures/x y.md"\n'
    assert "quoted path" in PORT.parse_diff(quoted)[0].problem
    short = "diff --git a/lectures/a.md b/lectures/a.md\n--- a/lectures/a.md\n+++ b/lectures/a.md\n@@ -1,3 +1,3 @@\n one\n"
    assert "line counts" in PORT.parse_diff(short)[0].problem


def test_hunks_apply_exactly_where_their_headers_say():
    (a,) = PORT.parse_diff(DIFF.split("diff --git a/lectures/b.md")[0])
    base = "one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\nnine\nten"
    assert PORT.apply_hunks(base, a.hunks) == "one\nTWO\nthree\nfour\nfive\nsix\nseven\neight\nnine\nten\n"
    with pytest.raises(PORT.PortError, match="does not match its base"):
        PORT.apply_hunks(base.replace("three", "3"), a.hunks)
    (b,) = [p for p in PORT.parse_diff(DIFF) if p.new == "lectures/b.md"]
    assert PORT.apply_hunks("", b.hunks) == "# B\n\n"


def test_a_line_is_only_ever_split_at_a_newline():
    # A carriage return or a form feed inside a line is the line's own.
    assert PORT.split_lines("a\r\nb\x0cc\nd") == ["a\r\n", "b\x0cc\n", "d"]


def test_a_pull_request_title_never_closes_anything_here():
    repo = "QuantEcon/lecture-python-programming"
    assert PORT.neutralise("Fixes #12: a typo", repo) == f"see {repo}#12: a typo"
    assert PORT.neutralise("Fix filename in an example", repo) == "Fix filename in an example"
    assert PORT.neutralise("Closes: QuantEcon/x#3", repo) == "see QuantEcon/x#3"
    assert PORT.neutralise("Fixes https://github.com/o/r/issues/5", repo) == "see https://github.com/o/r/issues/5"


# --------------------------------------------------------------------------- #
# Where a series file goes                                                    #
# --------------------------------------------------------------------------- #
def scratch_pool(root: Path, lectures=None, assets=None):
    (root / "lectures" / "_static" / "_shared").mkdir(parents=True)
    (root / "sites" / KEY / "_static").mkdir(parents=True)
    (root / "sites" / KEY / "_static" / "qe-logo.png").write_bytes(b"logo")
    (root / "lectures" / "_static" / "_shared" / "README.md").write_text("# Shared\n", encoding="utf-8")
    (root / "lectures" / "_static" / "_shared" / "d").mkdir()
    (root / "lectures" / "_static" / "_shared" / "d" / "intro_only.png").write_bytes(b"intro's")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    assets = assets if assets is not None else {
        "_static/a/fig.png": {"canonical": KEY, "digest": "x", "sources": [
            {"series": KEY, "path": "_static/lecture_specific/a/fig.png"}]},
        "_static/b/old.png": {"canonical": "pool", "digest": "x", "sources": [], "old_paths": [
            {"series": KEY, "path": "_static/lecture_specific/b/old.png"}]},
        "_static/c/same.png": {"canonical": "intro", "digest": "x", "sources": [
            {"series": "intro", "path": "_static/lecture_specific/c/same.png"},
            {"series": KEY, "path": "_static/lecture_specific/c/same.png", "differs": True}]},
        "_static/_shared/d/intro_only.png": {"canonical": "intro", "digest": "x", "sources": [
            {"series": "intro", "path": "_static/lecture_specific/d/intro_only.png"}]},
    }
    return PORT.Pool(KEY, lectures or {}, assets, root, repo="test/programming")


@pytest.mark.parametrize("path, kind, dest", [
    ("lectures/a.md", "lecture", "lectures/a.md"),
    ("lectures/intro.md", "page", "sites/programming/intro.md"),
    ("lectures/troubleshooting.md", "page", "sites/programming/troubleshooting.md"),
    ("lectures/_config.yml", "site", "sites/programming/_config.yml"),
    ("lectures/_toc.yml", "site", "sites/programming/_toc.yml"),
    # A file the ledger records the series' copy of: before the switch a row
    # of its sources, after it a row of its old_paths.
    ("lectures/_static/lecture_specific/a/fig.png", "file", "lectures/_static/a/fig.png"),
    ("lectures/_static/lecture_specific/b/old.png", "file", "lectures/_static/b/old.png"),
    # The site's own files.
    ("lectures/_static/qe-logo.png", "site", "sites/programming/_static/qe-logo.png"),
    # A file at the same path in both layouts.
    ("lectures/_static/_shared/README.md", "file", "lectures/_static/_shared/README.md"),
    # No place in the pool.
    ("lectures/_static/lecture_specific/c/same.png", "none", None),  # a different file under the name
    ("lectures/_static/lecture_specific/d/intro_only.png", "none", None),  # another series' row
    ("lectures/_static/_shared/d/intro_only.png", "none", None),  # another series' file at its pool path
    ("lectures/_static/lecture_specific/z/unused.png", "none", None),
    ("lectures/_static/quant-econ.bib", "none", None),
    ("lectures/myst.yml", "none", None),
    ("environment.yml", "none", None),
    (".github/workflows/ci.yml", "none", None),
    ("README.md", "none", None),
])
def test_each_series_path_has_its_place_or_a_reason(tmp_path, path, kind, dest):
    place = scratch_pool(tmp_path).place(path)
    assert (place.kind, place.path) == (kind, dest)
    if kind == "none":
        assert place.note


def test_the_real_ledger_places_programmings_files():
    # Read from this checkout's own records: a file's place follows the
    # series' row in sources before the switch and in old_paths after it.
    pool = PORT.Pool.load(KEY)
    assert pool.repo == "QuantEcon/lecture-python-programming"
    assert pool.place("lectures/about_py.md").path == "lectures/about_py.md"
    assert pool.place("lectures/_static/lecture_specific/about_py/qs.png").path == "lectures/_static/about_py/qs.png"
    assert pool.place("lectures/_admonition/gpu.md").path == "lectures/_static/_shared/_admonition/gpu.md"
    assert pool.place("lectures/_config.yml").path == "sites/programming/_config.yml"


# --------------------------------------------------------------------------- #
# The forward rewrites                                                        #
# --------------------------------------------------------------------------- #
def series_diff(tmp_path: Path, before: dict, after: dict):
    """The diff git makes between two trees of a series (``{path: text}``),
    as ``gh pr diff`` gives a pull request's, and a checkout of the first."""
    work = tmp_path / "series"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    for files in (before, after):
        for rel, text in files.items():
            f = work / rel
            if text is None:
                f.unlink()
                continue
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        git(work, "add", "-A")
        git(work, *GIT_ID, "commit", "-q", "--allow-empty", "-m", "a commit")
    diff = git(work, "diff", "HEAD~1", "HEAD")
    git(work, "checkout", "-q", "HEAD~1")
    return diff, work


def test_a_lectures_lines_take_its_recorded_rewrites_and_its_new_references_promotes(tmp_path):
    lectures = {"lectures/a.md": {"canonical": KEY, "rewrites": [{"from": FIG, "to": "_static/a/fig.png"}]}}
    pool = scratch_pool(tmp_path / "pool", lectures)
    after = (LECTURE.replace("A caption", "A better caption")
             .replace("The end.\n", "![again](_static/lecture_specific/a/fig.png)\n\n"
                                    "```{code-cell} ipython3\nopen('_static/lecture_specific/a/data.csv')\n```\n\n"
                                    "![missing](_static/lecture_specific/a/missing.png)\n\nThe end.\n"))
    diff, base = series_diff(tmp_path, {"lectures/a.md": LECTURE}, {
        "lectures/a.md": after,
        "lectures/_static/lecture_specific/a/data.csv": "x,y\n1,2\n",
    })
    warnings = []
    items = PORT.plan(PORT.parse_diff(diff), pool, PORT.Bases(base_dir=base, root=pool.root), warnings)
    data, a = items  # git's order: lectures/_static/... sorts before lectures/a.md
    # The figure's line keeps the pool's spelling, the caption changes.
    assert f"-```{{figure}} {FIG}" not in a.text
    assert " ```{figure} _static/a/fig.png\n-A caption\n+A better caption\n" in a.text
    # A new reference to a known file, written another way, and to a file the
    # pull request adds, take promote's rewrites; one that resolves nowhere
    # stays as written and is reported.
    assert "+![again](_static/a/fig.png)\n" in a.text
    assert "+open('_static/a/data.csv')\n" in a.text
    assert "+![missing](_static/lecture_specific/a/missing.png)\n" in a.text
    assert any("missing.png" in w for w in warnings)
    assert sorted(a.new_pairs) == [
        ("_static/lecture_specific/a/data.csv", "_static/a/data.csv"),
        ("_static/lecture_specific/a/fig.png", "_static/a/fig.png"),
    ]
    # The new file goes where promote would put a file one lecture uses.
    assert data.new.path == "lectures/_static/a/data.csv"
    assert data.text.startswith("diff --git a/lectures/_static/a/data.csv b/lectures/_static/a/data.csv\n")
    # The three-way base is the series' base with the recorded rewrites: the
    # pool's text, written as a blob.
    assert a.base == "--base-dir"
    base_id = blob = PORT.blob_id(LECTURE.replace(FIG, "_static/a/fig.png").encode())
    assert f"index {base_id}.." in a.text
    assert git(pool.root, "cat-file", "-t", blob).strip() == "blob"


def test_a_new_rewrite_inside_a_recorded_one_is_refused():
    pool = PORT.Pool(KEY, {}, {"_static/a/x.png": {"sources": [{"series": KEY, "path": "a/x.png"}]}}, Path("/nonexistent"))
    recorded = [("/_static/lecture_specific/a/x.png", "_static/a/x.png")]
    with pytest.raises(PORT.PortError, match="ordering hazard"):
        PORT.new_rewrites([("image-md", "a/x.png", "a/x.png")], recorded, pool, {})


# --------------------------------------------------------------------------- #
# The port, as the operator runs it                                           #
# --------------------------------------------------------------------------- #
def ported_repo(make_repo, extra_pool_edit=None):
    """A scratch pool, promoted with the real tools/promote, as a git
    repository: lecture ``a`` from ``programming``, with its figure."""
    repo = make_repo([KEY])
    shutil.copy(TOOLS_DIR / "port", repo.root / "tools" / "port")
    repo.lecture(KEY, "a", LECTURE)
    repo.mirror_file(KEY, "_static/lecture_specific/a/fig.png", b"\x89PNG fig")
    res = repo.promote("a")
    assert res.returncode == 0, res.stderr
    assert repo.entry("a")["rewrites"] == [{"from": FIG, "to": "_static/a/fig.png"}]
    site = repo.root / "sites" / KEY
    site.mkdir(parents=True)
    (site / "_config.yml").write_text("title: A series\n", encoding="utf-8")
    (site / "_toc.yml").write_text("format: jb-book\nroot: intro\nchapters:\n  - file: a\n", encoding="utf-8")
    (repo.root / ".gitignore").write_text("mirror/\n", encoding="utf-8")
    git(repo.root, "init", "-q", "-b", "main")
    git(repo.root, "add", "-A")
    git(repo.root, *GIT_ID, "commit", "-q", "-m", "the pool")
    if extra_pool_edit:
        a = repo.pool("a.md")
        a.write_text(a.read_text(encoding="utf-8").replace(*extra_pool_edit), encoding="utf-8")
        git(repo.root, *GIT_ID, "commit", "-q", "-am", "a pool edit")
    return repo


def pull_request(tmp_path, change):
    """A pull request on the series: ``change`` to lecture ``a``, a workflow
    and the environment. Its diff is written to a file."""
    before = {"lectures/a.md": LECTURE, ".github/workflows/ci.yml": "on: push\n", "environment.yml": "name: a\n"}
    after = {"lectures/a.md": LECTURE.replace(*change), ".github/workflows/ci.yml": "on: [push]\n",
             "environment.yml": "name: b\n"}
    diff, _ = series_diff(tmp_path, before, after)
    path = tmp_path / "pr.diff"
    path.write_text(diff, encoding="utf-8")
    return path


def port(repo, diff, *args):
    return subprocess.run(
        [sys.executable, str(repo.root / "tools" / "port"), KEY, "7", "--diff", str(diff),
         "--base-dir", str(repo.root / "mirror" / KEY), "--out", str(repo.root.parent / "out"), *args],
        capture_output=True, text=True, cwd=str(repo.root), env={**os.environ, **ENV},
    )


def report(repo):
    return json.loads((repo.root.parent / "out" / "report.json").read_text(encoding="utf-8"))


def status(repo, path="lectures/a.md"):
    return next(f["status"] for f in report(repo)["files"] if f["series_path"] == path)


def test_a_port_applies_on_a_new_branch_with_the_pools_spelling(make_repo, tmp_path):
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("A caption\n", "A better caption\n![again](/_static/lecture_specific/a/fig.png)\n"))

    res = port(repo, diff)

    assert res.returncode == 0, res.stdout + res.stderr
    assert git(repo.root, "rev-parse", "--abbrev-ref", "HEAD").strip() == "port/programming-7"
    text = repo.pool("a.md").read_text(encoding="utf-8")
    assert "```{figure} _static/a/fig.png\nA better caption\n![again](_static/a/fig.png)\n" in text
    # The workflow and the environment have no place in the pool.
    files = {f["series_path"]: f for f in report(repo)["files"]}
    assert files["lectures/a.md"]["status"] == "applied"
    assert files["lectures/a.md"]["detail"] == "three-way, clean"
    assert files[".github/workflows/ci.yml"]["status"] == "not ported"
    assert files["environment.yml"]["status"] == "not ported"
    assert git(repo.root, "diff", "--cached", "--name-only").split() == ["lectures/a.md"]
    assert "has not cut over" in res.stdout


def test_a_pool_edit_near_the_change_merges_three_ways(make_repo, tmp_path):
    # The pool changed a line the pull request's hunk holds as context, so
    # the patch does not apply directly: the three-way merge takes both.
    repo = ported_repo(make_repo, extra_pool_edit=("Some prose 2.", "Some prose two."))
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))
    assert subprocess.run(["git", "-C", str(repo.root), "apply", "--check", str(diff)],
                          capture_output=True).returncode != 0

    res = port(repo, diff)

    assert res.returncode == 0, res.stdout + res.stderr
    text = repo.pool("a.md").read_text(encoding="utf-8")
    assert "Some prose two.\nSome prose 3.\nSome prose 4.\nSome prose five.\n" in text


def test_a_conflict_is_left_marked_and_reported(make_repo, tmp_path):
    repo = ported_repo(make_repo, extra_pool_edit=("Some prose 5.", "Some prose V."))
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))

    res = port(repo, diff, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 1
    assert status(repo) == "conflicts"
    assert "<<<<<<<" in repo.pool("a.md").read_text(encoding="utf-8")
    assert "not committed" in res.stdout
    assert git(repo.root, "log", "--format=%s", "-1").strip() == "a pool edit"  # no commit made


def test_a_dry_run_changes_nothing(make_repo, tmp_path):
    repo = ported_repo(make_repo)
    before = repo.pool("a.md").read_bytes()
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))

    res = port(repo, diff, "--dry-run")

    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.pool("a.md").read_bytes() == before
    assert git(repo.root, "branch", "--format=%(refname:short)").split() == ["main"]
    assert status(repo) == "applied"


def test_a_clean_port_is_committed_with_its_author(make_repo, tmp_path):
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))

    res = port(repo, diff, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 0, res.stdout + res.stderr
    message = git(repo.root, "log", "--format=%B", "-1")
    assert message.startswith("Port test/programming#7 into the pool\n")
    assert message.rstrip().endswith("Co-authored-by: A Person <1+a@users.noreply.github.com>")
    assert git(repo.root, "status", "--porcelain", "--untracked-files=no").strip() == ""


def test_a_dirty_tree_or_a_branch_that_exists_stops_the_port(make_repo, tmp_path):
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))
    git(repo.root, "branch", "port/programming-7")
    res = port(repo, diff)
    assert res.returncode == 2 and "exists already" in res.stderr
    repo.pool("a.md").write_text("edited\n", encoding="utf-8")
    res = port(repo, diff, "--here")
    assert res.returncode == 2 and "working tree has changes" in res.stderr


# --------------------------------------------------------------------------- #
# What needs a hand (the review of QuantEcon/lectures#180)                    #
# --------------------------------------------------------------------------- #
BROKEN = (
    "diff --git a/lectures/b.md b/lectures/b.md\n"
    "index 1111111..2222222 100644\n"
    "--- a/lectures/b.md\n"
    "+++ b/lectures/b.md\n"
    "@@ -1,3 +1,3 @@\n"
    " one\n"
)


def test_a_section_the_tool_cannot_read_blocks_the_commit(make_repo, tmp_path):
    # A clean a.md beside a b.md whose hunk is cut short: a.md is applied, b.md
    # needs a hand, so the run exits 1 and nothing is committed.
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))
    diff.write_text(diff.read_text(encoding="utf-8") + BROKEN, encoding="utf-8")

    res = port(repo, diff, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 1, res.stdout + res.stderr
    assert status(repo) == "applied"
    assert status(repo, "lectures/b.md") == "by hand"
    assert git(repo.root, "log", "--format=%s", "-1").strip() == "the pool"


def test_a_rewrite_hazard_and_a_change_of_kind_need_a_hand(tmp_path):
    hazard = scratch_pool(tmp_path / "one", {"lectures/a.md": {"canonical": KEY, "rewrites": [
        {"from": "/_static/lecture_specific/a/x.png", "to": "_static/a/x.png"}]}},
        {"_static/a/x.png": {"canonical": KEY, "sources": [{"series": KEY, "path": "a/x.png"}]}})
    diff = ("diff --git a/lectures/a.md b/lectures/a.md\n--- a/lectures/a.md\n+++ b/lectures/a.md\n"
            "@@ -1 +1,2 @@\n # A\n+![y](a/x.png)\n")
    (item,) = PORT.plan(PORT.parse_diff(diff), hazard, PORT.Bases(root=hazard.root), [])
    assert item.status == "by hand" and "ordering hazard" in item.detail
    kinds = scratch_pool(tmp_path / "two")
    diff = ("diff --git a/lectures/a.md b/lectures/intro.md\nsimilarity index 100%\n"
            "rename from lectures/a.md\nrename to lectures/intro.md\n")
    (item,) = PORT.plan(PORT.parse_diff(diff), kinds, PORT.Bases(root=kinds.root), [])
    assert item.status == "by hand" and "from a lecture to a page" in item.detail


@pytest.mark.parametrize("change, verb", [({"lectures/a.md": None}, "deletes"),
                                          ({"lectures/a.md": None, "lectures/b.md": LECTURE}, "renames")])
def test_deleting_or_renaming_a_pool_lecture_needs_a_hand(make_repo, tmp_path, change, verb):
    # What lists the lecture and links to it must change with it.
    repo = ported_repo(make_repo)
    other = repo.pool("c.md")
    other.write_text("# C\n\nSee {doc}`a`.\n", encoding="utf-8")
    git(repo.root, "add", "-A")
    git(repo.root, *GIT_ID, "commit", "-q", "-m", "a lecture that links to a")
    diff, _ = series_diff(tmp_path, {"lectures/a.md": LECTURE}, change)
    path = tmp_path / "pr.diff"
    path.write_text(diff, encoding="utf-8")

    res = port(repo, path, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 1, res.stdout + res.stderr
    (item,) = report(repo)["files"]
    assert item["status"] == "by hand"
    assert item["detail"].startswith(f"{verb} lectures/a.md: listed by sites/programming/_toc.yml; linked from c")
    assert repo.pool("a.md").is_file()
    assert git(repo.root, "log", "--format=%s", "-1").strip() == "a lecture that links to a"
    assert "lectures/a.md" in (repo.root.parent / "out" / "failed.patch").read_text(encoding="utf-8")


def test_another_series_file_at_its_pool_path_is_not_this_series_to_change(tmp_path):
    place = scratch_pool(tmp_path).place("lectures/_static/_shared/d/intro_only.png")
    assert place.kind == "none" and place.hand and "intro's file" in place.note


def test_a_binary_file_gets_the_command_that_fetches_it(tmp_path):
    pool = scratch_pool(tmp_path)
    patches = [p for p in PORT.parse_diff(DIFF) if p.binary]
    (item,) = PORT.plan(patches, pool, PORT.Bases(root=pool.root), [], head="abc")
    assert item.status == "binary"
    assert ("`mkdir -p lectures/_static/a && gh api -H 'Accept: application/vnd.github.raw' "
            "'repos/test/programming/contents/lectures/_static/lecture_specific/a/fig.png?ref=abc' "
            "> lectures/_static/a/fig.png`") in item.detail


# --------------------------------------------------------------------------- #
# GitHub, stubbed                                                             #
# --------------------------------------------------------------------------- #
def fake_gh(monkeypatch, module, calls, *, author=None, base_ref="main", diff="", base=b"", compare=None, user=None):
    """``module.gh`` answering as GitHub would, recording each call; a value
    that is an exception is raised, as a failed ``gh`` call raises."""

    def gh(*args, raw=False):
        calls.append(args)

        def answer(value):
            if isinstance(value, Exception):
                raise value
            if isinstance(value, (dict, list)):
                value = json.dumps(value)
            data = value.encode("utf-8") if isinstance(value, str) else value
            return data if raw else data.decode("utf-8")

        if args[:2] == ("pr", "view"):
            return answer({"title": "A title", "url": "https://example.org/7", "state": "OPEN",
                           "author": author or {"login": "someone"}, "baseRefName": base_ref,
                           "headRefOid": "f" * 40})
        if args[:2] == ("pr", "diff"):
            return answer(diff)
        if args[0] == "api" and "/compare/" in args[1]:
            return answer(compare if compare is not None else "e" * 40)
        if args[0] == "api" and "/contents/" in args[-1]:
            return answer(base)
        if args[0] == "api" and args[1].startswith("users/"):
            return answer(user if user is not None else {"id": 42, "name": "Some One", "email": "one@example.org"})
        raise AssertionError(f"unexpected gh call: {args}")

    monkeypatch.setattr(module, "gh", gh)


def test_the_co_author_is_the_authors_no_reply_address_never_their_email(monkeypatch):
    calls = []
    fake_gh(monkeypatch, PORT, calls)
    pr = PORT.PullRequest("test/programming", 7)
    assert pr.co_author() == "Some One <42+someone@users.noreply.github.com>"
    assert ("api", "users/someone") in calls


@pytest.mark.parametrize("author", [{"login": "renovate", "is_bot": True}, {"login": "app/dependabot"}])
def test_a_bot_is_no_co_author(monkeypatch, author):
    calls = []
    fake_gh(monkeypatch, PORT, calls, author=author)
    pr = PORT.PullRequest("test/programming", 7)
    assert pr.co_author() is None
    assert not [c for c in calls if c[0] == "api"]


def test_a_base_whose_bytes_are_not_the_patchs_is_not_used(tmp_path):
    folder = tmp_path / "series" / "lectures"
    folder.mkdir(parents=True)
    (folder / "a.md").write_text("not the base\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    bases = PORT.Bases(base_dir=tmp_path / "series", root=tmp_path)
    assert bases.get("lectures/a.md", "1234567") == (None, "")
    right = PORT.blob_id(b"not the base\n")[:7]
    assert bases.get("lectures/a.md", right) == (b"not the base\n", "--base-dir")


def test_a_patch_that_does_not_fit_its_own_base_needs_a_hand(tmp_path):
    # The base's bytes are the index line's, but the hunk's lines are not the
    # base's: the rewrite cannot be trusted, so the file is never applied.
    pool = scratch_pool(tmp_path / "pool", {"lectures/a.md": {"canonical": KEY, "rewrites": [
        {"from": FIG, "to": "_static/a/fig.png"}]}})
    series = tmp_path / "series" / "lectures"
    series.mkdir(parents=True)
    (series / "a.md").write_text(LECTURE, encoding="utf-8")
    diff = (f"diff --git a/lectures/a.md b/lectures/a.md\nindex {PORT.blob_id(LECTURE.encode())[:7]}..1234567 100644\n"
            "--- a/lectures/a.md\n+++ b/lectures/a.md\n@@ -1 +1 @@\n-nonsense\n+other\n")
    (item,) = PORT.plan(PORT.parse_diff(diff), pool, PORT.Bases(base_dir=tmp_path / "series", root=pool.root), [])
    assert item.status == "by hand"
    assert "does not apply to its own rewritten base" in item.detail


def scratch_port(repo):
    """The copy of tools/port in a scratch repository, loaded as a module:
    its paths are the scratch repository's."""
    name = f"port_scratch_{repo.root.name}"
    loader = importlib.machinery.SourceFileLoader(name, str(repo.root / "tools" / "port"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


def test_a_github_failure_leaves_no_branch(make_repo, tmp_path, monkeypatch):
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five.")).read_text(encoding="utf-8")
    module = scratch_port(repo)
    fake_gh(monkeypatch, module, [], diff=diff, compare=module.PortError("gh api compare failed: HTTP 502"))

    status_ = module.main([KEY, "7", "--out", str(tmp_path / "out")])

    assert status_ == 2
    assert git(repo.root, "branch", "--format=%(refname:short)").split() == ["main"]
    assert git(repo.root, "status", "--porcelain", "--untracked-files=no").strip() == ""


def test_a_co_author_that_cannot_be_read_leaves_the_commit_without_its_trailer(make_repo, tmp_path, monkeypatch):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five.")).read_text(encoding="utf-8")
    module = scratch_port(repo)
    fake_gh(monkeypatch, module, [], diff=diff, base=LECTURE.encode(), base_ref="jb2",
            user=module.PortError("gh api users/someone failed: HTTP 502"))

    status_ = module.main([KEY, "7", "--out", str(tmp_path / "out"), "--commit"])

    assert status_ == 0
    assert git(repo.root, "rev-parse", "--abbrev-ref", "HEAD").strip() == "port/programming-7"
    message = git(repo.root, "log", "--format=%B", "-1")
    assert message.startswith("Port test/programming#7 into the pool\n\nA title\n")
    assert "Co-authored-by" not in message
    warnings = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))["warnings"]
    assert any("no-reply address could not be read" in w for w in warnings)
    assert any("based on jb2, not on main" in w for w in warnings)


def test_a_change_to_another_series_file_at_its_pool_path_blocks_the_commit(make_repo, tmp_path):
    # The pool's _static/_shared/d/other.txt is intro's file: programming's
    # change to it is held for a hand, beside a clean a.md, and stops --commit.
    repo = ported_repo(make_repo)
    ledger = repo.ledger()
    ledger.setdefault("assets", {})["_static/_shared/d/other.txt"] = {
        "canonical": "intro", "digest": "x", "sources": [{"series": "intro", "path": "_static/lecture_specific/d/other.txt"}]}
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    repo.pool("_static/_shared/d").mkdir(parents=True, exist_ok=True)
    repo.pool("_static/_shared/d/other.txt").write_text("intro's\n", encoding="utf-8")
    git(repo.root, "add", "-A")
    git(repo.root, *GIT_ID, "commit", "-q", "-m", "intro's file")
    diff, _ = series_diff(tmp_path, {"lectures/a.md": LECTURE, "lectures/_static/_shared/d/other.txt": "intro's\n"},
                          {"lectures/a.md": LECTURE.replace("Some prose 5.", "Some prose five."),
                           "lectures/_static/_shared/d/other.txt": "programming's\n"})
    path = tmp_path / "pr.diff"
    path.write_text(diff, encoding="utf-8")

    res = port(repo, path, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 1, res.stdout + res.stderr
    assert status(repo, "lectures/_static/_shared/d/other.txt") == "by hand"
    assert status(repo) == "applied"
    assert repo.pool("_static/_shared/d/other.txt").read_text(encoding="utf-8") == "intro's\n"
    assert git(repo.root, "log", "--format=%s", "-1").strip() == "intro's file"


# --------------------------------------------------------------------------- #
# Copilot's review of QuantEcon/lectures#180                                  #
# --------------------------------------------------------------------------- #
def test_only_a_404_is_a_base_that_is_not_there(tmp_path, monkeypatch):
    # gh's own failure, read from a stand-in for the gh command.
    stub = tmp_path / "bin" / "gh"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\necho \"gh: $GH_ANSWER\" >&2\nexit 1\n", encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GH_ANSWER", "Not Found (HTTP 404)")
    with pytest.raises(PORT.GitHubNotFound):
        PORT.gh("api", "repos/o/r/contents/x")
    monkeypatch.setenv("GH_ANSWER", "Server Error (HTTP 502)")
    with pytest.raises(PORT.PortError) as caught:
        PORT.gh("api", "repos/o/r/contents/x")
    assert not isinstance(caught.value, PORT.GitHubNotFound)


def test_a_base_github_cannot_serve_stops_the_port_before_any_branch(make_repo, tmp_path, monkeypatch):
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five.")).read_text(encoding="utf-8")
    module = scratch_port(repo)
    fake_gh(monkeypatch, module, [], diff=diff, base=module.PortError("gh api contents failed: HTTP 502"))

    assert module.main([KEY, "7", "--out", str(tmp_path / "out")]) == 2
    assert git(repo.root, "branch", "--format=%(refname:short)").split() == ["main"]


def test_a_base_the_merge_base_does_not_hold_is_applied_without_one(make_repo, tmp_path, monkeypatch):
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five.")).read_text(encoding="utf-8")
    module = scratch_port(repo)
    fake_gh(monkeypatch, module, [], diff=diff, base=module.GitHubNotFound("gh: Not Found (HTTP 404)"))

    assert module.main([KEY, "7", "--out", str(tmp_path / "out")]) == 0
    assert "Some prose five." in repo.pool("a.md").read_text(encoding="utf-8")


def renamed_figure(tmp_path, lecture_after):
    """A pull request renaming a's figure to new.png, with a.md as given."""
    fig = b"\x89PNG fig"
    diff, _ = series_diff(
        tmp_path,
        {"lectures/a.md": LECTURE, "lectures/_static/lecture_specific/a/fig.png": fig},
        {"lectures/a.md": lecture_after, "lectures/_static/lecture_specific/a/fig.png": None,
         "lectures/_static/lecture_specific/a/new.png": fig},
    )
    assert "rename from lectures/_static/lecture_specific/a/fig.png" in diff
    path = tmp_path / "pr.diff"
    path.write_text(diff, encoding="utf-8")
    return path


def test_a_renamed_file_a_lecture_names_is_placed_and_ported_with_it(make_repo, tmp_path):
    repo = ported_repo(make_repo)
    diff = renamed_figure(tmp_path, LECTURE.replace(FIG, "/_static/lecture_specific/a/new.png"))

    res = port(repo, diff, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.pool("_static/a/new.png").is_file() and not repo.pool("_static/a/fig.png").exists()
    assert "```{figure} _static/a/new.png\n" in repo.pool("a.md").read_text(encoding="utf-8")
    assert git(repo.root, "show", "--name-status", "--format=", "HEAD").split() == [
        "R100", "lectures/_static/a/fig.png", "lectures/_static/a/new.png", "M", "lectures/a.md"]


def test_a_rename_with_only_one_side_in_the_pool_needs_a_hand(make_repo, tmp_path):
    # No lecture names new.png, so the rename's new side has no place: the
    # rename is held, and the clean a.md beside it is not committed alone.
    repo = ported_repo(make_repo)
    diff = renamed_figure(tmp_path, LECTURE.replace("Some prose 5.", "Some prose five."))

    res = port(repo, diff, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 1, res.stdout + res.stderr
    assert status(repo, "lectures/_static/lecture_specific/a/fig.png -> lectures/_static/lecture_specific/a/new.png") \
        == "by hand"
    assert git(repo.root, "log", "--format=%s", "-1").strip() == "the pool"


def url_plan(tmp_path, url):
    pool = scratch_pool(tmp_path / "pool", {"lectures/a.md": {"canonical": KEY, "rewrites": [
        {"from": FIG, "to": "_static/a/fig.png"}]}})
    diff, base = series_diff(tmp_path, {"lectures/a.md": LECTURE},
                             {"lectures/a.md": LECTURE.replace("The end.\n", f"![x]({url})\n\nThe end.\n")})
    (item,) = PORT.plan(PORT.parse_diff(diff), pool, PORT.Bases(base_dir=base, root=pool.root), [])
    return item


def test_a_published_url_is_rewritten_whole_before_the_path_inside_it(tmp_path):
    item = url_plan(tmp_path, "https://python-programming.quantecon.org/_static/lecture_specific/a/fig.png")
    assert item.status == ""
    assert "+![x](_static/a/fig.png)\n" in item.text
    assert "quantecon.org_static" not in item.text


def test_a_published_url_that_cannot_be_rewritten_whole_needs_a_hand(tmp_path):
    # Its target (with a query) is no file, so the URL stays; the recorded
    # rewrite would cut into it.
    item = url_plan(tmp_path, "https://python-programming.quantecon.org/_static/lecture_specific/a/fig.png?v=2")
    assert item.status == "by hand" and "is not rewritten whole" in item.detail


def test_failed_patch_keeps_each_section_that_needs_a_hand(make_repo, tmp_path):
    repo = ported_repo(make_repo)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))
    diff.write_text(diff.read_text(encoding="utf-8") + BROKEN, encoding="utf-8")

    res = port(repo, diff)

    assert res.returncode == 1
    assert (repo.root.parent / "out" / "failed.patch").read_text(encoding="utf-8") == BROKEN
    files = {f["series_path"]: f for f in report(repo)["files"]}
    assert files["lectures/b.md"]["failed_patch"] == "original"


def test_a_port_that_stages_nothing_is_not_committed(make_repo, tmp_path):
    # The pool already has the pull request's change: the merge is clean and
    # stages nothing, so there is no commit to make, and that is no error.
    repo = ported_repo(make_repo, extra_pool_edit=("Some prose 5.", "Some prose five."))
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))

    res = port(repo, diff, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 0, res.stdout + res.stderr
    assert git(repo.root, "log", "--format=%s", "-1").strip() == "a pool edit"
    assert report(repo)["commit"] is None
    assert any("nothing is staged" in w for w in report(repo)["warnings"])


# --------------------------------------------------------------------------- #
# The review of the fixes for Copilot's comments                              #
# --------------------------------------------------------------------------- #
def test_a_404_elsewhere_in_an_error_is_no_404(tmp_path, monkeypatch):
    # Only gh's own "(HTTP 404)" says the file is not there; a 502 naming a
    # path with 404 in it stops the run like any other failure.
    stub = tmp_path / "bin" / "gh"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\necho \"gh: Server Error (HTTP 502) reading lectures/err404.md\" >&2\nexit 1\n",
                    encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(PORT.PortError) as caught:
        PORT.gh("api", "repos/o/r/contents/lectures/err404.md")
    assert not isinstance(caught.value, PORT.GitHubNotFound)


def test_a_port_that_stages_nothing_says_its_branch_is_empty(make_repo, tmp_path):
    repo = ported_repo(make_repo, extra_pool_edit=("Some prose 5.", "Some prose five."))
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))

    res = port(repo, diff, "--commit", "--co-author", "A Person <1+a@users.noreply.github.com>")

    assert res.returncode == 0, res.stdout + res.stderr
    assert report(repo)["outcome"] == "nothing-to-commit"
    assert "are staged" not in res.stdout
    last = res.stdout.strip().splitlines()[-1]
    assert "the branch port/programming-7 is empty" in last
    assert "`git switch - && git branch -D port/programming-7`" in last


@pytest.mark.parametrize("args, pool_edit, outcome, staged_line", [
    ((), None, "staged", True),
    (("--commit", "--co-author", "A Person <1+a@users.noreply.github.com>"), None, "committed", False),
    ((), ("Some prose 5.", "Some prose V."), "needs-hand", True),  # a conflict, left in the index
    (("--dry-run",), None, "dry-run", False),
])
def test_the_report_says_how_the_port_ended(make_repo, tmp_path, args, pool_edit, outcome, staged_line):
    repo = ported_repo(make_repo, extra_pool_edit=pool_edit)
    diff = pull_request(tmp_path, ("Some prose 5.", "Some prose five."))

    res = port(repo, diff, *args)

    assert report(repo)["outcome"] == outcome
    assert ("The applied changes are staged" in res.stdout) == staged_line
    assert "is empty" not in res.stdout
