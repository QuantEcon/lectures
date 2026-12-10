"""Watched copies and drift-issue identity (QuantEcon/project-monorepo#104,
the fourth pull request; decision D3, "Keep watching").

Once a series cuts over, another series' recorded copy of one of its
lectures, or of a file the pool now owns, stays recorded and is watched,
with the pool's lecture or file as its reference: unchanged is nothing (or
``stale-copy``, information, once the pool moved on), changed to the pool's
is ``converged`` (information), changed otherwise is ``diverged`` (drift,
an issue), gone is ``source-removed`` (drift). ``tools/promote
--accept-copy`` records a copy as it is, for a deliberate variant;
``--toc`` records a copy that is the same lecture as the pool's; the names
check compares a series listing a pool lecture's name with the pool's
lecture; the switch lists the copies it keeps that already differ. Drift
issues are matched by a marker in their body, so a switch that renames an
issue's subject retitles it, and an issue whose series cut over is closed
"No longer compared". Also here: an excluded series keeps its lecture rows
(the review's O1), and the switch says what the canonical map leaves
interim."""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys

import pytest
import yaml

from conftest import GIT_ID, TOOLS_DIR as TOOLS, git, lecture_text
from test_switch_source import (
    CASES, COMMON, EDITED, GPU_V1, OWN, POOL_VENN, SHARED_GPU, VENN, assets, estate, files, gpu_lecture, names_series,
    promoted, sha256, today,
)

PANDAS = lecture_text("Pandas panel", refs=[VENN])


def switched(make_repo):
    """October's fixture with programming switched: pandas_panel (with
    intermediate's copy and its figure watched) and autodiff (jax's copy
    watched) are the pool's."""
    repo = promoted(estate(make_repo))
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert repo.drift_check().returncode == 0
    return repo


def pool_edit(repo, rel, old, new):
    path = repo.pool(rel)
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


def commit_pool(repo, message):
    """Commit the pool as it stands: its git history then holds this
    version of each pool file."""
    if not (repo.root / ".git").exists():
        git(repo.root, "init", "-q", "-b", "main")
    git(repo.root, "add", "lectures")
    git(repo.root, *GIT_ID, "commit", "-q", "--allow-empty", "-m", message)


def lines_of(res, *kinds):
    return [line for line in res.stdout.splitlines() if any(f"[{k}]" in line for k in kinds)]


# --------------------------------------------------------------------------- #
# The drift-check: watched copies of a pool lecture, and of a pool file       #
# --------------------------------------------------------------------------- #
def test_watched_copy_after_a_switch(make_repo):
    # C2-6: intermediate's copy of pandas_panel, the pool's since
    # programming's switch, is judged against the pool's lecture.
    repo = switched(make_repo)

    # The pool edits the lecture; intermediate's copy, unchanged, is stale.
    pool_edit(repo, "pandas_panel.md", "# Pandas panel", "# Pandas panel, edited in the pool")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert ("[stale-copy] lectures/pandas_panel.md: the intermediate copy is not the pool's lecture as it stands (it "
            "is unchanged, or at an earlier version of the pool's lecture, while the pool moved on) — intermediate is "
            "stale") in dc.stdout

    # intermediate takes the edit: converged, exactly once the rewrites are
    # replayed (its copy names the figure at its own path).
    repo.lecture("intermediate", "pandas_panel", PANDAS.replace("# Pandas panel", "# Pandas panel, edited in the pool"))
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert ("[converged] lectures/pandas_panel.md: the intermediate copy changed and now matches the pool's lecture "
            "exactly; `tools/promote --accept-copy intermediate pandas_panel` records it as the copy's baseline") in dc.stdout

    # Spelling the figure's path from the root, as some series do: converged
    # still, once its asset paths are normalised.
    repo.lecture("intermediate", "pandas_panel",
                 lecture_text("Pandas panel, edited in the pool", refs=["/" + VENN]))
    dc = repo.drift_check()
    assert ("[converged] lectures/pandas_panel.md: the intermediate copy changed and now matches the pool's lecture "
            "up to asset path spelling") in dc.stdout

    # intermediate goes back to the text the pool was made from: an earlier
    # version of the pool's lecture, stale (information) and not drift.
    repo.lecture("intermediate", "pandas_panel", PANDAS)
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert "[stale-copy] lectures/pandas_panel.md: the intermediate copy is not the pool's lecture" in dc.stdout

    # intermediate edits its copy on its own: diverged, a drift issue.
    repo.lecture("intermediate", "pandas_panel", EDITED)
    dc = repo.drift_check("--print-issues")
    assert dc.returncode == 1, dc.stdout
    assert ("[diverged] lectures/pandas_panel.md: the intermediate copy lectures/pandas_panel.md no longer matches "
            "the pool's lecture") in dc.stdout
    assert "### drift(intermediate): lectures/pandas_panel.md differs from the pool's lecture\n" in dc.stdout
    assert (f"Port the change to the pool by pull request, revert it in intermediate, or accept it as a variant with "
            "`tools/promote --accept-copy intermediate pandas_panel`") in dc.stdout
    assert "<!-- drift-key: diverged:intermediate:pandas_panel.md -->" in dc.stdout
    assert "+# Pandas panel, edited in intermediate" in dc.stdout  # the diff, against the pool's lecture

    # intermediate drops it upstream: source-removed, a drift issue.
    (repo.root / "mirror" / "intermediate" / "lectures" / "pandas_panel.md").unlink()
    dc = repo.drift_check()
    assert dc.returncode == 1
    assert ("[source-removed] lectures/pandas_panel.md: the intermediate copy lectures/pandas_panel.md was removed "
            "upstream") in dc.stdout


def test_watched_file_after_a_switch(make_repo):
    # The figure the pool took from programming, intermediate's copy watched.
    repo = switched(make_repo)
    assert assets(repo)[POOL_VENN]["sources"] == [{"series": "intermediate", "path": VENN}]

    repo.pool(POOL_VENN).write_bytes(b"venn, redrawn in the pool")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert (f"[stale-copy] lectures/{POOL_VENN}: the intermediate copy is not the pool's file as it stands (it is "
            "unchanged, or at an earlier version of the pool's file, while the pool moved on) — intermediate is "
            "stale") in dc.stdout

    repo.mirror_file("intermediate", VENN, b"venn, redrawn in the pool")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert (f"[converged] lectures/{POOL_VENN}: the intermediate copy changed and now matches the pool's file; "
            f"`tools/promote --accept-copy intermediate {POOL_VENN}` records it as the copy's baseline") in dc.stdout

    repo.mirror_file("intermediate", VENN, b"venn diagram")  # back to the switch's version
    assert "[stale-copy]" in repo.drift_check().stdout

    repo.mirror_file("intermediate", VENN, b"venn, redrawn in intermediate")
    dc = repo.drift_check("--print-issues")
    assert dc.returncode == 1
    assert (f"[asset-diverged] lectures/{POOL_VENN}: the intermediate copy lectures/{VENN} no longer matches the "
            "pool's file") in dc.stdout
    assert f"### drift(intermediate): lectures/{VENN} differs from the pool's file\n" in dc.stdout
    assert f"<!-- drift-key: asset-diverged:intermediate:{VENN} -->" in dc.stdout

    (repo.root / "mirror" / "intermediate" / "lectures" / VENN).unlink()
    dc = repo.drift_check()
    assert dc.returncode == 1
    assert f"[source-removed] lectures/{POOL_VENN}: the intermediate copy lectures/{VENN} was removed upstream" in dc.stdout


