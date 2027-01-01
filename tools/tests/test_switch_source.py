"""``tools/promote --switch`` for a series that owns lectures
(QuantEcon/project-monorepo#104, the third pull request).

The switch makes the pool the source of truth for a series' lectures: each
entry canonical in it becomes ``canonical: pool`` with ``switched_at``, the
files only pool lectures use become the pool's, a shared file canonical in
it moves to the next series that holds the pool's version, and the series'
rows leave every other record, so nothing needs its mirror again. It
refuses, writing nothing and listing every reason, unless no canonical-map
line or interim entry names the series (R2), the pool holds its copies at
its pin, by content (R3), each shared file has another source at the pool's
version (R4), it feeds no bibliography (R5), and its toc is the one
recorded, every lecture it lists in the pool as its own (R6); R1, every
mirror at its pin, is promote's own check. A re-run after the pin moved
accepts the pin only if no switched lecture's text changed since, or with
``--accept-pin``, and says what it did not compare."""

import copy
import hashlib
import importlib.machinery
import importlib.util
import shutil
from datetime import datetime, timezone

import pytest
import yaml

from conftest import lecture_text

GPU_V1 = "```{admonition} GPU\nThis lecture runs on a GPU.\n```\n"
GPU_V2 = "```{admonition} GPU\nThis lecture runs on a GPU (v2).\n```\n"
VENN = "_static/lecture_specific/pandas_panel/venn_diag.png"
COMMON = "_static/lecture_specific/common/fig.png"
OWN = "_static/lecture_specific/names/global.png"
SHARED_GPU = "_static/_shared/_admonition/gpu.md"
POOL_VENN = "_static/pandas_panel/venn_diag.png"
POOL_OWN = "_static/names/global.png"
SHARED_COMMON = "_static/_shared/common/fig.png"
REFRESH_NOTE = (
    "The refresh: merge the refresh pull request the drift-check opens (or run `tools/promote --refresh` (CI adds "
    "`--exclude $PROMOTE_EXCLUDE`, from .github/workflows/drift-check.yml) after `tools/sync`), then run "
    "`tools/promote --switch programming` again on that main."
)


PIN_NOTE = (
    "       The pin: run `tools/promote --refresh` (CI adds `--exclude $PROMOTE_EXCLUDE`, from "
    ".github/workflows/drift-check.yml) locally first, then `tools/promote --switch programming` again. If `git diff "
    "origin/main -- lectures/` is then empty, the pool is as it was, and the refresh changed only sync/ledger.yml, "
    "bringing its records up to today's pins as the nightly refresh would (`promoted_at` pins, and the rows of copies "
    "that caught up, were added or were removed upstream). The switch removes programming's; another series' that "
    "lagged too stay, so the cutover pull request's sync/ledger.yml can carry those lines beside the switch's own: "
    "they are true, and change nothing in the pool. If it changed a file under lectures/, that is a change the pool "
    "had not taken (programming's, or another series' whose refresh is pending): land it by its own pull request "
    "first, as the nightly refresh's would be, then switch again on that main. If the refresh itself refuses on one "
    "of programming's lectures, saying it differs across series (the drift-check's `diverged`, or `name-shared` for a "
    "copy another series newly added), the pin is met once the copies are one lecture upstream. Either the edit goes "
    "into programming and flows down (for `name-shared`, the edit merges the two lectures into one), or the other "
    "series' copy is brought back, renamed or removed. A sync/canonical.yml line naming programming is refused by the "
    "switch. One naming the other series makes the lecture canonical there (`interim`). The switch then drops "
    "programming's own version, so programming's site publishes the other series' text.\n"
)


def earlier_pin(slugs, old, pin):
    """The pin rule's refusal line for each of ``slugs``."""
    return "".join(
        f"       [lectures/{slug}.md] was promoted from programming at {old[:7]}, not at its pin {pin[:7]}: its text "
        "is the copy the pool took, but the files it names were resolved at the earlier pin; the refresh resolves "
        "them at the pin\n"
        for slug in slugs
    )


def today():
    return datetime.now(timezone.utc).date().isoformat()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def gpu_lecture(title):
    return lecture_text(title) + "\n```{include} _admonition/gpu.md\n```\n"


def files(repo):
    """The bytes of every file under sync/ and lectures/."""
    return {
        p.relative_to(repo.root).as_posix(): p.read_bytes()
        for folder in ("sync", "lectures")
        for p in sorted((repo.root / folder).rglob("*"))
        if p.is_file()
    }


def pool_files(repo):
    return {k: v for k, v in files(repo).items() if k.startswith("lectures/")}


def names_series(repo, series):
    """Every ledger record that names ``series`` (a cut-over series has none)."""
    found = []
    for key, entry in repo.ledger().items():
        if key == "assets":
            for dest, meta in entry.items():
                found += [dest for i in meta.get("sources") or [] if i.get("series") == series]
                found += [dest] if meta.get("canonical") == series else []
            continue
        found += [key] if entry.get("canonical") == series else []
        for field in ("sources", "divergent", "superseded"):
            found += [key for i in entry.get(field) or [] if i.get("series") == series]
        found += [key for s in entry.get("promoted_at") or {} if s == series]
    return found


def assets(repo):
    return repo.ledger().get("assets") or {}


def estate(make_repo):
    """October's fixture, rebuilt and extended (C1-7). programming owns numba
    (it includes the GPU admonition, which intermediate's mccall_model and
    jax's kesten include too), pandas_panel (intermediate holds the same
    lecture and its figure), autodiff (jax holds the same lecture) and names
    (its own figure, and one it shares with intro's lake). dp, a consumer,
    republishes numba and mccall_model. Every toc is watched, and the
    drift-check is clean."""
    repo = make_repo(["intro", "programming", "intermediate", "dp", "jax"], consumers=("dp",))
    for s in ("programming", "intermediate", "jax"):
        repo.mirror_file(s, "_admonition/gpu.md", GPU_V1)
    for s in ("programming", "dp"):
        repo.lecture(s, "numba", gpu_lecture("Numba"))
    for s in ("programming", "intermediate"):
        repo.mirror_file(s, VENN, b"venn diagram")
        repo.lecture(s, "pandas_panel", lecture_text("Pandas panel", refs=[VENN]))
    for s in ("programming", "jax"):
        repo.lecture(s, "autodiff", lecture_text("Autodiff"))
    for s in ("intro", "programming"):
        repo.mirror_file(s, COMMON, b"a figure two series share")
    repo.mirror_file("programming", OWN, b"names' own figure")
    repo.lecture("programming", "names", lecture_text("Names", refs=[OWN, COMMON]))
    repo.lecture("intro", "lake", lecture_text("Lake", refs=[COMMON]))
    for s in ("intermediate", "dp"):
        repo.lecture(s, "mccall_model", gpu_lecture("McCall"))
    repo.lecture("jax", "kesten", gpu_lecture("Kesten"))
    repo.toc("intro", ["lake"])
    repo.toc("programming", ["numba", "pandas_panel", "autodiff", "names"])
    repo.toc("intermediate", ["mccall_model", "pandas_panel"])
    repo.toc("jax", ["kesten", "autodiff"])
    repo.toc("dp", ["numba", "mccall_model"])
    return repo


def promoted(repo):
    for series in ("intro", "programming", "intermediate", "jax", "dp"):
        res = repo.promote("--toc", series)
        assert res.returncode == 0, res.stdout + res.stderr
    assert repo.drift_check("--accept-toc", *repo.order).returncode == 0
    res = repo.drift_check()
    assert res.returncode == 0, res.stdout + res.stderr
    assert assets(repo)[SHARED_GPU]["canonical"] == "programming"
    assert assets(repo)[SHARED_COMMON]["canonical"] == "intro"
    return repo


