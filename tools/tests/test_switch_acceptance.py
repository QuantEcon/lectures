"""QuantEcon/project-monorepo#104's acceptance criteria, after the real switch.

``tools/promote --switch`` for a series that owns lectures is programming's
on 4 January 2027. Most of the issue's six criteria are tested where each
part was built (QuantEcon/lectures#146, #148, #152 and #158); the tests here
fill the gaps, each on October's fixture (``test_switch_source.estate``)
switched by the tool itself, not by ``ScratchRepo.hand_switch``:

1. The switch flips the series' lectures
   (``test_switch_frees_the_series_mirror``); the drift-check ignores the
   series' copies, with its mirror on disk and its pin moved, while other
   series' copies stay watched
   (``test_ac1_the_switched_series_copies_are_ignored_and_the_others_watched``;
   in detail, ``test_watched_copies.py``); no drift issue is closed as
   resolved while its copy differs (``test_issue_survives_a_title_change``,
   ``test_close_note_for_a_subject_no_longer_compared``, and a name collision
   across the switch below); ``--toc`` of another series meets a different
   lecture with the rule-1 error, whether the collision was there before
   the switch or added after it
   (``test_ac1_a_different_lecture_under_a_switched_name_stays_a_collision``).
2. The stanza is kept and marked (the owner's decision 1, 2026-12-04), the
   mirror deleted, and every check clean
   (``test_switch_frees_the_series_mirror``).
3. A shared file, a new lecture, an asset's regime, a figure a switched
   lecture newly uses, and a renamed or removed figure: the ``test_ac3_*``
   tests here (``test_pool_regime.py`` tests each on records written by
   ``hand_switch``, on fixtures the switch's preconditions never ran
   against); retiring a switched lecture,
   ``test_switch_after_the_switch_promote_retire_and_toc``.
4. The refusals and the listing:
   ``test_switch_refuses_an_entry_behind_its_pin``,
   ``test_switch_refuses_a_hand_edited_pool_file``,
   ``test_switch_lists_what_it_leaves_guarded`` and
   ``test_switch_lists_the_file_rows_it_drops``.
5. The decisions as the tool applies them: the mark
   (``test_switch_frees_the_series_mirror``), the window
   (``test_pin_moves_between_switch_and_merge``, ``test_cutover_pin_finding``)
   and the watched copies (``test_watched_copy_after_a_switch``).
6. The October reproductions, inverted: the tests named in the four pull
   requests' bodies, and these.
"""

import json

from conftest import lecture_text
from test_watched_copies import github, run_issues  # noqa: F401 (github is a fixture)
from test_switch_source import (
    COMMON, GPU_V1, GPU_V2, OWN, POOL_OWN, POOL_VENN, SHARED_COMMON, SHARED_GPU, VENN, assets, estate, files,
    gpu_lecture, names_series, promoted, sha256, today,
)

KALMAN = "_static/lecture_specific/kalman/k.png"
SHARED_KALMAN = "_static/_shared/kalman/k.png"


def switch(repo):
    """``tools/promote --switch programming``, as on the cutover morning,
    with every check clean before and after it."""
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stdout + res.stderr
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout + dc.stderr
    return repo


def switched(make_repo):
    """October's fixture, programming switched; programming's mirror stays
    on disk, frozen at its pin, as it does on any checkout that has it."""
    return switch(promoted(estate(make_repo)))


def pool_edit(repo, rel, old, new):
    """A pull request to a file in the pool: ``old`` becomes ``new``."""
    path = repo.pool(rel)
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


def findings(repo):
    """The drift-check's result and its findings, sorted, each as
    ``(severity, kind, subject)``."""
    res = repo.drift_check("--json", "report.json")
    found = json.loads((repo.root / "report.json").read_text(encoding="utf-8"))["findings"]
    return res, sorted((f["severity"], f["kind"], f["subject"]) for f in found)


