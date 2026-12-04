"""The page-history boundary of a cut-over series (QuantEcon/project-monorepo#104,
QuantEcon/quantecon-book-theme#488): ``tools/sync --boundary SERIES``.

The series side is the mark's ``pin``, written once and never changed; the
monorepo side is the commit that added the series' ``cutover:`` line to
``sync/manifest.yml``, found from git history. Dates are UTC."""

import os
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