def published(repo, upstreams, env):
    """Each series' mirror committed to its upstream, the pins there, and
    the mirrors rebuilt by tools/sync, as CI's sync leaves them."""
    pins = {}
    for series in repo.order:
        root = repo.root / "mirror" / series / "lectures"
        pins[series] = upstreams.commit(series, {
            f"lectures/{p.relative_to(root).as_posix()}": p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file()
        })
    repo.write_state(pins)
    res = repo.sync(env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    return repo


# --------------------------------------------------------------------------- #
# The switch                                                                  #
# --------------------------------------------------------------------------- #
def test_switch_frees_the_series_mirror(make_repo, upstreams, fake_uv):
    # C1-7: after the switch no record names programming, and nothing needs
    # its mirror: the drift-check (with and without --reconstruct), the
    # refresh and pool-check all run clean with it deleted.
    env = {**upstreams.env, **fake_uv[0]}
    repo = promoted(published(estate(make_repo), upstreams, env))
    assert repo.promote("--switch", "dp").returncode == 0  # dp cuts over first, as planned
    pin = repo.pin("programming")
    copies = {slug: (repo.root / "mirror" / "programming" / "lectures" / f"{slug}.md").read_bytes()
              for slug in ("numba", "pandas_panel", "autodiff", "names")}
    manifest = (repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8")
    before = files(repo)
    said = (f"programming: 4 lectures and 2 files now the pool's, 1 file's canonical moved, 1 row on other series' "
            f"files removed, toc watch removed, cut over at {pin} ({today()}); no file in lectures/ changed")
    listed = [
        "[autodiff] switched: canonical programming -> pool",
        "[names] switched: canonical programming -> pool",
        "[numba] switched: canonical programming -> pool",
        "[pandas_panel] switched: canonical programming -> pool",
        f"[{POOL_OWN}] switched: canonical programming -> pool, only pool lectures use it",
        f"[{POOL_VENN}] switched: canonical programming -> pool, only pool lectures use it",
        f"[{SHARED_GPU}] canonical moved: programming -> intermediate (still used by kesten, mccall_model)",
        "[autodiff] watched: jax's copy stays recorded",
        "[pandas_panel] watched: intermediate's copy stays recorded",
        f"[{POOL_VENN}] watched: intermediate's copy stays recorded",
        f"[{SHARED_COMMON}] programming's copy (lectures/{COMMON}) is no longer recorded; the file stays canonical in "
        "intro",
    ]

    res = repo.promote("--switch", "programming", "--dry-run")
    assert res.returncode == 0, res.stderr
    assert res.stdout.splitlines() == listed + [said + " (dry run: nothing written)"]
    assert files(repo) == before

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert res.stdout.splitlines() == listed + [said]
    # The mark: one line at the end of the stanza.
    assert (repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8") == manifest.replace(
        "    repo: test/programming\n", f"    repo: test/programming\n    cutover: {{date: '{today()}', pin: {pin}}}\n")
    # Each lecture is the pool's, its other series' copies watched.
    for slug, watched in (("numba", []), ("pandas_panel", ["intermediate"]), ("autodiff", ["jax"]), ("names", [])):
        entry = repo.entry(slug)
        assert entry["canonical"] == "pool"
        assert entry["switched_at"] == {
            "series": "programming", "pin": pin, "date": today(),
            "digest": sha256(copies[slug]), "pool": sha256(repo.pool(f"{slug}.md").read_bytes()),
        }
        assert [i["series"] for i in entry["sources"]] == watched
        assert sorted(entry["promoted_at"]) == watched
    assert [i["series"] for i in repo.entry("numba").get("superseded") or []] == []  # dp's went at dp's switch
    # Each file: the pool's when only pool lectures use it; the next series'
    # at the pool's version when another series' lecture still does.
    recorded = assets(repo)
    assert recorded[POOL_VENN]["canonical"] == "pool" and recorded[POOL_OWN]["canonical"] == "pool"
    assert recorded[POOL_VENN]["switched_at"] == {"series": "programming", "pin": pin, "date": today()}
    assert [i["series"] for i in recorded[POOL_VENN]["sources"]] == ["intermediate"]
    assert recorded[POOL_OWN]["sources"] == []
    assert recorded[SHARED_GPU] == {
        "canonical": "intermediate", "digest": sha256(GPU_V1.encode()),
        "sources": [{"series": "intermediate", "path": "_admonition/gpu.md"}, {"series": "jax", "path": "_admonition/gpu.md"}],
        "old_paths": [{"series": "programming", "path": "_admonition/gpu.md"}],
    }
    assert recorded[SHARED_COMMON]["canonical"] == "intro"
    assert [i["series"] for i in recorded[SHARED_COMMON]["sources"]] == ["intro"]
    assert names_series(repo, "programming") == []
    assert "programming" not in yaml.safe_load((repo.root / "sync" / "toc.yml").read_text(encoding="utf-8"))
    assert pool_files(repo) == {k: v for k, v in before.items() if k.startswith("lectures/")}

    # Idempotent.
    after = files(repo)
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert res.stdout == (f"programming: already cut over at {pin} ({today()}), at its pin; no file in lectures/ "
                          "changed\n")
    assert files(repo) == after

    # Nothing needs programming's mirror any more.
    shutil.rmtree(repo.root / "mirror" / "programming")
    res = repo.drift_check()
    assert res.returncode == 0, res.stdout + res.stderr
    res = repo.run("drift-check", "--reconstruct", env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "reconstructing mirror/ for: jax intro intermediate\n" in res.stdout
    assert not (repo.root / "mirror" / "programming").exists()
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "nothing to refresh" in res.stdout
    assert repo.pool_check().returncode == 0
    assert files(repo) == after

    # C1-6: a coordinated edit to the shared include, made in the series
    # still synced, reaches the pool's lecture too; nothing names programming.
    for series in ("intermediate", "jax"):
        repo.mirror_file(series, "_admonition/gpu.md", GPU_V2)
        repo.move_pin(series)
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.pool(SHARED_GPU).read_text(encoding="utf-8") == GPU_V2
    assert repo.pool("numba.md").read_bytes() == after["lectures/numba.md"]
    assert names_series(repo, "programming") == []
    assert repo.drift_check().returncode == 0


def test_switch_writes_what_hand_switch_writes(make_repo):
    # The pool regime's tests (test_pool_regime.py) build their records with
    # ScratchRepo.hand_switch: they are the records the switch writes.
    by_hand = promoted(estate(make_repo))
    by_tool = promoted(estate(make_repo))
    by_hand.hand_switch("programming", date=today())

    res = by_tool.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert by_tool.ledger() == by_hand.ledger()
    for rel in ("sync/manifest.yml", "lectures/numba.md", f"lectures/{SHARED_GPU}"):
        assert (by_tool.root / rel).read_text(encoding="utf-8") == (by_hand.root / rel).read_text(encoding="utf-8")
    toc = [yaml.safe_load((r.root / "sync" / "toc.yml").read_text(encoding="utf-8")) for r in (by_tool, by_hand)]
    assert {k: v["sha"] for k, v in toc[0].items()} == {k: v["sha"] for k, v in toc[1].items()}
    assert "programming" not in toc[0]


def test_switch_after_the_switch_promote_retire_and_toc(make_repo):
    # What the pool regime does with a lecture the switch made the pool's.
    repo = promoted(estate(make_repo))
    assert repo.promote("--switch", "programming").returncode == 0
    site = repo.root / "sites" / "programming"
    site.mkdir(parents=True)
    (site / "_toc.yml").write_text("format: jb-book\nroot: intro\nchapters:\n- file: pandas_panel\n- file: numba\n",
                                   encoding="utf-8")
    before = files(repo)

    res = repo.promote("pandas_panel")
    assert res.returncode == 1
    assert (f"[pandas_panel] FAILED: lectures/pandas_panel.md is canonical in the pool (switched from programming on "
            f"{today()}): promotion would overwrite it") in res.stderr
    res = repo.promote("--toc", "intermediate")
    assert res.returncode == 0, res.stderr
    assert (f"[pandas_panel] SKIP: canonical in the pool (switched from programming on {today()}); intermediate's "
            "copy is recorded as a watched copy") in res.stdout
    res = repo.promote("--retire", "pandas_panel")
    assert res.returncode == 1
    assert "sites/programming/_toc.yml still lists it" in res.stderr
    assert files(repo) == before

    (site / "_toc.yml").write_text("format: jb-book\nroot: intro\nchapters:\n- file: numba\n", encoding="utf-8")
    res = repo.promote("--retire", "pandas_panel")
    assert res.returncode == 0, res.stderr
    assert "lectures/pandas_panel.md" not in repo.ledger()
    assert not repo.pool("pandas_panel.md").exists() and not repo.pool(POOL_VENN).exists()
    assert POOL_VENN not in assets(repo)
    assert repo.drift_check().returncode == 1  # intermediate's toc lists a lecture the pool no longer holds
    shutil.rmtree(site)  # not a whole site: pool-check reads the pool alone
    assert repo.pool_check().returncode == 0


# --------------------------------------------------------------------------- #
# What it refuses                                                             #
# --------------------------------------------------------------------------- #
def test_switch_refuses_an_entry_behind_its_pin(make_repo):
    # C1-9 and R3: the pool must hold programming's copies at its pin. A
    # mirror behind its pin is promote's own refusal (R1); a lecture or a
    # file changed upstream that the pool has not taken is the switch's.
    repo = promoted(estate(make_repo))
    old = repo.pin("programming")
    repo.lecture("programming", "numba", gpu_lecture("Numba, revised"))
    repo.mirror_file("programming", OWN, b"names' own figure, redrawn")
    repo.move_pin("programming", mirror=False)
    before = files(repo)

    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert (f"error: mirror/programming is at {old[:7]}, its pin is {repo.pin('programming')[:7]}.\n"
            "       Run `tools/sync programming`, then this command again") in res.stderr
    assert files(repo) == before

    repo.write_mirror_pin("programming", repo.pin("programming"))  # tools/sync rebuilt it
    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    pin = repo.pin("programming")
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        + earlier_pin(["autodiff", "names"], old, pin)
        + f"       [lectures/numba.md] programming's copy at its pin {pin[:7]} is not the one the "
        f"pool took (at {old[:7]}): the pool must take it first, by the refresh\n"
        + earlier_pin(["pandas_panel"], old, pin)
        + f"       [lectures/{POOL_OWN}] programming's copy, lectures/{OWN}, changed upstream and the pool has not "
        "taken the change yet: the pool must take it first, by the refresh\n"
        f"       {REFRESH_NOTE}\n"
    )
    assert files(repo) == before

    assert repo.promote("--refresh").returncode == 0
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert repo.entry("numba")["switched_at"]["pin"] == repo.pin("programming")


def test_switch_refuses_a_lecture_gone_upstream(make_repo):
    # A lecture programming removed or renamed upstream has no copy for the
    # pool to have been taken from: it is retired or re-homed first.
    repo = promoted(estate(make_repo))
    (repo.root / "mirror" / "programming" / "lectures" / "autodiff.md").unlink()
    repo.move_pin("programming")

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert ("       [lectures/autodiff.md] programming's copy, lectures/autodiff.md, is gone upstream (removed or "
            "renamed): retire it or re-home it first. If it was removed or renamed, `tools/promote --toc "
            "programming` retires it") in res.stderr
    assert repo.entry("autodiff")["canonical"] == "programming"


def test_a_file_record_no_lecture_uses_becomes_the_pools(make_repo):
    # A file canonical in programming that no lecture uses (a record a hand
    # edit left) becomes the pool's like the rest, so no record names
    # programming once it is cut over; the pool never deletes its bytes.
    repo = promoted(estate(make_repo))
    repo.pool("_static/names/old.png").write_bytes(b"an old figure")
    repo.mirror_file("programming", "_static/lecture_specific/names/old.png", b"an old figure")
    ledger = repo.ledger()
    ledger["assets"]["_static/names/old.png"] = {
        "canonical": "programming", "digest": sha256(b"an old figure"),
        "sources": [{"series": "programming", "path": "_static/lecture_specific/names/old.png"}],
    }
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert "[_static/names/old.png] switched: canonical programming -> pool, no lecture uses it" in res.stdout
    assert assets(repo)["_static/names/old.png"] == {
        "canonical": "pool", "switched_at": {"series": "programming", "pin": repo.pin("programming"), "date": today()},
        "digest": sha256(b"an old figure"), "sources": [],
        "old_paths": [{"series": "programming", "path": "_static/lecture_specific/names/old.png"}],
    }
    assert names_series(repo, "programming") == []


def test_a_pin_move_that_changes_no_lecture_needs_a_local_refresh(make_repo):
    # A checklist commit after the series' last release moves its pin and
    # changes no lecture: the drift-check finds nothing, so no refresh runs,
    # and the entries' promoted_at pins lag. The design's rule refuses each;
    # with no other series' pin lagging, the local refresh writes only
    # programming's promoted_at pins, which the switch then removes, so the
    # cutover's diff is the one it would have been had the pool been taken
    # at the new pin (another series' lagging pin: the next test).
    repo = promoted(estate(make_repo))
    old = repo.pin("programming")
    repo.move_pin("programming")
    pin = repo.pin("programming")
    assert repo.drift_check().returncode == 0
    assert repo.entry("numba")["promoted_at"]["programming"] == old
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        + earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, pin) + PIN_NOTE
    )
    assert files(repo) == before

    ledger = repo.ledger()
    assert repo.promote("--refresh").returncode == 0
    assert pool_files(repo) == pool_files_of(before)  # `git diff origin/main -- lectures/` is empty
    for key in ("lectures/autodiff.md", "lectures/names.md", "lectures/numba.md", "lectures/pandas_panel.md"):
        ledger[key]["promoted_at"]["programming"] = pin
    assert repo.ledger() == ledger  # only promoted_at pins
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert repo.entry("numba")["switched_at"]["pin"] == pin

    taken = make_repo_at_the_new_pin(make_repo)
    assert taken.promote("--switch", "programming").returncode == 0
    assert repo.ledger() == taken.ledger()
    assert pool_files(repo) == pool_files(taken)
    for rel in ("sync/manifest.yml", "sync/state.yml"):
        assert yaml.safe_load((repo.root / rel).read_text(encoding="utf-8")).keys() == yaml.safe_load(
            (taken.root / rel).read_text(encoding="utf-8")).keys()
    assert (repo.root / "sync" / "manifest.yml").read_bytes() == (taken.root / "sync" / "manifest.yml").read_bytes()
    toc = [yaml.safe_load((r.root / "sync" / "toc.yml").read_text(encoding="utf-8")) for r in (repo, taken)]
    assert {k: v["sha"] for k, v in toc[0].items()} == {k: v["sha"] for k, v in toc[1].items()}


