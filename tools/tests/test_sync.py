"""tools/sync: the mirror records its pin, and a cut-over series is never
re-pinned and is rebuilt only when named (QuantEcon/project-monorepo#104).

Each test runs the real tools/sync against local bare repositories that
stand in for the series' GitHub repositories (conftest's ``Upstreams``,
reached through git's ``url.<base>.insteadOf``), so its own ``git
ls-remote`` and ``git fetch`` run unchanged."""

import shutil

import yaml

from conftest import lecture_text

TOC = "format: jb-book\nroot: intro\nchapters:\n- file: mccall\n"


def synced_repo(make_repo, upstreams):
    """intermediate and dp, each with one commit upstream, pinned to it,
    with no mirror yet."""
    repo = make_repo(["intermediate", "dp"], consumers=("dp",))
    shutil.rmtree(repo.root / "mirror")
    pins = {
        series: upstreams.commit(series, {
            "lectures/mccall.md": lecture_text(f"McCall, as {series} has it"),
            "lectures/_toc.yml": TOC,
            "environment.yml": "name: quantecon\n",
            "README.md": "not on the allowlist\n",
        })
        for series in repo.order
    }
    repo.write_state(pins)
    return repo, pins


def state(repo):
    return yaml.safe_load((repo.root / "sync" / "state.yml").read_text(encoding="utf-8"))


def mirror_pin(repo, series):
    path = repo.root / "mirror" / series / ".pin"
    return path.read_text(encoding="utf-8") if path.exists() else None


def test_sync_writes_the_mirror_pin(make_repo, upstreams):
    repo, pins = synced_repo(make_repo, upstreams)

    res = repo.sync(env=upstreams.env)

    assert res.returncode == 0, res.stdout + res.stderr
    for series, pin in pins.items():
        mirror = repo.root / "mirror" / series
        assert mirror_pin(repo, series) == pin + "\n"
        assert (mirror / "lectures" / "mccall.md").read_text() == lecture_text(f"McCall, as {series} has it")
        assert (mirror / "environment.yml").is_file()
        assert not (mirror / "README.md").exists() and not (mirror / ".git").exists()
    assert repo.promote("mccall").returncode == 0  # promote reads a mirror at its pin

    # A checkout that fails writes no pin, so its readers refuse the mirror
    # (here nothing was checked out, so it is missing too).
    repo.write_state({**pins, "intermediate": "0" * 40})
    res = repo.sync("intermediate", env=upstreams.env)
    assert res.returncode == 1
    assert "[intermediate] FAILED" in res.stderr
    assert mirror_pin(repo, "intermediate") is None
    res = repo.promote("mccall")
    assert res.returncode == 1
    assert "mirror missing for: intermediate" in res.stderr


def test_sync_never_repins_a_marked_series(make_repo, upstreams):
    repo, pins = synced_repo(make_repo, upstreams)
    assert repo.sync(env=upstreams.env).returncode == 0
    repo.write_manifest(consumers=("dp",), marks={"dp": {"date": "2026-12-10", "pin": pins["dp"]}})
    frozen = state(repo)["dp"]
    moved = {series: upstreams.commit(series, {"lectures/mccall.md": lecture_text("McCall, later")}) for series in repo.order}

    # CI's nightly re-pin.
    res = repo.sync("--update", "--pin-only", env=upstreams.env)

    assert res.returncode == 0, res.stdout + res.stderr
    assert f"[dp] cut over at {pins['dp'][:7]} (2026-12-10): not re-pinned" in res.stdout
    assert f"[intermediate] pinned test/intermediate@{moved['intermediate'][:12]} (main)" in res.stdout
    assert "summary [pin-only (resolve, no download)]: 1 ok, 0 failed, 1 cut over (left alone)" in res.stdout
    assert state(repo)["dp"] == frozen
    assert state(repo)["intermediate"]["sha"] == moved["intermediate"]

    # --update with no keys: neither re-pinned nor rebuilt.
    res = repo.sync("--update", env=upstreams.env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "[dp] cut over at" in res.stdout and "not reconstructed (`tools/sync dp` rebuilds it)" in res.stdout
    assert state(repo)["dp"] == frozen
    assert mirror_pin(repo, "intermediate") == moved["intermediate"] + "\n"

    # Named, it is rebuilt, at its frozen pin, and still not re-pinned.
    res = repo.sync("--update", "dp", env=upstreams.env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "[dp] cut over at" in res.stdout and "not re-pinned" in res.stdout
    assert state(repo)["dp"] == frozen
    assert mirror_pin(repo, "dp") == pins["dp"] + "\n"
    assert (repo.root / "mirror" / "dp" / "lectures" / "mccall.md").read_text() == lecture_text("McCall, as dp has it")


def test_sync_rebuilds_a_marked_series_only_by_name(make_repo, upstreams):
    repo, pins = synced_repo(make_repo, upstreams)
    repo.write_manifest(consumers=("dp",), marks={"dp": {"date": "2026-12-10", "pin": pins["dp"]}})
    upstreams.commit("dp", {"lectures/mccall.md": lecture_text("McCall, after the cutover")})  # the relay's copy

    # CI's refresh job runs bare tools/sync: a cut-over series is left alone.
    res = repo.sync(env=upstreams.env)

    assert res.returncode == 0, res.stdout + res.stderr
    assert not (repo.root / "mirror" / "dp").exists()
    assert mirror_pin(repo, "intermediate") == pins["intermediate"] + "\n"
    assert "summary [reconstruct]: 1 ok, 0 failed, 1 cut over (left alone)" in res.stdout
    assert "  CUT OVER: dp" in res.stdout

    # Named (site-build's series environment does this), it is rebuilt at
    # its frozen pin, never at its branch's head.
    res = repo.sync("dp", env=upstreams.env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert mirror_pin(repo, "dp") == pins["dp"] + "\n"
    assert (repo.root / "mirror" / "dp" / "lectures" / "mccall.md").read_text() == lecture_text("McCall, as dp has it")


def test_sync_on_an_unmarked_manifest_prints_what_it_did(make_repo, upstreams):
    # With no mark, the output is the one it always was.
    repo, pins = synced_repo(make_repo, upstreams)

    res = repo.sync("--update", "--pin-only", env=upstreams.env)

    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.splitlines()[-4:] == [
        "─" * 60, "summary [pin-only (resolve, no download)]: 2 ok, 0 failed", "  PASS: intermediate, dp", "─" * 60,
    ]
    assert "cut over" not in res.stdout.lower()
