"""The pool regime (QuantEcon/project-monorepo#104, the second pull request).

A lecture or file whose record says ``canonical: pool`` is the pool's own:
people edit it by pull request, and promote never writes its text or its
bytes. Its records follow the pool (the nightly refresh keeps them current),
its references are read from its text wherever a file's users are counted,
and no check compares it with a series. The records here are made by
``ScratchRepo.hand_switch``, as ``tools/promote --switch`` writes them for a
series that owns lectures (``test_switch_source.py`` holds the two equal).
"""

import hashlib
import shutil

import yaml

from conftest import lecture_text

GPU_V1 = "```{admonition} GPU\nThis lecture runs on a GPU (v1).\n```\n"
GPU_V2 = "```{admonition} GPU\nThis lecture runs on a GPU (v2, a coordinated edit).\n```\n"
GPU = "_static/_shared/_admonition/gpu.md"
COMMON = "_static/lecture_specific/common/fig.png"
SHARED_COMMON = "_static/_shared/common/fig.png"
KALMAN = "_static/lecture_specific/kalman/k.png"
SHARED_KALMAN = "_static/_shared/kalman/k.png"


def gpu_lecture(title):
    return lecture_text(title) + "\n```{include} _admonition/gpu.md\n```\n"


def pool_edit(repo, slug, old, new):
    """A pull request to a pool lecture: ``old`` becomes ``new`` in its text."""
    path = repo.pool(f"{slug}.md")
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


def append(repo, slug, line):
    path = repo.pool(f"{slug}.md")
    path.write_text(path.read_text(encoding="utf-8") + "\n" + line + "\n", encoding="utf-8")


def site_toc(repo, key, slugs):
    path = repo.root / "sites" / key / "_toc.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("format: jb-book\nroot: intro\nchapters:\n" + "".join(f"- file: {s}\n" for s in slugs), encoding="utf-8")


def assets(repo):
    return repo.ledger().get("assets") or {}


def names_series(repo, series):
    """Every ledger row that names ``series`` (a cut-over series has none)."""
    found = []
    for key, entry in repo.ledger().items():
        if key == "assets":
            for dest, meta in entry.items():
                found += [dest for i in meta.get("sources") or [] if i.get("series") == series]
                found += [dest] if meta.get("canonical") == series else []
            continue
        for field in ("sources", "divergent", "superseded"):
            found += [key for i in entry.get(field) or [] if i.get("series") == series]
        found += [key for s in entry.get("promoted_at") or {} if s == series]
    return found


def two_series(make_repo):
    """mccall, canonical in intermediate with its own figure; lake in intro."""
    repo = make_repo(["intro", "intermediate"])
    repo.mirror_file("intermediate", "_static/lecture_specific/mccall/fig.png", b"figure v1")
    repo.lecture("intermediate", "mccall", lecture_text("McCall", refs=["_static/lecture_specific/mccall/fig.png"]))
    repo.lecture("intro", "lake", lecture_text("Lake"))
    assert repo.promote("mccall", "lake").returncode == 0
    return repo


def shared_figure(make_repo):
    """lake (intro) and mccall (intermediate) share one figure."""
    repo = make_repo(["intro", "intermediate"])
    for s in repo.order:
        repo.mirror_file(s, COMMON, b"figure v1")
    repo.lecture("intro", "lake", lecture_text("Lake", refs=[COMMON]))
    repo.lecture("intermediate", "mccall", lecture_text("McCall", refs=[COMMON]))
    assert repo.promote("lake", "mccall").returncode == 0
    assert repo.entry("lake")["assets"] == repo.entry("mccall")["assets"] == [SHARED_COMMON]
    return repo


# --------------------------------------------------------------------------- #
# Refresh, named promotion, --toc                                              #
# --------------------------------------------------------------------------- #
def test_refresh_never_touches_a_pool_entry(make_repo):
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    append(repo, "mccall", "A fix made in the pool.")
    edited = repo.pool("mccall.md").read_bytes()
    shutil.rmtree(repo.root / "mirror" / "intermediate")  # nothing needs a cut-over series' mirror
    before = repo.ledger_path.read_bytes()

    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert "nothing to refresh" in res.stdout
    assert repo.ledger_path.read_bytes() == before

    repo.lecture("intro", "lake", lecture_text("Lake, edited"))
    repo.move_pin("intro")
    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stderr
    assert "summary [refresh]: 1 promoted, 0 unchanged, 0 skipped, 0 failed" in res.stdout
    assert "mccall" not in res.stdout + res.stderr  # never a target, a skip or a failure
    assert repo.pool("mccall.md").read_bytes() == edited
    assert repo.entry("mccall")["canonical"] == "pool"
    assert repo.drift_check().returncode == 0


def test_named_promotion_refuses_a_pool_entry(make_repo):
    repo = two_series(make_repo)
    repo.hand_switch("intermediate", date="2026-12-10")
    append(repo, "mccall", "A fix made in the pool.")
    edited = repo.pool("mccall.md").read_bytes()
    before = repo.ledger_path.read_bytes()
    # A series that is still synced holds a copy under the name, too.
    repo.lecture("intro", "mccall", lecture_text("McCall"))

    res = repo.promote("mccall")

    assert res.returncode == 1
    assert ("[mccall] FAILED: lectures/mccall.md is canonical in the pool (switched from intermediate on "
            "2026-12-10): promotion would overwrite it") in res.stderr
    assert repo.pool("mccall.md").read_bytes() == edited
    assert repo.ledger_path.read_bytes() == before