def test_the_local_refresh_brings_other_series_lagging_pins_up_to_date_too(make_repo):
    # Review P1: the local refresh is estate-wide. With intermediate's and
    # jax's pins moved too, nothing changed (the drift-check is clean), it
    # brings their pins up to date as well: on their own lectures, and on
    # their rows of programming's (pandas_panel's intermediate, autodiff's
    # jax). The switch removes programming's pins, not theirs. So the
    # cutover's sync/ledger.yml differs from what the content check alone
    # gives (the same estate with only programming's pins up to date, which
    # the switch removes) by exactly those pins: every other file under
    # sync/ and lectures/ is byte-identical, and so is what the switch says.
    repo = promoted(estate(make_repo))
    old = {s: repo.pin(s) for s in ("intermediate", "jax")}
    for series in ("programming", "intermediate", "jax"):
        repo.move_pin(series)
    pin = repo.pin("programming")
    assert repo.drift_check().returncode == 0
    content = copy.copy(repo)  # the content check alone, from the same bytes
    content.root = repo.root.parent / "content-check"
    shutil.copytree(repo.root, content.root)

    res = repo.promote("--switch", "programming")
    assert res.returncode == 1 and res.stderr.endswith(PIN_NOTE)
    before = files(repo)
    assert repo.promote("--refresh").returncode == 0
    after = files(repo)
    assert sorted(k for k in after if after[k] != before.get(k)) == ["sync/ledger.yml"]  # lectures/ unchanged
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr

    ledger = content.ledger()
    for entry in ledger.values():
        if "programming" in (entry.get("promoted_at") or {}):
            entry["promoted_at"]["programming"] = pin
    content.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    alone = content.promote("--switch", "programming")
    assert alone.returncode == 0, alone.stderr
    assert alone.stdout == res.stdout

    ours, theirs = files(repo), files(content)
    assert sorted(k for k in set(ours) | set(theirs) if ours.get(k) != theirs.get(k)) == ["sync/ledger.yml"]
    moved = []
    ours, theirs = repo.ledger(), content.ledger()
    for key in sorted(set(ours) | set(theirs)):
        a, b = ours.get(key) or {}, theirs.get(key) or {}
        for series in sorted(set(a.get("promoted_at") or {}) | set(b.get("promoted_at") or {})):
            if (a.get("promoted_at") or {}).get(series) != (b.get("promoted_at") or {}).get(series):
                moved.append((key, series, b["promoted_at"][series], a["promoted_at"][series]))
        assert {k: v for k, v in a.items() if k != "promoted_at"} == {k: v for k, v in b.items() if k != "promoted_at"}
    assert moved == [
        ("lectures/autodiff.md", "jax", old["jax"], repo.pin("jax")),
        ("lectures/kesten.md", "jax", old["jax"], repo.pin("jax")),
        ("lectures/mccall_model.md", "intermediate", old["intermediate"], repo.pin("intermediate")),
        ("lectures/pandas_panel.md", "intermediate", old["intermediate"], repo.pin("intermediate")),
    ]
    assert repo.drift_check().returncode == 0


def pool_files_of(snapshot):
    return {k: v for k, v in snapshot.items() if k.startswith("lectures/")}


def make_repo_at_the_new_pin(make_repo):
    """The estate with programming pinned at the moved pin from the start:
    the pool taken there."""
    repo = estate(make_repo)
    repo.move_pin("programming")
    return promoted(repo)


def test_switch_refuses_a_file_a_lecture_names_that_the_pool_never_took(make_repo):
    # Review S3, the case the content check alone passes: names' unchanged
    # text reads a data file in a code string that programming does not hold
    # yet (a heuristic reference, which need not resolve when promoted).
    # programming adds the file in a commit that changes no lecture, and the
    # pin moves. The drift-check finds nothing, so no refresh pull request
    # opens; the switch would freeze the pool without the file. The rule
    # refuses, and the local refresh brings the file and the rewrite.
    data = "_static/lecture_specific/names/data.csv"
    repo = estate(make_repo)
    code = f'```{{code-cell}} python3\ndf = pd.read_csv("{data}")\n```'
    repo.lecture("programming", "names", lecture_text("Names", body=code, refs=[OWN, COMMON]))
    promoted(repo)
    old = repo.pin("programming")
    assert "_static/names/data.csv" not in assets(repo)
    repo.mirror_file("programming", data, b"a,b\n1,2\n")
    repo.move_pin("programming")
    pin = repo.pin("programming")
    assert repo.drift_check().returncode == 0
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        + earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, pin) + PIN_NOTE
    )
    assert files(repo) == before

    assert repo.promote("--refresh").returncode == 0
    changed = sorted(k for k in pool_files(repo) if pool_files(repo)[k] != before.get(k))
    assert changed == ["lectures/_static/names/data.csv", "lectures/names.md"]  # a change the pool had not taken
    assert repo.pool("_static/names/data.csv").read_bytes() == b"a,b\n1,2\n"
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert "[_static/names/data.csv] switched: canonical programming -> pool, only pool lectures use it" in res.stdout
    assert assets(repo)["_static/names/data.csv"]["canonical"] == "pool"
    assert repo.drift_check().returncode == 0


# The pin rule's local refresh can itself refuse, on one of programming's
# lectures whose copies differ across series: another series edited its copy
# (the drift-check's `diverged`), or newly added a different lecture under the
# name (`name-shared`). The tests below are each way out the note names.

HEADER = "error: programming cannot be switched yet, so nothing was written:\n"
EDITED = lecture_text("Pandas panel, edited in intermediate", refs=[VENN])
INTERMEDIATES_AUTODIFF = lecture_text("Autodiff, intermediate's own lecture")


def differs(repo, slug, same, different):
    """The refresh's refusal of ``slug``, whose copies differ across series."""
    def digest(series):
        return sha256((repo.root / "mirror" / series / "lectures" / f"{slug}.md").read_bytes())[:12]
    return (
        f"[{slug}] FAILED: {slug}.md differs across series (same: " + ", ".join(f"{s}:{digest(s)}" for s in same)
        + "; different: " + ", ".join(f"{s}:{digest(s)}" for s in different) + ") — a same-named file must be one "
        "lecture: reconcile or rename it upstream, or name the canonical series in sync/canonical.yml\n"
    )


def the_refresh_refuses(repo, slug, same, finding):
    """intermediate's and programming's pins move, nothing changed in
    programming. The switch refuses by the pin rule, with the note; the
    local refresh it asks for refuses ``slug`` (intermediate's copy differs)
    and brings programming's other lectures to the pin, so the switch then
    names ``slug`` alone."""
    old = repo.pin("programming")
    for series in ("intermediate", "programming"):
        repo.move_pin(series)
    pin = repo.pin("programming")
    assert finding in repo.drift_check().stdout
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr == HEADER + earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, pin) + PIN_NOTE
    res = repo.promote("--refresh")
    assert res.returncode == 1
    assert differs(repo, slug, same, ["intermediate"]) in res.stderr
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr == HEADER + earlier_pin([slug], old, pin) + PIN_NOTE
    return repo


def diverged(make_repo):
    """intermediate edits its copy of pandas_panel, canonical in programming."""
    repo = promoted(estate(make_repo))
    repo.lecture("intermediate", "pandas_panel", EDITED)
    return the_refresh_refuses(
        repo, "pandas_panel", ["programming"],
        "[diverged] lectures/pandas_panel.md: the intermediate copy lectures/pandas_panel.md no longer matches its "
        "canonical home in programming",
    )


def name_shared_new(make_repo):
    """intermediate adds and lists its own autodiff, a different lecture from
    programming's (canonical there; jax holds the same copy)."""
    repo = promoted(estate(make_repo))
    repo.lecture("intermediate", "autodiff", INTERMEDIATES_AUTODIFF)
    repo.toc("intermediate", ["mccall_model", "pandas_panel", "autodiff"])
    repo = the_refresh_refuses(
        repo, "autodiff", ["programming", "jax"],
        "[name-shared] lectures/autodiff.md: intermediate and programming both publish a lecture named autodiff, "
        "and they are different lectures",
    )
    assert "[diverged]" not in repo.drift_check().stdout
    return repo


CASES = {"diverged": (diverged, "pandas_panel"), "name-shared": (name_shared_new, "autodiff")}


def test_a_diverged_copy_the_edit_goes_into_the_series(make_repo):
    # The edit goes into programming, so the copies are one lecture again.
    # The refresh brings it (a change under lectures/, landed by its own pull
    # request), and the switch passes, intermediate's copy watched.
    repo = diverged(make_repo)
    repo.lecture("programming", "pandas_panel", EDITED)
    repo.move_pin("programming", 3)
    before = pool_files(repo)
    assert repo.promote("--refresh").returncode == 0
    assert sorted(k for k, v in pool_files(repo).items() if v != before.get(k)) == ["lectures/pandas_panel.md"]

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert "[pandas_panel] switched: canonical programming -> pool\n" in res.stdout
    assert "[pandas_panel] watched: intermediate's copy stays recorded\n" in res.stdout
    assert repo.pool("pandas_panel.md").read_text(encoding="utf-8") == EDITED.replace(VENN, POOL_VENN)
    assert names_series(repo, "programming") == []
    assert repo.drift_check().returncode == 0


@pytest.mark.parametrize("remedy", ["brought back", "renamed", "removed"])
def test_a_diverged_copy_brought_back_renamed_or_removed(make_repo, remedy):
    # intermediate's copy is brought back, or renamed or removed: the refresh
    # passes with lectures/ unchanged, and the switch passes.
    repo = diverged(make_repo)
    if remedy == "brought back":
        repo.lecture("intermediate", "pandas_panel", lecture_text("Pandas panel", refs=[VENN]))
    else:
        (repo.root / "mirror" / "intermediate" / "lectures" / "pandas_panel.md").unlink()
        listed = ["mccall_model"]
        if remedy == "renamed":
            repo.lecture("intermediate", "pandas_panel_v2", EDITED)
            listed.append("pandas_panel_v2")
        repo.toc("intermediate", listed)
    repo.move_pin("intermediate", 3)
    before = pool_files(repo)
    assert repo.promote("--refresh").returncode == 0
    assert pool_files(repo) == before

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert "[pandas_panel] switched: canonical programming -> pool\n" in res.stdout
    watched = "[pandas_panel] watched: intermediate's copy stays recorded\n" in res.stdout
    assert watched == (remedy == "brought back")
    assert names_series(repo, "programming") == []


@pytest.mark.parametrize("remedy", ["merged", "renamed", "removed"])
def test_a_new_copy_under_the_name_merged_renamed_or_removed(make_repo, remedy):
    # `name-shared`: the two lectures are merged into one, which both series
    # hold (in programming alone, the refresh still refuses), or
    # intermediate's copy is renamed or removed. The refresh passes (jax's
    # copy, unmerged, is stale: an earlier version), and so does the switch.
    repo = name_shared_new(make_repo)
    text = lecture_text("Autodiff")
    if remedy == "merged":
        text = lecture_text("Autodiff, the two lectures merged")
        repo.lecture("programming", "autodiff", text)
        repo.move_pin("programming", 3)
        res = repo.promote("--refresh")
        assert res.returncode == 1 and "[autodiff] FAILED: autodiff.md differs across series" in res.stderr
        repo.lecture("intermediate", "autodiff", text)
    else:
        (repo.root / "mirror" / "intermediate" / "lectures" / "autodiff.md").unlink()
        listed = ["mccall_model", "pandas_panel"]
        if remedy == "renamed":
            repo.lecture("intermediate", "autodiff_intermediate", INTERMEDIATES_AUTODIFF)
            listed.append("autodiff_intermediate")
        repo.toc("intermediate", listed)
    repo.move_pin("intermediate", 3)
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stderr
    assert ("stale: jax at an earlier promoted version" in res.stdout) == (remedy == "merged")

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert "[autodiff] switched: canonical programming -> pool\n" in res.stdout
    watched = "[autodiff] watched: intermediate's copy stays recorded\n" in res.stdout
    assert watched == (remedy == "merged")
    # jax's copy, unmerged, is an earlier version of the merged lecture: the
    # switch keeps it watched and says it is not the pool's lecture (C2-6).
    assert "[autodiff] watched: jax's copy stays recorded" + (
        "; it is not the pool's lecture as it stands (an earlier version): the drift-check reports it as "
        "information (`stale-copy`)" if remedy == "merged" else ""
    ) + "\n" in res.stdout
    assert repo.pool("autodiff.md").read_text(encoding="utf-8") == text
    assert names_series(repo, "programming") == []


