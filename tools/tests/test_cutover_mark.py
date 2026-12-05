"""The cut-over mark (QuantEcon/project-monorepo#104): ``cutover: {date, pin}``
on a series' stanza in ``sync/manifest.yml``, the tools that read it, and
``tools/promote --switch`` for a consumer series.

A marked series is never re-pinned, never considered by promote and never
read by the drift-check; the records must agree with the mark; and the
switch for a consumer writes the mark, drops the consumer's superseded rows,
pins and toc watch, and changes no lecture."""

import importlib.machinery
import importlib.util
import json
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


def test_promote_refuses_an_excluded_mirror_behind_its_pin(make_repo):
    # An excluded series is not considered, but a mirror of it on disk is
    # still read: here a retirement asks whether advanced still holds the
    # lecture intermediate dropped. Its mirror is behind its pin, which holds
    # it, so a run on the old text would retire a lecture advanced publishes.
    repo = make_repo(["intermediate", "advanced"])
    for slug in ("mccall", "lqcontrol"):
        repo.lecture("intermediate", slug, lecture_text(slug))
    repo.toc("intermediate", ["mccall", "lqcontrol"])
    assert repo.promote("--toc", "intermediate").returncode == 0
    (repo.root / "mirror" / "intermediate" / "lectures" / "lqcontrol.md").unlink()
    repo.toc("intermediate", ["mccall"])
    repo.move_pin("intermediate")
    old = repo.pin("advanced")
    repo.move_pin("advanced", mirror=False)  # advanced's new pin holds lqcontrol; its mirror is the old one
    before = files(repo)

    res = repo.promote("--toc", "intermediate", "--exclude", "advanced")

    assert res.returncode == 1
    assert (f"error: mirror/advanced is at {old[:7]}, its pin is {repo.pin('advanced')[:7]}: run "
            "`tools/sync advanced`, or remove mirror/advanced to leave it unread.") in res.stderr
    assert "lectures/lqcontrol.md" in repo.ledger()
    assert files(repo) == before

    # An excluded mirror that is not on disk is not read, so it is no bar.
    shutil.copytree(repo.root / "mirror" / "advanced", repo.root / "advanced.kept")
    shutil.rmtree(repo.root / "mirror" / "advanced")
    res = repo.promote("--toc", "intermediate", "--exclude", "advanced", "--dry-run")
    assert res.returncode == 0, res.stderr

    # `tools/sync advanced` rebuilds it at its pin: advanced still holds the
    # lecture, so it is not retired.
    shutil.move(repo.root / "advanced.kept", repo.root / "mirror" / "advanced")
    repo.lecture("advanced", "lqcontrol", lecture_text("lqcontrol"))
    repo.write_mirror_pin("advanced", repo.pin("advanced"))
    res = repo.promote("--toc", "intermediate", "--exclude", "advanced")
    assert res.returncode == 0, res.stderr
    assert "lectures/lqcontrol.md" in repo.ledger()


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
    assert ("For intro, the switch writes intro's mark last, so a switch interrupted before it leaves these records "
            "without one: restore sync/ with `git checkout -- sync/` and run `tools/promote --switch intro` again (if "
            "this state was committed, revert the commit that brought it instead of the checkout).") in res.stderr


def test_toc_retirement_never_asks_a_marked_series(make_repo):
    # A cut-over series is neither a holder nor an unseen series: its mirror,
    # left stale on disk or gone, never keeps a dropped lecture from retiring.
    repo = consumer_repo(make_repo)
    assert repo.promote("--switch", "dp").returncode == 0
    (repo.root / "mirror" / "intermediate" / "lectures" / "lake.md").unlink()
    repo.toc("intermediate", ["mccall"])
    repo.move_pin("intermediate")
    assert (repo.root / "mirror" / "dp" / "lectures" / "lake.md").is_file()  # dp's old mirror still holds it

    res = repo.promote("--toc", "intermediate", "--dry-run")

    assert res.returncode == 0, res.stderr
    assert "[lake] would retire: lectures/lake.md and its ledger entry" in res.stdout
    assert "still holds" not in res.stdout

    shutil.rmtree(repo.root / "mirror" / "dp")  # and with it gone, nothing is unseen
    res = repo.promote("--toc", "intermediate", "--dry-run")
    assert res.returncode == 0, res.stderr
    assert "[lake] would retire: lectures/lake.md and its ledger entry" in res.stdout
    assert "could not be checked" not in res.stdout