def test_toc_meets_a_switched_name(make_repo):
    repo = make_repo(["intermediate", "jax", "dp"], consumers=["dp"])
    repo.lecture("intermediate", "mccall", lecture_text("McCall"))
    repo.lecture("intermediate", "lake", lecture_text("Lake"))
    repo.lecture("jax", "mccall", lecture_text("McCall"))
    repo.lecture("jax", "kesten", lecture_text("Kesten"))
    assert repo.promote("mccall", "lake", "kesten").returncode == 0
    assert [s["series"] for s in repo.entry("mccall")["sources"]] == ["intermediate", "jax"]
    repo.hand_switch("intermediate")
    append(repo, "mccall", "A fix made in the pool.")
    edited = repo.pool("mccall.md").read_bytes()

    # jax's copy is recorded as a watched copy of the pool lecture.
    repo.toc("jax", ["mccall", "kesten"])
    res = repo.promote("--toc", "jax")
    assert res.returncode == 0, res.stderr
    assert "[mccall] SKIP: canonical in the pool (switched from intermediate on 2026-12-10); jax's copy is recorded as a watched copy" in res.stdout

    # A different lecture under the name, no record naming it, is the
    # same-name collision (C1-12); nothing is written.
    append(repo, "lake", "A fix made in the pool.")
    repo.lecture("jax", "lake", lecture_text("A different lake, in JAX"))
    repo.toc("jax", ["mccall", "lake", "kesten"])
    before = repo.ledger_path.read_bytes()
    res = repo.promote("--toc", "jax")
    assert res.returncode == 1
    assert ("[lake] FAILED: lectures/lake.md is canonical in the pool (switched from intermediate on 2026-12-10), "
            "and jax's copy of lake.md is a different lecture under the same name") in res.stderr
    assert repo.entry("lake")["canonical"] == "pool"
    assert repo.pool("mccall.md").read_bytes() == edited

    # A copy no record names that is the same lecture (the text the pool
    # was made from, though the pool has moved on) is skipped, never
    # promoted over the pool, and recorded as a watched copy: its digest,
    # the pool's then, and jax's pin (QuantEcon/project-monorepo#104, D3).
    repo.lecture("jax", "lake", lecture_text("Lake"))
    res = repo.promote("--toc", "jax", "--dry-run")
    assert "[lake] watched: jax's copy would be recorded, and compared with the pool's lecture from now on" in res.stdout
    assert repo.ledger_path.read_bytes() == before
    res = repo.promote("--toc", "jax")
    assert res.returncode == 0, res.stderr
    assert "[lake] SKIP: canonical in the pool (switched from intermediate on 2026-12-10), and jax's copy is the same lecture" in res.stdout
    assert "[lake] watched: jax's copy is recorded, and compared with the pool's lecture from now on" in res.stdout
    entry = repo.entry("lake")
    assert entry["sources"] == [{
        "series": "jax", "path": "lake.md",
        "digest": hashlib.sha256(lecture_text("Lake").encode()).hexdigest(),
        "pool": hashlib.sha256(repo.pool("lake.md").read_bytes()).hexdigest(),
    }]
    assert entry["promoted_at"] == {"jax": repo.pin("jax")}
    assert repo.pool("lake.md").read_text(encoding="utf-8").endswith("A fix made in the pool.\n")
    assert repo.drift_check().returncode == 0

    # Recorded, it is skipped as watched; edited to a different lecture
    # since, it is the drift-check's `diverged`, never promoted over the pool.
    repo.lecture("jax", "lake", lecture_text("A different lake, in JAX"))
    res = repo.promote("--toc", "jax")
    assert res.returncode == 0, res.stderr
    assert "[lake] SKIP: canonical in the pool (switched from intermediate on 2026-12-10); jax's copy is recorded as a watched copy" in res.stdout
    dc = repo.drift_check()
    assert dc.returncode == 1
    assert "[diverged] lectures/lake.md: the jax copy lectures/lake.md no longer matches the pool's lecture" in dc.stdout

    # A consumer's toc republishes the pool's lecture.
    repo.lecture("dp", "mccall", lecture_text("McCall"))
    repo.toc("dp", ["mccall"])
    res = repo.promote("--toc", "dp")
    assert res.returncode == 0, res.stderr
    assert "[mccall] SKIP: canonical in the pool (switched from intermediate on 2026-12-10): dp republishes the pool's lecture" in res.stdout
    assert repo.pool("mccall.md").read_bytes() == edited