@pytest.mark.parametrize("case", ["diverged", "name-shared"])
def test_a_canonical_map_line_naming_the_series_is_refused(make_repo, case):
    # The refresh's other remedy, settled in programming's favour: the
    # refresh passes (`interim`), and R2 refuses the switch.
    make, slug = CASES[case]
    repo = make(make_repo)
    repo.write_canonical_map({slug: "programming"})
    assert repo.promote("--refresh").returncode == 0
    entry = repo.entry(slug)
    assert (entry["canonical"], entry["interim"]) == ("programming", True)
    assert [i["series"] for i in entry["divergent"]] == ["intermediate"]
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == HEADER + (
        f"       [sync/canonical.yml] names programming for {slug}: settle the collision it settles upstream (a "
        "rename or a merge) and delete the line first, since after the switch no series' copy competes for the "
        "name\n"
        f"       [lectures/{slug}.md] is interim: canonical in programming over differing copies (intermediate) by "
        "sync/canonical.yml; settle the collision upstream first\n"
    )
    assert files(repo) == before


@pytest.mark.parametrize("case", ["diverged", "name-shared"])
def test_a_canonical_map_line_naming_the_other_series(make_repo, case):
    # The line names intermediate instead. The refresh passes: the lecture is
    # canonical in intermediate (`interim`), intermediate's text in the pool,
    # programming's copy recorded as divergent (which R6 takes as its own).
    # The switch passes and says it drops programming's own version, so its
    # site publishes intermediate's text; programming's copy upstream still
    # differs. For `name-shared` jax's copy, programming's lecture, stays
    # divergent, and the entry interim.
    make, slug = CASES[case]
    repo = make(make_repo)
    theirs = (repo.root / "mirror" / "intermediate" / "lectures" / f"{slug}.md").read_text(encoding="utf-8")
    text = theirs.replace(VENN, POOL_VENN)  # with its recorded rewrites
    repo.write_canonical_map({slug: "intermediate"})
    assert repo.promote("--refresh").returncode == 0
    entry = repo.entry(slug)
    assert (entry["canonical"], entry["interim"]) == ("intermediate", True)
    others = [] if case == "diverged" else ["jax"]
    assert [i["series"] for i in entry["divergent"]] == ["programming"] + others
    assert repo.pool(f"{slug}.md").read_text(encoding="utf-8") == text

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert (f"[{slug}] programming's own version of {slug} is dropped (divergent): it differs from intermediate's, "
            f"which the pool holds, so where programming's site lists {slug} it will publish intermediate's text; "
            f"{slug} stays canonical in intermediate\n") in res.stdout
    assert f"[{slug}] switched" not in res.stdout
    entry = repo.entry(slug)
    assert entry["canonical"] == "intermediate"
    assert [i["series"] for i in entry.get("divergent") or []] == others
    assert entry.get("interim", False) is bool(others)
    assert repo.pool(f"{slug}.md").read_text(encoding="utf-8") == text
    assert repo.root.joinpath("mirror", "programming", "lectures", f"{slug}.md").read_text(encoding="utf-8") != theirs
    assert names_series(repo, "programming") == []
    assert f"lectures/{slug}.md" not in repo.drift_check().stdout


def test_switch_refuses_a_hand_edited_pool_file(make_repo):
    # C1-10: a pool edit to a lecture or a file the series owns would become
    # the pool's text unseen. Every reason is listed at once.
    repo = promoted(estate(make_repo))
    numba = repo.pool("numba.md").read_bytes()
    repo.pool("numba.md").write_bytes(numba + b"\nA fix made in the pool.\n")
    repo.pool(POOL_OWN).write_bytes(b"redrawn in the pool")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        "       [lectures/numba.md] the pool file is not programming's copy with its recorded rewrites: it was edited "
        "in the pool (the drift-check's `pool-edited`), and the switch would make the edit the pool's text unseen: "
        "revert it, or make the change in programming and let the refresh bring it\n"
        f"       [lectures/{POOL_OWN}] the pool file is not its recorded version: it was edited in the pool (the "
        "drift-check's `asset-edited`), and the switch would make the edit the pool's unseen: revert it\n"
    )
    assert files(repo) == before

    repo.pool("numba.md").write_bytes(numba)
    repo.pool(POOL_OWN).write_bytes(b"names' own figure")
    assert repo.promote("--switch", "programming").returncode == 0


def test_switch_refuses_while_the_canonical_map_names_the_series(make_repo):
    # R2 (C1-7, C1-11): a collision the map settles in programming's favour
    # is settled upstream first; both the line and the interim entry are named.
    repo = promoted(estate(make_repo))
    repo.lecture("programming", "mccall_model", lecture_text("A different McCall"))
    repo.write_canonical_map({"mccall_model": "programming"})
    assert repo.promote("mccall_model").returncode == 0
    assert repo.entry("mccall_model")["interim"] is True
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert ("       [sync/canonical.yml] names programming for mccall_model: settle the collision it settles upstream "
            "(a rename or a merge) and delete the line first, since after the switch no series' copy competes for "
            "the name\n") in res.stderr
    assert ("       [lectures/mccall_model.md] is interim: canonical in programming over differing copies "
            "(intermediate) by sync/canonical.yml; settle the collision upstream first\n") in res.stderr
    assert files(repo) == before


def test_a_shared_file_moves_to_the_next_series_at_the_pools_version(make_repo):
    # R4 (C1-7): the GPU include, canonical in programming and still used by
    # intermediate's and jax's lectures, needs another source at the pool's
    # version once programming is no longer read.
    repo = promoted(estate(make_repo))
    for series in ("programming", "jax"):  # intermediate's copy falls behind
        repo.mirror_file(series, "_admonition/gpu.md", GPU_V2)
        repo.move_pin(series)
    assert repo.promote("--refresh").returncode == 0
    gpu = assets(repo)[SHARED_GPU]
    assert gpu["canonical"] == "programming" and "stale_since" in gpu["sources"][1]

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert f"[{SHARED_GPU}] canonical moved: programming -> jax (still used by kesten, mccall_model)" in res.stdout
    gpu = assets(repo)[SHARED_GPU]
    assert gpu["canonical"] == "jax"
    assert [i["series"] for i in gpu["sources"]] == ["intermediate", "jax"]
    assert gpu["sources"][1] == {"series": "jax", "path": "_admonition/gpu.md"}
    assert repo.drift_check().returncode == 0


def test_switch_refuses_a_shared_file_no_other_series_holds_at_the_pools_version(make_repo):
    repo = promoted(estate(make_repo))
    repo.mirror_file("programming", "_admonition/gpu.md", GPU_V2)  # programming leads; the others fall behind
    repo.move_pin("programming")
    assert repo.promote("--refresh").returncode == 0
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert (f"       [lectures/{SHARED_GPU}] is canonical in programming and still used by kesten, mccall_model from "
            "other series, and no other series it is recorded in holds the pool's version (intermediate's copy is "
            "not the pool's version; jax's copy is not the pool's version): bring a copy up to the pool's version "
            "upstream, so the file has a source once programming is no longer read\n") in res.stderr
    assert files(repo) == before

    # A series this run leaves out is never taken: its copy was not read.
    stale = assets(repo)[SHARED_GPU]["sources"]
    assert [(i["series"], sorted(i)) for i in stale] == [
        ("programming", ["path", "series"]),
        ("intermediate", ["digest", "path", "series", "stale_since"]),
        ("jax", ["digest", "path", "series", "stale_since"]),
    ]
    repo.mirror_file("jax", "_admonition/gpu.md", GPU_V2)
    repo.move_pin("jax")
    res = repo.promote("--switch", "programming", "--exclude", "jax")
    assert res.returncode == 1
    assert "(intermediate's copy is not the pool's version; jax's copy is not read in this run)" in res.stderr
    assert repo.promote("--switch", "programming").returncode == 0
    assert assets(repo)[SHARED_GPU]["canonical"] == "jax"
    # jax's row was recorded as behind; it holds the pool's version now, so
    # it is recorded as current, and intermediate's stays as it was.
    assert assets(repo)[SHARED_GPU]["sources"] == [stale[1], {"series": "jax", "path": "_admonition/gpu.md"}]


def differs_caught_up(make_repo):
    """R4 with a copy recorded as a different file under the name
    (`differs`): intermediate holds programming's growth, with its own figure
    under the figure's name, and jax's growth_jax uses programming's figure.
    programming redraws it (jax's copy falls behind), and intermediate then
    takes the redrawn figure, before the refresh records it. Returns the
    repo, the figure's path in the series and in the pool, and the file's
    rows as the refresh left them."""
    fig = "_static/lecture_specific/growth/fig.png"
    shared = "_static/_shared/growth/fig.png"
    repo = promoted(estate(make_repo))
    for series in ("programming", "intermediate"):
        repo.lecture(series, "growth", lecture_text("Growth", refs=[fig]))
    repo.lecture("jax", "growth_jax", lecture_text("Growth in JAX", refs=[fig]))
    for series in ("programming", "jax"):
        repo.mirror_file(series, fig, b"the growth figure")
    repo.mirror_file("intermediate", fig, b"intermediate's own figure, a different file")
    assert repo.promote("growth", "growth_jax").returncode == 0
    repo.mirror_file("programming", fig, b"the growth figure, redrawn")  # programming leads; jax falls behind
    repo.move_pin("programming")
    assert repo.promote("--refresh").returncode == 0
    stale = assets(repo)[shared]["sources"]
    assert [(i["series"], sorted(i)) for i in stale] == [
        ("programming", ["path", "series"]),
        ("intermediate", ["differs", "digest", "path", "series"]),
        ("jax", ["digest", "path", "series", "stale_since"]),
    ]
    repo.mirror_file("intermediate", fig, b"the growth figure, redrawn")  # caught up; the refresh is pending
    repo.move_pin("intermediate")
    assert (f"[asset-caught-up] lectures/{shared}: the intermediate copy now matches the pool's version"
            in repo.drift_check().stdout)
    return repo, fig, shared, stale