def test_switch_a_consumer(make_repo):
    # C1-13: dp's switch writes the mark, drops dp's superseded copies, its
    # pins and its toc watch, and changes no lecture. C1-25: no watch is left
    # on a cut-over series.
    repo = consumer_repo(make_repo)
    before = files(repo)
    pin = repo.pin("dp")
    said = f"dp: 2 superseded copies and 2 pins removed, toc watch removed, cut over at {pin} ({today()}); no lecture changed"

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
    assert f"dp: already cut over at {pin} ({today()}), at its pin; no lecture changed" in res.stdout
    assert files(repo) == after

    # Nothing needs dp's mirror any more.
    shutil.rmtree(repo.root / "mirror" / "dp")
    assert repo.promote("--refresh").returncode == 0
    res = repo.promote("--switch", "dp")  # a re-run reads dp's mirror: `tools/sync dp` first
    assert res.returncode == 1
    assert ("error: mirror missing for: dp\n       Run `tools/sync dp` first: the switch checks that dp's mirror "
            "is at the pin its mark records, on a re-run too") in res.stderr
    assert "dedup must see" not in res.stderr


def test_switch_a_consumer_accepts_a_moved_pin(make_repo):
    # C3-1, for a consumer: the pin moved between the switch and the merge.
    # The re-run accepts it beside the mark, whose pin (the page-history
    # boundary's series side) never changes.
    repo = consumer_repo(make_repo)
    rows = repo.ledger_path.read_bytes()
    assert repo.promote("--switch", "dp").returncode == 0
    pin, when = repo.pin("dp"), today()
    repo.move_pin("dp")  # the sync ran before the cutover pull request merged
    moved = repo.pin("dp")

    res = repo.promote("--switch", "dp")

    assert res.returncode == 0, res.stderr
    assert (f"dp: cut over at {pin} ({when}); its pin moved to {moved} after the switch, accepted on "
            f"{today()} (dp owns no lecture, so nothing needs porting") in res.stdout
    assert (f"dp: check that the accepted pin {moved} comes after the mark's pin {pin} in dp's history: this "
            "tool works offline and cannot check a pin's ancestry") in res.stdout
    mark = load_tool(repo, "promote").load_marks()["dp"]
    assert mark == {"date": when, "pin": pin, "accepted": {"pin": moved, "date": today()}}
    assert f"    cutover: {{date: '{when}', pin: {pin}, accepted: {{pin: {moved}, date: '{today()}'}}}}\n" in (
        repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8")
    before = files(repo)
    assert repo.promote("--switch", "dp").returncode == 0
    assert files(repo) == before

    # dp's rows back (a pull request from before the cutover, merged after
    # it): at the accepted pin, the mark is no typo, and the rows go again.
    repo.ledger_path.write_bytes(rows)
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert f"dp: 2 superseded copies and 2 pins removed, already cut over at {pin} ({when}), at its pin" in res.stdout
    assert files(repo)["sync/manifest.yml"] == before["sync/manifest.yml"]

    # Back at the mark's own pin, the accepted pin goes.
    repo.write_state({**{k: repo.pin(k) for k in repo.order}, "dp": pin})
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert load_tool(repo, "promote").load_marks()["dp"] == {"date": when, "pin": pin}


def test_switch_refuses_a_hand_written_mark_with_a_mistyped_pin(make_repo):
    # A mark written by hand, its last hex digit wrong, with dp's records
    # still there. Taken for a re-run, the switch would drop the records and
    # accept the real pin beside the mistyped one, making the typo the
    # page-history boundary for good.
    repo = consumer_repo(make_repo)
    pin = repo.pin("dp")
    typo = pin[:-1] + ("0" if pin[-1] != "0" else "1")
    path = repo.root / "sync" / "manifest.yml"
    path.write_text(MANIFEST.replace(
        "    class: consumer\n", f"    class: consumer\n    cutover: {{date: '2026-12-10', pin: {typo}}}\n"),
        encoding="utf-8")
    before = files(repo)

    res = repo.promote("--switch", "dp")

    assert res.returncode == 1
    assert (f"error: dp's `cutover:` mark in sync/manifest.yml names pin {typo}, but dp's pin in sync/state.yml is "
            f"{pin}, and dp's records are still there (2 superseded copies and 2 pins in sync/ledger.yml and its toc "
            "watch in sync/toc.yml), which the switch removes before it writes a mark: most likely the mark was "
            "written by hand and the switch has not run for it") in res.stderr
    assert f"If the mark's pin is mistyped, correct the line to `pin: {pin}`." in res.stderr
    assert files(repo) == before

    # dp's rows taken out by hand, its toc watch left: still not switched.
    ledger = repo.ledger()
    for entry in ledger.values():
        kept = [i for i in entry.get("superseded") or [] if i.get("series") != "dp"]
        entry.pop("superseded", None)
        if kept:
            entry["superseded"] = kept
        (entry.get("promoted_at") or {}).pop("dp", None)
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    res = repo.promote("--switch", "dp")
    assert res.returncode == 1
    assert ("and dp's records are still there (its toc watch in sync/toc.yml), which the switch removes before it "
            "writes a mark") in res.stderr

    # Corrected, it is kept as it is, and nothing is accepted beside it.
    path.write_text(path.read_text(encoding="utf-8").replace(typo, pin), encoding="utf-8")
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert f"already cut over at {pin} (2026-12-10), at its pin" in res.stdout
    assert load_tool(repo, "promote").load_marks()["dp"] == {"date": "2026-12-10", "pin": pin}


def test_switch_refusal_names_the_remedy_for_rows_restored_after_a_moved_pin(make_repo):
    # The mistyped-pin refusal's known false positive: dp switched at its
    # pin, the pin moved before the cutover pull request merged (the
    # merge-window race), and a pull request from before the cutover, merged
    # after it, brought dp's rows back. The mark is right, and correcting it
    # or taking it out would move the page-history boundary, so the refusal
    # names a third remedy, with how to tell the cases apart: remove the
    # restored rows by hand (the drift-check lists them) and re-run, which
    # accepts the new pin and leaves the mark's pin alone.
    repo = consumer_repo(make_repo)
    rows = repo.ledger_path.read_bytes()
    assert repo.promote("--switch", "dp").returncode == 0
    pin, when = repo.pin("dp"), today()
    switched = repo.ledger_path.read_bytes()
    repo.move_pin("dp")
    moved = repo.pin("dp")
    repo.ledger_path.write_bytes(rows)  # the stale pull request's rows
    before = files(repo)

    res = repo.promote("--switch", "dp")

    assert res.returncode == 1
    assert ("\n       If instead this mark has been on main since its switch and only the records came back (a pull "
            "request from before the cutover, merged after it), the mark is right and neither of those applies, "
            "since each would move the page-history boundary. Check that first, because for a mistyped mark what "
            "follows would make the typo the boundary for good: `tools/sync --boundary dp` prints the commit that "
            "added the mark, which must be one already on main (if it finds none, or names a commit of the change "
            "in hand, the mark is new, and the cases above apply), and `git log -p -- sync/ledger.yml sync/toc.yml` "
            "shows the records the switch removed and their return. Then remove the restored records by hand: "
            "`tools/drift-check` lists each as a `cutover-record` violation (dp's `superseded` entries, its "
            "`promoted_at` pins and its watch in sync/toc.yml). Do not check out sync/ledger.yml from the cutover "
            "commit, which would also undo every ledger change since, the stale pull request's own among them. Then run `tools/promote --switch "
            f"dp` again, which records {moved} as `accepted` and leaves the mark's pin, the boundary, alone.\n"
            ) in res.stderr
    assert (f"error: dp's `cutover:` mark in sync/manifest.yml names pin {pin}, but dp's pin in sync/state.yml is "
            f"{moved}, and dp's records are still there (2 superseded copies and 2 pins in sync/ledger.yml), which "
            "the switch removes before it writes a mark: most likely the mark was written by hand") in res.stderr
    assert "the switch has not run for this mark" not in res.stderr  # no longer asserted as fact
    assert files(repo) == before

    # As the refusal says, the drift-check lists each restored record.
    listed = [line.strip() for line in repo.drift_check().stdout.splitlines() if "[cutover-record]" in line]
    assert listed == [
        f"[cutover-record] lectures/{slug}.md {problem}: run `tools/promote --switch dp`"
        for slug in ("lake", "mccall")
        for problem in ("records dp's copy under `superseded`, and dp is cut over",
                        "has a `promoted_at` pin for dp, which is cut over")
    ]

    # The remedy: the restored rows out, and the switch again.
    repo.ledger_path.write_bytes(switched)
    res = repo.promote("--switch", "dp")
    assert res.returncode == 0, res.stderr
    assert (f"dp: cut over at {pin} ({when}); its pin moved to {moved} after the switch, accepted on "
            f"{today()}") in res.stdout
    assert load_tool(repo, "promote").load_marks()["dp"] == {
        "date": when, "pin": pin, "accepted": {"pin": moved, "date": today()}}
    assert names_dp(repo) == []


def test_switch_takes_one_known_series_and_no_other_mode(make_repo):
    # The switch for a series that owns lectures is test_switch_source.py's.
    repo = consumer_repo(make_repo)
    before = files(repo)
    assert repo.promote("--switch", "nosuch").returncode == 2
    assert repo.promote("--switch", "dp", "--refresh").returncode == 2
    assert repo.promote("--switch", "dp", "--exclude", "dp").returncode == 2
    assert files(repo) == before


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


# --------------------------------------------------------------------------- #
# Every loader, and tools/drift-check                                         #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("mark, why", [
    ("yes", "expected a mapping"),
    ("{date: '2026-12-10'}", "`pin` must be a full commit SHA"),
    ("{date: '2026-12-10', pin: abc123}", "`pin` must be a full commit SHA"),
    (f"{{date: '10 Dec 2026', pin: {fake_sha('dp')}}}", "`date` must be a date, YYYY-MM-DD"),
    (f"{{date: '2026-12-10', pin: {fake_sha('dp')}, by: me}}", "unknown field(s): by"),
    (f"{{date: '2026-12-10', pin: {fake_sha('dp')}, accepted: {{pin: {fake_sha('dp', 2)}}}}}", "`accepted` must be {pin, date}"),
])
def test_mark_is_read_and_pool_is_reserved(make_repo, mark, why):
    repo = make_repo(["intermediate", "dp"], consumers=("dp",))
    repo.lecture("intermediate", "mccall", lecture_text("McCall"))
    assert repo.promote("mccall").returncode == 0
    good = (repo.root / "sync" / "manifest.yml").read_text(encoding="utf-8")
    # A mark written by hand with an unquoted date is read as the same date.
    (repo.root / "sync" / "manifest.yml").write_text(
        good + f"    cutover: {{date: 2026-12-10, pin: {fake_sha('dp')}, accepted: {{pin: {fake_sha('dp', 2)}, date: 2026-12-11}}}}\n",
        encoding="utf-8",
    )
    assert load_tool(repo, "promote").load_marks()["dp"] == {
        "date": "2026-12-10", "pin": fake_sha("dp"), "accepted": {"pin": fake_sha("dp", 2), "date": "2026-12-11"},
    }

    # Every loader refuses a malformed mark, naming what is wrong.
    (repo.root / "sync" / "manifest.yml").write_text(good + f"    cutover: {mark}\n", encoding="utf-8")
    for tool, args, status in (
        ("promote", ["--refresh"], 1),
        ("sync", ["--update", "--pin-only"], 1),
        ("drift-check", [], 2),
        ("pool-check", [], 2),
        ("assets-report", ["--check-index"], 2),
    ):
        res = repo.run(tool, *args)
        assert res.returncode == status, (tool, res.stdout, res.stderr)
        assert "series 'dp'" in res.stderr and "malformed `cutover:` mark" in res.stderr and why in res.stderr, tool
        assert "Correct the line by hand (`tools/promote --switch dp` reads it too, so it cannot)" in res.stderr, tool
        assert "Traceback" not in res.stderr, tool

    # `pool` is the canonical value of a lecture the pool owns: no series' key.
    (repo.root / "sync" / "manifest.yml").write_text(good + "  pool:\n    repo: test/pool\n", encoding="utf-8")
    for tool, args, status in (("promote", ["--refresh"], 1), ("sync", ["--update", "--pin-only"], 1),
                               ("drift-check", [], 2), ("pool-check", [], 2), ("assets-report", ["--check-index"], 2)):
        res = repo.run(tool, *args)
        assert res.returncode == status, (tool, res.stdout, res.stderr)
        assert "a series named 'pool', a reserved name" in res.stderr, tool


