"""The cut-over mark (QuantEcon/project-monorepo#104): ``cutover: {date, pin}``
on a series' stanza in ``sync/manifest.yml``, the tools that read it, and
``tools/promote --switch`` for a consumer series.

A marked series is never re-pinned, never considered by promote and never
read by the drift-check; the records must agree with the mark; and the
switch for a consumer writes the mark, drops the consumer's superseded rows,
pins and toc watch, and changes no lecture."""

import importlib.machinery
import importlib.util
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from conftest import fake_sha, lecture_text, mark_line

# The manifest's comments must survive the switch's one-line edit.
MANIFEST = """\
# sync/manifest.yml — a test manifest; the switch keeps every comment.
defaults:
  branch: main

series:
  intermediate:
    repo: test/intermediate
  dp:
    repo: test/dp
    # dp republishes other series' lectures.
    class: consumer
  # jax comes last.
  jax:
    repo: test/jax
"""


def today():
    return datetime.now(timezone.utc).date().isoformat()


def load_tool(repo, name):
    """A scratch repository's copy of a tool, imported: its paths are that
    repository's."""
    loader = importlib.machinery.SourceFileLoader(f"qe_{name.replace('-', '_')}", str(repo.root / "tools" / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def consumer_repo(make_repo):
    """intermediate and jax, and dp, a consumer that republishes
    intermediate's mccall (with its figure) and lake: two superseded rows
    and two dp pins in the ledger, every toc watched, the drift-check clean."""
    repo = make_repo(["intermediate", "dp", "jax"], consumers=("dp",))
    (repo.root / "sync" / "manifest.yml").write_text(MANIFEST, encoding="utf-8")
    for series in ("intermediate", "dp"):
        repo.mirror_file(series, "_static/lecture_specific/mccall/fig.png", b"mccall's figure")
        repo.lecture(series, "mccall", lecture_text("McCall", refs=["_static/lecture_specific/mccall/fig.png"]))
        repo.lecture(series, "lake", lecture_text("Lake"))
        repo.toc(series, ["mccall", "lake"])
    repo.lecture("jax", "jax_intro", lecture_text("JAX"))
    repo.toc("jax", ["jax_intro"])
    for args in (("--toc", "intermediate"), ("--toc", "jax"), ("--toc", "dp")):
        res = repo.promote(*args)
        assert res.returncode == 0, res.stdout + res.stderr
    assert repo.drift_check("--accept-toc", "intermediate", "dp", "jax").returncode == 0
    res = repo.drift_check()
    assert res.returncode == 0, res.stdout + res.stderr
    assert [s["series"] for s in repo.entry("mccall")["superseded"]] == ["dp"]
    return repo


def names_dp(repo):
    """Every ledger row that names dp."""
    found = []
    for key, entry in repo.ledger().items():
        if key == "assets":
            for rel, meta in entry.items():
                if meta.get("canonical") == "dp" or any(i["series"] == "dp" for i in meta.get("sources") or []):
                    found.append(rel)
            continue
        for field in ("sources", "divergent", "superseded"):
            found += [f"{key}:{field}" for i in entry.get(field) or [] if i["series"] == "dp"]
        if "dp" in (entry.get("promoted_at") or {}):
            found.append(f"{key}:promoted_at")
    return found


def files(repo):
    """The bytes of every file under sync/ and lectures/."""
    return {
        p.relative_to(repo.root).as_posix(): p.read_bytes()
        for folder in ("sync", "lectures")
        for p in sorted((repo.root / folder).rglob("*"))
        if p.is_file()
    }


# --------------------------------------------------------------------------- #
# Reading the mark                                                            #
# --------------------------------------------------------------------------- #
def test_load_manifest_keeps_marked_series(make_repo):
    # The trap: pool-check (series keys, {doc} prefixes, local_links) and
    # assets-report (the series' order) read load_manifest, and need a
    # cut-over series there; the marked set is load_marks'.
    repo = make_repo(["intermediate", "dp", "jax"], consumers=("dp",))
    mark = {"date": "2026-12-10", "pin": fake_sha("dp")}
    repo.write_manifest(consumers=("dp",), marks={"dp": mark})
    promote = load_tool(repo, "promote")

    assert promote.load_manifest() == (["intermediate", "dp", "jax"], {"dp"})
    assert promote.load_marks() == {"dp": mark}
    assert load_tool(repo, "sync").load_marks() == {"dp": mark}
    assert list(load_tool(repo, "sync").load_manifest()) == ["intermediate", "dp", "jax"]


# --------------------------------------------------------------------------- #
# tools/promote                                                               #
# --------------------------------------------------------------------------- #
def test_promote_refuses_a_mirror_behind_its_pin(make_repo):
    # C1-9: a refresh on a mirror behind its pin would stamp the new pin on
    # the old text and call it unchanged.
    repo = make_repo(["intermediate"])
    repo.lecture("intermediate", "mccall", lecture_text("McCall"))
    assert repo.promote("mccall").returncode == 0
    old = repo.pin("intermediate")
    repo.move_pin("intermediate", mirror=False)  # the pin moved; the mirror was not rebuilt
    before = files(repo)

    res = repo.promote("--refresh")

    assert res.returncode == 1
    assert f"error: mirror/intermediate is at {old[:7]}, its pin is {repo.pin('intermediate')[:7]}." in res.stderr
    assert ("Run `tools/sync intermediate`, then `tools/promote --refresh` again (CI adds "
            "`--exclude $PROMOTE_EXCLUDE`, from .github/workflows/drift-check.yml)") in res.stderr
    assert files(repo) == before

    (repo.root / "mirror" / "intermediate" / ".pin").unlink()  # a mirror from before .pin, or a failed one
    res = repo.promote("mccall")
    assert res.returncode == 1
    assert "mirror/intermediate records no pin (mirror/intermediate/.pin is missing)" in res.stderr
    assert "Run `tools/sync intermediate`, then this command again" in res.stderr

    repo.write_mirror_pin("intermediate", repo.pin("intermediate"))  # tools/sync rebuilt it
    assert repo.promote("--refresh").returncode == 0
    assert repo.entry("mccall")["promoted_at"]["intermediate"] == repo.pin("intermediate")


def test_promote_never_considers_a_marked_series(make_repo):
    # N2: a cut-over series is not an excluded one. Nothing of it is read or
    # recorded, and nothing waits on its mirror.
    repo = consumer_repo(make_repo)
    assert repo.promote("--switch", "dp").returncode == 0
    shutil.rmtree(repo.root / "mirror" / "dp")  # no tool rebuilds it any more

    # A refresh, a promotion and a toc run read no dp copy and record none.
    repo.lecture("intermediate", "mccall", lecture_text("McCall, revised", refs=["_static/lecture_specific/mccall/fig.png"]))
    repo.move_pin("intermediate")
    res = repo.promote("--refresh")
    assert res.returncode == 0, res.stdout + res.stderr
    repo.lecture("intermediate", "solow", lecture_text("Solow"))
    assert repo.promote("solow").returncode == 0
    # A lecture dropped from intermediate's toc is retired: dp, with no
    # mirror, is not a series "excluded, with no mirror on disk" that could
    # still hold it.
    (repo.root / "mirror" / "intermediate" / "lectures" / "lake.md").unlink()
    repo.toc("intermediate", ["mccall", "solow"])
    res = repo.promote("--toc", "intermediate")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "[lake] retired" in res.stdout
    assert "could not be checked" not in res.stdout
    assert names_dp(repo) == []
    assert repo.entry("mccall")["promoted_at"] == {"intermediate": repo.pin("intermediate")}


def test_a_canonical_map_entry_is_not_held_back_by_a_marked_series(make_repo):
    # The canonical map's check of the series a run leaves out: a cut-over
    # series is not one of them, mirror or not.
    repo = make_repo(["intro", "intermediate", "extra"])
    repo.write_manifest(marks={"extra": {"date": "2026-12-10", "pin": fake_sha("extra")}})
    shutil.rmtree(repo.root / "mirror" / "extra")
    for series in ("intro", "intermediate"):
        repo.lecture(series, "mccall", lecture_text("McCall"))
    repo.write_canonical_map({"mccall": "intermediate"})

    res = repo.promote("mccall")

    assert res.returncode == 0, res.stdout + res.stderr
    assert "the map entry settles nothing and can be removed" in res.stdout
    assert "could not be checked" not in res.stdout


def test_toc_or_exclude_of_a_marked_series_is_refused(make_repo):
    repo = consumer_repo(make_repo)
    assert repo.promote("--switch", "dp").returncode == 0
    before = files(repo)

    res = repo.promote("--toc", "dp")
    assert res.returncode == 2
    assert "series 'dp' is cut over (`cutover:` in sync/manifest.yml): the pool is its source of truth" in res.stderr

    res = repo.promote("--refresh", "--exclude", "dp")
    assert res.returncode == 2
    assert "--exclude names dp, cut over" in res.stderr and "nothing to exclude" in res.stderr
    assert files(repo) == before


def test_promote_refuses_while_mark_and_ledger_disagree(make_repo):
    repo = consumer_repo(make_repo)
    mark = {"date": "2026-12-10", "pin": repo.pin("dp")}
    manifest = (repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8")
    # A mark a person wrote, its rows and toc watch not yet dropped.
    (repo.root / "sync" / "manifest.yml").write_text(
        manifest.replace("    class: consumer\n", "    class: consumer\n    " + mark_line(mark) + "\n"), encoding="utf-8")
    before = files(repo)

    for args in (["--refresh"], ["mccall"], ["--toc", "intermediate"], ["--retire", "lake"]):
        res = repo.promote(*args)
        assert res.returncode == 1, args
        assert "error: the records disagree with the cut-over marks in sync/manifest.yml:" in res.stderr
        assert "lectures/mccall.md records dp's copy under `superseded`, and dp is cut over" in res.stderr
        assert "lectures/lake.md has a `promoted_at` pin for dp, which is cut over" in res.stderr
        assert "sync/toc.yml watches dp's toc, and dp is cut over" in res.stderr
        assert "For dp, run `tools/promote --switch dp`." in res.stderr
        assert files(repo) == before

    # The switch brings them into step, keeping the mark as it is.
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert "dp: 2 superseded copies and 2 pins removed, toc watch removed, already cut over at" in res.stdout
    assert (repo.root / "sync" / "manifest.yml").read_bytes() == before["sync/manifest.yml"]
    assert repo.promote("--refresh").returncode == 0

    # A sync/canonical.yml line naming a cut-over series, and a switched
    # lecture whose series has lost its mark.
    repo.write_canonical_map({"jax_intro": "extra"})
    repo.order.append("extra")
    (repo.root / "mirror" / "extra" / "lectures").mkdir(parents=True)
    repo.write_manifest(consumers=("dp",), marks={"dp": mark, "extra": {"date": "2026-12-10", "pin": fake_sha("extra")}})
    res = repo.promote("--refresh")
    assert res.returncode == 1
    assert "sync/canonical.yml names extra for jax_intro, and extra is cut over" in res.stderr
    assert "For extra, run `tools/promote --switch extra`." in res.stderr
    (repo.root / "sync" / "canonical.yml").unlink()
    ledger = repo.ledger()
    ledger["lectures/lake.md"]["switched_at"] = {"series": "intro", "pin": fake_sha("intro"), "date": "2026-12-10"}
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    res = repo.promote("--refresh")
    assert res.returncode == 1
    assert "lectures/lake.md was switched from intro (`switched_at`), which is not marked `cutover:` in sync/manifest.yml" in res.stderr
    assert "For intro, restore intro's `cutover:` line in sync/manifest.yml (git history has it)." in res.stderr


def test_switch_a_consumer(make_repo):
    # C1-13: dp's switch writes the mark, drops dp's superseded copies, its
    # pins and its toc watch, and changes no lecture. C1-25: no watch is left
    # on a cut-over series.
    repo = consumer_repo(make_repo)
    before = files(repo)
    pin = repo.pin("dp")
    said = f"dp: 2 superseded copies and 2 pins removed, toc watch removed, cut over at {pin[:7]} ({today()}); no lecture changed"

    res = repo.promote("--switch", "dp", "--dry-run")
    assert res.returncode == 0, res.stderr
    assert said + " (dry run: nothing written)" in res.stdout
    assert files(repo) == before

    res = repo.promote("--switch", "dp")

    assert res.returncode == 0, res.stderr
    assert said in res.stdout
    after = files(repo)
    # The one line, at the end of dp's stanza, every comment kept.
    assert after["sync/manifest.yml"].decode() == MANIFEST.replace(
        "    class: consumer\n",
        f"    class: consumer\n    cutover: {{date: '{today()}', pin: {pin}}}\n",
    )
    assert load_tool(repo, "promote").load_marks() == {"dp": {"date": today(), "pin": pin}}
    # No row names dp; no lecture or asset changed.
    assert names_dp(repo) == []
    assert "superseded" not in repo.entry("mccall")
    assert {k: v for k, v in after.items() if k.startswith("lectures/")} == {
        k: v for k, v in before.items() if k.startswith("lectures/")
    }
    # The toc watch goes, the file's header and the other watches stay.
    toc = yaml.safe_load(after["sync/toc.yml"])
    assert sorted(toc) == ["intermediate", "jax"]
    kept = before["sync/toc.yml"].decode().splitlines(keepends=True)
    dp_at = kept.index("dp:\n")
    assert after["sync/toc.yml"].decode() == "".join(kept[:dp_at] + kept[dp_at + 4:])

    # Idempotent.
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert f"dp: already cut over at {pin[:7]} ({today()}), at its pin; no lecture changed" in res.stdout
    assert files(repo) == after

    # Nothing needs dp's mirror any more.
    shutil.rmtree(repo.root / "mirror" / "dp")
    assert repo.promote("--refresh").returncode == 0
    assert repo.promote("--switch", "dp").returncode == 1  # a re-run reads dp's mirror: `tools/sync dp` first


def test_switch_a_consumer_accepts_a_moved_pin(make_repo):
    # C3-1, for a consumer: the pin moved between the switch and the merge.
    # The re-run accepts it beside the mark, whose pin (the page-history
    # boundary's series side) never changes.
    repo = consumer_repo(make_repo)
    assert repo.promote("--switch", "dp").returncode == 0
    pin, when = repo.pin("dp"), today()
    repo.move_pin("dp")  # the sync ran before the cutover pull request merged
    moved = repo.pin("dp")

    res = repo.promote("--switch", "dp")

    assert res.returncode == 0, res.stderr
    assert (f"dp: cut over at {pin[:7]} ({when}); its pin moved to {moved[:7]} after the switch, accepted on "
            f"{today()} (dp owns no lecture, so nothing needs porting") in res.stdout
    mark = load_tool(repo, "promote").load_marks()["dp"]
    assert mark == {"date": when, "pin": pin, "accepted": {"pin": moved, "date": today()}}
    assert f"    cutover: {{date: '{when}', pin: {pin}, accepted: {{pin: {moved}, date: '{today()}'}}}}\n" in (
        repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8")
    before = files(repo)
    assert repo.promote("--switch", "dp").returncode == 0
    assert files(repo) == before

    # Back at the mark's own pin, the accepted pin goes.
    repo.write_state({**{k: repo.pin(k) for k in repo.order}, "dp": pin})
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert load_tool(repo, "promote").load_marks()["dp"] == {"date": when, "pin": pin}


def test_switch_refuses_a_source_series_for_now(make_repo):
    repo = consumer_repo(make_repo)
    before = files(repo)

    res = repo.promote("--switch", "intermediate")

    assert res.returncode == 1
    assert ("intermediate owns lectures (it is not `class: consumer` in sync/manifest.yml), and the switch for a "
            "series that owns lectures lands in a later release of this tool") in res.stderr
    assert "the third pull request of QuantEcon/project-monorepo#104" in res.stderr
    assert files(repo) == before
    assert repo.promote("--switch", "nosuch").returncode == 2
    assert repo.promote("--switch", "dp", "--refresh").returncode == 2


def test_switch_writes_nothing_to_a_stanza_it_cannot_edit(make_repo):
    # A stanza on one line, or a mark the switch must change written over
    # several lines: a person writes the line, and the switch's re-run
    # checks it.
    repo = consumer_repo(make_repo)
    dp = "  dp:\n    repo: test/dp\n    # dp republishes other series' lectures.\n    class: consumer\n"
    path = repo.root / "sync" / "manifest.yml"
    path.write_text(MANIFEST.replace(dp, "  dp: {repo: test/dp, class: consumer}\n"), encoding="utf-8")
    before = files(repo)

    res = repo.promote("--switch", "dp")

    assert res.returncode == 1
    assert "error: cannot write dp's mark into sync/manifest.yml: no line `dp:` on its own" in res.stderr
    assert f"         cutover: {{date: '{today()}', pin: {repo.pin('dp')}}}\n" in res.stderr
    assert "then run `tools/promote --switch dp` again" in res.stderr
    assert files(repo) == before

    # Written by hand over several lines, at the pin: the re-run drops the
    # rows and leaves the mark alone.
    block = dp + f"    cutover:\n      date: '2026-12-10'\n      pin: {repo.pin('dp')}\n"
    path.write_text(MANIFEST.replace(dp, block), encoding="utf-8")
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert "2 superseded copies and 2 pins removed, toc watch removed, already cut over" in res.stdout
    assert path.read_text(encoding="utf-8") == MANIFEST.replace(dp, block)

    # The pin moved: the mark must change, and the switch cannot edit it.
    repo.move_pin("dp")
    before = files(repo)
    res = repo.promote("--switch", "dp")
    assert res.returncode == 1
    assert "`dp`'s `cutover:` is not a one-line mapping" in res.stderr
    assert f"accepted: {{pin: {repo.pin('dp')}, date: '{today()}'}}" in res.stderr
    assert files(repo) == before


def test_refresh_after_the_switch_records_no_dp_copy(make_repo):
    # A consumer's copies are no longer recorded at all, so a refresh never
    # brings dp's superseded rows back.
    repo = consumer_repo(make_repo)
    assert repo.promote("--switch", "dp").returncode == 0
    repo.lecture("intermediate", "lake", lecture_text("Lake, revised"))
    repo.lecture("dp", "lake", lecture_text("Lake, a variant dp kept"))
    repo.move_pin("intermediate")

    res = repo.promote("--refresh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert "lake" in res.stdout and names_dp(repo) == []