def test_a_shared_file_moves_to_a_different_file_that_caught_up(make_repo):
    # intermediate's copy, recorded as a different file under the name, is at
    # the pool's version, which promote judges afresh each run (the
    # drift-check's `asset-caught-up`); the switch does too, before the
    # refresh records it, so the file moves to intermediate, its row recorded
    # as current.
    repo, fig, shared, stale = differs_caught_up(make_repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert f"[{shared}] canonical moved: programming -> intermediate (still used by growth_jax)\n" in res.stdout
    record = assets(repo)[shared]
    assert record["canonical"] == "intermediate"
    assert record["digest"] == sha256(b"the growth figure, redrawn")
    # The flag and the old digest go, as for a stale copy that caught up;
    # jax's row stays as it was.
    assert record["sources"] == [{"series": "intermediate", "path": fig}, stale[2]]
    assert names_series(repo, "programming") == []
    assert repo.drift_check().returncode == 0


def test_a_caught_up_different_file_in_a_series_left_out_is_not_read(make_repo):
    # The same copy, with intermediate left out of the run (`--exclude`): the
    # run does not read it, so it is not taken, and the refusal says so,
    # rather than that intermediate holds a different file, whose remedy (a
    # copy brought up to the pool's version upstream) is already met. Run
    # without the exclusion, the switch takes it (above).
    repo, _, shared, _ = differs_caught_up(make_repo)
    before = files(repo)

    res = repo.promote("--switch", "programming", "--exclude", "intermediate")

    assert res.returncode == 1
    assert (f"       [lectures/{shared}] is canonical in programming and still used by growth_jax from other "
            "series, and no other series it is recorded in holds the pool's version (intermediate's copy is not read "
            "in this run; jax's copy is not the pool's version): bring a copy up to the pool's version upstream, so "
            "the file has a source once programming is no longer read\n") in res.stderr
    assert "holds a different file under the name" not in res.stderr
    assert files(repo) == before
    assert repo.promote("--switch", "programming").returncode == 0
    assert assets(repo)[shared]["canonical"] == "intermediate"


def test_switch_lists_what_it_leaves_guarded(make_repo):
    # C1-11: programming's copies of lectures canonical elsewhere are no longer
    # recorded, each listed, with a word when the copy had changed (the
    # drift-check's `diverged`, which nothing reports once the row is gone).
    repo = promoted(estate(make_repo))
    for series in ("intro", "programming"):
        repo.lecture(series, "solow", lecture_text("Solow"))
    repo.lecture("programming", "lake", lecture_text("Lake", refs=[COMMON]))
    assert repo.promote("lake", "solow").returncode == 0
    assert [i["series"] for i in repo.entry("lake")["sources"]] == ["intro", "programming"]
    assert repo.entry("solow")["canonical"] == "intro"
    repo.lecture("programming", "solow", lecture_text("Solow, edited in programming"))
    repo.move_pin("programming")
    assert "[diverged] lectures/solow.md" in repo.drift_check().stdout
    assert repo.promote("--refresh").returncode == 0  # the pin rule: programming's lectures at the new pin

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert ("[lake] programming's copy of lake is no longer recorded (sources); lake stays canonical in intro\n"
            in res.stdout)
    assert ("[solow] programming's copy of solow is no longer recorded (sources); solow stays canonical in intro "
            "(programming's copy had changed since it was recorded)\n") in res.stdout
    assert "2 rows on other series' lectures removed" in res.stdout
    for slug in ("lake", "solow"):
        assert [i["series"] for i in repo.entry(slug)["sources"]] == ["intro"]
        assert sorted(repo.entry(slug)["promoted_at"]) == ["intro"]
    assert names_series(repo, "programming") == []
    assert repo.drift_check().returncode == 0


def test_switch_lists_the_file_rows_it_drops(make_repo):
    # The series' rows on files canonical in other series go too, each
    # listed, with a word when its copy was behind the pool's version or a
    # different file under the name (the main test lists a current one).
    repo = promoted(estate(make_repo))
    repo.mirror_file("intro", COMMON, b"intro redrew the shared figure")  # programming's copy falls behind
    repo.move_pin("intro")
    assert repo.promote("--refresh").returncode == 0
    since = assets(repo)[SHARED_COMMON]["sources"][1]["stale_since"]
    fig = "_static/lecture_specific/solow/fig.png"
    repo.mirror_file("intro", fig, b"intro's solow figure")
    repo.mirror_file("programming", fig, b"programming's solow figure, a different file")
    for series in ("intro", "programming"):
        repo.lecture(series, "solow", lecture_text("Solow", refs=[fig]))
    assert repo.promote("solow").returncode == 0
    assert assets(repo)["_static/solow/fig.png"]["sources"][1]["differs"] is True

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert (f"[{SHARED_COMMON}] programming's copy (lectures/{COMMON}) is no longer recorded (programming's copy "
            f"was behind the pool's version, since {since}); the file stays canonical in intro\n") in res.stdout
    assert (f"[_static/solow/fig.png] programming's copy (lectures/{fig}) is no longer recorded (a different file "
            "under the name, which programming's own lectures showed; the pool's show intro's); the file stays "
            "canonical in intro\n") in res.stdout
    assert ", 1 row on other series' lectures removed, 2 rows on other series' files removed," in res.stdout
    assert names_series(repo, "programming") == []
    assert repo.drift_check().returncode == 0


def test_a_dropped_file_row_on_a_file_the_pool_takes(make_repo):
    # A file canonical in another series that only programming's lectures use
    # (a record written by hand here) becomes the pool's at the switch: the
    # row programming drops says so, rather than "stays canonical in intro".
    repo = promoted(estate(make_repo))
    repo.mirror_file("intro", OWN, b"names' own figure")
    ledger = repo.ledger()
    ledger["assets"][POOL_OWN] = {
        "canonical": "intro", "digest": sha256(b"names' own figure"),
        "sources": [{"series": "intro", "path": OWN}, {"series": "programming", "path": OWN}],
    }
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert f"[{POOL_OWN}] switched: canonical intro -> pool, only pool lectures use it\n" in res.stdout
    assert (f"[{POOL_OWN}] programming's copy (lectures/{OWN}) is no longer recorded; the file is now the "
            "pool's\n") in res.stdout
    assert assets(repo)[POOL_OWN]["canonical"] == "pool"
    assert names_series(repo, "programming") == []


def test_switch_drops_a_divergent_copy_and_the_interim_mark(make_repo):
    repo = promoted(estate(make_repo))
    repo.lecture("programming", "kesten", lecture_text("A different Kesten"))
    repo.write_canonical_map({"kesten": "jax"})
    assert repo.promote("kesten").returncode == 0
    assert repo.entry("kesten")["interim"] is True

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    # A different text under the name: said in other words than an
    # identical copy's, since the cut-over site will publish jax's text.
    assert ("[kesten] programming's own version of kesten is dropped (divergent): it differs from jax's, which the "
            "pool holds, so where programming's site lists kesten it will publish jax's text; kesten stays canonical "
            "in jax\n") in res.stdout
    assert "programming's copy of kesten is no longer recorded" not in res.stdout
    entry = repo.entry("kesten")
    assert "divergent" not in entry and "interim" not in entry
    res = repo.promote("kesten")  # the map's line now settles nothing
    assert "the map entry settles nothing and can be removed" in res.stdout


def test_switch_says_a_divergent_copy_had_changed(make_repo):
    # programming lists its own kesten, which the canonical map settles for
    # jax: its copy is recorded as divergent, which R6 takes as programming's
    # own (the switch drops it, listed). A divergent copy that changed since
    # it was recorded says so, as a watched copy's row does: nothing reports
    # it once the row is gone.
    repo = promoted(estate(make_repo))
    repo.lecture("programming", "kesten", lecture_text("A different Kesten"))
    repo.toc("programming", ["numba", "pandas_panel", "autodiff", "names", "kesten"])
    repo.write_canonical_map({"kesten": "jax"})
    assert repo.promote("--toc", "programming").returncode == 0
    assert repo.drift_check("--accept-toc", "programming").returncode == 0
    assert [i["series"] for i in repo.entry("kesten")["divergent"]] == ["programming"]
    repo.lecture("programming", "kesten", lecture_text("A different Kesten, edited again"))
    repo.move_pin("programming")
    assert repo.promote("--refresh").returncode == 0  # the pin rule: programming's lectures at the new pin

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert ("[kesten] programming's own version of kesten is dropped (divergent): it differs from jax's, which the "
            "pool holds, so where programming's site lists kesten it will publish jax's text; kesten stays canonical "
            "in jax (programming's copy had changed since it was recorded)\n") in res.stdout


ALPHA = "@article{Alpha2000,\n  title = {A},\n  journal = {J},\n  year = {2000}\n}\n"
BETA = "@book{Beta2001,\n  title = {B},\n  publisher = {P},\n  year = {2001}\n}\n"


def test_switch_runs_the_bibliographys_cutover_check(make_repo):
    # R5 (K4): tools/bib-merge --cutover-check passes the series: no key it
    # holds is held, and the import's record was written from its file at
    # the pin being frozen (QuantEcon/project-monorepo#163). It runs for
    # every series, and fails closed.
    repo = promoted(estate(make_repo))
    repo.bib_rulings(["intro", "programming"])
    repo.bib("intro", ALPHA)
    repo.bib("programming", ALPHA + BETA)
    repo.pool("_static/quant-econ.bib").write_text("", encoding="utf-8")
    assert repo.bib_merge("--write").returncode == 0
    recorded = repo.pool("_static/quant-econ.bib").read_text(encoding="utf-8")
    before = files(repo)

    # programming's file moved since the import's record was written.
    repo.bib("programming", ALPHA + BETA.replace("{B}", "{B, revised}"))
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr.startswith(
        "error: programming cannot be switched yet, so nothing was written:\n"
        "       [sync/bib.yml] the bibliography's cutover check refuses programming: its file at the "
        "pin being frozen (mirror/programming/lectures/_static/quant-econ.bib, digest "
    )
    assert ("the nightly import has not taken it, or its refresh pull request has not merged. Do what it says "
            "(tonight's import and its refresh pull request take a series' file; `tools/bib-merge --propose` prints "
            "a sealed stub for a held key), then switch again\n") in res.stderr
    assert files(repo) == before

    # A key it holds is held: a pull request changed the pool's entry, and
    # programming's copy moved too.
    repo.pool("_static/quant-econ.bib").write_text(recorded.replace("{B}", "{B, the pool's}"), encoding="utf-8")
    assert repo.bib_merge("--write").returncode == 2
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert "`Beta2001` is held for a maintainer: a pull request changed it since the import last took it" in res.stderr

    # Settled: the pool's entry made equal to programming's copy, and the import run.
    repo.pool("_static/quant-econ.bib").write_text(recorded.replace("{B}", "{B, revised}"), encoding="utf-8")
    assert repo.bib_merge("--write").returncode == 0

    # Fails closed: a check that exits with anything but 0 or 1 refuses.
    tool = repo.root / "tools" / "bib-merge"
    real = tool.read_text(encoding="utf-8")
    tool.write_text("import sys\nprint('it broke', file=sys.stderr)\nsys.exit(3)\n", encoding="utf-8")
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert ("[sync/bib.yml] the bibliography's cutover check failed (exit 3: it broke): run "
            "`tools/bib-merge --cutover-check programming` by hand, after `tools/sync`, to see why\n") in res.stderr
    tool.write_text(real, encoding="utf-8")

    # A sync/bib.yml the check cannot read refuses too, whatever promote
    # would make of it: `series` not a list, or the file missing.
    rulings = repo.root / "sync" / "bib.yml"
    kept = rulings.read_text(encoding="utf-8")
    snapshot = files(repo)
    for broken in ("series: programming\nrulings: {}\n", None):
        if broken is None:
            rulings.unlink()
        else:
            rulings.write_text(broken, encoding="utf-8")
        res = repo.promote("--switch", "programming")
        assert res.returncode == 1, res.stdout
        assert "[sync/bib.yml] the bibliography's cutover check failed (exit 2: " in res.stderr
        unchanged = lambda fs: {k: v for k, v in fs.items() if k != "sync/bib.yml"}  # noqa: E731
        assert unchanged(files(repo)) == unchanged(snapshot)
    rulings.write_text(kept, encoding="utf-8")

    # A series not listed whose mirror holds a bibliography is refused: the
    # import never read its file.
    repo.bib_rulings(["intro"])
    res = repo.bib_merge("--write")
    assert res.returncode == 0, res.stdout
    assert ("[info:series-unlisted] programming: its mirror holds mirror/programming/lectures/_static/quant-econ.bib, "
            "and sync/bib.yml's `series` does not list it") in res.stdout
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert ("the bibliography's cutover check refuses programming: its mirror holds "
            "mirror/programming/lectures/_static/quant-econ.bib, and sync/bib.yml's `series` does not list it: add "
            "it to `series`") in res.stderr

    # Listed again and imported: it passes.
    repo.bib_rulings(["intro", "programming"])
    assert repo.bib_merge("--write").returncode == 0
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stdout + res.stderr


def test_the_cutover_check_that_cannot_run_refuses(make_repo, monkeypatch):
    # R5 fails closed in-process too: a check that cannot be started, and
    # one with neither pybtex nor uv to run it, are refusals.
    promote = load_promote(promoted(estate(make_repo)))
    monkeypatch.setattr(promote.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no such file")))
    assert promote.bib_cutover_problem("programming") == (
        "the bibliography's cutover check could not be started (no such file): run `tools/bib-merge --cutover-check "
        "programming` by hand, after `tools/sync`, to see why"
    )
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None)
    monkeypatch.setattr(promote.shutil, "which", lambda name, *a, **k: None)
    assert promote.bib_cutover_problem("programming").startswith(
        "the bibliography's cutover check cannot run here (no uv, and no pybtex): run `tools/bib-merge"
    )


TOC_COMMAND = ("`tools/promote --toc programming` with the refresh's exclusions (`--exclude $PROMOTE_EXCLUDE`, from "
               ".github/workflows/drift-check.yml)")


def new_lecture_in_the_toc(repo):
    """programming writes a lecture and lists it in its toc, and its pin
    moves: the drift-check's `toc-changed`, which a person settles (no
    nightly refresh does)."""
    repo.lecture("programming", "brand_new", lecture_text("Brand new"))
    repo.toc("programming", ["numba", "pandas_panel", "autodiff", "names", "brand_new"])
    repo.move_pin("programming")
    assert "[toc-changed] programming: lectures/_toc.yml changed" in repo.drift_check().stdout
    return repo


def test_switch_refuses_a_toc_it_has_not_recorded(make_repo):
    # R6: once programming is cut over nothing reads its toc (the toc watch,
    # the names check and the sites check all skip it), so a lecture it newly
    # lists would be left out of the pool for good, with clean checks. The
    # switch refuses until the toc's change is settled as the drift-check's
    # issue says: promote what follows it, then record it.
    repo = promoted(estate(make_repo))
    recorded = yaml.safe_load((repo.root / "sync" / "toc.yml").read_text(encoding="utf-8"))["programming"]["sha"]
    old = repo.pin("programming")
    new_lecture_in_the_toc(repo)
    pin = repo.pin("programming")
    header = "error: programming cannot be switched yet, so nothing was written:\n"
    refusal = (
        f"       [sync/toc.yml] records programming's lectures/_toc.yml at {recorded[:7]}, and its toc at its pin "
        f"{pin[:7]} differs (the drift-check's `toc-changed`): once programming is cut over nothing reads its toc, "
        "so a lecture it newly lists would never reach the pool. Bring what follows the toc into step first: "
        f"{TOC_COMMAND} promotes a lecture newly listed and retires one dropped, and `sites/programming/_toc.yml` "
        "follows the toc if it copies it (a deliberate divergence needs neither); then record the toc with "
        "`tools/drift-check --accept-toc programming`\n"
    )
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    lagging = earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, pin)
    assert res.stderr == header + lagging + refusal + PIN_NOTE
    assert files(repo) == before

    # Promoted but not recorded: still refused, since the toc's change is
    # still outstanding.
    assert repo.promote("--toc", "programming").returncode == 0
    assert repo.entry("brand_new")["canonical"] == "programming"
    before = files(repo)
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr == header + refusal  # --toc promoted every lecture it lists at the pin
    assert files(repo) == before

    # Recorded: the switch takes the new lecture with the rest.
    assert repo.drift_check("--accept-toc", "programming").returncode == 0
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert "[brand_new] switched: canonical programming -> pool" in res.stdout
    assert repo.entry("brand_new")["canonical"] == "pool"
    assert repo.drift_check().returncode == 0