def test_toc_knows_the_same_lecture_by_its_rewrites_or_its_normalised_text(make_repo):
    # The design's rule for `--toc` of a series that owns lectures, with
    # neither of the switched copy's digests to go by: jax's copy is the same
    # lecture as the pool's once the entry's recorded rewrites are applied
    # (mccall: a pool fix jax made too; its figure, shared with lake, is in
    # _shared/, where normalising jax's reference would not put it), or once
    # its asset references are normalised to pool paths (kesten: jax spells
    # the figure's path from the root, which no recorded rewrite matches).
    MCCALL = "_static/lecture_specific/mccall/fig.png"
    KESTEN = "_static/lecture_specific/kesten/k.png"
    repo = make_repo(["intermediate", "jax"])
    for s in repo.order:
        repo.mirror_file(s, MCCALL, b"mccall fig")
        repo.mirror_file(s, KESTEN, b"kesten fig")
    repo.lecture("intermediate", "mccall", lecture_text("McCall", refs=[MCCALL]))
    repo.lecture("intermediate", "lake", lecture_text("Lake", refs=[MCCALL]))
    repo.lecture("intermediate", "kesten", lecture_text("Kesten", refs=[KESTEN]))
    assert repo.promote("mccall", "lake", "kesten").returncode == 0
    assert repo.entry("mccall")["assets"] == ["_static/_shared/mccall/fig.png"]
    repo.hand_switch("intermediate")
    append(repo, "mccall", "A fix made in the pool.")
    repo.lecture("jax", "mccall", lecture_text("McCall", refs=[MCCALL]) + "\nA fix made in the pool.\n")
    repo.lecture("jax", "kesten", lecture_text("Kesten", refs=["/" + KESTEN]))
    pool = {slug: repo.pool(f"{slug}.md").read_bytes() for slug in ("mccall", "kesten")}
    repo.toc("jax", ["mccall", "kesten"])

    res = repo.promote("--toc", "jax")

    assert res.returncode == 0, res.stderr
    for slug in ("mccall", "kesten"):
        assert (f"[{slug}] SKIP: canonical in the pool (switched from intermediate on 2026-12-10), and jax's copy is "
                "the same lecture") in res.stdout
        assert repo.pool(f"{slug}.md").read_bytes() == pool[slug]

# --------------------------------------------------------------------------- #
# Shared files with a pool user                                                #
# --------------------------------------------------------------------------- #
def test_shared_file_moves_on_with_a_pool_user(make_repo):
    # C1-6: gpu.md is shared by three series' lectures; intermediate cuts
    # over, its copy frozen at v1; the other two make a coordinated edit.
    repo = make_repo(["intro", "programming", "intermediate", "jax"])
    for s in ("programming", "intermediate", "jax"):
        repo.mirror_file(s, "_admonition/gpu.md", GPU_V1)
    repo.lecture("programming", "numba", gpu_lecture("Numba"))
    repo.lecture("intermediate", "mccall_model", gpu_lecture("McCall"))
    repo.lecture("jax", "kesten", gpu_lecture("Kesten"))
    assert repo.promote("numba", "mccall_model", "kesten").returncode == 0
    repo.hand_switch("intermediate")
    for s in ("programming", "jax"):
        repo.mirror_file(s, "_admonition/gpu.md", GPU_V2)
        repo.move_pin(s)

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stderr
    assert "mccall_model" not in res.stdout + res.stderr  # never pulled into the batch
    assert repo.pool(GPU).read_text(encoding="utf-8") == GPU_V2  # the pool lecture sees v2
    assert repo.entry("mccall_model")["canonical"] == "pool"
    assert names_series(repo, "intermediate") == []
    assert assets(repo)[GPU]["canonical"] == "programming"
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout + dc.stderr


def test_pool_reference_survives_its_owners_refresh(make_repo):
    # C3-2: a pool lecture starts to use a shared figure; the lectures from
    # the series that use it drop it one by one.
    repo = make_repo(["intro", "intermediate"])
    repo.mirror_file("intermediate", KALMAN, b"kalman fig")
    repo.lecture("intermediate", "kalman", lecture_text("Kalman", refs=[KALMAN]))
    repo.lecture("intermediate", "kalman2", lecture_text("Kalman 2", refs=[KALMAN]))
    repo.lecture("intro", "lake", lecture_text("Lake"))
    assert repo.promote("kalman", "kalman2", "lake").returncode == 0
    repo.hand_switch("intro")
    append(repo, "lake", f"![reused]({SHARED_KALMAN})")
    assert repo.pool_check().returncode == 0
    dc = repo.drift_check()
    assert dc.returncode == 1 and "[pool-record] lectures/lake.md: its text uses _static/_shared/kalman/k.png" in dc.stdout

    repo.lecture("intermediate", "kalman2", lecture_text("Kalman 2, figure dropped"))
    repo.move_pin("intermediate")
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert repo.pool(SHARED_KALMAN).read_bytes() == b"kalman fig"
    assert repo.entry("lake")["assets"] == [SHARED_KALMAN]
    assert assets(repo)[SHARED_KALMAN]["canonical"] == "intermediate"  # kalman still uses it
    assert repo.drift_check().returncode == 0

    repo.lecture("intermediate", "kalman", lecture_text("Kalman, figure dropped"))
    repo.move_pin("intermediate", 3)
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert "pruned" not in res.stdout
    assert repo.pool(SHARED_KALMAN).read_bytes() == b"kalman fig"
    record = assets(repo)[SHARED_KALMAN]
    assert record["canonical"] == "pool"
    assert record["switched_at"]["series"] == "intermediate"  # intermediate is not cut over
    dc = repo.drift_check()
    assert dc.returncode == 0, dc.stdout
    assert repo.pool_check().returncode == 0
    assert "nothing to refresh" in repo.promote("--refresh").stdout