@pytest.mark.parametrize("history", [True, False, "no git"])
def test_a_copy_that_took_a_pool_edit_is_stale_once_the_pool_moves_on(make_repo, history):
    # S2 of the review of QuantEcon/lectures#158: the pool takes edit A,
    # intermediate's copies take it too (converged, not accepted), and the
    # pool takes edit B. Each copy is at a version the pool's lecture or file
    # has had: behind it, `stale-copy`, information, never `diverged`. The
    # check reads those versions from the pool's git history; with none (no
    # checkout, or a shallow one, or no git to read it) the copy reads as
    # diverged, which is why drift-check.yml fetches all of it.
    repo = switched(make_repo)
    env = {"PATH": str(repo.root / "no-git")} if history == "no git" else None

    def commit(message):
        if history:
            commit_pool(repo, message)

    commit("programming's switch")
    pool_edit(repo, "pandas_panel.md", "# Pandas panel", "# Pandas panel, edit A")
    repo.pool(POOL_VENN).write_bytes(b"venn, edit A")
    commit("edit A")
    # The figure's path spelled from the root, as some series do: the pool's
    # text once asset paths are normalised.
    repo.lecture("intermediate", "pandas_panel", lecture_text("Pandas panel, edit A", refs=["/" + VENN]))
    repo.mirror_file("intermediate", VENN, b"venn, edit A")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert ("[converged] lectures/pandas_panel.md: the intermediate copy changed and now matches the pool's lecture "
            "up to asset path spelling") in dc.stdout
    assert f"[converged] lectures/{POOL_VENN}: the intermediate copy changed and now matches the pool's file" in dc.stdout

    pool_edit(repo, "pandas_panel.md", "edit A", "edit B")
    repo.pool(POOL_VENN).write_bytes(b"venn, edit B")
    commit("edit B")
    dc = repo.run("drift-check", env=env)

    if history is True:
        assert dc.returncode == 0, dc.stdout
        assert ("[stale-copy] lectures/pandas_panel.md: the intermediate copy is not the pool's lecture as it stands "
                "(it is unchanged, or at an earlier version of the pool's lecture, while the pool moved on)") in dc.stdout
        assert (f"[stale-copy] lectures/{POOL_VENN}: the intermediate copy is not the pool's file as it stands (it "
                "is unchanged, or at an earlier version of the pool's file, while the pool moved on)") in dc.stdout
        assert "diverged]" not in dc.stdout
        # Taken back to edit A's text exactly, its rewrites replayed: stale too.
        repo.lecture("intermediate", "pandas_panel", lecture_text("Pandas panel, edit A", refs=[VENN]))
        assert "[stale-copy] lectures/pandas_panel.md" in repo.drift_check().stdout
        # A version the pool never had is still drift.
        repo.mirror_file("intermediate", VENN, b"venn, edit C, intermediate's own")
        dc = repo.drift_check()
        assert dc.returncode == 1
        assert f"[asset-diverged] lectures/{POOL_VENN}: the intermediate copy" in dc.stdout
        # Its figure gone from intermediate, the copy's asset paths cannot be
        # normalised; its rewrites alone show it is edit A's text: stale.
        (repo.root / "mirror" / "intermediate" / "lectures" / VENN).unlink()
        dc = repo.drift_check()
        assert "[stale-copy] lectures/pandas_panel.md" in dc.stdout, dc.stdout
        assert f"[source-removed] lectures/{POOL_VENN}: the intermediate copy" in dc.stdout
    else:
        assert dc.returncode == 1, dc.stdout
        assert "[diverged] lectures/pandas_panel.md: the intermediate copy" in dc.stdout
        assert f"[asset-diverged] lectures/{POOL_VENN}: the intermediate copy" in dc.stdout


def test_the_pools_history_is_its_branchs_not_a_pull_requests(make_repo):
    # A pull request merged with a merge commit brings its own commits into
    # the history; the pool had only the merge's result. A copy at a
    # version the pull request passed through is diverged; at the merge's
    # result, once the pool moved on, stale. And drift-check.yml fetches the
    # whole history for its check.
    repo = switched(make_repo)
    commit_pool(repo, "programming's switch")
    git(repo.root, "checkout", "-q", "-b", "pr")
    repo.pool(POOL_VENN).write_bytes(b"venn, a draft")
    commit_pool(repo, "a draft")
    repo.pool(POOL_VENN).write_bytes(b"venn, reviewed")
    commit_pool(repo, "reviewed")
    git(repo.root, "checkout", "-q", "main")
    git(repo.root, *GIT_ID, "merge", "-q", "--no-ff", "-m", "merge", "pr")
    repo.pool(POOL_VENN).write_bytes(b"venn, later")
    commit_pool(repo, "later")

    repo.mirror_file("intermediate", VENN, b"venn, a draft")
    assert f"[asset-diverged] lectures/{POOL_VENN}" in repo.drift_check().stdout
    repo.mirror_file("intermediate", VENN, b"venn, reviewed")
    assert f"[stale-copy] lectures/{POOL_VENN}" in repo.drift_check().stdout

    workflow = yaml.safe_load((TOOLS / ".." / ".github" / "workflows" / "drift-check.yml").read_text(encoding="utf-8"))
    (checkout,) = [s for s in workflow["jobs"]["check"]["steps"] if str(s.get("uses", "")).startswith("actions/checkout")]
    assert checkout["with"]["fetch-depth"] == 0


@pytest.mark.parametrize("history", [True, False])
def test_a_copy_taken_from_the_pool_with_the_pools_paths(make_repo, history):
    # Copilot's review of QuantEcon/lectures#158 (comment 4813809522): jax's
    # watched copy of numba takes the pool's text as it is, with the pool's
    # path for the GPU admonition, and jax holds the file there, as its own
    # site needs. Replaying the entry's rewrites spoils that path (the
    # include's `from` is inside its `to`, so it gains `_static/_shared/`
    # twice), and normalising moves it; read as it is, the copy is the pool's
    # lecture: `converged`, and `stale-copy` once the pool moves on (at the
    # row's baseline, with or without the pool's history; at a later
    # version, from the history). A copy that differs in that spelling is
    # still `diverged`; and an accepted variant the pool then takes as it is
    # is current, not stale.
    repo = switched(make_repo)
    repo.lecture("jax", "numba", gpu_lecture("Numba"))
    repo.toc("jax", ["kesten", "autodiff", "numba"])
    assert repo.drift_check("--accept-toc", "jax").returncode == 0
    res = repo.promote("--toc", "jax")
    assert res.returncode == 0, res.stderr
    assert repo.entry("numba")["rewrites"] == [{"from": "_admonition/gpu.md", "to": SHARED_GPU}]
    repo.mirror_file("jax", SHARED_GPU, GPU_V1)

    def commit(message):
        if history:
            commit_pool(repo, message)

    def take_the_pools():
        text = repo.pool("numba.md").read_text(encoding="utf-8")
        assert f"{{include}} {SHARED_GPU}\n" in text
        repo.lecture("jax", "numba", text)

    def jax_copy(dc):
        return [line for line in dc.stdout.splitlines() if "lectures/numba.md: the jax copy" in line]

    commit("programming's switch")
    take_the_pools()  # the pool's text at the row's baseline
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert jax_copy(dc) == [
        "  [converged] lectures/numba.md: the jax copy changed and now matches the pool's lecture exactly; "
        "`tools/promote --accept-copy jax numba` records it as the copy's baseline"]

    pool_edit(repo, "numba.md", "# Numba", "# Numba, edit A")
    commit("edit A")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert [line.split(":")[0] for line in jax_copy(dc)] == ["  [stale-copy] lectures/numba.md"]

    take_the_pools()  # edit A
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert [line.split(":")[0] for line in jax_copy(dc)] == ["  [converged] lectures/numba.md"]
    assert "matches the pool's lecture exactly" in jax_copy(dc)[0]

    pool_edit(repo, "numba.md", "edit A", "edit B")
    commit("edit B")
    dc = repo.drift_check()
    if history:
        assert dc.returncode == 0, dc.stdout
        assert [line.split(":")[0] for line in jax_copy(dc)] == ["  [stale-copy] lectures/numba.md"]
    else:  # edit A is no baseline, and only the history holds it
        assert [line.split(":")[0] for line in jax_copy(dc)] == ["  [diverged] lectures/numba.md"]

    # jax's own edit, in the pool's spelling: drift.
    variant = repo.pool("numba.md").read_text(encoding="utf-8").replace("# Numba, edit B", "# Numba, jax's own")
    repo.lecture("jax", "numba", variant)
    dc = repo.drift_check()
    assert dc.returncode == 1
    assert [line.split(":")[0] for line in jax_copy(dc)] == ["  [diverged] lectures/numba.md"]

    # Accepted as a variant, then taken into the pool as it is: the copy,
    # unchanged, is the pool's lecture as it stands, so current (nothing).
    res = repo.promote("--accept-copy", "jax", "numba")
    assert res.returncode == 0, res.stderr
    repo.pool("numba.md").write_text(variant, encoding="utf-8")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert jax_copy(dc) == []


SHARED_VENN = "_static/_shared/pandas_panel/venn_diag.png"