def test_the_switch_keeps_the_toc_files_header():
    # The switch rewrites sync/toc.yml as --accept-toc writes it.
    root = Path(__file__).resolve().parent.parent
    headers = []
    for name in ("promote", "drift-check"):
        loader = importlib.machinery.SourceFileLoader(f"header_{name.replace('-', '_')}", str(root / name))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        headers.append(module.TOC_HEADER)
    assert headers[0] == headers[1]
    committed = (root.parent / "sync" / "toc.yml").read_text(encoding="utf-8")
    assert committed.startswith(headers[0])


def test_drift_check_needs_no_mirror_of_a_marked_series(make_repo, upstreams, fake_uv):
    # After dp's switch the check job never rebuilds dp's mirror: with and
    # without --reconstruct, the check reads none of it.
    repo = make_repo(["intermediate", "dp"], consumers=("dp",))
    pins = {}
    for series in ("intermediate", "dp"):
        pins[series] = upstreams.commit(series, {
            "lectures/mccall.md": lecture_text("McCall"),
            "lectures/_toc.yml": "format: jb-book\nroot: intro\nchapters:\n- file: mccall\n",
        })
    repo.write_state(pins)
    env = {**upstreams.env, **fake_uv[0]}
    res = repo.sync(env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.promote("--toc", "intermediate").returncode == 0
    assert repo.promote("--toc", "dp").returncode == 0
    assert repo.drift_check("--accept-toc", "intermediate", "dp").returncode == 0
    assert repo.promote("--switch", "dp").returncode == 0
    shutil.rmtree(repo.root / "mirror" / "dp")

    res = repo.drift_check()
    assert res.returncode == 0, res.stdout + res.stderr

    res = repo.run("drift-check", "--reconstruct", env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "reconstructing mirror/ for: intermediate\n" in res.stdout
    assert not (repo.root / "mirror" / "dp").exists()
    assert fake_uv[1].read_text().splitlines() == [f"run --quiet --script {(repo.root / 'tools' / 'sync').resolve()} intermediate"]


def test_drift_check_reports_mark_and_ledger_disagreement(make_repo):
    repo = consumer_repo(make_repo)
    repo.order.append("extra")
    (repo.root / "mirror" / "extra" / "lectures").mkdir(parents=True)
    repo.write_state({**{k: repo.pin(k) for k in repo.order if k != "extra"}, "extra": fake_sha("extra")})
    marks = {"dp": {"date": "2026-12-10", "pin": repo.pin("dp")}, "extra": {"date": "2026-12-10", "pin": fake_sha("extra")}}
    repo.write_manifest(consumers=("dp",), marks=marks)  # a row, a toc watch: dp's switch has not run
    repo.write_canonical_map({"jax_intro": "extra"})  # a canonical.yml line naming a cut-over series
    # Even while the records disagree, no mirror of a cut-over series is read.
    shutil.rmtree(repo.root / "mirror" / "dp")
    shutil.rmtree(repo.root / "mirror" / "extra")

    res = repo.drift_check("--json", "report.json")

    assert res.returncode == 2
    found = [f for f in json.loads((repo.root / "report.json").read_text())["findings"] if f["kind"] == "cutover-record"]
    assert {f["severity"] for f in found} == {"violation"}
    summaries = [f["summary"] for f in found]
    assert ("lectures/mccall.md records dp's copy under `superseded`, and dp is cut over: "
            "run `tools/promote --switch dp`") in summaries
    assert "sync/toc.yml watches dp's toc, and dp is cut over: run `tools/promote --switch dp`" in summaries
    assert "sync/canonical.yml names extra for jax_intro, and extra is cut over: run `tools/promote --switch extra`" in summaries
    # Nothing of a cut-over series is read: no dp toc finding, no dp copy.
    assert not [f for f in json.loads((repo.root / "report.json").read_text())["findings"] if f["kind"] != "cutover-record"]


def test_cutover_pin_finding(make_repo):
    repo = consumer_repo(make_repo)
    assert repo.promote("--switch", "dp").returncode == 0
    pin = repo.pin("dp")
    repo.move_pin("dp", mirror=False)
    shutil.rmtree(repo.root / "mirror" / "dp")  # the finding reads no mirror

    res = repo.drift_check("--print-issues", "--json", "report.json")

    assert res.returncode == 1
    (found,) = json.loads((repo.root / "report.json").read_text())["findings"]
    assert (found["severity"], found["kind"], found["series"]) == ("drift", "cutover-pin", "dp")
    assert found["issue_title"] == "drift(dp): pin moved after its cutover"
    assert f"dp's pin in sync/state.yml is {repo.pin('dp')}, and its cutover mark's is {pin}" in found["summary"]
    assert ("Run `tools/sync dp` and `tools/promote --switch dp`, which accepts the pin if no switched lecture "
            "changed and lists the ones that did, for a port by hand.") in res.stdout
    assert "### drift(dp): pin moved after its cutover" in res.stdout

    # `tools/sync dp`, then the switch's re-run accepts the pin: the finding clears.
    (repo.root / "mirror" / "dp" / "lectures").mkdir(parents=True)
    repo.write_mirror_pin("dp", repo.pin("dp"))
    assert repo.promote("--switch", "dp").returncode == 0
    res = repo.drift_check()
    assert res.returncode == 0, res.stdout + res.stderr


def test_drift_check_refuses_a_mirror_not_at_its_pin(make_repo):
    # Every check reads the mirrors, so a mirror behind its pin, or one that
    # records none, stops the run before any finding is made of old text.
    repo = make_repo(["intro"])
    repo.lecture("intro", "lake", lecture_text("Lake"))
    assert repo.promote("lake").returncode == 0
    old = repo.pin("intro")
    repo.move_pin("intro", mirror=False)  # the pin moved; the mirror was not rebuilt

    res = repo.drift_check()

    assert res.returncode == 2
    assert (f"mirror/ is not at its pin: mirror/intro is at {old[:7]}, its pin is {repo.pin('intro')[:7]}\n"
            "       run `tools/sync intro` first, or pass --reconstruct.") in res.stderr

    (repo.root / "mirror" / "intro" / ".pin").unlink()  # a mirror from before .pin, or a failed one
    res = repo.drift_check()
    assert res.returncode == 2
    assert (f"mirror/ is not at its pin: mirror/intro records no pin (.pin is missing), its pin is "
            f"{repo.pin('intro')[:7]}\n       run `tools/sync intro` first, or pass --reconstruct.") in res.stderr

    repo.write_mirror_pin("intro", repo.pin("intro"))  # tools/sync rebuilt it
    res = repo.drift_check()
    assert "not at its pin" not in res.stderr, res.stderr


def test_drift_check_refuses_a_mirror_with_no_pin_on_either_side(make_repo):
    # A mirror that records no pin, for a series with no pin in
    # sync/state.yml: two missing pins are two problems, not one pin.
    repo = make_repo(["intro"])
    repo.lecture("intro", "lake", lecture_text("Lake"))
    assert repo.promote("lake").returncode == 0
    (repo.root / "mirror" / "intro" / ".pin").unlink()
    (repo.root / "sync" / "state.yml").write_text("{}\n", encoding="utf-8")

    res = repo.drift_check()

    assert res.returncode == 2
    assert "sync/state.yml has no pin for intro (`tools/sync --update intro` pins it)" in res.stderr


def test_accept_toc_refuses_a_marked_series(make_repo):
    repo = consumer_repo(make_repo)
    assert repo.promote("--switch", "dp").returncode == 0
    before = files(repo)

    res = repo.drift_check("--accept-toc", "dp")

    assert res.returncode == 2
    assert ("cannot accept dp: cut over (`cutover:` in sync/manifest.yml), so its toc is no longer watched; "
            "the pool is the source of truth") in res.stderr
    assert files(repo) == before
    # The watch on a series that is not cut over is still accepted, at its pin.
    repo.move_pin("intermediate", mirror=False)
    res = repo.drift_check("--accept-toc", "intermediate")
    assert res.returncode == 2
    assert "run `tools/sync intermediate` first, or pass --reconstruct" in res.stderr
    repo.write_mirror_pin("intermediate", repo.pin("intermediate"))
    assert repo.drift_check("--accept-toc", "intermediate").returncode == 0


def test_sites_names_and_toc_checks_skip_a_marked_series(make_repo):
    # After its cutover a series' site folder is its own, and its toc and
    # names are the pool's business: nothing compares them with its frozen
    # mirror. (extra is a cut-over source series holding no row.)
    repo = consumer_repo(make_repo)
    repo.order.append("extra")
    repo.mirror_file("extra", "jax_intro.md", lecture_text("A different lecture under jax's name"))
    repo.toc("extra", ["jax_intro"])
    repo.write_state({**{k: repo.pin(k) for k in repo.order if k != "extra"}, "extra": fake_sha("extra")})
    site = repo.root / "sites" / "dp"
    site.mkdir(parents=True)
    (site / "_toc.yml").write_text("format: jb-book\nroot: intro\nchapters:\n- file: mccall\n", encoding="utf-8")
    (site / "intro.md").write_text("# dp's own page, edited after its cutover\n", encoding="utf-8")
    repo.write_manifest(consumers=("dp",))
    res = repo.drift_check()
    kinds = {line.split("]")[0].strip(" [") for line in res.stdout.splitlines() if line.startswith("  [")}
    assert res.returncode == 1 and {"site-stale", "name-shared"} <= kinds

    assert repo.promote("--switch", "dp").returncode == 0
    marks = {"dp": load_tool(repo, "promote").load_marks()["dp"], "extra": {"date": "2026-12-10", "pin": fake_sha("extra")}}
    repo.write_manifest(consumers=("dp",), marks=marks)
    shutil.rmtree(repo.root / "mirror" / "extra")  # a cut-over source series' mirror is not needed either

    res = repo.drift_check()
    assert res.returncode == 0, res.stdout + res.stderr