def test_a_refresh_never_moves_a_file_a_pool_lecture_uses(make_repo):
    # The slug-folder variant of C3-2: a pool lecture uses mccall's own
    # figure (pool-check's asset-owner rule asks it to take a copy); a
    # second lecture would move that figure to _shared/.
    repo = two_series(make_repo)
    repo.hand_switch("intro")
    append(repo, "lake", "![reused](_static/mccall/fig.png)")
    pc = repo.pool_check()
    assert pc.returncode == 1
    assert ("[asset-owner] lectures/lake.md uses _static/mccall/fig.png, which belongs to lectures/mccall.md: "
            "lake is a pool lecture, so copy the file to _static/lake/ and point lectures/lake.md at the copy") in pc.stdout
    before = repo.ledger_path.read_bytes()

    repo.lecture("intermediate", "mccall2", lecture_text("McCall 2", refs=["_static/lecture_specific/mccall/fig.png"]))
    res = repo.promote("mccall2")

    assert res.returncode == 1
    assert ("[mccall2] FAILED: asset _static/lecture_specific/mccall/fig.png is recorded at _static/mccall/fig.png but "
            "now maps to _static/_shared/mccall/fig.png, and the pool lecture lake uses it at _static/mccall/fig.png: "
            "promote never moves a file a pool lecture uses") in res.stderr
    assert repo.ledger_path.read_bytes() == before
    assert repo.pool("_static/mccall/fig.png").is_file()


def test_a_pool_lecture_keeps_a_file_it_shares_in_shared(make_repo):
    # A pool user counts towards whether a file is shared: the lecture from
    # a series that also uses it refreshes, and the file stays where both
    # use it, at its new version.
    FIG = "_static/fig.png"
    repo = make_repo(["intro", "intermediate"])
    for s in repo.order:
        repo.mirror_file(s, FIG, b"v1")
    repo.lecture("intro", "aaa", lecture_text("A", refs=[FIG]))
    repo.lecture("intermediate", "bbb", lecture_text("B", refs=[FIG]))
    assert repo.promote("aaa", "bbb").returncode == 0
    repo.hand_switch("intermediate")
    repo.mirror_file("intro", FIG, b"v2")
    repo.lecture("intro", "aaa", lecture_text("A, edited", refs=[FIG]))
    repo.move_pin("intro")

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stderr
    assert repo.entry("aaa")["assets"] == repo.entry("bbb")["assets"] == ["_static/_shared/fig.png"]
    assert repo.pool("_static/_shared/fig.png").read_bytes() == b"v2"
    assert not repo.pool("_static/aaa").exists()
    assert repo.drift_check().returncode == 0


# --------------------------------------------------------------------------- #
# The regime follows the users; a pool-owned file is invisible to the lookup   #
# --------------------------------------------------------------------------- #
def test_asset_regime_follows_its_users(make_repo):
    # C1-8 (b): the last lecture from a series that uses a shared figure
    # drops it, and only a pool lecture is left.
    repo = shared_figure(make_repo)
    repo.hand_switch("intermediate")
    assert assets(repo)[SHARED_COMMON]["canonical"] == "intro"  # lake still uses it
    repo.lecture("intro", "lake", lecture_text("Lake, figure dropped"))
    repo.move_pin("intro")

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stderr
    assert ("[ledger] follows the pool: _static/_shared/common/fig.png: now the pool's (`canonical: pool`, switched "
            "from intro): only pool lectures use it (mccall)") in res.stdout
    record = assets(repo)[SHARED_COMMON]
    assert record["canonical"] == "pool" and record["switched_at"]["series"] == "intro"
    assert repo.pool(SHARED_COMMON).read_bytes() == b"figure v1"
    assert repo.drift_check().returncode == 0
    # The second night: nothing to do, and nothing left for the drift-check.
    assert "nothing to refresh" in repo.promote("--refresh").stdout
    # intro's copy is no longer the pool's business.
    repo.mirror_file("intro", COMMON, b"figure v2")
    repo.move_pin("intro", 3)
    assert repo.drift_check().returncode == 0



def test_a_file_the_pool_takes_keeps_only_its_watched_copies(make_repo):
    # The refresh, not the switch, makes the file the pool's: of the series'
    # copies its record lists, it keeps only those of series that hold a
    # watched copy of a lecture that uses it (jax, through mccall), not the
    # copy of the series whose lecture let it go (intro).
    repo = make_repo(["intro", "intermediate", "jax"])
    for s in repo.order:
        repo.mirror_file(s, COMMON, b"figure v1")
    repo.lecture("intro", "lake", lecture_text("Lake", refs=[COMMON]))
    for s in ("intermediate", "jax"):
        repo.lecture(s, "mccall", lecture_text("McCall", refs=[COMMON]))
    assert repo.promote("lake", "mccall").returncode == 0
    assert [i["series"] for i in assets(repo)[SHARED_COMMON]["sources"]] == ["intro", "intermediate", "jax"]
    repo.hand_switch("intermediate")
    assert [i["series"] for i in repo.entry("mccall")["sources"]] == ["jax"]
    assert assets(repo)[SHARED_COMMON]["canonical"] == "intro"  # lake still uses it
    repo.lecture("intro", "lake", lecture_text("Lake, figure dropped"))
    repo.move_pin("intro")

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stderr
    record = assets(repo)[SHARED_COMMON]
    assert record["canonical"] == "pool" and record["switched_at"]["series"] == "intro"
    assert [i["series"] for i in record["sources"]] == ["jax"]
    assert repo.drift_check().returncode == 0