def test_switch_refuses_a_recorded_toc_listing_a_lecture_the_pool_lacks(make_repo):
    # R6, the other half: a toc recorded before what it lists was promoted
    # (the drift-check's `toc-unpromoted`) is refused too, naming the lecture.
    repo = promoted(estate(make_repo))
    old = repo.pin("programming")
    new_lecture_in_the_toc(repo)
    assert repo.drift_check("--accept-toc", "programming").returncode == 0
    assert ("[toc-unpromoted] programming: the accepted lectures/_toc.yml lists 1 lecture(s) the pool does not "
            "hold: brand_new") in repo.drift_check().stdout
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        + earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, repo.pin("programming"))
        + "       [lectures/brand_new.md] is listed in programming's lectures/_toc.yml and is not in the pool (the "
        "drift-check's `toc-unpromoted`): once programming is cut over nothing reads its toc, so it would never "
        f"reach the pool. Promote it first: {TOC_COMMAND}\n" + PIN_NOTE
    )
    assert files(repo) == before
    assert repo.promote("--toc", "programming").returncode == 0
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert repo.entry("brand_new")["canonical"] == "pool"


def test_switch_refuses_a_watched_toc_gone_upstream(make_repo):
    # R6: a watched toc gone at the pin (the drift-check's `toc-removed`) is
    # settled first; nothing it listed can be checked.
    repo = promoted(estate(make_repo))
    (repo.root / "mirror" / "programming" / "lectures" / "_toc.yml").unlink()
    repo.move_pin("programming")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr.endswith(
        "       [sync/toc.yml] watches programming's lectures/_toc.yml, which is gone at its pin "
        f"{repo.pin('programming')[:7]} (the drift-check's `toc-removed`): settle what replaced it upstream, and "
        "what follows it here, first\n" + PIN_NOTE
    )
    assert files(repo) == before


def name_shared(slug, holder):
    """R6's refusal line for a lecture programming lists whose pool entry is
    ``holder``'s and records no copy of programming's."""
    return (
        f"       [lectures/{slug}.md] is listed in programming's lectures/_toc.yml, and the pool's {slug} is canonical "
        f"in {holder} with no copy of programming's recorded. Once programming is cut over nothing reads its toc: "
        f"if programming's {slug} is a different lecture (the drift-check's `name-shared`), it would be lost "
        f"unseen, and its site would publish {holder}'s {slug} under the name. Reconcile it in programming first, "
        "as the drift-check's issue says (rename one copy with a redirect, or merge the two into one lecture); "
        f"then, or now if it is the same lecture, record programming's copy: {TOC_COMMAND}\n"
    )


def test_switch_refuses_a_listed_name_the_pool_holds_as_another_series_lecture(make_repo):
    # R6 (review D1): in the pool by name is not enough. programming writes
    # its own lake, a different lecture from intro's (canonical intro in the
    # pool), and lists it. `--toc programming` refuses it as a same-name
    # collision; the toc is recorded all the same (re-accepting clears
    # `toc-changed` and promotes nothing), leaving `name-shared` open. The
    # switch would close it unseen: programming's lake lost, its site
    # publishing intro's under the name. Refused, nothing written.
    repo = promoted(estate(make_repo))
    repo.lecture("programming", "lake", lecture_text("Programming's own lake, a different lecture"))
    repo.toc("programming", ["numba", "pandas_panel", "autodiff", "names", "lake"])
    repo.move_pin("programming")
    res = repo.promote("--toc", "programming")
    assert res.returncode == 1 and "[lake] FAILED: lake.md differs across series" in res.stderr
    assert repo.drift_check("--accept-toc", "programming").returncode == 0
    drift = repo.drift_check().stdout
    assert ("[name-shared] lectures/lake.md: programming and intro both publish a lecture named lake, and they are "
            "different lectures") in drift
    assert "[toc-" not in drift
    refusal = "error: programming cannot be switched yet, so nothing was written:\n" + name_shared("lake", "intro")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == refusal
    assert files(repo) == before

    # Reconciled upstream (the two merged into intro's lecture): the same
    # lecture under the name, which the drift-check no longer reports, but
    # programming's copy is not recorded until `--toc` records it, and the
    # switch takes only what the pool records as programming's.
    repo.lecture("programming", "lake", lecture_text("Lake", refs=[COMMON]))
    old = repo.pin("programming")
    repo.move_pin("programming", 3)
    assert repo.drift_check().returncode == 0
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        + earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, repo.pin("programming"))
        + name_shared("lake", "intro") + PIN_NOTE
    )
    assert repo.promote("--toc", "programming").returncode == 0
    assert [i["series"] for i in repo.entry("lake")["sources"]] == ["intro", "programming"]

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert ("[lake] programming's copy of lake is no longer recorded (sources); lake stays canonical in intro\n"
            in res.stdout)
    assert repo.entry("lake")["canonical"] == "intro"
    assert names_series(repo, "programming") == []
    assert repo.drift_check().returncode == 0


def test_switch_reads_the_toc_of_a_series_it_does_not_watch(make_repo):
    # R6 for a series with no toc watch (no sync/toc.yml entry): there is no
    # recorded toc to compare, but each lecture its toc lists is still
    # checked, so one the pool lacks is refused, and so is a name the pool
    # holds as another series' lecture.
    repo = promoted(estate(make_repo))
    toc_state = repo.root / "sync" / "toc.yml"
    recorded = yaml.safe_load(toc_state.read_text(encoding="utf-8"))
    del recorded["programming"]
    toc_state.write_text(yaml.safe_dump(recorded, sort_keys=False), encoding="utf-8")
    repo.lecture("programming", "brand_new", lecture_text("Brand new"))
    repo.lecture("programming", "lake", lecture_text("Programming's own lake, a different lecture"))
    repo.toc("programming", ["numba", "pandas_panel", "autodiff", "names", "brand_new", "lake"])
    old = repo.pin("programming")
    repo.move_pin("programming")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        + earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, repo.pin("programming"))
        + "       [lectures/brand_new.md] is listed in programming's lectures/_toc.yml and is not in the pool (the "
        "drift-check's `toc-unpromoted`): once programming is cut over nothing reads its toc, so it would never "
        f"reach the pool. Promote it first: {TOC_COMMAND}\n"
        + name_shared("lake", "intro") + PIN_NOTE
    )
    assert files(repo) == before


def test_a_malformed_entry_is_r3s_alone(make_repo):
    # An entry canonical in programming that records no copy of programming's
    # is R3's malformed ledger; R6 takes an entry canonical in the series as
    # its own, so it does not report the lecture again as another's.
    repo = promoted(estate(make_repo))
    ledger = repo.ledger()
    ledger["lectures/numba.md"]["sources"] = []
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        "       [lectures/numba.md] records no copy of programming's under `sources`: the ledger is malformed; "
        "restore it from git\n"
    )
    assert files(repo) == before


# --------------------------------------------------------------------------- #
# The re-run                                                                  #
# --------------------------------------------------------------------------- #
def not_compared(pin, moved):
    """What the re-run says on every pin it accepts: what it did not compare."""
    return (
        "programming: only the switched lectures' text was compared. Not compared: their files (figures, data, "
        f"includes), and any lecture programming added since the switch. Read `git diff {pin[:12]} {moved[:12]} -- "
        "lectures/` in programming's repository and port what the pool needs by pull request; a later change in "
        "programming is for the two-week watch (QuantEcon/project-monorepo#82) to catch"
    )