# --------------------------------------------------------------------------- #
# Criterion 1: the drift-check ignores the switched series' copies, other     #
# series' copies stay watched (item 5), and --toc of another series meets a   #
# different lecture under a switched name with the rule-1 error               #
# --------------------------------------------------------------------------- #
def test_ac1_the_switched_series_copies_are_ignored_and_the_others_watched(make_repo):
    # After the switch the pool edits two of programming's lectures, and
    # programming's pin moves in the window before the cutover merges (C3-1):
    # its mirror, rebuilt at the new pin, holds its own edit of numba and a
    # new lecture in its toc. The drift-check reads none of programming's
    # copies (no name-shared, diverged or toc finding for programming): its
    # one programming finding is `cutover-pin`, which reads no mirror.
    # intermediate's copy of pandas_panel stays watched against the pool's
    # lecture (decision 3, "Keep watching"): unchanged while the pool moved
    # on, it is `stale-copy`.
    repo = switched(make_repo)
    pool_edit(repo, "numba.md", "# Numba", "# Numba, edited in the pool")
    pool_edit(repo, "pandas_panel.md", "# Pandas panel", "# Pandas panel, edited in the pool")
    for slug in ("numba", "pandas_panel", "autodiff", "names"):
        assert repo.entry(slug)["canonical"] == "pool"
    repo.lecture("programming", "numba", gpu_lecture("Numba, edited in programming after its cutover"))
    repo.lecture("programming", "extra", lecture_text("A lecture programming added after its cutover"))
    repo.toc("programming", ["numba", "pandas_panel", "autodiff", "names", "extra"])
    repo.move_pin("programming")

    res, found = findings(repo)

    assert res.returncode == 1, res.stdout + res.stderr
    assert found == [
        ("drift", "cutover-pin", "sync/state.yml (programming)"),
        ("info", "stale-copy", "lectures/pandas_panel.md"),
    ], res.stdout
    assert ("[stale-copy] lectures/pandas_panel.md: the intermediate copy is not the pool's lecture as it stands"
            in res.stdout)

    # Edited in intermediate on its own, the watched copy is drift.
    repo.lecture("intermediate", "pandas_panel", lecture_text("Pandas panel, edited in intermediate", refs=[VENN]))
    res, found = findings(repo)
    assert found == [
        ("drift", "cutover-pin", "sync/state.yml (programming)"),
        ("drift", "diverged", "lectures/pandas_panel.md"),
    ], res.stdout