def test_a_guarded_record_with_only_pool_users_is_a_refresh_finding(make_repo):
    # C1-8 (b), in a ledger written before the regime followed its users: a
    # record left guarded while only pool lectures use it is a refresh
    # finding, and the refresh, with no pin moved, clears it.
    repo = shared_figure(make_repo)
    repo.hand_switch("intermediate")
    guarded = assets(repo)[SHARED_COMMON]
    repo.lecture("intro", "lake", lecture_text("Lake, figure dropped"))
    repo.move_pin("intro")
    assert repo.promote("lake").returncode == 0
    assert assets(repo)[SHARED_COMMON]["canonical"] == "pool"
    ledger = repo.ledger()
    ledger["assets"][SHARED_COMMON] = guarded
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    dc = repo.drift_check()
    assert dc.returncode == 1, dc.stdout
    assert ("[pool-record] lectures/_static/_shared/common/fig.png: only pool lectures use it now (mccall), so it is "
            "the pool's") in dc.stdout
    assert "[asset-record]" not in dc.stdout
    dry = repo.promote("--refresh", "--dry-run")
    assert "[ledger] would follow the pool: _static/_shared/common/fig.png: now the pool's" in dry.stdout
    assert assets(repo)[SHARED_COMMON]["canonical"] == "intro"  # a dry run writes nothing
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert assets(repo)[SHARED_COMMON]["canonical"] == "pool"
    assert repo.drift_check().returncode == 0


def test_new_lecture_beside_a_pool_owned_file(make_repo):
    # QuantEcon/lectures#16: mccall's own figure is the pool's; a new lecture
    # from a series brings the same bytes under the same name.
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    assert assets(repo)["_static/mccall/fig.png"]["canonical"] == "pool"
    repo.mirror_file("intro", "_static/lecture_specific/mccall/fig.png", b"figure v1")
    repo.lecture("intro", "lake2", lecture_text("Lake 2", refs=["_static/lecture_specific/mccall/fig.png"]))

    res = repo.promote("lake2")

    assert res.returncode == 0, res.stderr
    assert repo.entry("lake2")["assets"] == ["_static/_shared/mccall/fig.png"]  # its own copy
    assert repo.entry("mccall")["assets"] == ["_static/mccall/fig.png"]
    record = assets(repo)["_static/mccall/fig.png"]
    assert record["canonical"] == "pool" and record["switched_at"]["series"] == "intermediate"
    assert assets(repo)["_static/_shared/mccall/fig.png"]["canonical"] == "intro"
    assert repo.drift_check().returncode == 0
    assert repo.pool_check().returncode == 0


def test_a_watched_copy_series_never_joins_a_pool_owned_file(make_repo):
    # programming's pandas_panel, with intermediate's identical copy watched,
    # and its own figure: the pool's after programming's cutover, with
    # intermediate's copy of it watched too. The pool redraws the figure; a
    # new lecture from intermediate under the same path gets its own copy,
    # and is never counted with, moved with or checked against the pool's.
    VENN = "_static/lecture_specific/pandas_panel/venn_diag.png"
    repo = make_repo(["programming", "intermediate"])
    for s in repo.order:
        repo.mirror_file(s, VENN, b"venn v1")
        repo.lecture(s, "pandas_panel", lecture_text("Pandas panel", refs=[VENN]))
    assert repo.promote("pandas_panel").returncode == 0
    repo.hand_switch("programming")
    record = assets(repo)["_static/pandas_panel/venn_diag.png"]
    assert record["canonical"] == "pool" and [i["series"] for i in record["sources"]] == ["intermediate"]
    repo.pool("_static/pandas_panel/venn_diag.png").write_bytes(b"venn, redrawn in the pool")
    repo.lecture("intermediate", "pandas_more", lecture_text("More pandas", refs=[VENN]))

    res = repo.promote("pandas_more")

    assert res.returncode == 0, res.stderr
    assert repo.entry("pandas_more")["assets"] == ["_static/_shared/pandas_panel/venn_diag.png"]
    assert repo.pool("_static/_shared/pandas_panel/venn_diag.png").read_bytes() == b"venn v1"
    assert repo.pool("_static/pandas_panel/venn_diag.png").read_bytes() == b"venn, redrawn in the pool"
    assert assets(repo)["_static/pandas_panel/venn_diag.png"] == record
    assert repo.drift_check().returncode == 0


