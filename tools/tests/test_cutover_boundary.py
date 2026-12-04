"""The page-history boundary of a cut-over series (QuantEcon/project-monorepo#104,
QuantEcon/quantecon-book-theme#488): ``tools/sync --boundary SERIES``.

The series side is the mark's ``pin``, written once and never changed; the
monorepo side is the commit that added the series' ``cutover:`` line to
``sync/manifest.yml``, found from git history. Dates are UTC."""

import os
import shutil
import subprocess
import sys

from conftest import GIT_ID, fake_sha, git

MARK = {"date": "2026-12-10", "pin": fake_sha("dp")}


def commit(repo, message, when="2026-12-10T15:30:00+11:00"):
    """Commit the working tree at a committer date with an offset, so the
    printed date shows it is UTC."""
    git(repo.root, "add", "-A")
    subprocess.run(
        ["git", "-C", str(repo.root), *GIT_ID, "commit", "-q", "-m", message],
        check=True, capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": when},
    )
    return git(repo.root, "rev-parse", "HEAD").strip()


def boundary(repo):
    res = repo.sync("--boundary", "dp")
    return res.returncode, res.stdout + res.stderr


def test_cutover_boundary_is_the_commit_that_adds_the_mark(make_repo, tmp_path):
    repo = make_repo(["intermediate", "dp", "jax"], consumers=("dp",))
    (repo.root / ".gitignore").write_text("/mirror/\n", encoding="utf-8")
    git(repo.root, "init", "-q", "-b", "main")
    commit(repo, "the manifest")
    manifest = repo.root / "sync" / "manifest.yml"
    manifest.write_text(manifest.read_text() + "# an unrelated edit\n", encoding="utf-8")
    commit(repo, "an unrelated manifest edit")

    # Marked in the working tree only: no commit adds the mark.
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK})
    status, out = boundary(repo)
    assert status == 2
    assert "no commit adds the mark" in out

    marked = commit(repo, "promote --switch dp (#1)", when="2026-12-10T15:30:00+11:00")
    jax = {"date": "2026-12-11", "pin": fake_sha("jax")}
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK, "jax": jax})
    commit(repo, "another series' mark")
    accepted = {**MARK, "accepted": {"pin": fake_sha("dp", 2), "date": "2026-12-11"}}
    repo.write_manifest(consumers=("dp",), marks={"dp": accepted, "jax": jax})
    commit(repo, "a re-run of the switch accepts a moved pin")
    manifest.write_text("# a comment edit\n" + manifest.read_text(), encoding="utf-8")
    commit(repo, "a comment edit")

    status, out = boundary(repo)

    assert status == 0, out
    assert "dp: the page-history boundary (cut over at 787b289 (2026-12-10)" in out
    assert f"  series side:   test/dp at {MARK['pin']}: the series' history of lectures/<path> up to and including" in out
    assert f"  monorepo side: {marked} (2026-12-10T04:30:00Z): the commit that added dp's `cutover:` line" in out
    assert f"  accepted:      {fake_sha('dp', 2)} (2026-12-11)" in out

    # Reverted and re-applied: the re-apply is the boundary.
    repo.write_manifest(consumers=("dp",), marks={"jax": jax})
    commit(repo, "Revert the switch")
    status, out = boundary(repo)
    assert status == 2 and "dp is not marked `cutover:`" in out
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK, "jax": jax})
    reapplied = commit(repo, "Reapply the switch", when="2026-12-12T09:00:00+00:00")
    status, out = boundary(repo)
    assert status == 0, out
    assert f"  monorepo side: {reapplied} (2026-12-12T09:00:00Z)" in out

    # A shallow clone's oldest commit would seem to add everything.
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", repo.root.as_uri(), str(shallow)], check=True, capture_output=True)
    res = subprocess.run([sys.executable, str(shallow / "tools" / "sync"), "--boundary", "dp"],
                         capture_output=True, text=True)
    assert res.returncode == 2
    assert "needs full history" in res.stderr


def test_boundary_needs_a_marked_series_and_takes_nothing_else(make_repo):
    repo = make_repo(["intermediate", "dp"], consumers=("dp",))

    status, out = boundary(repo)
    assert status == 2 and "dp is not marked `cutover:` in sync/manifest.yml" in out
    assert repo.sync("--boundary", "nosuch").returncode == 2
    assert repo.sync("--boundary", "dp", "--update").returncode == 2
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK})
    status, out = boundary(repo)
    assert status == 2 and "is not a git repository" in out


def history(make_repo):
    """A scratch monorepo under git, its manifest not yet committed."""
    repo = make_repo(["intermediate", "dp"], consumers=("dp",))
    (repo.root / ".gitignore").write_text("/mirror/\n", encoding="utf-8")
    git(repo.root, "init", "-q", "-b", "main")
    return repo


def add_comment(repo, text):
    manifest = repo.root / "sync" / "manifest.yml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + f"# {text}\n", encoding="utf-8")