def test_a_copy_spelling_a_shared_figures_path_from_the_root(make_repo):
    # Copilot's review of QuantEcon/lectures#158 (comment 4813809548): names
    # uses pandas_panel's figure too, so the pool holds it in _shared/, under
    # pandas_panel's name. intermediate's watched copy of pandas_panel takes
    # the pool's edit, spelling the figure's path from the root. Its rewrites
    # replayed leave that `/`; normalised for pandas_panel alone, the figure
    # takes the lecture's own path, `_static/pandas_panel/`. Resolved to the
    # path the entry's rewrites record for the file, it is the pool's text:
    # `converged`, and `stale-copy` once the pool moves on. A copy that
    # differs, spelt so, is still `diverged`.
    repo = estate(make_repo)
    repo.lecture("programming", "names", lecture_text("Names", refs=[OWN, COMMON, VENN]))
    promoted(repo)
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert repo.entry("pandas_panel")["rewrites"] == [{"from": VENN, "to": SHARED_VENN}]
    assert assets(repo)[SHARED_VENN]["sources"] == [{"series": "intermediate", "path": VENN}]
    assert repo.drift_check().returncode == 0
    commit_pool(repo, "programming's switch")

    pool_edit(repo, "pandas_panel.md", "# Pandas panel", "# Pandas panel, edit A")
    commit_pool(repo, "edit A")
    repo.lecture("intermediate", "pandas_panel", lecture_text("Pandas panel, edit A", refs=["/" + VENN]))
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert ("[converged] lectures/pandas_panel.md: the intermediate copy changed and now matches the pool's lecture "
            "up to asset path spelling") in dc.stdout

    pool_edit(repo, "pandas_panel.md", "edit A", "edit B")
    commit_pool(repo, "edit B")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert "[stale-copy] lectures/pandas_panel.md: the intermediate copy" in dc.stdout

    repo.lecture("intermediate", "pandas_panel",
                 lecture_text("Pandas panel, edited in intermediate", refs=["/" + VENN]))
    dc = repo.drift_check()
    assert dc.returncode == 1
    assert "[diverged] lectures/pandas_panel.md: the intermediate copy" in dc.stdout

    # A row that is no pair of strings names no file, as replay_rewrites
    # skips it; nor does one whose `from` leaves the lectures tree, which
    # to_src_rel refuses, as it does such a reference for normalised_text.
    loader = importlib.machinery.SourceFileLoader("qe_promote_recorded", str(repo.root / "tools" / "promote"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    promote = importlib.util.module_from_spec(spec)
    loader.exec_module(promote)
    assert promote.recorded_destinations({"rewrites": [
        {"from": "/" + VENN, "to": SHARED_VENN}, "a row", {"from": 1, "to": "_static/one.png"},
        {"from": "_static/none.png", "to": None}, {"from": "../outside.png", "to": "_static/outside.png"},
    ]}) == {VENN: SHARED_VENN}


def test_the_pools_text_with_a_figure_at_the_lectures_own_path(make_repo):
    # The review of 8609bf6 on QuantEcon/lectures#158, finding 1. A version
    # of the pool's lecture can name its figure at the lecture's own path
    # while the entry's rewrites record the figure's _shared/ path. A copy
    # at that version matches it only with its asset paths normalised as the
    # lecture alone places them, not resolved to the recorded path or with
    # the rewrites replayed; that form is read beside the recorded one.
    def intermediate_copy(dc):
        return [line for line in dc.stdout.splitlines() if "pandas_panel.md: the intermediate copy" in line]

    # programming takes edit A, which the pool takes with the figure at
    # pandas_panel's own path; then edit B, as names starts using the
    # figure, so the pool takes B with it in _shared/, the path the
    # rewrites now record; then programming switches.
    repo = promoted(estate(make_repo))
    commit_pool(repo, "promoted")
    repo.lecture("programming", "pandas_panel", lecture_text("Pandas panel, edit A", refs=[VENN]))
    repo.move_pin("programming")
    assert repo.promote("--refresh").returncode == 0
    assert f"]({POOL_VENN})" in repo.pool("pandas_panel.md").read_text(encoding="utf-8")
    commit_pool(repo, "edit A")
    repo.lecture("programming", "pandas_panel", lecture_text("Pandas panel, edit B", refs=[VENN]))
    repo.lecture("programming", "names", lecture_text("Names", refs=[OWN, COMMON, VENN]))
    repo.move_pin("programming", 3)
    assert repo.promote("--refresh").returncode == 0
    assert f"]({SHARED_VENN})" in repo.pool("pandas_panel.md").read_text(encoding="utf-8")
    assert repo.entry("pandas_panel")["rewrites"] == [{"from": VENN, "to": SHARED_VENN}]
    commit_pool(repo, "edit B, the figure shared")
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    commit_pool(repo, "programming's switch")

    # intermediate, which lagged, catches up to edit A in its own spelling:
    # a version the pool's lecture has had, so `stale-copy`, never
    # `diverged`.
    repo.lecture("intermediate", "pandas_panel", lecture_text("Pandas panel, edit A", refs=[VENN]))
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert [line.split(":")[0] for line in intermediate_copy(dc)] == ["  [stale-copy] lectures/pandas_panel.md"]

    # By pull request the pool's lecture takes edit C with its figure at its
    # own path, and the refresh brings the records into step; the rewrites
    # still record _shared/. intermediate takes edit C in its own spelling:
    # the pool's lecture as it stands, `converged`.
    pool_edit(repo, "pandas_panel.md", "edit B", "edit C")
    pool_edit(repo, "pandas_panel.md", SHARED_VENN, POOL_VENN)
    repo.pool(POOL_VENN).parent.mkdir(parents=True, exist_ok=True)
    repo.pool(POOL_VENN).write_bytes(repo.pool(SHARED_VENN).read_bytes())
    commit_pool(repo, "edit C, the figure at the lecture's own path")
    assert repo.promote("--refresh").returncode == 0
    assert repo.entry("pandas_panel")["rewrites"] == [{"from": VENN, "to": SHARED_VENN}]
    commit_pool(repo, "the records follow the pool")
    repo.lecture("intermediate", "pandas_panel", lecture_text("Pandas panel, edit C", refs=[VENN]))
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert intermediate_copy(dc) == [
        "  [converged] lectures/pandas_panel.md: the intermediate copy changed and now matches the pool's lecture up "
        "to asset path spelling; `tools/promote --accept-copy intermediate pandas_panel` records it as the copy's "
        "baseline"]


def test_a_pool_file_that_is_gone_is_reported_and_its_copies_are_not_judged(make_repo):
    # A pool lecture or file that is gone is a violation of its own; the
    # names check and the watched copies of the file do not read it (S3 of
    # the review of QuantEcon/lectures#158).
    repo = switched(make_repo)
    repo.lecture("intro", "numba", lecture_text("Intro's own numba, a different lecture"))
    repo.toc("intro", ["lake", "numba"])
    assert repo.drift_check("--accept-toc", "intro").returncode == 0
    repo.mirror_file("intermediate", VENN, b"venn, redrawn in intermediate")
    dc = repo.drift_check()
    assert "[name-shared] lectures/numba.md" in dc.stdout and f"[asset-diverged] lectures/{POOL_VENN}" in dc.stdout

    repo.pool("numba.md").unlink()
    repo.pool(POOL_VENN).unlink()
    dc = repo.drift_check()

    assert dc.returncode == 2, dc.stdout + dc.stderr
    assert "[pool-missing] lectures/numba.md" in dc.stdout
    assert f"[asset-missing] lectures/{POOL_VENN} is in the ledger but not in the pool" in dc.stdout
    assert "[name-shared]" not in dc.stdout and "[asset-diverged]" not in dc.stdout
    assert "internal error" not in dc.stderr and "Traceback" not in dc.stderr


def test_a_cut_over_series_row_is_never_read_as_a_watched_copy(make_repo):
    # A row of a cut-over series on a pool lecture (a ledger brought back by
    # hand) is a `cutover-record` violation, and its mirror, gone, is not
    # read for it: no `source-removed` beside the violation.
    repo = switched(make_repo)
    ledger = repo.ledger()
    ledger["lectures/pandas_panel.md"]["sources"].append(
        {"series": "programming", "path": "pandas_panel.md", "digest": sha256(b"x")})
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    shutil.rmtree(repo.root / "mirror" / "programming")
    dc = repo.drift_check()
    assert dc.returncode == 2
    assert "[cutover-record] lectures/pandas_panel.md records programming's copy under `sources`" in dc.stdout
    assert "[source-removed]" not in dc.stdout


def test_a_watched_copy_recorded_as_a_different_file(make_repo):
    # A row kept as a different file under the name (`differs: true`, as a
    # guarded record writes it) is information, never drift, moved or not.
    repo = switched(make_repo)
    repo.mirror_file("jax", VENN, b"jax's own venn")
    ledger = repo.ledger()
    ledger["assets"][POOL_VENN]["sources"].append(
        {"series": "jax", "path": VENN, "digest": sha256(b"jax's own venn"), "differs": True})
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    dc = repo.drift_check()
    assert dc.returncode == 0
    assert (f"[differing-copy] lectures/{POOL_VENN}: the jax copy lectures/{VENN} is a different file from the "
            "pool's\n") in dc.stdout
    repo.mirror_file("jax", VENN, b"jax's own venn, redrawn")
    dc = repo.drift_check()
    assert dc.returncode == 0
    assert (f"[differing-copy] lectures/{POOL_VENN}: the jax copy lectures/{VENN} is a different file from the "
            "pool's, and has changed\n") in dc.stdout


def test_names_check_compares_with_the_pool(make_repo):
    # C1-12, the drift-check's half: a pool lecture's name, listed by a
    # series no record names, is compared with the pool's lecture, even when
    # that series is the only one listing it. Before, the base had to be a
    # series that lists the name, so one holder was never compared.
    repo = switched(make_repo)
    repo.lecture("intro", "numba", lecture_text("Intro's own numba, a different lecture"))
    repo.toc("intro", ["lake", "numba"])
    assert repo.drift_check("--accept-toc", "intro").returncode == 0

    dc = repo.drift_check("--print-issues")

    assert dc.returncode == 1
    assert (f"[name-shared] lectures/numba.md: intro publishes a lecture named numba, and it is a different lecture "
            f"from the pool's (switched from programming on {today()})") in dc.stdout
    assert "### drift(intro): lectures/numba.md is a different lecture from the pool's\n" in dc.stdout
    assert "once it is the same lecture, `tools/promote --toc intro` records it as a watched copy" in dc.stdout
    assert "<!-- drift-key: name-shared:intro:lectures/numba.md -->" in dc.stdout

    # The same lecture under the name (the pool's text, the include's path
    # as intro spells it): clean, and `--toc intro` records it as watched.
    repo.mirror_file("intro", "_admonition/gpu.md", GPU_V1)
    repo.lecture("intro", "numba", gpu_lecture("Numba"))
    assert repo.drift_check().returncode == 0
    repo.toc("intro", ["numba"])  # a run with nothing to promote still writes the watched copy
    res = repo.promote("--toc", "intro")
    assert res.returncode == 0, res.stderr
    assert "summary [toc intro]: 0 promoted, 0 unchanged, 2 skipped, 0 failed" in res.stdout
    assert "[numba] watched: intro's copy is recorded, and compared with the pool's lecture from now on" in res.stdout
    assert [i["series"] for i in repo.entry("numba")["sources"]] == ["intro"]
    # Recorded, the names check leaves it to the watch: an edit is `diverged`.
    repo.lecture("intro", "numba", lecture_text("Intro's own numba, a different lecture"))
    dc = repo.drift_check()
    assert "[name-shared]" not in dc.stdout
    assert "[diverged] lectures/numba.md: the intro copy lectures/numba.md no longer matches the pool's lecture" in dc.stdout


# --------------------------------------------------------------------------- #
# promote: --toc records a copy of a pool lecture; --accept-copy               #
# --------------------------------------------------------------------------- #
def test_toc_records_a_copy_of_a_pool_lecture_so_r6_is_met(make_repo):
    # The review's N1 (delta 2 of QuantEcon/lectures#152): after
    # programming's switch, jax adds a copy of numba, the pool's lecture, and
    # lists it. R6 refuses jax's switch, naming `--toc jax`, which now
    # records jax's copy as watched, so the switch then passes and drops it,
    # listed.
    repo = switched(make_repo)
    repo.lecture("jax", "numba", gpu_lecture("Numba"))
    repo.toc("jax", ["kesten", "autodiff", "numba"])
    assert repo.drift_check("--accept-toc", "jax").returncode == 0
    assert repo.drift_check().returncode == 0
    before = files(repo)

    res = repo.promote("--switch", "jax")
    assert res.returncode == 1
    assert ("       [lectures/numba.md] is listed in jax's lectures/_toc.yml, and the pool's numba is canonical in the "
            "pool with no copy of jax's recorded.") in res.stderr
    assert "then, or now if it is the same lecture, record jax's copy: `tools/promote --toc jax`" in res.stderr
    assert files(repo) == before

    res = repo.promote("--toc", "jax")
    assert res.returncode == 0, res.stderr
    assert "[numba] watched: jax's copy is recorded, and compared with the pool's lecture from now on" in res.stdout
    assert repo.entry("numba")["sources"][0]["series"] == "jax"
    assert repo.entry("numba")["promoted_at"]["jax"] == repo.pin("jax")
    assert repo.drift_check().returncode == 0

    res = repo.promote("--switch", "jax")

    assert res.returncode == 0, res.stderr
    assert (f"[numba] jax's copy of numba is no longer recorded (sources); numba stays canonical in the pool "
            f"(switched from programming on {today()})\n") in res.stdout
    assert (f"[autodiff] jax's copy of autodiff is no longer recorded (sources); autodiff stays canonical in the pool "
            f"(switched from programming on {today()})\n") in res.stdout
    assert names_series(repo, "jax") == []
    assert repo.drift_check().returncode == 0


@pytest.mark.parametrize("redrawn", [False, True])
def test_toc_records_the_copies_of_the_pool_files_too(make_repo, redrawn):
    # jax adds pandas_panel and names, the pool's lectures, with their
    # figures: `--toc jax` records jax's copies of the lectures and of the
    # files the pool owns, found by their bytes (the record's version, or a
    # figure the pool redrew, by the pool's bytes); a file a series still
    # owns (names' shared figure, intro's) gets no row: its record follows
    # its users at the next refresh.
    repo = switched(make_repo)
    venn = b"venn, redrawn in the pool" if redrawn else b"venn diagram"
    repo.pool(POOL_VENN).write_bytes(venn)
    repo.mirror_file("jax", POOL_VENN, venn)  # the new-style path, as the pool has it
    repo.lecture("jax", "pandas_panel", lecture_text("Pandas panel", refs=[POOL_VENN]))
    repo.mirror_file("jax", "_static/lecture_specific/names/global.png", b"names' own figure")
    repo.mirror_file("jax", COMMON, b"a figure two series share")
    repo.lecture("jax", "names", repo.root.joinpath("mirror", "programming", "lectures", "names.md").read_text(encoding="utf-8"))
    repo.toc("jax", ["kesten", "autodiff", "pandas_panel", "names"])
    common = assets(repo)["_static/_shared/common/fig.png"]

    res = repo.promote("--toc", "jax")

    assert res.returncode == 0, res.stderr
    assert f"[{POOL_VENN}] watched: jax's copy (lectures/{POOL_VENN}) is recorded too" in res.stdout
    row = {"series": "jax", "path": POOL_VENN}
    if redrawn:
        row.update({"digest": sha256(venn), "pool": sha256(venn)})
    assert assets(repo)[POOL_VENN]["sources"] == [{"series": "intermediate", "path": VENN}, row]
    assert assets(repo)["_static/names/global.png"]["sources"] == [
        {"series": "jax", "path": "_static/lecture_specific/names/global.png"}]
    assert assets(repo)["_static/_shared/common/fig.png"] == common
    assert [i["series"] for i in repo.entry("pandas_panel")["sources"]] == ["intermediate", "jax"]
    assert repo.drift_check("--accept-toc", "jax").returncode == 0
    assert repo.drift_check().returncode == 0
    dc = repo.drift_check()
    assert dc.returncode == 0 and "the jax copy" not in dc.stdout, dc.stdout  # (intermediate's is stale if redrawn)
    repo.mirror_file("jax", POOL_VENN, b"venn, redrawn in jax")
    assert f"[asset-diverged] lectures/{POOL_VENN}: the jax copy lectures/{POOL_VENN}" in repo.drift_check().stdout


def test_accept_copy(make_repo):
    # A deliberate variant: intermediate's own edit to pandas_panel, kept.
    repo = switched(make_repo)
    repo.lecture("intermediate", "pandas_panel", EDITED)
    repo.mirror_file("intermediate", VENN, b"venn, redrawn in intermediate")
    repo.move_pin("intermediate")  # the row's pin moves to the pin it is accepted at
    assert repo.drift_check().returncode == 1
    before = files(repo)

    res = repo.promote("--accept-copy", "intermediate", "pandas_panel", POOL_VENN, "--dry-run")
    assert res.returncode == 0, res.stderr
    assert files(repo) == before
    res = repo.promote("--accept-copy", "intermediate", "pandas_panel", f"lectures/{POOL_VENN}")

    assert res.returncode == 0, res.stderr
    assert res.stdout == (
        "[pandas_panel] accepted: intermediate's copy is recorded as it is now, a variant of the pool's lecture (at "
        "intermediate's switch its own version is dropped, and its site publishes the pool's text); the drift-check "
        "reports it again if it changes\n"
        f"[{POOL_VENN}] accepted: intermediate's copy is recorded as it is now, a variant of the pool's file; the "
        "drift-check reports it again if it changes\n"
    )
    row = repo.entry("pandas_panel")["sources"][0]
    assert row == {"series": "intermediate", "path": "pandas_panel.md", "digest": sha256(EDITED.encode()),
                   "pool": sha256(repo.pool("pandas_panel.md").read_bytes()), "variant": True}
    assert repo.entry("pandas_panel")["promoted_at"] == {"intermediate": repo.pin("intermediate")}
    assert assets(repo)[POOL_VENN]["sources"] == [{
        "series": "intermediate", "path": VENN, "digest": sha256(b"venn, redrawn in intermediate"),
        "pool": sha256(b"venn diagram"), "variant": True,
    }]
    dc = repo.drift_check()
    assert dc.returncode == 0 and "clean:" in dc.stdout, dc.stdout  # nothing reported, info included
    assert files(repo)["sync/ledger.yml"] != before["sync/ledger.yml"]
    assert {k: v for k, v in files(repo).items() if k != "sync/ledger.yml"} == {
        k: v for k, v in before.items() if k != "sync/ledger.yml"}
    res = repo.promote("--accept-copy", "intermediate", "pandas_panel")
    assert res.stdout == "[pandas_panel] nothing to accept: intermediate's copy is at its recorded baseline\n"

    # Later movement is reported again: the pool moving on (the copy is
    # stale, and, back at the pool's text as it was when accepted, stale
    # still), or the copy (diverged).
    pool_edit(repo, "pandas_panel.md", "# Pandas panel", "# Pandas panel, edited in the pool")
    repo.pool(POOL_VENN).write_bytes(b"venn, redrawn in the pool")
    dc = repo.drift_check()
    assert dc.returncode == 0
    assert "[stale-copy] lectures/pandas_panel.md: the intermediate copy" in dc.stdout
    assert f"[stale-copy] lectures/{POOL_VENN}: the intermediate copy" in dc.stdout
    repo.lecture("intermediate", "pandas_panel", PANDAS)
    repo.mirror_file("intermediate", VENN, b"venn diagram")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert "[stale-copy] lectures/pandas_panel.md: the intermediate copy" in dc.stdout
    assert f"[stale-copy] lectures/{POOL_VENN}: the intermediate copy" in dc.stdout
    repo.lecture("intermediate", "pandas_panel", EDITED + "\nEdited again.\n")
    repo.mirror_file("intermediate", VENN, b"venn, redrawn again in intermediate")
    dc = repo.drift_check()
    assert "[diverged] lectures/pandas_panel.md: the intermediate copy" in dc.stdout
    assert f"[asset-diverged] lectures/{POOL_VENN}: the intermediate copy" in dc.stdout

    # At intermediate's own switch the variant is dropped, in the words of
    # a divergent copy: its site publishes the pool's text.
    repo.lecture("intermediate", "pandas_panel", EDITED)
    assert repo.promote("--refresh").returncode == 0  # the pin rule: intermediate's own lectures at its pin
    res = repo.promote("--switch", "intermediate")
    assert res.returncode == 0, res.stderr
    assert ("[pandas_panel] intermediate's own version of pandas_panel is dropped (an accepted variant): it differs "
            "from the pool's lecture, so where intermediate's site lists pandas_panel it will publish the pool's "
            f"text; pandas_panel stays canonical in the pool (switched from programming on {today()})\n") in res.stdout


def test_accept_copy_of_a_copy_gone_upstream_and_its_refusals(make_repo):
    repo = switched(make_repo)
    (repo.root / "mirror" / "jax" / "lectures" / "autodiff.md").unlink()
    repo.toc("jax", ["kesten"])
    assert repo.drift_check("--accept-toc", "jax").returncode == 0
    assert "[source-removed] lectures/autodiff.md: the jax copy" in repo.drift_check().stdout
    before = files(repo)

    # All or nothing: one refusal writes nothing.
    for args, why in (
        (["jax", "autodiff", "kesten"], "[kesten] FAILED: not accepted: lectures/kesten.md is canonical in jax, not "
                                        "the pool's"),
        (["jax", "autodiff", "numba"], "[numba] FAILED: not accepted: jax's copy of numba is not recorded, so it is "
                                       "not watched: `tools/promote --toc jax` records it"),
        (["jax", "autodiff", "nowhere"], "[nowhere] FAILED: not accepted: lectures/nowhere.md is not in the ledger"),
        (["jax", "autodiff", SHARED_GPU], f"[{SHARED_GPU}] FAILED: not accepted: lectures/{SHARED_GPU} is canonical "
                                          "in intermediate, not the pool's"),
    ):
        res = repo.promote("--accept-copy", *args)
        assert res.returncode == 1
        assert why in res.stderr
        assert "error: nothing was accepted (1 of 2 refused; --accept-copy is all or nothing).\n" in res.stderr
        assert files(repo) == before
    for args, why in (
        (["programming", "autodiff"], "series 'programming' is cut over"),
        (["dp", "numba"], "series 'dp' is a consumer"),
        (["jax"], "--accept-copy takes a series and at least one NAME"),
        (["nobody", "autodiff"], "unknown series 'nobody'"),
    ):
        res = repo.promote("--accept-copy", *args)
        assert res.returncode == 2 and why in res.stderr, res.stderr
    assert repo.promote("--switch", "dp").returncode == 0
    res = repo.promote("--accept-copy", "dp", "numba")
    assert res.returncode == 2 and "series 'dp' is cut over" in res.stderr

    res = repo.promote("--accept-copy", "jax", "autodiff")

    assert res.returncode == 0, res.stderr
    assert res.stdout == "[autodiff] accepted: jax's copy is gone upstream, so it is no longer recorded or watched\n"
    assert repo.entry("autodiff")["sources"] == [] and repo.entry("autodiff")["promoted_at"] == {}
    assert repo.drift_check().returncode == 0


def test_accept_copy_refuses_a_missing_pool_file_and_an_excluded_series(make_repo):
    repo = switched(make_repo)
    res = repo.promote("--accept-copy", "jax", "autodiff", "--exclude", "jax")
    assert res.returncode == 2 and "--accept-copy jax cannot also exclude jax: its copies are read." in res.stderr

    repo.lecture("intermediate", "pandas_panel", EDITED)
    repo.mirror_file("intermediate", VENN, b"venn, redrawn in intermediate")
    repo.pool("pandas_panel.md").unlink()
    repo.pool(POOL_VENN).unlink()
    before = repo.ledger_path.read_bytes()
    for name, kind in (("pandas_panel", "pool-missing"), (POOL_VENN, "asset-missing")):
        res = repo.promote("--accept-copy", "intermediate", name)
        assert res.returncode == 1, res.stderr
        assert (f"[{name}] FAILED: not accepted: its pool file is missing (the drift-check's `{kind}`): restore it "
                "first\n") in res.stderr
        assert "Traceback" not in res.stderr
        assert repo.ledger_path.read_bytes() == before


def test_accept_copy_of_a_copy_recorded_as_a_different_file(make_repo):
    # A row kept as a different file under the name (`differs: true`) keeps
    # that mark when accepted: it is never made a watched variant.
    repo = switched(make_repo)
    repo.mirror_file("jax", VENN, b"jax's own venn")
    ledger = repo.ledger()
    ledger["assets"][POOL_VENN]["sources"].append(
        {"series": "jax", "path": VENN, "digest": sha256(b"jax's own venn"), "differs": True})
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    before = repo.ledger_path.read_bytes()

    res = repo.promote("--accept-copy", "jax", POOL_VENN)
    assert res.returncode == 0, res.stderr
    assert res.stdout == f"[{POOL_VENN}] nothing to accept: jax's copy is at its recorded baseline\n"
    assert repo.ledger_path.read_bytes() == before

    repo.mirror_file("jax", VENN, b"jax's own venn, redrawn")
    res = repo.promote("--accept-copy", "jax", POOL_VENN)
    assert res.returncode == 0, res.stderr
    assert res.stdout == (f"[{POOL_VENN}] accepted: jax's copy is recorded as it is now, a different file under the "
                          "name; the drift-check reports it again if it changes\n")
    assert assets(repo)[POOL_VENN]["sources"][-1] == {
        "series": "jax", "path": VENN, "digest": sha256(b"jax's own venn, redrawn"), "differs": True}
    dc = repo.drift_check()
    assert dc.returncode == 0
    assert (f"[differing-copy] lectures/{POOL_VENN}: the jax copy lectures/{VENN} is a different file from the "
            "pool's\n") in dc.stdout


# --------------------------------------------------------------------------- #
# The switch: the watched copies it keeps that already differ                 #
# --------------------------------------------------------------------------- #
def test_switch_lists_watched_copies_that_already_differ(make_repo):
    # C2-6, at the switch: intermediate's copy of pandas_panel and of its
    # figure changed on their own (no pin moved, so the switch is not held
    # back); the switch keeps them watched and says they already differ.
    repo = promoted(estate(make_repo))
    repo.lecture("intermediate", "pandas_panel", EDITED)
    repo.mirror_file("intermediate", VENN, b"venn, redrawn in intermediate")

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert ("[pandas_panel] watched: intermediate's copy stays recorded; it already differs from the pool's lecture, "
            "having changed since it was recorded: the drift-check reports it (`diverged`)\n") in res.stdout
    assert (f"[{POOL_VENN}] watched: intermediate's copy stays recorded; it already differs from the pool's file, "
            "having changed since it was recorded: the drift-check reports it (`asset-diverged`)\n") in res.stdout
    assert "[autodiff] watched: jax's copy stays recorded\n" in res.stdout
    dc = repo.drift_check()
    assert "[diverged] lectures/pandas_panel.md: the intermediate copy" in dc.stdout
    assert f"[asset-diverged] lectures/{POOL_VENN}: the intermediate copy" in dc.stdout


def test_a_later_switch_drops_its_watched_copies_in_the_pools_words(make_repo):
    # intermediate's own switch, after programming's: its watched copies of
    # programming's lecture and figure leave the records, each listed; the
    # include it held for the pool moves on to jax.
    repo = switched(make_repo)

    res = repo.promote("--switch", "intermediate")

    assert res.returncode == 0, res.stderr
    assert (f"[pandas_panel] intermediate's copy of pandas_panel is no longer recorded (sources); pandas_panel stays "
            f"canonical in the pool (switched from programming on {today()})\n") in res.stdout
    assert (f"[{POOL_VENN}] intermediate's copy (lectures/{VENN}) is no longer recorded; the file stays the "
            "pool's\n") in res.stdout
    assert f"[{SHARED_GPU}] canonical moved: intermediate -> jax (still used by kesten)\n" in res.stdout
    assert names_series(repo, "intermediate") == []
    assert repo.drift_check().returncode == 0


# --------------------------------------------------------------------------- #
# Drift issues: identity by a marker, retitled, closed with the reason         #
# --------------------------------------------------------------------------- #
FAKE_GH = r'''
import json, os, sys
store = os.environ["FAKE_GH_STORE"]
args = sys.argv[1:]
data = json.load(open(store)) if os.path.exists(store) else {"issues": [], "log": []}
data["log"].append(args)

def arg(name):
    return args[args.index(name) + 1] if name in args else None

def done(out=""):
    json.dump(data, open(store, "w"), indent=1)
    if out:
        print(out)
    sys.exit(0)

if args[:2] == ["label", "create"]:
    done()
if args[:2] == ["issue", "list"]:
    # Newest first, as gh lists them.
    done(json.dumps([{k: i[k] for k in ("number", "title", "body")} for i in reversed(data["issues"])
                     if i["state"] == "open"]))
if args[:2] == ["issue", "create"]:
    n = len(data["issues"]) + 1
    data["issues"].append({"number": n, "title": arg("--title"), "body": sys.stdin.read(), "state": "open", "comments": []})
    done(f"https://github.com/test/lectures/issues/{n}")
if args[:2] == ["issue", "edit"]:
    it = data["issues"][int(args[2]) - 1]
    it["body"] = sys.stdin.read()
    if arg("--title"):
        it["title"] = arg("--title")
    done()
if args[:2] == ["issue", "close"]:
    it = data["issues"][int(args[2]) - 1]
    it["state"] = "closed"
    it["comments"].append(arg("--comment"))
    done()
sys.exit(3)
'''


@pytest.fixture
def github(tmp_path):
    """``(env, issues)``: a ``gh`` first on PATH that keeps the repository's
    issues in a file, and a reader of them."""
    bin_dir = tmp_path / "gh-bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(f"#!{sys.executable}\n" + FAKE_GH, encoding="utf-8")
    gh.chmod(0o755)
    store = tmp_path / "issues.json"
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_GH_STORE": str(store), "GITHUB_RUN_ID": ""}

    def issues():
        return json.loads(store.read_text())["issues"] if store.exists() else []

    return env, issues


def run_issues(repo, env):
    return repo.run("drift-check", "--issues", "--repo", "test/lectures", env=env)


def test_issue_survives_a_title_change(make_repo, github):
    # C2-6/C2-9: intermediate's edited copy of pandas_panel is drift against
    # programming's copy, then, once programming is cut over, against the
    # pool's lecture. The title names the reference, so it changes at the
    # switch; the marker in the body does not, so the same issue is updated
    # and retitled, never closed as "Resolved" and opened again.
    env, issues = github
    repo = promoted(estate(make_repo))
    repo.lecture("intermediate", "pandas_panel", EDITED)
    res = run_issues(repo, env)
    assert res.returncode == 1, res.stdout + res.stderr
    assert "issues: 1 opened, 0 updated, 0 closed" in res.stdout
    (issue,) = issues()
    assert issue["title"] == "drift(intermediate): lectures/pandas_panel.md differs from its canonical copy in programming"
    assert issue["body"].endswith("\n<!-- drift-key: diverged:intermediate:pandas_panel.md -->")

    assert repo.promote("--switch", "programming").returncode == 0
    res = run_issues(repo, env)

    assert "issues: 0 opened, 1 updated, 0 closed\n  updated #1 (retitled)" in res.stdout
    (issue,) = issues()
    assert issue["state"] == "open"
    assert issue["title"] == "drift(intermediate): lectures/pandas_panel.md differs from the pool's lecture"
    assert "no longer matches the pool's lecture" in issue["body"]

    # Taken back to the pool's text in intermediate: resolved.
    repo.lecture("intermediate", "pandas_panel", PANDAS)
    res = run_issues(repo, env)
    assert "issues: 0 opened, 0 updated, 1 closed" in res.stdout
    (issue,) = issues()
    assert issue["state"] == "closed" and issue["comments"] == ["Resolved: the finding cleared."]


def test_an_issue_opened_before_the_marker_is_matched_by_its_title(make_repo, github):
    env, issues = github
    repo = promoted(estate(make_repo))
    repo.lecture("intermediate", "pandas_panel", EDITED)
    title = "drift(intermediate): lectures/pandas_panel.md differs from its canonical copy in programming"
    store = env["FAKE_GH_STORE"]
    with open(store, "w") as fh:
        json.dump({"issues": [
            {"number": 1, "title": title, "body": "an older body, with no marker", "state": "open", "comments": []},
            {"number": 2, "title": "drift(jax): lectures/autodiff.md removed upstream", "body": "older",
             "state": "open", "comments": []},
        ], "log": []}, fh)

    res = run_issues(repo, env)

    assert "issues: 0 opened, 1 updated, 1 closed\n  updated #1\n  closed  #2" in res.stdout
    first, second = issues()
    assert first["state"] == "open" and "<!-- drift-key: diverged:intermediate:pandas_panel.md -->" in first["body"]
    assert second["state"] == "closed" and second["comments"] == ["Resolved: the finding cleared."]


def test_close_note_for_a_subject_no_longer_compared(make_repo, github):
    # programming's edited copy of intro's solow is drift; once programming
    # cuts over, its copy is no longer compared, so the issue closes saying
    # so, never "Resolved", while the copy still differs.
    env, issues = github
    repo = promoted(estate(make_repo))
    for series in ("intro", "programming"):
        repo.lecture(series, "solow", lecture_text("Solow"))
    assert repo.promote("solow").returncode == 0
    repo.lecture("programming", "solow", lecture_text("Solow, edited in programming"))
    run_issues(repo, env)
    (issue,) = issues()
    assert issue["title"] == "drift(programming): lectures/solow.md differs from its canonical copy in intro"
    assert repo.promote("--switch", "programming").returncode == 0

    res = run_issues(repo, env)

    assert "issues: 0 opened, 0 updated, 1 closed" in res.stdout
    (issue,) = issues()
    assert issue["state"] == "closed"
    assert issue["comments"] == [
        f"No longer compared: programming was cut over on {today()} (`cutover:` in sync/manifest.yml), so "
        "`tools/drift-check` no longer reads its copies. This closes the issue; it does not say the finding cleared."
    ]
    # An issue opened before the marker is read by its title.
    repo.root.joinpath("unused").write_text("")
    with open(env["FAKE_GH_STORE"]) as fh:
        data = json.load(fh)
    data["issues"].append({"number": 2, "title": "drift(programming): _toc.yml changed since it was accepted",
                           "body": "older", "state": "open", "comments": []})
    data["issues"].append({"number": 3, "title": "drift(programming): pin moved after its cutover",
                           "body": "older", "state": "open", "comments": []})
    with open(env["FAKE_GH_STORE"], "w") as fh:
        json.dump(data, fh)
    run_issues(repo, env)
    assert issues()[1]["comments"][0].startswith("No longer compared: programming was cut over on ")
    assert issues()[2]["comments"] == ["Resolved: the finding cleared."]


PANDAS_TITLE = "drift(intermediate): lectures/pandas_panel.md differs from the pool's lecture"
PANDAS_MARKER = "<!-- drift-key: diverged:intermediate:pandas_panel.md -->"


def seed_issues(env, *issues):
    """Open issues already there, numbered from 1 in order: ``(title, body)``."""
    with open(env["FAKE_GH_STORE"], "w") as fh:
        json.dump({"issues": [{"number": n, "title": title, "body": body, "state": "open", "comments": []}
                              for n, (title, body) in enumerate(issues, 1)], "log": []}, fh)


@pytest.mark.parametrize("jax_too", [False, True])
def test_a_marker_in_a_series_lecture_is_never_read(make_repo, github, jax_too):
    # S1 of the review of QuantEcon/lectures#158, its reproduction: a
    # marker-shaped line in intermediate's copy of pandas_panel, naming jax's
    # autodiff, reaches the issue body in the diff. Only the body's last line
    # is read, and the quoted line is shown with `&lt;`: night after night
    # the same issue is updated, never closed "Resolved" and opened again;
    # and with jax's autodiff diverged too, jax's issue keeps its own.
    env, issues = github
    repo = switched(make_repo)
    forged = "<!-- drift-key: diverged:jax:autodiff.md -->"
    repo.lecture("intermediate", "pandas_panel",
                 lecture_text("Pandas panel, edited in intermediate", body=forged, refs=[VENN]))
    if jax_too:
        repo.lecture("jax", "autodiff", lecture_text("Autodiff, edited in jax"))
    n = 2 if jax_too else 1

    runs = [run_issues(repo, env) for _ in range(3)]

    assert f"issues: {n} opened, 0 updated, 0 closed" in runs[0].stdout, runs[0].stdout + runs[0].stderr
    for res in runs[1:]:
        assert f"issues: 0 opened, {n} updated, 0 closed" in res.stdout, res.stdout
        assert "retitled" not in res.stdout
    by_title = {i["title"]: i for i in issues()}
    assert len(issues()) == n and all(i["state"] == "open" for i in issues())
    body = by_title[PANDAS_TITLE]["body"]
    assert body.endswith("\n" + PANDAS_MARKER)
    assert "+&lt;!-- drift-key: diverged:jax:autodiff.md -->" in body
    assert body.count("<!-- drift-key:") == 1
    if jax_too:
        jax = by_title["drift(jax): lectures/autodiff.md differs from the pool's lecture"]["body"]
        assert jax.endswith("\n<!-- drift-key: diverged:jax:autodiff.md -->")


def test_an_issue_whose_marker_names_no_finding_is_matched_by_its_title(make_repo, github):
    # An issue whose marker no finding has (its finding changed kind, say)
    # is matched by its title, as one with no marker is, and takes the
    # finding's marker; a marker above the body's last line is not read.
    env, issues = github
    repo = switched(make_repo)
    repo.lecture("intermediate", "pandas_panel", EDITED)
    seed_issues(
        env,
        (PANDAS_TITLE, "older\n\n<!-- drift-key: source-removed:intermediate:pandas_panel.md -->"),
        ("drift(jax): lectures/autodiff.md removed upstream", f"older\n\n{PANDAS_MARKER}\n\nA note below it."),
        ("drift(jax): lectures/autodiff.md differs from the pool's lecture", ""),
    )

    res = run_issues(repo, env)

    assert "issues: 0 opened, 1 updated, 2 closed\n  updated #1\n  closed  #2\n  closed  #3" in res.stdout, res.stdout
    first, second, third = issues()
    assert first["title"] == PANDAS_TITLE and first["body"].endswith("\n" + PANDAS_MARKER)
    assert second["comments"] == third["comments"] == ["Resolved: the finding cleared."]


def test_two_issues_for_one_finding_keep_the_older(make_repo, github):
    # Two issues with the finding's marker (one under an older title), and a
    # third with its title and none: the oldest with the marker keeps the
    # finding, whatever order gh lists them in (newest first), and the
    # others close as duplicates, not "Resolved", since the finding persists.
    env, issues = github
    repo = switched(make_repo)
    repo.lecture("intermediate", "pandas_panel", EDITED)
    seed_issues(env, (PANDAS_TITLE, "first\n" + PANDAS_MARKER),
                ("drift(intermediate): lectures/pandas_panel.md differs from its canonical copy in programming",
                 "second, under its title before the switch\n" + PANDAS_MARKER),
                (PANDAS_TITLE, "a third, opened by hand"))

    res = run_issues(repo, env)

    assert "issues: 0 opened, 1 updated, 2 closed\n  updated #1\n  closed  #2\n  closed  #3" in res.stdout, res.stdout
    note = "Duplicate: this finding is tracked in #1. This closes the duplicate; it does not say the finding cleared."
    first, second, third = issues()
    assert first["state"] == "open" and second["comments"] == [note] and third["comments"] == [note]


def load_drift_check(repo):
    """The scratch repository's tools/drift-check, imported."""
    loader = importlib.machinery.SourceFileLoader("qe_drift_check_issues", str(repo.root / "tools" / "drift-check"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_two_findings_never_share_an_issue(make_repo, github, monkeypatch, capsys):
    # Two findings with one title (their keys differ) and one issue with
    # that title and no marker: the first keeps it, the second opens its own.
    env, issues = github
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    dc = load_drift_check(make_repo(["jax"]))
    title = "drift(jax): lectures/autodiff.md differs from the pool's lecture"
    seed_issues(env, (title, "older"))
    findings = [dc.Finding("drift", kind, "lectures/autodiff.md", "s", issue_title=title,
                           data={"series": "jax", "path": "autodiff.md"}) for kind in ("diverged", "source-removed")]

    done = dc.sync_issues(findings, {}, "test/lectures")

    assert done["updated"] == [1] and done["opened"] == ["https://github.com/test/lectures/issues/2"]
    first, second = issues()
    assert first["body"].endswith("\n<!-- drift-key: diverged:jax:autodiff.md -->")
    assert second["body"].endswith("\n<!-- drift-key: source-removed:jax:autodiff.md -->")

    # An issue whose marker a finding has is that finding's, never taken by
    # its title for another, even one met first.
    seed_issues(env, (title, "older\n<!-- drift-key: source-removed:jax:autodiff.md -->"))
    done = dc.sync_issues(findings, {}, "test/lectures")
    assert done["updated"] == [1] and done["opened"] == ["https://github.com/test/lectures/issues/2"]
    first, second = issues()
    assert first["body"].endswith("\n<!-- drift-key: source-removed:jax:autodiff.md -->")
    assert second["body"].endswith("\n<!-- drift-key: diverged:jax:autodiff.md -->")


def test_a_key_is_written_on_one_line_and_cannot_end_the_comment(make_repo, monkeypatch):
    # A path is a series' file name: its line breaks, backslashes, < and >
    # are written escaped, so the marker stays the body's one last line,
    # and it is read back as written.
    dc = load_drift_check(make_repo(["jax"]))
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    path = "a\\b<c>-->\nd\u2028e.md"
    forged = "<!-- drift-key: diverged:jax:autodiff.md -->"
    f = dc.Finding("drift", "diverged", "lectures/x.md", f"summary {forged}", detail=f"detail {forged}",
                   issue_title="t", data={"series": "jax", "path": path})
    body = dc.issue_body(f, {})
    assert body.startswith("**summary &lt;!-- drift-key: diverged:jax:autodiff.md -->**\n\n"
                           "detail &lt;!-- drift-key: diverged:jax:autodiff.md -->\n")
    assert body.count("<!-- drift-key:") == 1
    assert body.endswith("\n<!-- drift-key: diverged:jax:a\\u005cb\\u003cc\\u003e--\\u003e\\u000ad\\u2028e.md -->")
    assert dc.marker_of(body) == dc.marker_key(dc.drift_key(f))
    assert dc.marker_of(body + "\n\nmore") is None


# --------------------------------------------------------------------------- #
# O1: an excluded series keeps its lecture rows                                #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("left_out", ["intermediate", "dp", "programming"])
def test_an_excluded_series_keeps_its_lecture_rows(make_repo, left_out):
    # The review's O1 (QuantEcon/lectures#152): a refresh that leaves a
    # series out keeps that series' recorded rows on the lectures it
    # refreshes (and their pins), as a file's record keeps its item; it
    # dropped them, so an edited copy stopped being watched, unseen.
    repo = promoted(estate(make_repo))
    slug = {"intermediate": "pandas_panel", "dp": "numba", "programming": "kesten"}[left_out]
    field = {"intermediate": "sources", "dp": "superseded", "programming": "divergent"}[left_out]
    moved = "jax" if left_out == "programming" else "programming"
    if left_out == "intermediate":
        repo.lecture("intermediate", "pandas_panel", EDITED)  # diverged: a plain refresh refuses it
        repo.lecture("programming", "pandas_panel", lecture_text("Pandas panel, v2", refs=[VENN]))
    elif left_out == "dp":
        repo.lecture("programming", "numba", gpu_lecture("Numba, v2"))
    else:
        # kesten is jax's by the canonical map, over programming's different
        # copy (interim); jax edits it.
        repo.lecture("programming", "kesten", lecture_text("A different Kesten"))
        repo.write_canonical_map({"kesten": "jax"})
        assert repo.promote("kesten").returncode == 0
        repo.lecture("jax", "kesten", gpu_lecture("Kesten, v2"))
    repo.move_pin(moved)
    row = next(i for i in repo.entry(slug)[field] if i["series"] == left_out)
    pin = repo.entry(slug)["promoted_at"][left_out]

    res = repo.promote("--refresh", "--exclude", left_out)

    assert res.returncode == 0, res.stdout + res.stderr
    entry = repo.entry(slug)
    assert entry["promoted_at"][moved] == repo.pin(moved)
    assert next(i for i in entry[field] if i["series"] == left_out) == row
    assert entry.get("interim", False) is (left_out == "programming")
    assert entry["promoted_at"][left_out] == pin
    assert list(entry["promoted_at"]) == [s for s in repo.order if s in entry["promoted_at"]]
    if left_out == "intermediate":
        assert ("[diverged] lectures/pandas_panel.md: the intermediate copy lectures/pandas_panel.md no longer "
                "matches its canonical home in programming") in repo.drift_check().stdout
    else:
        assert repo.drift_check().returncode == 0, repo.drift_check().stdout


# --------------------------------------------------------------------------- #
# What the canonical map leaves interim                                        #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("case", ["diverged", "name-shared"])
def test_the_switch_says_what_stays_interim(make_repo, case):
    # The way out the pin rule's note documents, a sync/canonical.yml line
    # naming the other series: the lecture is intermediate's (`interim`) and
    # the switch drops programming's version. For `name-shared`, jax's copy,
    # programming's lecture, stays divergent, so the entry stays interim and
    # intermediate's own switch is refused (R2) until it is settled; for
    # `diverged` nothing differs any more, and the line settles nothing.
    make, slug = CASES[case]
    repo = make(make_repo)
    repo.write_canonical_map({slug: "intermediate"})
    assert repo.promote("--refresh").returncode == 0

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    if case == "name-shared":
        assert ("[autodiff] stays interim: canonical in intermediate over the differing copy of jax by "
                "sync/canonical.yml; intermediate's own switch is refused while it is, until the collision is "
                "settled upstream and the line deleted\n") in res.stdout
        assert repo.entry(slug)["interim"] is True
    else:
        assert ("[pandas_panel] is no longer interim: no differing copy is left, so the sync/canonical.yml line "
                "naming intermediate for pandas_panel settles nothing now; delete it, since intermediate's own switch "
                "is refused while it is there\n") in res.stdout
        assert "interim" not in repo.entry(slug)
    assert "stays interim" not in res.stdout or case == "name-shared"
    refused = repo.promote("--switch", "intermediate", "--dry-run")
    assert refused.returncode == 1
    assert "[sync/canonical.yml] names intermediate for " + slug in refused.stderr


# --------------------------------------------------------------------------- #
# The old path of each file row a switch removes (for the owner to confirm)   #
# --------------------------------------------------------------------------- #
def test_the_switch_keeps_each_removed_rows_old_path(make_repo):
    # A switch removes the series' rows from every file's record: its own,
    # and its watched copies'. Each leaves the path the series served the
    # file at in the record's `old_paths`, so the series' site can still
    # serve it there (QuantEcon/lectures#156 copies files to their old
    # paths). intermediate's figure of programming's pandas_panel, which
    # intermediate's site publishes as a watched copy, is the case nothing
    # else records once intermediate is cut over.
    repo = promoted(estate(make_repo))
    fig = "_static/lecture_specific/solow/fig.png"
    repo.mirror_file("intro", fig, b"intro's solow figure")
    repo.mirror_file("programming", fig, b"programming's solow figure, a different file")
    for series in ("intro", "programming"):
        repo.lecture(series, "solow", lecture_text("Solow", refs=[fig]))
    assert repo.promote("solow").returncode == 0
    gpu = "_admonition/gpu.md"
    # A path already kept (a cutover reverted by hand, say) is kept once.
    ledger = repo.ledger()
    ledger["assets"][POOL_VENN]["old_paths"] = [{"series": "programming", "path": VENN}]
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    assert repo.promote("--switch", "programming").returncode == 0

    recorded = assets(repo)
    assert recorded[POOL_VENN]["old_paths"] == [{"series": "programming", "path": VENN}]
    assert recorded["_static/names/global.png"]["old_paths"] == [
        {"series": "programming", "path": "_static/lecture_specific/names/global.png"}]
    assert recorded[SHARED_GPU]["old_paths"] == [{"series": "programming", "path": gpu}]
    assert recorded["_static/_shared/common/fig.png"]["old_paths"] == [{"series": "programming", "path": COMMON}]
    assert recorded["_static/solow/fig.png"]["old_paths"] == [{"series": "programming", "path": fig, "differs": True}]
    assert names_series(repo, "programming") == []  # a record of a path, not a row
    assert repo.drift_check().returncode == 0
    assert repo.pool_check().returncode == 0  # of the shape pool-check reads

    assert repo.promote("--switch", "intermediate").returncode == 0

    recorded = assets(repo)
    assert recorded[POOL_VENN]["old_paths"] == [
        {"series": "programming", "path": VENN}, {"series": "intermediate", "path": VENN}]
    assert recorded[POOL_VENN]["sources"] == []
    assert recorded[SHARED_GPU]["old_paths"] == [
        {"series": "programming", "path": gpu}, {"series": "intermediate", "path": gpu}]
    assert recorded[SHARED_GPU]["canonical"] == "jax"

    # The record stays with the file: through a refresh that rewrites its
    # record, and when the file becomes the pool's.
    repo.lecture("intro", "lake", lecture_text("Lake, edited", refs=[COMMON]))
    repo.move_pin("intro")
    assert repo.promote("--refresh").returncode == 0
    assert assets(repo)["_static/_shared/common/fig.png"]["old_paths"] == [{"series": "programming", "path": COMMON}]
    repo.lecture("intro", "lake", lecture_text("Lake, figure dropped"))
    repo.move_pin("intro", 3)
    assert repo.promote("--refresh").returncode == 0
    record = assets(repo)["_static/_shared/common/fig.png"]
    assert record["canonical"] == "pool"
    assert record["old_paths"] == [{"series": "programming", "path": COMMON}]
    assert repo.drift_check().returncode == 0


def test_pool_check_reads_the_shape_of_old_paths(make_repo):
    # Nothing but a site's staging reads `old_paths` (QuantEcon/lectures#156),
    # so pool-check checks its shape: what promote writes, and nothing else.
    repo = switched(make_repo)
    assert repo.pool_check().returncode == 0, repo.pool_check().stdout
    ledger = repo.ledger()
    good = {"series": "programming", "path": VENN}
    ledger["assets"][POOL_VENN]["old_paths"] = [
        "programming",
        {**good, "digest": "x"},
        {"series": "nobody", "path": VENN},
        {"series": "intermediate", "path": VENN},
        {"series": "programming", "path": "../" + VENN},
        {"series": "programming", "path": "/" + VENN},
        {"series": "programming"},
        {"series": "programming", "path": "_static\\venn.png"},
        {"series": "programming", "path": "_static/./venn.png"},
        {**good, "differs": "yes"},
        good,
        {**good, "differs": True},
        good,
    ]
    ledger["assets"][SHARED_GPU]["old_paths"] = "programming"
    ledger["assets"]["_static/names/global.png"]["old_paths"] = []
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    res = repo.pool_check()

    assert res.returncode == 1
    where = f"  [old-paths] sync/ledger.yml, lectures/{POOL_VENN}: `old_paths` item"
    problems = [line for line in res.stdout.splitlines() if line.startswith("  [old-paths]")]
    assert problems == sorted([
        f"  [old-paths] sync/ledger.yml, lectures/{SHARED_GPU}: `old_paths` is not a list of {{series, path}} items",
        "  [old-paths] sync/ledger.yml, lectures/_static/names/global.png: `old_paths` is not a list of {series, "
        "path} items",
    ] + [
        f"{where} 1 is not a mapping",
        f"{where} 2 has a field promote never writes: digest",
        f"{where} 3 names 'nobody', not a series in sync/manifest.yml",
        f"{where} 4 names intermediate, which is not cut over (only its switch writes the item)",
        f"{where} 5 has the path '../{VENN}': not relative to programming's lectures/, or leaving it",
        f"{where} 6 has the path '/{VENN}': not relative to programming's lectures/, or leaving it",
        f"{where} 7 has the path None: not relative to programming's lectures/, or leaving it",
        f"{where} 8 has the path '_static\\\\venn.png': not relative to programming's lectures/, or leaving it",
        f"{where} 9 has the path '_static/./venn.png': not relative to programming's lectures/, or leaving it",
        f"{where} 10 has `differs: 'yes'`: only `true` is written",
        f"{where} 13 repeats an earlier item",
    ], key=lambda line: line.split(": `old_paths`")[0]), res.stdout