def test_a_guarded_lecture_never_takes_a_pool_owned_path(make_repo):
    # C1-8 (a): a shared figure is the pool's once both its lectures are; a
    # lecture from a series whose copy maps to that path is refused.
    repo = make_repo(["intro", "intermediate"])
    for s in repo.order:
        repo.mirror_file(s, KALMAN, b"kalman fig")
    repo.lecture("intermediate", "kalman", lecture_text("Kalman", refs=[KALMAN]))
    repo.lecture("intermediate", "kalman2", lecture_text("Kalman 2", refs=[KALMAN]))
    assert repo.promote("kalman", "kalman2").returncode == 0
    repo.hand_switch("intermediate")
    assert assets(repo)[SHARED_KALMAN]["canonical"] == "pool"
    before = repo.ledger_path.read_bytes()
    repo.lecture("intro", "lake", lecture_text("Lake", refs=[KALMAN]))

    res = repo.promote("lake")

    assert res.returncode == 1
    assert ("[lake] FAILED: asset _static/lecture_specific/kalman/k.png maps to _static/_shared/kalman/k.png, a file "
            "the pool owns (used by kalman, kalman2): a lecture from a series never shares or replaces a file the "
            "pool owns — rename it upstream") in res.stderr
    assert repo.ledger_path.read_bytes() == before



def test_a_file_the_pool_adds_is_the_pools_before_its_record_says_so(make_repo):
    # A pull request gives the pool lecture mccall a figure in _shared/; the
    # refresh records it (`added_at`) only when it next writes the ledger.
    # Until then it is the pool's all the same: a lecture from a series that
    # brings the same bytes under a path that maps to it is refused, never
    # recorded as that series' file and later overwritten by its edits.
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    repo.pool(SHARED_KALMAN).parent.mkdir(parents=True)
    repo.pool(SHARED_KALMAN).write_bytes(b"kalman fig")
    append(repo, "mccall", f"![kalman]({SHARED_KALMAN})")
    assert SHARED_KALMAN not in assets(repo)
    before = repo.ledger_path.read_bytes()
    repo.mirror_file("intro", KALMAN, b"kalman fig")
    repo.lecture("intro", "filter", lecture_text("Filter", refs=[KALMAN]))

    res = repo.promote("filter")

    assert res.returncode == 1
    assert ("[filter] FAILED: asset _static/lecture_specific/kalman/k.png maps to _static/_shared/kalman/k.png, a file "
            "the pool owns (used by mccall): a lecture from a series never shares or replaces a file the pool owns "
            "— rename it upstream") in res.stderr
    assert repo.ledger_path.read_bytes() == before
    assert repo.pool(SHARED_KALMAN).read_bytes() == b"kalman fig"

# --------------------------------------------------------------------------- #
# Records follow the pool                                                      #
# --------------------------------------------------------------------------- #
def test_rename_a_pool_figure(make_repo):
    # C3-3: a pull request renames a switched lecture's figure, and its
    # reference, in the pool.
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    pool_edit(repo, "mccall", "_static/mccall/fig.png", "_static/mccall/fig2.png")
    repo.pool("_static/mccall/fig.png").rename(repo.pool("_static/mccall/fig2.png"))
    assert repo.pool_check().returncode == 0

    dc = repo.drift_check()
    assert dc.returncode == 1, dc.stdout + dc.stderr  # refresh findings, not violations
    assert "VIOLATIONS" not in dc.stdout
    assert "[pool-record] lectures/mccall.md: its text uses _static/mccall/fig2.png" in dc.stdout
    assert "[pool-record] lectures/_static/mccall/fig.png: the pool's file is gone and no lecture uses it" in dc.stdout
    assert "REFRESH (RECORDS) — the ledger lags the pool" in dc.stdout
    assert "the canonical copy moved" not in dc.stdout  # no series moved

    before = repo.ledger_path.read_bytes()
    dry = repo.promote("--refresh", "--dry-run")
    assert dry.returncode == 0 and "would follow the pool" in dry.stdout
    assert repo.ledger_path.read_bytes() == before

    res = repo.promote("--refresh")  # no pin moved: a record-only refresh

    assert res.returncode == 0, res.stderr
    assert "3 pool records followed" in res.stdout
    assert repo.entry("mccall")["assets"] == ["_static/mccall/fig2.png"]
    assert "_static/mccall/fig.png" not in assets(repo)
    assert assets(repo)["_static/mccall/fig2.png"]["canonical"] == "pool"
    assert assets(repo)["_static/mccall/fig2.png"]["added_at"]["date"]
    assert repo.drift_check().returncode == 0
    assert "nothing to refresh" in repo.promote("--refresh").stdout


def new_pool_lecture(make_repo):
    """A lecture written in the pool, with a figure, after intermediate's
    cutover; intermediate's site lists mccall."""
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    repo.pool("_static/search").mkdir(parents=True)
    repo.pool("_static/search/f.png").write_bytes(b"a new figure")
    repo.pool("search.md").write_text(lecture_text("Job search", refs=["_static/search/f.png"]), encoding="utf-8")
    site_toc(repo, "intermediate", ["mccall"])
    return repo