def fake_git(tmp_path, refuse, says):
    """A ``git`` first on PATH that fails, saying ``says``, whenever one of
    its arguments matches the shell pattern ``refuse``, and runs the real
    git otherwise."""
    folder = tmp_path / f"git-{len(list(tmp_path.glob('git-*')))}"
    folder.mkdir()
    script = folder / "git"
    script.write_text(
        "#!/bin/sh\n"
        f'for a in "$@"; do case "$a" in {refuse}) echo "{says}" >&2; exit 128;; esac; done\n'
        f'exec "{shutil.which("git")}" "$@"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    return {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}


def test_a_comment_quoting_the_pin_never_moves_the_boundary(make_repo):
    # The boundary is where dp's own `cutover.pin` became the mark's pin, read
    # by parsing the manifest, not wherever the 40 hex digits come and go.
    repo = history(make_repo)
    add_comment(repo, f"dp is to cut over at {MARK['pin']}")
    commit(repo, "a comment quotes the pin before the mark", when="2026-12-09T09:00:00+00:00")
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK})
    add_comment(repo, f"dp is to cut over at {MARK['pin']}")
    marked = commit(repo, "promote --switch dp", when="2026-12-10T09:00:00+00:00")
    add_comment(repo, f"dp's page-history boundary is at {MARK['pin']}")
    commit(repo, "a later comment quotes the pin", when="2026-12-11T09:00:00+00:00")

    status, out = boundary(repo)

    assert status == 0, out
    assert f"  monorepo side: {marked} (2026-12-10T09:00:00Z)" in out


def test_a_mark_that_replaces_a_comment_quoting_its_pin_is_found(make_repo):
    # The commit that adds the mark drops a comment that quoted its pin: the
    # pin occurs as often before as after, so a search for a change in that
    # count (git's -S) would never see the commit. -G sees its lines.
    repo = history(make_repo)
    add_comment(repo, f"dp is to cut over at {MARK['pin']}")
    commit(repo, "a comment quotes the pin before the mark", when="2026-12-09T09:00:00+00:00")
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK})
    marked = commit(repo, "promote --switch dp", when="2026-12-10T09:00:00+00:00")

    status, out = boundary(repo)

    assert status == 0, out
    assert f"  monorepo side: {marked} (2026-12-10T09:00:00Z)" in out


def test_the_boundary_of_a_merged_mark_is_the_merge_commit(make_repo, tmp_path):
    # On main, the cutover pull request's merge commit adds the mark. A
    # --no-ff merge has two parents, and the branch's own commit, dated
    # earlier, is not on main's first-parent line.
    repo = history(make_repo)
    commit(repo, "the manifest", when="2026-11-30T09:00:00+00:00")
    git(repo.root, "checkout", "-q", "-b", "switch-dp")
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK})
    branch = commit(repo, "promote --switch dp", when="2026-12-01T09:00:00+00:00")
    git(repo.root, "checkout", "-q", "main")
    (repo.root / "README.md").write_text("main moves on\n", encoding="utf-8")
    commit(repo, "main moves on", when="2026-12-02T09:00:00+00:00")
    subprocess.run(
        ["git", "-C", str(repo.root), *GIT_ID, "merge", "-q", "--no-ff", "switch-dp", "-m", "Merge pull request #2"],
        check=True, capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": "2026-12-10T09:00:00+00:00"},
    )
    merged = git(repo.root, "rev-parse", "HEAD").strip()
    assert len(git(repo.root, "rev-list", "--parents", "-n", "1", merged).split()) == 3  # two parents

    status, out = boundary(repo)

    assert status == 0, out
    assert f"  monorepo side: {merged} (2026-12-10T09:00:00Z)" in out
    assert branch not in out

    # A git before 2.31 has no --diff-merges; -m with --first-parent finds the same commit.
    res = repo.sync("--boundary", "dp", env=fake_git(tmp_path, "--diff-merges*", "fatal: unrecognized argument: $a"))
    assert res.returncode == 0, res.stderr
    assert f"  monorepo side: {merged} (2026-12-10T09:00:00Z)" in res.stdout


def test_a_git_failure_is_reported_as_one(make_repo, tmp_path):
    # A partial clone offline cannot read an old manifest: that is a failure
    # of git's, not a history in which no commit adds the mark.
    repo = history(make_repo)
    repo.write_manifest(consumers=("dp",), marks={"dp": MARK})
    commit(repo, "promote --switch dp")

    res = repo.sync("--boundary", "dp", env=fake_git(tmp_path, "show", "fatal: could not fetch 1234 from promisor remote"))

    assert res.returncode == 2
    assert ("error: git could not read the history of sync/manifest.yml, and the boundary is read from it: "
            "`git show HEAD:sync/manifest.yml` failed: fatal: could not fetch 1234 from promisor remote") in res.stderr
    assert "no commit adds the mark" not in res.stderr

    # A git log that fails in both forms names the fallback's failure: on a
    # git before 2.31 the first form's is only its refusal of --diff-merges.
    res = repo.sync("--boundary", "dp", env=fake_git(tmp_path, "-G*", "fatal: bad object"))
    assert res.returncode == 2
    assert "`git log --first-parent -m --no-patch -G" in res.stderr and "failed: fatal: bad object" in res.stderr