def test_pin_moves_between_switch_and_merge(make_repo):
    # C3-1: a sync re-pins programming between the cutover pull request's
    # last regeneration and its merge. The drift-check's issue asks for the
    # re-run, which accepts a pin under which no switched lecture changed,
    # and refuses one under which one did, unless --accept-pin.
    repo = promoted(estate(make_repo))
    assert repo.promote("--switch", "programming").returncode == 0
    pin, when = repo.pin("programming"), today()
    ledger = repo.ledger_path.read_bytes()
    repo.move_pin("programming")  # a checklist commit: no lecture changed
    moved = repo.pin("programming")
    res = repo.drift_check()
    assert res.returncode == 1 and "[cutover-pin]" in res.stdout

    before = files(repo)
    res = repo.promote("--switch", "programming", "--dry-run")
    assert res.returncode == 0 and files(repo) == before
    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert res.stdout.splitlines() == [
        f"programming: cut over at {pin} ({when}); its pin moved to {moved} after the switch, accepted on {today()} "
        "(the text of each of the 4 switched lectures is unchanged since the switch, and nothing else was "
        "compared; the mark's pin, the page-history boundary, is unchanged); no file in lectures/ changed",
        not_compared(pin, moved),
        f"programming: check that the accepted pin {moved} comes after the mark's pin {pin} in programming's "
        "history: this tool works offline and cannot check a pin's ancestry",
    ]
    marks = yaml.safe_load((repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8"))["series"]
    assert marks["programming"]["cutover"] == {"date": when, "pin": pin, "accepted": {"pin": moved, "date": today()}}
    assert repo.ledger_path.read_bytes() == ledger  # switched_at never moves
    assert repo.drift_check().returncode == 0

    # Again, and this time a switched lecture changed: refused, and listed.
    repo.lecture("programming", "numba", gpu_lecture("Numba, revised after the switch"))
    repo.move_pin("programming", n=3)
    later = repo.pin("programming")
    before = files(repo)
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr == (
        f"error: programming's pin moved after its switch, from {moved} to {later}, and 1 switched lecture changed "
        "in programming since: the pool does not have that change. Nothing was written.\n"
        f"       [lectures/numba.md] programming's copy changed since the switch at {pin[:7]}\n"
        f"       Port each change into the pool by pull request (`git diff {moved[:12]} {later[:12]} -- lectures/` in "
        "programming's repository shows them), or decide to drop it; then run `tools/promote --switch programming "
        f"--accept-pin`, which records {later} as `accepted`. The mark's pin, the page-history boundary, never "
        "changes.\n"
    )
    assert files(repo) == before

    res = repo.promote("--switch", "programming", "--accept-pin")
    assert res.returncode == 0, res.stderr
    assert ("accepted on " + today() + " (1 switched lecture changed since, which --accept-pin says was ported into "
            "the pool or dropped: numba; the mark's pin, the page-history boundary, is unchanged)") in res.stdout
    assert not_compared(pin, later) + "\n" in res.stdout
    marks = yaml.safe_load((repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8"))["series"]
    assert marks["programming"]["cutover"] == {"date": when, "pin": pin, "accepted": {"pin": later, "date": today()}}
    assert repo.ledger_path.read_bytes() == ledger

    # Back at the mark's own pin, the accepted pin goes.
    repo.write_state({**{k: repo.pin(k) for k in repo.order}, "programming": pin})
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    marks = yaml.safe_load((repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8"))["series"]
    assert marks["programming"]["cutover"] == {"date": when, "pin": pin}


def test_the_re_run_refuses_a_switched_lecture_gone_from_the_series(make_repo):
    # A switched lecture the series removed or renamed in the window is a
    # change the pool does not have either: listed with a changed one.
    repo = promoted(estate(make_repo))
    assert repo.promote("--switch", "programming").returncode == 0
    pin = repo.pin("programming")
    (repo.root / "mirror" / "programming" / "lectures" / "autodiff.md").unlink()
    repo.lecture("programming", "numba", gpu_lecture("Numba, revised in the window"))
    repo.move_pin("programming")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert ("and 2 switched lectures changed in programming since: the pool does not have those changes. Nothing "
            "was written.\n"
            f"       [lectures/autodiff.md] programming's copy is gone since the switch at {pin[:7]}\n"
            f"       [lectures/numba.md] programming's copy changed since the switch at {pin[:7]}\n") in res.stderr
    assert files(repo) == before
    res = repo.promote("--switch", "programming", "--accept-pin")
    assert res.returncode == 0, res.stderr
    assert "which --accept-pin says were ported into the pool or dropped: autodiff, numba;" in res.stdout


def test_the_re_run_says_what_it_did_not_compare(make_repo):
    # Departure (b), the messaging: the re-run compares the switched lectures'
    # text only, as the design specifies. A file the switch handed to the
    # pool, the shared include, and a lecture new in the series all change in
    # the window; the pin is accepted, and the line says what was not compared
    # and gives the diff to read, instead of reading as an all-clear.
    repo = promoted(estate(make_repo))
    assert repo.promote("--switch", "programming").returncode == 0
    pin = repo.pin("programming")
    ledger = repo.ledger_path.read_bytes()
    repo.mirror_file("programming", OWN, b"names' own figure, redrawn in the window")
    repo.mirror_file("programming", "_admonition/gpu.md", GPU_V2)
    repo.lecture("programming", "brand_new", lecture_text("Brand new"))
    repo.move_pin("programming")
    moved = repo.pin("programming")

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert "no switched lecture changed" not in res.stdout
    assert ("(the text of each of the 4 switched lectures is unchanged since the switch, and nothing else was "
            "compared;") in res.stdout
    assert not_compared(pin, moved) + "\n" in res.stdout
    assert repo.ledger_path.read_bytes() == ledger


def test_the_re_run_refuses_a_canonical_map_line_naming_the_series(make_repo):
    # A sync/canonical.yml line naming programming, back after its switch (a
    # pull request from before the cutover, merged after it, say): the
    # records disagree with the mark (the drift-check's `cutover-record`), and
    # the refresh sends the operator to the switch. The re-run refuses it, as
    # R2 does at the switch, before its own path and before the records-back
    # refusal, with the remedy for a cut-over series: remove the line.
    repo = promoted(estate(make_repo))
    stale = repo.ledger()["lectures/numba.md"]
    assert repo.promote("--switch", "programming").returncode == 0
    pin = repo.pin("programming")
    switched = repo.ledger_path.read_bytes()
    repo.write_canonical_map({"numba": "programming"})
    res = repo.drift_check()
    assert res.returncode == 2 and "[cutover-record]" in res.stdout
    assert ("sync/canonical.yml names programming for numba, and programming is cut over: run `tools/promote "
            "--switch programming`") in res.stdout
    res = repo.promote("--refresh")
    assert res.returncode == 1 and "For programming, run `tools/promote --switch programming`.\n" in res.stderr
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    refused = (
        "error: programming is cut over (`cutover:` in sync/manifest.yml), but sync/canonical.yml names it:\n"
        "       [sync/canonical.yml] names programming for numba\n"
        "       Remove the line: a cut-over series' lectures are the pool's and no run reads its copies, so a line "
        "naming it settles no collision. Then run `tools/promote --switch programming` again.\n"
    )
    assert res.stderr == refused + "       Nothing was written.\n"
    assert files(repo) == before

    # Beside records that came back too: both are said, each with its remedy.
    restored = yaml.safe_load(switched)
    restored["lectures/numba.md"] = stale
    repo.ledger_path.write_text(yaml.safe_dump(restored, sort_keys=False), encoding="utf-8")
    before = files(repo)
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr.startswith(refused + "error: programming is cut over (`cutover:` in sync/manifest.yml), and 3 "
                                 "lectures switched from it are the pool's, but programming's records are back")
    assert res.stderr.count("Nothing was written.") == 1 and "Revert its merge commit" in res.stderr
    assert files(repo) == before

    repo.ledger_path.write_bytes(switched)
    (repo.root / "sync" / "canonical.yml").unlink()
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert res.stdout == (f"programming: already cut over at {pin} ({today()}), at its pin; no file in lectures/ "
                          "changed\n")
    assert repo.drift_check().returncode == 0


def test_a_series_that_owned_nothing_refuses_a_canonical_map_line_on_a_re_run(make_repo):
    # A series that owned no lecture at its switch (its one lecture canonical
    # in intro, its copy recorded there) has none switched from it, and no
    # records once it is cut over. A sync/canonical.yml line naming it is
    # still the line of a cut-over series: refused on a re-run, not passed
    # over by the re-run's own path.
    repo = make_repo(["intro", "programming"])
    for series in repo.order:
        repo.lecture(series, "lake", lecture_text("Lake"))
        repo.toc(series, ["lake"])
        assert repo.promote("--toc", series).returncode == 0
    assert repo.drift_check("--accept-toc", *repo.order).returncode == 0
    assert repo.entry("lake")["canonical"] == "intro"
    assert repo.promote("--switch", "programming").returncode == 0
    pin = repo.pin("programming")
    assert names_series(repo, "programming") == []
    assert "switched_at" not in repo.entry("lake")
    repo.write_canonical_map({"lake": "programming"})
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming is cut over (`cutover:` in sync/manifest.yml), but sync/canonical.yml names it:\n"
        "       [sync/canonical.yml] names programming for lake\n"
        "       Remove the line: a cut-over series' lectures are the pool's and no run reads its copies, so a line "
        "naming it settles no collision. Then run `tools/promote --switch programming` again.\n"
        "       Nothing was written.\n"
    )
    assert files(repo) == before

    (repo.root / "sync" / "canonical.yml").unlink()
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert res.stdout == (f"programming: already cut over at {pin} ({today()}), at its pin; no file in lectures/ "
                          "changed\n")


def last_source(make_repo):
    """intro and programming own lectures, and dp republishes programming's
    numba. intro is cut over, so programming is the last series that owns
    lectures: once it is marked, no series is canonical-eligible."""
    repo = make_repo(["intro", "programming", "dp"], consumers=("dp",))
    repo.lecture("intro", "lake", lecture_text("Lake"))
    for series in ("programming", "dp"):
        repo.lecture(series, "numba", lecture_text("Numba"))
    repo.lecture("programming", "names", lecture_text("Names"))
    repo.toc("intro", ["lake"])
    repo.toc("programming", ["numba", "names"])
    repo.toc("dp", ["numba"])
    for series in repo.order:
        res = repo.promote("--toc", series)
        assert res.returncode == 0, res.stdout + res.stderr
    assert repo.drift_check("--accept-toc", *repo.order).returncode == 0
    assert repo.promote("--switch", "intro").returncode == 0
    return repo


def test_the_last_series_to_cut_over_switches_again(make_repo):
    # Once programming, the last series that owns lectures, is marked, no
    # series is left to promote from. A promotion run says so (a usage
    # error), as before; the switch is not a promotion run. It completes a
    # mark written by hand, re-runs and takes --accept-pin for the last
    # series as for any other, and a consumer still switches after it.
    repo = last_source(make_repo)
    pin = repo.pin("programming")
    path = repo.root / "sync" / "manifest.yml"
    stanza = "  programming:\n    repo: test/programming\n"
    path.write_text(path.read_text(encoding="utf-8").replace(
        stanza, stanza + f"    cutover: {{date: '2026-12-10', pin: {pin}}}\n"), encoding="utf-8")

    res = repo.promote("--switch", "programming")

    assert res.returncode == 0, res.stderr
    assert res.stdout.endswith(f"cut over at {pin} (2026-12-10), the mark written by hand; no file in lectures/ "
                               "changed\n")
    assert repo.entry("numba")["canonical"] == "pool" and names_series(repo, "programming") == []
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert res.stdout == (f"programming: already cut over at {pin} (2026-12-10), at its pin; no file in lectures/ "
                          "changed\n")

    repo.lecture("programming", "numba", lecture_text("Numba, revised after the switch"))
    repo.move_pin("programming")
    moved = repo.pin("programming")
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert "and 1 switched lecture changed in programming since" in res.stderr
    res = repo.promote("--switch", "programming", "--accept-pin")
    assert res.returncode == 0, res.stderr
    marks = yaml.safe_load(path.read_text(encoding="utf-8"))["series"]
    assert marks["programming"]["cutover"] == {
        "date": "2026-12-10", "pin": pin, "accepted": {"pin": moved, "date": today()},
    }

    for args in (["--refresh"], ["numba"], ["--toc", "dp"]):
        res = repo.promote(*args)
        assert res.returncode == 2
        assert "every canonical-eligible series is excluded — nothing can be promoted." in res.stderr
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert repo.drift_check().returncode == 0


def test_a_hand_written_mark_completes_the_switch(make_repo):
    # A stanza the switch cannot edit: it writes nothing and prints the line;
    # written by hand, at the pin, the re-run completes the switch and leaves
    # the line as it is. A mistyped pin is refused, as for a consumer.
    repo = promoted(estate(make_repo))
    path = repo.root / "sync" / "manifest.yml"
    plain = path.read_text(encoding="utf-8")
    stanza = "  programming:\n    repo: test/programming\n"
    path.write_text(plain.replace(stanza, "  programming: {repo: test/programming}\n"), encoding="utf-8")
    pin = repo.pin("programming")
    before = files(repo)

    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert "error: cannot write programming's mark into sync/manifest.yml: no line `programming:` on its own" in res.stderr
    assert f"         cutover: {{date: '{today()}', pin: {pin}}}\n" in res.stderr
    assert files(repo) == before

    typo = pin[:-1] + ("0" if pin[-1] != "0" else "1")
    block = stanza + f"    cutover:\n      date: '2026-12-10'\n      pin: {typo}\n"
    path.write_text(plain.replace(stanza, block), encoding="utf-8")
    before = files(repo)
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert (f"error: programming's `cutover:` mark in sync/manifest.yml names pin {typo}, but programming's pin in "
            f"sync/state.yml is {pin}, and programming's records are still there (4 lectures canonical in "
            "programming, 4 files' records naming programming in sync/ledger.yml and its toc watch in "
            "sync/toc.yml), which the switch hands to the pool or removes before it writes a mark") in res.stderr
    assert "Revert its merge commit" in res.stderr
    assert files(repo) == before

    path.write_text(plain.replace(stanza, block.replace(typo, pin)), encoding="utf-8")
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert f"cut over at {pin} (2026-12-10), the mark written by hand; no file in lectures/ changed" in res.stdout
    assert path.read_text(encoding="utf-8") == plain.replace(stanza, block.replace(typo, pin))
    assert repo.entry("numba")["canonical"] == "pool"
    assert repo.drift_check().returncode == 0


def test_a_hand_written_mark_beside_a_canonical_map_line_meets_r2(make_repo):
    # A mark written by hand beside the records is a first switch, not yet
    # done: a sync/canonical.yml line naming the series meets R2, with R2's
    # remedy (settle the collision upstream, then delete the line), as it
    # would with no mark. The remedy for a cut-over series' line (remove it)
    # would leave the collision unsettled and the lecture interim.
    repo = promoted(estate(make_repo))
    repo.lecture("programming", "mccall_model", lecture_text("A different McCall"))
    repo.write_canonical_map({"mccall_model": "programming"})
    assert repo.promote("mccall_model").returncode == 0
    assert repo.entry("mccall_model")["interim"] is True
    unmarked = repo.promote("--switch", "programming")
    path = repo.root / "sync" / "manifest.yml"
    stanza = "  programming:\n    repo: test/programming\n"
    path.write_text(path.read_text(encoding="utf-8").replace(
        stanza, stanza + f"    cutover: {{date: '2026-12-10', pin: {repo.pin('programming')}}}\n"), encoding="utf-8")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == unmarked.returncode == 1
    assert res.stderr == unmarked.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        "       [sync/canonical.yml] names programming for mccall_model: settle the collision it settles upstream "
        "(a rename or a merge) and delete the line first, since after the switch no series' copy competes for the "
        "name\n"
        "       [lectures/mccall_model.md] is interim: canonical in programming over differing copies "
        "(intermediate) by sync/canonical.yml; settle the collision upstream first\n"
    )
    assert files(repo) == before


def test_a_hand_written_mark_beside_lagging_pins_says_to_take_its_line_out(make_repo):
    # Review P2: programming's pin moves with nothing changed, and its mark
    # is written by hand at that pin (README's path for a stanza the switch
    # cannot edit). The pin rule refuses and asks for a local refresh, which
    # refuses beside the mark and sends the operator back to the switch. So
    # the note says to run the refresh with the line out and put it back;
    # followed, the switch completes the mark.
    hand = (", with programming's `cutover:` line taken out of sync/manifest.yml and put back as it was afterwards "
            "(the refresh refuses to run beside the mark while programming's records remain)")
    stanza = "  programming:\n    repo: test/programming\n"

    def hand_marked(repo):
        path = repo.root / "sync" / "manifest.yml"
        plain = path.read_text(encoding="utf-8")
        marked = plain.replace(stanza, stanza + f"    cutover: {{date: '2026-12-10', pin: {repo.pin('programming')}}}\n")
        path.write_text(marked, encoding="utf-8")
        return path, plain, marked

    repo = promoted(estate(make_repo))
    old = repo.pin("programming")
    repo.move_pin("programming")
    pin = repo.pin("programming")
    path, plain, marked = hand_marked(repo)
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert res.stderr == (
        "error: programming cannot be switched yet, so nothing was written:\n"
        + earlier_pin(["autodiff", "names", "numba", "pandas_panel"], old, pin)
        + PIN_NOTE.replace(" locally first,", " locally first" + hand + ",", 1)
    )
    assert files(repo) == before
    res = repo.promote("--refresh")  # beside the mark the refresh refuses: why the line comes out
    assert res.returncode == 1 and "`tools/promote --switch programming`" in res.stderr
    assert files(repo) == before

    path.write_text(plain, encoding="utf-8")
    assert repo.promote("--refresh").returncode == 0
    assert pool_files(repo) == pool_files_of(before)
    path.write_text(marked, encoding="utf-8")
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert f"cut over at {pin} (2026-12-10), the mark written by hand; no file in lectures/ changed" in res.stdout
    assert path.read_text(encoding="utf-8") == marked
    assert names_series(repo, "programming") == []
    assert repo.drift_check().returncode == 0

    # A change the pool has not taken, beside a hand-written mark: the
    # refresh note's local refresh says the same.
    repo = promoted(estate(make_repo))
    repo.lecture("programming", "numba", gpu_lecture("Numba, edited"))
    repo.move_pin("programming")
    hand_marked(repo)
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr.endswith(
        "       " + REFRESH_NOTE.replace("after `tools/sync`)", "after `tools/sync`" + hand + ")", 1) + "\n"
    )


def test_records_back_beside_switched_lectures_are_refused(make_repo):
    # A pull request from before the cutover, merged after it, brings
    # programming's records back: switching them again would make whatever
    # text it brought the pool's. A switched ledger without its mark would
    # move the boundary. Both are refused, naming the remedy.
    repo = promoted(estate(make_repo))
    stale = repo.ledger_path.read_bytes()
    manifest = (repo.root / "sync" / "manifest.yml").read_bytes()
    assert repo.promote("--switch", "programming").returncode == 0
    switched = repo.ledger_path.read_bytes()
    restored = yaml.safe_load(switched)
    restored["lectures/numba.md"] = yaml.safe_load(stale)["lectures/numba.md"]  # the stale pull request's
    repo.ledger_path.write_text(yaml.safe_dump(restored, sort_keys=False), encoding="utf-8")
    before = files(repo)

    res = repo.promote("--switch", "programming")

    assert res.returncode == 1
    assert ("error: programming is cut over (`cutover:` in sync/manifest.yml), and 3 lectures switched from it are "
            "the pool's, but programming's records are back (1 lecture canonical in programming in sync/ledger.yml)"
            ) in res.stderr
    assert "Revert its merge commit" in res.stderr
    assert files(repo) == before

    repo.ledger_path.write_bytes(switched)
    (repo.root / "sync" / "manifest.yml").write_bytes(manifest)  # the mark lost
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr == INTERRUPTED


NO_MARK_REMEDY = (
    "the switch writes programming's mark last, so a switch interrupted before it leaves these records without one: "
    "restore sync/ with `git checkout -- sync/` and run `tools/promote --switch programming` again (if this state "
    "was committed, revert the commit that brought it instead of the checkout)"
)
INTERRUPTED = (
    "error: 4 lectures were switched from programming (`switched_at`), but programming has no `cutover:` mark in "
    f"sync/manifest.yml: {NO_MARK_REMEDY}. This run writes no mark beside them, since a new mark could move the "
    "page-history boundary. Nothing was written.\n"
)


def load_promote(repo):
    """The scratch repository's tools/promote, imported: its paths are that
    repository's."""
    loader = importlib.machinery.SourceFileLoader("qe_promote_interrupted", str(repo.root / "tools" / "promote"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_a_switch_interrupted_before_its_mark(make_repo, capsys):
    # The switch writes the ledger, then the toc, then the mark: once the mark
    # is there everything else is done. Interrupted before the mark, it leaves
    # switched records with no mark, which the re-run, the refresh and the
    # drift-check refuse with one remedy, true for this state: no git history
    # holds a mark to restore, and `git checkout -- sync/` and the switch again
    # complete it.
    repo = promoted(estate(make_repo))
    before = files(repo)
    promote = load_promote(repo)
    real, written = promote.atomic_write, []

    class Interrupted(Exception):
        pass

    def atomic_write(path, data):
        if path == promote.MANIFEST_PATH:
            raise Interrupted
        written.append(path.relative_to(promote.REPO_ROOT).as_posix())
        real(path, data)

    promote.atomic_write = atomic_write
    with pytest.raises(Interrupted):
        promote.main(["--switch", "programming", "--no-history"])
    capsys.readouterr()

    assert written == ["sync/ledger.yml", "sync/toc.yml"]  # the mark last
    half = files(repo)
    assert half["sync/manifest.yml"] == before["sync/manifest.yml"]
    assert repo.entry("numba")["canonical"] == "pool"
    res = repo.promote("--switch", "programming")
    assert res.returncode == 1
    assert res.stderr == INTERRUPTED
    res = repo.promote("--refresh")
    assert res.returncode == 1 and f"For programming, {NO_MARK_REMEDY}.\n" in res.stderr
    res = repo.drift_check()
    assert res.returncode == 2
    assert ("lectures/numba.md was switched from programming (`switched_at`), which is not marked `cutover:` in "
            f"sync/manifest.yml: {NO_MARK_REMEDY}") in res.stdout
    assert files(repo) == half

    # `git checkout -- sync/`, and the switch again.
    for rel in written:
        (repo.root / rel).write_bytes(before[rel])
    assert files(repo) == before
    res = repo.promote("--switch", "programming")
    assert res.returncode == 0, res.stderr
    assert repo.drift_check().returncode == 0


def test_accept_pin_goes_with_a_re_run(make_repo):
    repo = promoted(estate(make_repo))
    assert repo.promote("--refresh", "--accept-pin").returncode == 2
    assert repo.promote("--switch", "dp", "--accept-pin").returncode == 2
    res = repo.promote("--switch", "programming", "--accept-pin")
    assert res.returncode == 1
    assert ("error: --accept-pin is for a re-run of the switch, after programming's pin moved; programming has not "
            "been switched yet. Nothing was written.") in res.stderr