def test_unrecorded_pool_lecture(make_repo):
    # N6: a lecture in the pool with no ledger entry, that no cut-over
    # series' site lists, is in no record: on main no check saw it.
    # A site of a series that has not cut over (intro) lists what that
    # series publishes, and records nothing in the pool.
    repo = new_pool_lecture(make_repo)
    site_toc(repo, "intro", ["lake", "search"])

    dc = repo.drift_check()

    assert dc.returncode == 2
    assert "[pool-unrecorded] lectures/search.md has no ledger entry, and no cut-over series' site lists it" in dc.stdout
    assert "nothing to refresh" in repo.promote("--refresh").stdout
    assert "lectures/search.md" not in repo.ledger()


def test_add_a_pool_lecture(make_repo):
    # C3-3: a lecture written in the pool after its series' cutover, listed
    # by that series' site, is recorded by the refresh.
    repo = new_pool_lecture(make_repo)
    site_toc(repo, "intermediate", ["mccall", "search"])
    dc = repo.drift_check()
    assert dc.returncode == 1, dc.stdout
    assert "[pool-unrecorded] lectures/search.md has no ledger entry, and sites/intermediate/_toc.yml lists it" in dc.stdout
    assert "REFRESH (RECORDS) — the ledger lags the pool" in dc.stdout and "the canonical copy moved" not in dc.stdout
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    entry = repo.entry("search")
    assert entry["canonical"] == "pool" and entry["added_at"]["date"] and "switched_at" not in entry
    assert entry["assets"] == ["_static/search/f.png"]
    assert assets(repo)["_static/search/f.png"]["canonical"] == "pool"
    assert repo.drift_check().returncode == 0
    res = repo.promote("search")
    assert res.returncode == 1 and "canonical in the pool (added on " in res.stderr



def test_a_lecture_written_in_the_pool_takes_a_copy_of_a_file_it_shares(make_repo):
    # pool-check's asset-owner remedy for a lecture the pool owns holds for
    # one with no ledger entry yet: promote never moves a file it uses.
    repo = new_pool_lecture(make_repo)
    repo.pool("search.md").write_text(lecture_text("Job search", refs=["_static/mccall/fig.png"]), encoding="utf-8")

    pc = repo.pool_check()

    assert pc.returncode == 1
    assert ("[asset-owner] lectures/search.md uses _static/mccall/fig.png, which belongs to lectures/mccall.md: "
            "search is a pool lecture, so copy the file to _static/search/ and point lectures/search.md at the "
            "copy") in pc.stdout


def test_the_bibliography_and_the_shared_index_are_no_pool_lectures_assets(make_repo):
    # bib-merge owns the merged bibliography and assets-report the _shared
    # index: a pool lecture that refers to either does not use it as an asset.
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    repo.pool("_static/quant-econ.bib").write_text("@article{a, title={A}}\n", encoding="utf-8")
    repo.pool("_static/_shared").mkdir(parents=True)
    repo.pool("_static/_shared/README.md").write_text("# Shared files\n", encoding="utf-8")
    append(repo, "mccall", "```{bibliography} _static/quant-econ.bib\n```")
    append(repo, "mccall", "See {download}`the shared files <_static/_shared/README.md>`.")
    before = repo.ledger_path.read_bytes()

    assert repo.drift_check().returncode == 0
    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stderr
    assert "nothing to refresh" in res.stdout
    assert repo.ledger_path.read_bytes() == before
    assert repo.entry("mccall")["assets"] == ["_static/mccall/fig.png"]


def test_a_site_page_in_the_pool_is_never_recorded(make_repo):
    # A site's toc lists its own pages (its root, `intro`, among them), which
    # are never pool content: one in lectures/ is a violation, which the
    # refresh never clears, not a record for it to write.
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    site_toc(repo, "intermediate", ["mccall"])
    repo.pool("intro.md").write_text(lecture_text("Intermediate"), encoding="utf-8")

    dc = repo.drift_check()

    assert dc.returncode == 2
    assert ("[pool-unrecorded] lectures/intro.md is a site page (per-series boilerplate): a sites/<key>/ page, never "
            "pool content") in dc.stdout
    assert "the refresh records it" not in dc.stdout
    res = repo.promote("--refresh")
    assert res.returncode == 0 and "nothing to refresh" in res.stdout
    assert "lectures/intro.md" not in repo.ledger()

def test_a_site_toc_is_read_only_when_a_pool_lecture_needs_it(make_repo):
    # Promote reads a site's toc to record or retire a pool lecture, and for
    # nothing else: one it cannot parse never stops a refresh that has no
    # use for it, while the drift-check that needs one says so, as an error.
    repo = new_pool_lecture(make_repo)
    (repo.root / "sites" / "intermediate" / "_toc.yml").write_text("chapters: [unparseable\n", encoding="utf-8")
    repo.pool("search.md").unlink()

    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert "nothing to refresh" in res.stdout
    assert repo.drift_check().returncode == 0

    repo.pool("search.md").write_text(lecture_text("Job search"), encoding="utf-8")
    res = repo.promote("--refresh")
    assert res.returncode == 1 and "could not parse" in res.stderr
    dc = repo.drift_check()
    assert dc.returncode == 2 and "could not parse" in dc.stderr