def test_ac1_a_different_lecture_under_a_switched_name_stays_a_collision(make_repo, github):
    # C1-12, with the real switch, in both of the October review's cases:
    # jax publishes a lecture of its own under the name of programming's
    # names before the switch, and intro one under numba's after it. Each
    # `--toc` run fails it with the rule-1 error and writes nothing, and the
    # drift-check reports each as `name-shared`. The drift issue jax's
    # collision opened before the switch is retitled, never closed, while the
    # collision stands (the first criterion's "no drift issue is closed as
    # resolved while its copy still differs"); renamed upstream, each lecture
    # is promoted and the issues close as resolved.
    env, issues = github
    repo = promoted(estate(make_repo))
    repo.lecture("jax", "names", lecture_text("Names, jax's own lecture"))
    repo.toc("jax", ["kesten", "autodiff", "names"])
    assert repo.drift_check("--accept-toc", "jax").returncode == 0
    res = run_issues(repo, env)
    assert "issues: 1 opened, 0 updated, 0 closed" in res.stdout, res.stdout
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stdout + res.stderr
    repo.lecture("intro", "numba", lecture_text("Numba, intro's own lecture"))
    repo.toc("intro", ["lake", "numba"])
    assert repo.drift_check("--accept-toc", "intro").returncode == 0
    before = files(repo)

    for series, slug in (("jax", "names"), ("intro", "numba")):
        res = repo.promote("--toc", series)
        assert res.returncode == 1, res.stdout + res.stderr
        assert (f"[{slug}] FAILED: lectures/{slug}.md is canonical in the pool (switched from programming on "
                f"{today()}), and {series}'s copy of {slug}.md is a different lecture under the same name — a "
                f"same-named file must be one lecture: rename {series}'s copy upstream (with a redirect), or bring it "
                "into step with the pool's") in res.stderr
    assert files(repo) == before
    res, found = findings(repo)
    assert res.returncode == 1
    assert found == [("drift", "name-shared", "lectures/names.md"), ("drift", "name-shared", "lectures/numba.md")]
    res = run_issues(repo, env)
    assert ("issues: 1 opened, 1 updated, 0 closed\n  opened  https://github.com/test/lectures/issues/2\n"
            "  updated #1 (retitled)") in res.stdout, res.stdout
    assert [(i["number"], i["state"], i["title"]) for i in issues()] == [
        (1, "open", "drift(jax): lectures/names.md is a different lecture from the pool's"),
        (2, "open", "drift(intro): lectures/numba.md is a different lecture from the pool's"),
    ]

    for series, slug, toc in (("jax", "names", ["kesten", "autodiff"]), ("intro", "numba", ["lake"])):
        lectures = repo.root / "mirror" / series / "lectures"
        (lectures / f"{slug}.md").rename(lectures / f"{slug}_{series}.md")
        repo.toc(series, toc + [f"{slug}_{series}"])
        repo.move_pin(series)
        res = repo.promote("--toc", series)
        assert res.returncode == 0, res.stdout + res.stderr
        assert repo.entry(f"{slug}_{series}")["canonical"] == series
        assert repo.drift_check("--accept-toc", series).returncode == 0
    assert files(repo)["lectures/names.md"] == before["lectures/names.md"]
    assert files(repo)["lectures/numba.md"] == before["lectures/numba.md"]
    res = run_issues(repo, env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert [(i["state"], i["comments"]) for i in issues()] == [("closed", ["Resolved: the finding cleared."])] * 2


# --------------------------------------------------------------------------- #
# Criterion 3, after the real switch                                          #
# --------------------------------------------------------------------------- #
def test_ac3_a_guarded_shared_file_still_refreshes_when_its_bytes_change_upstream(make_repo):
    # C1-6, after the real switch. test_switch_frees_the_series_mirror
    # covers the GPU include; this adds a `_shared` figure a pool lecture
    # uses: intro redraws the figure its lake shares with names (now the
    # pool's), while intermediate and jax move the include to v2.
    # programming's v1 copy stays on disk, which the switch makes unread.
    # The refresh takes both new versions for every user, pulls no pool
    # lecture into its batch, and no record names programming.
    repo = switched(make_repo)
    pool = files(repo)
    frozen = repo.root / "mirror" / "programming" / "lectures" / "_admonition" / "gpu.md"
    assert frozen.read_text(encoding="utf-8") == GPU_V1
    for series in ("intermediate", "jax"):
        repo.mirror_file(series, "_admonition/gpu.md", GPU_V2)
        repo.move_pin(series)
    repo.mirror_file("intro", COMMON, b"a figure two series share, redrawn in intro")
    repo.move_pin("intro")
    dc = repo.drift_check()
    assert dc.returncode == 1 and "[asset-moved]" in dc.stdout, dc.stdout

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.pool(SHARED_GPU).read_text(encoding="utf-8") == GPU_V2
    assert repo.pool(SHARED_COMMON).read_bytes() == b"a figure two series share, redrawn in intro"
    for slug in ("numba", "names", "pandas_panel", "autodiff"):
        assert f"[{slug}]" not in res.stdout + res.stderr  # never pulled into the batch
        assert repo.pool(f"{slug}.md").read_bytes() == pool[f"lectures/{slug}.md"]
    assert assets(repo)[SHARED_GPU]["canonical"] == "intermediate"
    assert assets(repo)[SHARED_COMMON]["canonical"] == "intro"
    assert names_series(repo, "programming") == []
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout + dc.stderr


def test_ac3_a_new_lecture_is_promoted_beside_a_switched_lectures_file(make_repo):
    # QuantEcon/lectures#16, after the real switch: a new lecture uses a
    # file a switched lecture uses, which the switch made the pool's (the
    # same bytes, the same path upstream). It is promoted, with a copy of its
    # own; the pool's file, its record and its lecture are untouched. First
    # intermediate, whose copy of pandas_panel and its figure the pool
    # watches, so the file's record names intermediate's path (the case
    # intermediate's own venn_diag.png is on real data); then intro, which
    # no record of the file names.
    repo = switched(make_repo)
    venn, own = assets(repo)[POOL_VENN], assets(repo)[POOL_OWN]
    assert venn["canonical"] == "pool" and [i["series"] for i in venn["sources"]] == ["intermediate"]
    assert own["canonical"] == "pool" and own["sources"] == []
    pool = files(repo)
    repo.lecture("intermediate", "panel2", lecture_text("Panel 2", refs=[VENN]))
    repo.mirror_file("intro", OWN, b"names' own figure")
    repo.lecture("intro", "lake2", lecture_text("Lake 2", refs=[OWN]))

    res = repo.promote("panel2", "lake2")

    assert res.returncode == 0, res.stdout + res.stderr
    for slug, series, copy, data in (
        ("panel2", "intermediate", "_static/_shared/pandas_panel/venn_diag.png", b"venn diagram"),
        ("lake2", "intro", "_static/_shared/names/global.png", b"names' own figure"),
    ):
        assert repo.entry(slug)["assets"] == [copy]
        assert repo.pool(copy).read_bytes() == data
        assert assets(repo)[copy]["canonical"] == series
    assert assets(repo)[POOL_VENN] == venn and assets(repo)[POOL_OWN] == own
    for rel in ("pandas_panel.md", "names.md", POOL_VENN, POOL_OWN):
        assert repo.pool(rel).read_bytes() == pool[f"lectures/{rel}"]
    assert repo.drift_check().returncode == 0
    assert repo.pool_check().returncode == 0


def test_ac3_an_assets_regime_follows_its_users(make_repo):
    # C1-8, after the real switch: the shared figure stays intro's while
    # intro's lake uses it. Once lake drops it, only names (the pool's)
    # does, and the refresh makes it the pool's; intro's later redraw of
    # its copy is no longer the pool's business.
    repo = switched(make_repo)
    assert assets(repo)[SHARED_COMMON]["canonical"] == "intro"
    repo.lecture("intro", "lake", lecture_text("Lake, figure dropped"))
    repo.move_pin("intro")

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert (f"[ledger] follows the pool: {SHARED_COMMON}: now the pool's (`canonical: pool`, switched from intro): "
            "only pool lectures use it (names)") in res.stdout
    record = assets(repo)[SHARED_COMMON]
    assert record["canonical"] == "pool" and record["switched_at"]["series"] == "intro"
    assert repo.pool(SHARED_COMMON).read_bytes() == b"a figure two series share"
    assert repo.drift_check().returncode == 0
    assert "nothing to refresh" in repo.promote("--refresh").stdout
    repo.mirror_file("intro", COMMON, b"a figure two series share, redrawn in intro")
    repo.move_pin("intro", 3)
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout + dc.stderr


def test_ac3_a_figure_an_edited_switched_lecture_newly_uses_survives_its_owners_refresh(make_repo):
    # C3-2, after the real switch: intermediate's kalman and kalman2 share
    # a figure. A pull request makes autodiff (the pool's since the switch)
    # use it too. intermediate then drops it from both lectures, one night
    # at a time: the refreshes never prune it, and once only autodiff uses
    # it, it is the pool's.
    repo = estate(make_repo)
    repo.mirror_file("intermediate", KALMAN, b"kalman's figure")
    repo.lecture("intermediate", "kalman", lecture_text("Kalman", refs=[KALMAN]))
    repo.lecture("intermediate", "kalman2", lecture_text("Kalman 2", refs=[KALMAN]))
    repo.toc("intermediate", ["mccall_model", "pandas_panel", "kalman", "kalman2"])
    repo = switch(promoted(repo))
    assert assets(repo)[SHARED_KALMAN]["canonical"] == "intermediate"
    path = repo.pool("autodiff.md")
    path.write_text(path.read_text(encoding="utf-8") + f"\n![reused]({SHARED_KALMAN})\n", encoding="utf-8")
    assert repo.pool_check().returncode == 0
    dc = repo.drift_check()
    assert dc.returncode == 1 and f"[pool-record] lectures/autodiff.md: its text uses {SHARED_KALMAN}" in dc.stdout

    repo.lecture("intermediate", "kalman2", lecture_text("Kalman 2, figure dropped"))
    repo.move_pin("intermediate")
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.pool(SHARED_KALMAN).read_bytes() == b"kalman's figure"
    assert repo.entry("autodiff")["assets"] == [SHARED_KALMAN]
    assert assets(repo)[SHARED_KALMAN]["canonical"] == "intermediate"  # kalman still uses it
    assert repo.drift_check().returncode == 0

    repo.lecture("intermediate", "kalman", lecture_text("Kalman, figure dropped"))
    repo.move_pin("intermediate", 3)
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "pruned" not in res.stdout
    assert repo.pool(SHARED_KALMAN).read_bytes() == b"kalman's figure"
    record = assets(repo)[SHARED_KALMAN]
    assert record["canonical"] == "pool" and record["switched_at"]["series"] == "intermediate"
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout + dc.stderr
    assert repo.pool_check().returncode == 0


def test_ac3_a_switched_figure_is_renamed_or_removed_without_a_hand_edit(make_repo):
    # C3-3, after the real switch: pull requests rename names' own figure
    # and remove pandas_panel's from the pool. The drift-check reports the
    # records as lagging (a refresh finding, not a violation), and the
    # nightly refresh, with no pin moved, brings them into step: nobody
    # edits sync/ledger.yml by hand.
    repo = switched(make_repo)
    renamed = "_static/names/global_v2.png"
    pool_edit(repo, "names.md", POOL_OWN, renamed)
    repo.pool(POOL_OWN).rename(repo.pool(renamed))
    pool_edit(repo, "pandas_panel.md", f"![figure]({POOL_VENN})", "No figure now.")
    repo.pool(POOL_VENN).unlink()
    assert repo.pool_check().returncode == 0

    dc = repo.drift_check()
    assert dc.returncode == 1, dc.stdout + dc.stderr  # refresh findings
    assert "VIOLATIONS" not in dc.stdout
    assert "REFRESH (RECORDS) — the ledger lags the pool" in dc.stdout
    assert f"[pool-record] lectures/names.md: its text uses {renamed}" in dc.stdout

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert "pool records followed" in res.stdout
    assert repo.entry("names")["assets"] == sorted([renamed, SHARED_COMMON])
    assert repo.entry("pandas_panel")["assets"] == []
    recorded = assets(repo)
    assert POOL_OWN not in recorded and POOL_VENN not in recorded
    assert recorded[renamed]["canonical"] == "pool" and recorded[renamed]["added_at"]["date"] == today()
    assert recorded[renamed]["digest"] == sha256(b"names' own figure")
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout + dc.stderr
    assert "nothing to refresh" in repo.promote("--refresh").stdout