def test_retire_a_pool_lecture(make_repo):
    # C3-3: a switched lecture leaves the pool once no site lists it, with the
    # files the pool owns that no other lecture uses.
    repo = shared_figure(make_repo)
    repo.mirror_file("intermediate", "_static/lecture_specific/mccall/own.png", b"mccall's own")
    repo.lecture("intermediate", "mccall", lecture_text("McCall", refs=[COMMON, "_static/lecture_specific/mccall/own.png"]))
    repo.move_pin("intermediate")
    assert repo.promote("--refresh").returncode == 0
    repo.lecture("intro", "kalman", lecture_text("Kalman, see {doc}`mccall`"))
    assert repo.promote("kalman").returncode == 0
    repo.hand_switch("intermediate")
    site_toc(repo, "intermediate", ["mccall"])

    res = repo.promote("--retire", "mccall")
    assert res.returncode == 1
    assert ("[mccall] FAILED: not retired: it is canonical in the pool (switched from intermediate on 2026-12-10), "
            "and sites/intermediate/_toc.yml still lists it — it is still published; take it out of that toc "
            "first") in res.stderr

    site_toc(repo, "intermediate", [])
    res = repo.promote("--retire", "mccall")

    assert res.returncode == 0, res.stderr
    assert "[mccall] WARN: 1 pool lecture(s) link to mccall with {doc} and will not resolve it: kalman" in res.stdout
    assert "lectures/mccall.md" not in repo.ledger()
    assert not repo.pool("mccall.md").exists()
    assert not repo.pool("_static/mccall/own.png").exists() and "_static/mccall/own.png" not in assets(repo)
    assert repo.pool(SHARED_COMMON).is_file()  # lake still uses it
    assert assets(repo)[SHARED_COMMON]["canonical"] == "intro"


def test_a_pool_owned_file_no_lecture_uses_is_kept_while_it_is_there(make_repo):
    # Promote never deletes the pool's bytes on its own: an orphan is for
    # tools/assets-report --check-index to report, and a person to remove.
    repo = two_series(make_repo)
    repo.hand_switch("intermediate")
    pool_edit(repo, "mccall", "![figure](_static/mccall/fig.png)", "No figure now.")
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert repo.pool("_static/mccall/fig.png").is_file()
    assert assets(repo)["_static/mccall/fig.png"]["canonical"] == "pool"
    assert repo.entry("mccall")["assets"] == []
    check = repo.assets_report("--check-index")
    assert check.returncode == 1 and "lectures/_static/mccall/fig.png is used by no pool lecture" in check.stdout

    repo.pool("_static/mccall/fig.png").unlink()
    repo.pool("_static/mccall").rmdir()
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert "_static/mccall/fig.png" not in assets(repo)
    assert repo.drift_check().returncode == 0


# --------------------------------------------------------------------------- #
# The drift-check                                                              #
# --------------------------------------------------------------------------- #
def test_drift_check_on_pool_entries_and_assets(make_repo):
    repo = shared_figure(make_repo)
    repo.mirror_file("intermediate", "_static/lecture_specific/mccall/own.png", b"mccall's own")
    repo.lecture("intermediate", "mccall", lecture_text("McCall", refs=[COMMON, "_static/lecture_specific/mccall/own.png"]))
    repo.move_pin("intermediate")
    assert repo.promote("--refresh").returncode == 0
    repo.hand_switch("intermediate")
    shutil.rmtree(repo.root / "mirror" / "intermediate")
    assert repo.drift_check().returncode == 0

    # The pool's own file may be edited: no violation, no finding.
    repo.pool("_static/mccall/own.png").write_bytes(b"redrawn in the pool")
    append(repo, "mccall", "A fix made in the pool.")
    assert repo.drift_check().returncode == 0

    # A lecture from a series whose record lists a file the pool owns.
    ledger = repo.ledger()
    ledger["lectures/lake.md"]["assets"].append("_static/mccall/own.png")
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    dc = repo.drift_check()
    assert dc.returncode == 2
    assert ("[regime] lectures/_static/mccall/own.png is the pool's (`canonical: pool`), but the record of "
            "lectures/lake.md, a lecture from a series, lists it") in dc.stdout
    ledger["lectures/lake.md"]["assets"].remove("_static/mccall/own.png")
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    # The pool's own file gone while its lecture uses it, and the lecture gone.
    repo.pool("_static/mccall/own.png").unlink()
    dc = repo.drift_check()
    assert dc.returncode == 2 and "[asset-missing] lectures/_static/mccall/own.png is in the ledger but not in the pool" in dc.stdout
    report = repo.root / "report.json"
    repo.drift_check("--json", str(report))
    missing = [f for f in __import__("json").loads(report.read_text())["findings"] if f["kind"] == "asset-missing"]
    assert missing[0]["detail"] == (
        "lectures/_static/mccall/own.png is the pool's: no series holds it for the refresh to restore. Restore it "
        "from git, or, by pull request, take its reference out of lectures/mccall.md; the refresh then drops its "
        "record."
    )
    repo.pool("mccall.md").unlink()
    dc = repo.drift_check()
    assert dc.returncode == 2
    assert "[pool-missing] lectures/mccall.md is in the ledger but not in the pool" in dc.stdout
    repo.drift_check("--json", str(report))
    missing = [f for f in __import__("json").loads(report.read_text())["findings"] if f["kind"] == "pool-missing"]
    assert "`tools/promote --retire mccall`" in missing[0]["detail"]
