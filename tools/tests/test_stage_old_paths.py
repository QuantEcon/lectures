"""tools/stage-site's copies at the series' old paths (``old_paths`` in a
site's ``site.yml``; the owner's decision of 2026-12-05 on
QuantEcon/project-monorepo#82), and pool-check's rule for the field."""

import copy
import hashlib
import importlib.machinery
import importlib.util
import json
import shutil
from pathlib import Path

import pytest
import yaml

from conftest import lecture_text
from test_sites import config, make_site, problems, site_yml, stage_site_module, staged, write

PROG_URL = "https://python-programming.quantecon.org/"
OLD = "_static/lecture_specific"
REAL = Path(__file__).resolve().parent.parent.parent
REAL_SITES = REAL / "sites"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source(series, path, **extra):
    return {"series": series, "path": path, **extra}


def lecture_entry(series, slug, assets, rewrites=()):
    return {
        "canonical": series,
        "sources": [{"series": series, "path": f"{slug}.md", "digest": sha(slug.encode())}],
        "promoted_at": {series: "0" * 40},
        "assets": list(assets),
        "rewrites": [{"from": f, "to": t} for f, t in rewrites],
    }


# The pool's files, and where the ledger records programming's copy of each.
# fig.png and shared.png moved; intro's copy of shared.png sat elsewhere;
# programming's differs.png was a different file; gone.png's pool file is
# missing; gpu.md is an include, not a file the site served; unlisted.png is
# used by a lecture the site does not list.
POOL_FILES = {
    "_static/about_py/fig.png": b"fig",
    "_static/_shared/sci/shared.png": b"shared",
    "_static/numba/differs.png": b"the pool's differs",
    "_static/numba/notes.pdf": b"notes",
    "_static/other/unlisted.png": b"unlisted",
    "_static/_shared/_admonition/gpu.md": b"gpu",
}
ASSETS = {
    "_static/about_py/fig.png": [source("programming", f"{OLD}/about_py/fig.png")],
    "_static/_shared/sci/shared.png": [source("programming", f"{OLD}/sci/shared.png"),
                                       source("intro", f"{OLD}/sci_intro/shared.png")],
    # A different file under the name: promote records its own digest.
    "_static/numba/differs.png": [source("programming", f"{OLD}/numba/differs.png",
                                         digest=sha(b"programming's differs"), differs=True)],
    "_static/numba/notes.pdf": [source("programming", f"{OLD}/numba/notes.pdf")],
    "_static/numba/gone.png": [source("programming", f"{OLD}/numba/gone.png")],
    "_static/other/unlisted.png": [source("programming", f"{OLD}/other/unlisted.png")],
    "_static/_shared/_admonition/gpu.md": [source("programming", "_admonition/gpu.md")],
}
USES = {
    "about_py": ["_static/about_py/fig.png", "_static/_shared/sci/shared.png", "_static/_shared/_admonition/gpu.md"],
    "numba": ["_static/_shared/sci/shared.png", "_static/numba/differs.png", "_static/numba/notes.pdf",
              "_static/numba/gone.png"],
    "other": ["_static/other/unlisted.png"],
}
# The rewrites promote recorded, in the forms the series' text names them.
REWRITES = {
    "about_py": [(f"/{OLD}/about_py/fig.png", "_static/about_py/fig.png"),
                 ("_admonition/gpu.md", "_static/_shared/_admonition/gpu.md")],
    "numba": [(f"./{OLD}/sci/shared.png", "_static/_shared/sci/shared.png"),
              (f"{PROG_URL}{OLD}/numba/notes.pdf", "_static/numba/notes.pdf"),
              (f"{OLD}/numba/differs.png", "_static/numba/differs.png"),
              (f"{OLD}/numba/gone.png", "_static/numba/gone.png")],
    "other": [(f"{OLD}/other/unlisted.png", "_static/other/unlisted.png")],
}
COPIED = [f"{OLD}/about_py/fig.png", f"{OLD}/numba/notes.pdf", f"{OLD}/sci/shared.png"]


def write_ledger(repo, assets=None, uses=None, rewrites=None):
    assets = ASSETS if assets is None else assets
    uses = USES if uses is None else uses
    rewrites = REWRITES if rewrites is None else rewrites
    doc = {f"lectures/{slug}.md": lecture_entry("programming", slug, used, rewrites.get(slug, ()))
           for slug, used in uses.items()}
    doc["assets"] = {
        dest: {"canonical": "programming", "digest": sha(POOL_FILES.get(dest, b"")), "sources": items}
        for dest, items in assets.items()
    }
    repo.ledger_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def prog_yml(**fields):
    return site_yml(runner="g4dn.2xlarge", publishes=["html", "pdf", "notebooks"], url=PROG_URL, **fields)


def old_paths_repo(make_repo, old_paths=True):
    """programming's site, listing about_py and numba (not other), with the
    pool files and the ledger above; dp a consumer beside it."""
    repo = make_repo(["intro", "programming", "dp"], consumers=("dp",))
    for slug in USES:
        write(repo.pool(f"{slug}.md"), lecture_text(slug))
    for rel, data in POOL_FILES.items():
        write(repo.pool(rel), data)
    write_ledger(repo)
    site = make_site(repo, key="programming", toc=("intro", "about_py", "numba"),
                     cfg=config("programming", url=PROG_URL), meta=prog_yml(old_paths=old_paths))
    write(site / "_static" / "lecture_specific" / "troubleshooting" / "launch.png", "the site's own launch.png")
    return repo


def summary(res):
    return [line for line in res.stdout.splitlines() if "old paths" in line]


def test_old_paths_copies_each_moved_file_the_site_lists_and_clean_removes_them(make_repo):
    repo = old_paths_repo(make_repo)
    before = staged(repo)

    step_summary = repo.root / "step-summary.md"

    res = repo.run("stage-site", "programming", env={"GITHUB_STEP_SUMMARY": str(step_summary)})

    assert res.returncode == 0, res.stdout + res.stderr
    # The counts and each warning in the step's summary too, under Actions.
    assert step_summary.read_text() == (
        "#### Old paths (`tools/stage-site programming`)\n\n"
        "3 file(s) copied to the series' old paths, 0 skipped as already present, 1 missing\n\n"
        f"- `[missing] lectures/{OLD}/numba/gone.png: the ledger records it as moved to lectures/_static/numba/gone.png, "
        "which is not there to copy`\n\n"
    )
    # The first line counts every file copied, as --clean counts every file
    # it removes.
    assert res.stdout.splitlines() == [
        "stage-site programming: 10 file(s) copied into lectures/, 3 of them to the series' old paths (recorded in "
        "_build/stage-site.json)",
        f"  [missing] lectures/{OLD}/numba/gone.png: the ledger records it as moved to lectures/_static/numba/gone.png, "
        "which is not there to copy",
        "stage-site programming: old paths (site.yml old_paths): 3 file(s) copied to the series' old paths, 0 skipped "
        "as already present, 1 missing",
    ]
    for old, new in zip(COPIED, ["_static/about_py/fig.png", "_static/numba/notes.pdf", "_static/_shared/sci/shared.png"]):
        assert repo.pool(old).read_bytes() == POOL_FILES[new], old
    # Not intro's path, not a different file, not an include outside
    # _static/, not a lecture the site does not list, and not a file the pool
    # lacks.
    lecture_specific = sorted(p.relative_to(repo.pool("")).as_posix() for p in repo.pool(OLD).rglob("*") if p.is_file())
    assert lecture_specific == sorted(COPIED + [f"{OLD}/troubleshooting/launch.png"])
    assert not repo.pool("_admonition").exists()
    record = json.loads((repo.root / "_build" / "stage-site.json").read_text())
    assert [f for f in record["files"] if "from" in f] == [
        {"path": f"lectures/{OLD}/about_py/fig.png", "sha256": sha(b"fig"), "from": "lectures/_static/about_py/fig.png"},
        {"path": f"lectures/{OLD}/numba/notes.pdf", "sha256": sha(b"notes"), "from": "lectures/_static/numba/notes.pdf"},
        {"path": f"lectures/{OLD}/sci/shared.png", "sha256": sha(b"shared"),
         "from": "lectures/_static/_shared/sci/shared.png"},
    ]
    assert record["dirs"] == [f"lectures/{OLD}", f"lectures/{OLD}/troubleshooting", f"lectures/{OLD}/about_py",
                              f"lectures/{OLD}/numba", f"lectures/{OLD}/sci"]

    res = repo.stage_site("--clean", "programming")

    assert res.returncode == 0, res.stdout
    assert "10 file(s) removed" in res.stdout
    assert staged(repo) == before


def test_old_paths_is_off_without_the_field_and_unless_true(make_repo):
    for old_paths in (None, False, "yes"):
        repo = old_paths_repo(make_repo, old_paths=old_paths)
        step_summary = repo.root / "step-summary.md"

        res = repo.run("stage-site", "programming", env={"GITHUB_STEP_SUMMARY": str(step_summary)})

        assert res.returncode == 0, res.stdout + res.stderr
        # What staging printed before the field existed, and nothing more.
        assert res.stdout.splitlines() == [
            "stage-site programming: 7 file(s) copied into lectures/ (recorded in _build/stage-site.json)",
        ]
        assert sorted(p.name for p in repo.pool(OLD).rglob("*") if p.is_file()) == ["launch.png"]
        record = json.loads((repo.root / "_build" / "stage-site.json").read_text())
        assert all("from" not in f for f in record["files"])
        assert not step_summary.exists()


def test_a_consumers_site_stages_as_before_with_the_real_dp_site_yml(make_repo):
    # dp's loss at its cutover was accepted (QuantEcon/project-monorepo#85):
    # its real site.yml does not set the field, so staging dp copies nothing to
    # an old path, even with a ledger that would give it some, and prints and
    # records what it did before.
    real = yaml.safe_load((REAL_SITES / "dp" / "site.yml").read_text(encoding="utf-8"))
    assert "old_paths" not in real
    repo = old_paths_repo(make_repo)
    assets = {k: v + [source("dp", v[0]["path"])] for k, v in ASSETS.items()}
    write_ledger(repo, assets=assets)
    make_site(repo, key="dp", toc=("intro", "about_py", "numba"), cfg=config("dp", mapping={"intro": [PROG_URL, None]}),
              meta=(REAL_SITES / "dp" / "site.yml").read_text(encoding="utf-8"))

    step_summary = repo.root / "step-summary.md"

    res = repo.run("stage-site", "dp", env={"GITHUB_STEP_SUMMARY": str(step_summary)})

    assert res.returncode == 0, res.stdout + res.stderr
    assert not step_summary.exists()
    assert res.stdout.splitlines() == ["stage-site dp: 6 file(s) copied into lectures/ (recorded in _build/stage-site.json)"]
    assert not repo.pool(OLD).exists()
    record = json.loads((repo.root / "_build" / "stage-site.json").read_text())
    assert record == {
        "site": "dp",
        "files": [{"path": f"lectures/{name}", "sha256": sha((repo.root / "sites" / "dp" / name).read_bytes())}
                  for name in ("_config.yml", "_toc.yml", "intro.md", "_static/lectures-favicon.ico",
                               "_static/qe-logo.png", "_static/quantecon-logo-transparent.png")],
        "dirs": [],
        "rewritten": [],
    }


def test_the_five_series_sites_switch_old_paths_on_and_dp_does_not():
    found = {p.parent.name: yaml.safe_load(p.read_text(encoding="utf-8")).get("old_paths")
             for p in sorted(REAL_SITES.glob("*/site.yml"))}
    assert found == {"advanced": True, "dp": None, "intermediate": True, "intro": True, "jax": True,
                     "programming": True}


def test_old_paths_never_overwrites_what_is_there(make_repo):
    repo = old_paths_repo(make_repo)
    outside = repo.root / "outside.png"
    assets = {
        **ASSETS,
        # One left in lectures/ by an earlier build, one at the path of a file
        # the site's own _static/ stages, and a link that leads out.
        "_static/about_py/kept.png": [source("programming", f"{OLD}/about_py/kept.png")],
        "_static/about_py/launch.png": [source("programming", f"{OLD}/troubleshooting/launch.png")],
        "_static/about_py/link.png": [source("programming", f"{OLD}/about_py/link.png")],
    }
    uses = {**USES, "about_py": USES["about_py"] + ["_static/about_py/kept.png", "_static/about_py/launch.png",
                                                    "_static/about_py/link.png"]}
    write_ledger(repo, assets=assets, uses=uses)
    for name in ("kept.png", "launch.png", "link.png"):
        write(repo.pool(f"_static/about_py/{name}"), f"the pool's {name}")
    write(repo.pool(f"{OLD}/about_py/kept.png"), "left from an earlier build")
    repo.pool(f"{OLD}/about_py/link.png").symlink_to(outside)

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert [line for line in res.stdout.splitlines() if "[present]" in line] == [
        f"  [present] lectures/{OLD}/about_py/kept.png: left as it is, never overwritten",
        f"  [present] lectures/{OLD}/about_py/link.png: left as it is, never overwritten",
        f"  [present] lectures/{OLD}/troubleshooting/launch.png: left as it is, never overwritten",
    ]
    assert summary(res)[-1].endswith("3 file(s) copied to the series' old paths, 3 skipped as already present, 1 missing")
    assert repo.pool(f"{OLD}/about_py/kept.png").read_text() == "left from an earlier build"
    assert repo.pool(f"{OLD}/troubleshooting/launch.png").read_text() == "the site's own launch.png"
    assert not outside.exists()
    # The file left there is not staging's, so --clean leaves it.
    assert repo.stage_site("--clean", "programming").returncode == 0
    assert repo.pool(f"{OLD}/about_py/kept.png").read_text() == "left from an earlier build"


def test_a_missing_pool_file_is_a_warning_and_the_rest_are_copied(make_repo):
    repo = old_paths_repo(make_repo)
    repo.pool("_static/numba/notes.pdf").unlink()
    repo.pool("_static/about_py/fig.png").unlink()
    repo.pool("_static/about_py/fig.png").symlink_to(repo.pool("_static/_shared/sci/shared.png"))

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert [line for line in res.stdout.splitlines() if "[missing]" in line] == [
        f"  [missing] lectures/{OLD}/about_py/fig.png: the ledger records it as moved to "
        "lectures/_static/about_py/fig.png, which is not there to copy",
        f"  [missing] lectures/{OLD}/numba/gone.png: the ledger records it as moved to "
        "lectures/_static/numba/gone.png, which is not there to copy",
        f"  [missing] lectures/{OLD}/numba/notes.pdf: the ledger records it as moved to "
        "lectures/_static/numba/notes.pdf, which is not there to copy",
    ]
    assert summary(res)[-1].endswith("1 file(s) copied to the series' old paths, 0 skipped as already present, 3 missing")
    assert repo.pool(f"{OLD}/sci/shared.png").read_bytes() == b"shared"


def test_an_old_path_recorded_as_moved_to_two_files_is_copied_only_when_they_match(make_repo):
    repo = old_paths_repo(make_repo)
    assets = {**ASSETS,
              "_static/numba/twin.png": [source("programming", f"{OLD}/numba/twin.png")],
              "_static/about_py/twin.png": [source("programming", f"{OLD}/numba/twin.png")],
              "_static/numba/pair.png": [source("programming", f"{OLD}/numba/pair.png")],
              "_static/about_py/pair.png": [source("programming", f"{OLD}/numba/pair.png")]}
    uses = {**USES, "numba": USES["numba"] + ["_static/numba/twin.png", "_static/numba/pair.png"],
            "about_py": USES["about_py"] + ["_static/about_py/twin.png", "_static/about_py/pair.png"]}
    write_ledger(repo, assets=assets, uses=uses)
    write(repo.pool("_static/numba/twin.png"), "one")
    write(repo.pool("_static/about_py/twin.png"), "another")
    write(repo.pool("_static/numba/pair.png"), "the same")
    write(repo.pool("_static/about_py/pair.png"), "the same")

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert [line for line in res.stdout.splitlines() if "[ambiguous]" in line] == [
        f"  [ambiguous] lectures/{OLD}/numba/twin.png: the ledger records it as moved to "
        "lectures/_static/about_py/twin.png and lectures/_static/numba/twin.png, which differ, so neither is copied",
    ]
    assert summary(res)[-1].endswith("4 file(s) copied to the series' old paths, 0 skipped as already present, "
                                     "1 missing, 1 ambiguous")
    assert not repo.pool(f"{OLD}/numba/twin.png").exists()
    assert repo.pool(f"{OLD}/numba/pair.png").read_text() == "the same"


def listed_map(repo, key="programming", listed=("about_py", "numba"), url=PROG_URL, ledger=None):
    tool = stage_site_module()
    return tool.old_path_map(key, url, set(listed), repo.ledger() if ledger is None else ledger)


def without(ledger, field):
    """A copy of ``ledger`` with ``field`` taken out of every record: a
    lecture's (``rewrites``) or a file's (``old_paths``)."""
    ledger = copy.deepcopy(ledger)
    for record in [*ledger["assets"].values(), *(e for k, e in ledger.items() if k != "assets")]:
        record.pop(field, None)
    return ledger


def promote_module():
    loader = importlib.machinery.SourceFileLoader("promote_under_test", str(Path(__file__).parent.parent / "promote"))
    spec = importlib.util.spec_from_loader("promote_under_test", loader)
    tool = importlib.util.module_from_spec(spec)
    loader.exec_module(tool)
    return tool


def real_switch(repo, key):
    """``tools/promote --switch KEY`` on the scratch repository, the real
    switch, once its preconditions hold. It refuses, writing nothing, unless
    the pool holds the series' copies at its pin, so the mirrors get them
    first: each lecture canonical in the series, the pool file with its
    rewrites undone (checked to replay to the pool file, as the switch
    checks), recorded by its digest and promoted at the pin; and each file's
    current copy (a row with no `digest` of its own, so neither behind nor
    `differs`), the pool's bytes at the path the row records. What
    stage-site's map reads is left as it is: each lecture's `rewrites` and
    `assets`, which series it is canonical in, and each row's series, path
    and `differs`. The scratch repository carries the real manifest's
    cut-over marks (the caller writes them), and has no canonical map,
    bibliography list or toc watch, which a cutover settles first; any other refusal (the
    switch's message is the failure) is one the series' cutover would meet
    too. Returns the switch's ledger."""
    replay = promote_module().replay_rewrites
    ledger = repo.ledger()
    pin = repo.pin(key)
    for name, entry in ledger.items():
        if name == "assets" or entry.get("canonical") != key:
            continue
        pool = repo.pool(name[len("lectures/"):]).read_bytes().decode("utf-8")
        text = pool
        for item in reversed(entry.get("rewrites") or []):
            text = text.replace(item["to"], item["from"])
        assert replay(text, entry.get("rewrites")) == pool, f"{name}: no copy of {key}'s replays to the pool file"
        own = next(i for i in entry["sources"] if i["series"] == key)
        repo.mirror_file(key, own["path"], text)
        own["digest"] = sha(text.encode("utf-8"))
        entry["promoted_at"][key] = pin
    for dest, meta in (ledger.get("assets") or {}).items():
        for item in meta.get("sources") or []:
            if "digest" not in item and not item.get("differs") and repo.pool(dest).is_file():
                repo.mirror_file(item["series"], item["path"], repo.pool(dest).read_bytes())
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False, allow_unicode=True, width=4096),
                                encoding="utf-8")

    res = repo.promote("--switch", key)

    assert res.returncode == 0, res.stdout + res.stderr
    return repo.ledger()


def test_the_map_is_the_ledgers_record_for_the_series_and_the_lectures_listed(make_repo):
    repo = old_paths_repo(make_repo)

    assert listed_map(repo) == {
        f"{OLD}/about_py/fig.png": {"_static/about_py/fig.png"},
        f"{OLD}/numba/gone.png": {"_static/numba/gone.png"},
        f"{OLD}/numba/notes.pdf": {"_static/numba/notes.pdf"},
        f"{OLD}/sci/shared.png": {"_static/_shared/sci/shared.png"},
    }
    assert listed_map(repo, key="intro") == {f"{OLD}/sci_intro/shared.png": {"_static/_shared/sci/shared.png"}}
    assert listed_map(repo, listed=("other",)) == {f"{OLD}/other/unlisted.png": {"_static/other/unlisted.png"}}
    # A lecture listed but recorded nowhere, and a path that would leave
    # lectures/_static/.
    assert listed_map(repo, listed=("cobweb",)) == {}
    for odd in (f"{OLD}/../../../notes.pdf", f"{OLD}//numba/notes.pdf", f"{OLD}/./numba/notes.pdf"):
        # A path that leaves lectures/_static/, or one a path library reads
        # as another path (so two old paths could name one file).
        write_ledger(repo, assets={**ASSETS, "_static/numba/notes.pdf": [source("programming", odd)]})
        assert sorted(listed_map(repo)) == [f"{OLD}/about_py/fig.png", f"{OLD}/numba/gone.png", f"{OLD}/sci/shared.png"]
    # A ledger with no assets map.
    repo.ledger_path.write_text("lectures/about_py.md: {assets: [_static/about_py/fig.png]}\n", encoding="utf-8")
    assert listed_map(repo) == {}


def test_the_map_reads_each_files_old_paths_for_the_sites_own_series(make_repo):
    # A switch moves each row of the series' that it removes into the file's
    # old_paths, with differs: true for a different file, and does so for a
    # watched copy's files too, whose lecture keeps no rewrites of the
    # series. Here programming's rows are all in old_paths and no lecture is
    # switched, so old_paths alone give the map.
    repo = old_paths_repo(make_repo)
    old_paths = {
        "_static/about_py/fig.png": [source("programming", f"{OLD}/about_py/fig.png")],
        "_static/_shared/sci/shared.png": [source("programming", f"{OLD}/sci/shared.png")],
        # Another series' path, a different file, an include, a path that
        # leaves lectures/_static/, and a lecture the site does not list.
        "_static/numba/notes.pdf": [source("intro", f"{OLD}/numba/notes.pdf")],
        "_static/numba/differs.png": [source("programming", f"{OLD}/numba/differs.png", differs=True)],
        "_static/_shared/_admonition/gpu.md": [source("programming", "_admonition/gpu.md")],
        "_static/numba/gone.png": [source("programming", f"{OLD}/../../gone.png")],
        "_static/other/unlisted.png": [source("programming", f"{OLD}/other/unlisted.png")],
    }
    ledger = repo.ledger()
    for dest, meta in ledger["assets"].items():
        meta["sources"] = [i for i in meta["sources"] if i["series"] != "programming"]
        meta["old_paths"] = old_paths[dest]
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    assert listed_map(repo) == {
        f"{OLD}/about_py/fig.png": {"_static/about_py/fig.png"},
        f"{OLD}/sci/shared.png": {"_static/_shared/sci/shared.png"},
    }
    # intro's own: its sources row for shared.png, and its old path for notes.pdf.
    assert listed_map(repo, key="intro") == {f"{OLD}/sci_intro/shared.png": {"_static/_shared/sci/shared.png"},
                                             f"{OLD}/numba/notes.pdf": {"_static/numba/notes.pdf"}}
    assert listed_map(repo, listed=("other",)) == {f"{OLD}/other/unlisted.png": {"_static/other/unlisted.png"}}

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert summary(res)[-1].endswith("2 file(s) copied to the series' old paths, 0 skipped as already present, 0 missing")
    assert repo.pool(f"{OLD}/about_py/fig.png").read_bytes() == b"fig"
    assert repo.pool(f"{OLD}/sci/shared.png").read_bytes() == b"shared"
    assert not repo.pool(f"{OLD}/numba").exists()
    assert not repo.pool(f"{OLD}/other").exists()


def test_the_map_outlasts_the_series_switch_through_old_paths_and_rewrites(make_repo):
    # The switch takes the series out of every file's sources, keeping each
    # row's path in the file's old_paths; its lectures keep their rewrites,
    # with switched_at naming the series.
    repo = old_paths_repo(make_repo)
    before = listed_map(repo)
    # The ledger's own rewrites, not the sources, before the switch: a lecture
    # not switched is read from its files' sources alone.
    write_ledger(repo, assets={k: [i for i in v if i["series"] != "programming"] for k, v in ASSETS.items()})
    assert listed_map(repo) == {}

    write_ledger(repo)
    # The pool's text names the files each lecture uses, so the switch, which
    # reads a pool lecture's assets from its text, finds the ones recorded;
    # gone.png is there for the switch (it refuses a missing pool file), and
    # gone again before staging.
    for slug, used in USES.items():
        write(repo.pool(f"{slug}.md"), lecture_text(slug, refs=used))
    write(repo.pool("_static/numba/gone.png"), b"")
    ledger = real_switch(repo, "programming")
    repo.pool("_static/numba/gone.png").unlink()
    assert {k: ledger[f"lectures/{k}.md"]["assets"] for k in USES} == {k: sorted(v) for k, v in USES.items()}
    assert all(i["series"] != "programming" for meta in ledger["assets"].values() for i in meta["sources"])
    assert ledger["lectures/numba.md"]["switched_at"]["series"] == "programming"
    assert ledger["assets"]["_static/numba/differs.png"]["old_paths"] == [
        {"series": "programming", "path": f"{OLD}/numba/differs.png", "differs": True}]

    after = listed_map(repo)

    # The same map as before the switch: the two readings agree, each old path once,
    # and differs.png's copy, a different file, stays out, by its mark in
    # old_paths.
    assert after == before
    assert listed_map(repo, ledger=without(ledger, "rewrites")) == before
    # The rewrites alone name differs.png's path too (the series' text used
    # it), so its mark keeps it out of what they give.
    assert listed_map(repo, ledger=without(ledger, "old_paths")) == {
        **before, f"{OLD}/numba/differs.png": {"_static/numba/differs.png"}}
    # intro reads no rewrite of a lecture switched from programming, and only
    # the site's own address is read as the site in a rewrite.
    assert listed_map(repo, key="intro") == {}
    assert f"{OLD}/numba/notes.pdf" not in listed_map(repo, url="https://python.quantecon.org/",
                                                     ledger=without(ledger, "old_paths"))
    # A rewrite whose `to` leaves lectures/_static/ is not a move.
    ledger = repo.ledger()
    ledger["lectures/numba.md"]["rewrites"].append({"from": f"{OLD}/numba/escape.png", "to": "_static/../../outside.png"})
    ledger["lectures/numba.md"]["rewrites"].append({"from": f"{OLD}/numba/escape2.png", "to": "../outside.png"})
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    write(repo.root / "outside.png", "not the pool's")
    assert listed_map(repo) == after

    res = repo.stage_site("programming")
    assert res.returncode == 0, res.stdout + res.stderr
    assert summary(res)[-1].endswith("3 file(s) copied to the series' old paths, 0 skipped as already present, 1 missing")
    assert not repo.pool(f"{OLD}/numba/differs.png").exists()
    assert repo.stage_site("--clean", "programming").returncode == 0

    # Where the two readings disagree, the old path is recorded as moved to
    # two files, listed as ambiguous when they differ, as before the switch.
    ledger["assets"]["_static/numba/notes.pdf"]["old_paths"].append(
        {"series": "programming", "path": f"{OLD}/about_py/fig.png"})
    repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert not_copied(res, "ambiguous") == [
        f"  [ambiguous] lectures/{OLD}/about_py/fig.png: the ledger records it as moved to "
        "lectures/_static/about_py/fig.png and lectures/_static/numba/notes.pdf, which differ, so neither is copied"]
    assert not repo.pool(f"{OLD}/about_py/fig.png").exists()


def test_site_yml_old_paths_is_true_or_false_and_not_a_consumers(make_repo):
    repo = make_repo(["intro", "dp"], consumers=("dp",))
    write(repo.pool("solow.md"), lecture_text("Solow"))
    write(repo.pool("_static/quant-econ.bib"), "")
    make_site(repo, key="intro", meta=site_yml(old_paths="yes"))
    make_site(repo, key="dp", cfg=config("dp", mapping={"intro": ["https://intro.quantecon.org/", None]}),
              meta=site_yml(old_paths=True))

    res = repo.pool_check()

    assert problems(res) == [
        "[site-yml] sites/dp/site.yml: old_paths is for a site whose series owns lectures, and `dp` is "
        "`class: consumer` in sync/manifest.yml: the ledger records no file of its copies",
        "[site-yml] sites/intro/site.yml: old_paths 'yes' is not true or false",
    ]

    write(repo.root / "sites" / "intro" / "site.yml", site_yml(old_paths=True))
    write(repo.root / "sites" / "dp" / "site.yml", site_yml(old_paths=False))
    res = repo.pool_check()
    assert res.returncode == 0, res.stdout + res.stderr


def extra_rows(repo, rows):
    """The fixture's ledger with more files: ``{pool path: (user lecture,
    programming's old path, bytes or None)}``; a file with bytes is written to
    the pool."""
    assets, uses = dict(ASSETS), {k: list(v) for k, v in USES.items()}
    for new, (slug, old, data) in rows.items():
        assets[new] = [source("programming", old)]
        uses[slug].append(new)
        if data is not None:
            write(repo.pool(new), data)
    write_ledger(repo, assets=assets, uses=uses)


def not_copied(res, kind):
    return [line for line in res.stdout.splitlines() if line.startswith(f"  [{kind}]")]


def test_old_paths_that_differ_only_in_case_are_not_copied(make_repo):
    # A disk that ignores case (macOS) takes them for one file, so neither is
    # copied; nor is one that differs only in case from a file the site's own
    # _static/ stages.
    repo = old_paths_repo(make_repo)
    extra_rows(repo, {"_static/about_py/upper.png": ("about_py", f"{OLD}/about_py/FIG.png", "upper"),
                      "_static/about_py/site.png": ("about_py", f"{OLD}/troubleshooting/LAUNCH.png", "the pool's")})

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert not_copied(res, "blocked") == [
        f"  [blocked] lectures/{OLD}/about_py/FIG.png: lectures/{OLD}/about_py/fig.png differs from it only in case, "
        "so neither is copied",
        f"  [blocked] lectures/{OLD}/about_py/fig.png: lectures/{OLD}/about_py/FIG.png differs from it only in case, "
        "so neither is copied",
    ]
    assert not_copied(res, "present") == [
        f"  [present] lectures/{OLD}/troubleshooting/LAUNCH.png: left as it is, never overwritten"]
    assert summary(res)[-1].endswith("2 file(s) copied to the series' old paths, 1 skipped as already present, "
                                     "1 missing, 2 blocked")
    assert not repo.pool(f"{OLD}/about_py").exists()
    assert repo.pool(f"{OLD}/troubleshooting/launch.png").read_text() == "the site's own launch.png"
    assert sorted(p.name for p in repo.pool(f"{OLD}/troubleshooting").iterdir()) == ["launch.png"]


def test_an_old_path_that_would_be_a_file_and_a_folder_at_once_is_not_copied(make_repo):
    # Two old paths where one is the other's folder, and old paths at a folder
    # of, or under, a file the site's own _static/ stages: listed, and staging
    # goes on.
    repo = old_paths_repo(make_repo)
    extra_rows(repo, {"_static/numba/x.png": ("numba", f"{OLD}/numba/x.png", "x"),
                      "_static/numba/inner.png": ("numba", f"{OLD}/numba/x.png/inner.png", "inner"),
                      "_static/about_py/under.png": ("about_py", f"{OLD}/troubleshooting/launch.png/under.png", "u"),
                      "_static/about_py/folder.png": ("about_py", f"{OLD}/troubleshooting", "f")})

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    under, way = ("another file staging writes lies under it, so it would be a file and a folder at once",
                  "a folder on its way is another file staging writes, so it would be a file and a folder at once")
    assert not_copied(res, "blocked") == [
        f"  [blocked] lectures/{OLD}/numba/x.png: {under}",
        f"  [blocked] lectures/{OLD}/numba/x.png/inner.png: {way}",
        f"  [blocked] lectures/{OLD}/troubleshooting: {under}",
        f"  [blocked] lectures/{OLD}/troubleshooting/launch.png/under.png: {way}",
    ]
    assert not repo.pool(f"{OLD}/numba/x.png").exists()
    assert repo.pool(f"{OLD}/troubleshooting/launch.png").read_text() == "the site's own launch.png"
    assert repo.pool(f"{OLD}/numba/notes.pdf").read_bytes() == b"notes"
    assert repo.stage_site("--clean", "programming").returncode == 0


def test_an_old_path_at_a_folder_of_a_staged_file_alone_is_not_copied(make_repo):
    # Only the site's own launch.png makes troubleshooting/ a folder: no other
    # old path lies under it.
    repo = old_paths_repo(make_repo)
    extra_rows(repo, {"_static/about_py/folder.png": ("about_py", f"{OLD}/troubleshooting", "f")})

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert not_copied(res, "blocked") == [
        f"  [blocked] lectures/{OLD}/troubleshooting: another file staging writes lies under it, so it would be a "
        "file and a folder at once"]
    assert repo.pool(f"{OLD}/troubleshooting/launch.png").read_text() == "the site's own launch.png"


def test_an_old_path_that_differs_only_in_case_from_an_upper_case_staged_file_is_present(make_repo):
    repo = old_paths_repo(make_repo)
    write(repo.root / "sites/programming/_static/lecture_specific/workspace/Sine.PNG", "the site's own Sine.PNG")
    extra_rows(repo, {"_static/about_py/sine.png": ("about_py", f"{OLD}/workspace/sine.png", "the pool's")})

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert not_copied(res, "present") == [
        f"  [present] lectures/{OLD}/workspace/sine.png: left as it is, never overwritten"]
    assert [(p.name, p.read_text()) for p in repo.pool(f"{OLD}/workspace").iterdir()] == [
        ("Sine.PNG", "the site's own Sine.PNG")]


def test_the_tests_never_write_to_the_runs_own_step_summary(make_repo, monkeypatch, tmp_path):
    # conftest's run drops GITHUB_STEP_SUMMARY, so under GitHub Actions a
    # fixture's numbers never reach the tests job's summary; a test that
    # checks the summary passes its own file.
    runs_own = tmp_path / "the-runs-own-summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(runs_own))
    repo = old_paths_repo(make_repo)

    assert repo.stage_site("programming").returncode == 0
    assert repo.stage_site("--clean", "programming").returncode == 0
    assert not runs_own.exists()
    own = tmp_path / "own.md"
    assert repo.run("stage-site", "programming", env={"GITHUB_STEP_SUMMARY": str(own)}).returncode == 0
    assert own.read_text().startswith("#### Old paths (`tools/stage-site programming`)")
    assert not runs_own.exists()


def test_staging_never_writes_through_a_linked_folder_or_over_a_file_on_the_way(make_repo):
    repo = old_paths_repo(make_repo)
    outside = repo.root / "outside"
    outside.mkdir()
    repo.pool(OLD).mkdir(parents=True)
    repo.pool(f"{OLD}/about_py").symlink_to(outside, target_is_directory=True)
    write(repo.pool(f"{OLD}/numba"), "a file where a folder goes")

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert not_copied(res, "blocked") == [
        f"  [blocked] lectures/{OLD}/about_py/fig.png: lectures/{OLD}/about_py is a link, and staging never writes "
        "through a link or over a file",
        f"  [blocked] lectures/{OLD}/numba/gone.png: lectures/{OLD}/numba is a file, and staging never writes "
        "through a link or over a file",
        f"  [blocked] lectures/{OLD}/numba/notes.pdf: lectures/{OLD}/numba is a file, and staging never writes "
        "through a link or over a file",
    ]
    assert list(outside.iterdir()) == []
    assert repo.pool(f"{OLD}/numba").read_text() == "a file where a folder goes"
    assert repo.pool(f"{OLD}/sci/shared.png").read_bytes() == b"shared"
    assert summary(res)[-1].endswith("1 file(s) copied to the series' old paths, 0 skipped as already present, "
                                     "0 missing, 3 blocked")


def test_a_malformed_site_yml_toc_or_ledger_is_a_clear_error_and_nothing_is_copied(make_repo):
    for name in ("sites/programming/site.yml", "sites/programming/_toc.yml", "sync/ledger.yml"):
        repo = old_paths_repo(make_repo)
        before = staged(repo)
        write(repo.root / name, "old_paths: [true\n")

        res = repo.stage_site("programming")

        assert res.returncode == 2, res.stdout + res.stderr
        assert res.stderr.startswith(f"error: {name} could not be read as YAML: "), res.stderr
        assert "Traceback" not in res.stderr
        assert staged(repo) == before
        assert not (repo.root / "_build" / "stage-site.json").exists()


def shape(ledger, where, value):
    """``ledger`` with the part at ``where`` (keys, outermost first; none for
    the whole) set to ``value``."""
    if not where:
        return value
    part = ledger
    for k in where[:-1]:
        part = part[k]
    part[where[-1]] = value
    return ledger


@pytest.mark.parametrize("where, said", [
    ((), "its top level is not a mapping"),
    (("assets",), "`assets` is not a mapping"),
    (("lectures/numba.md",), "lectures/numba.md is not a mapping"),
    (("lectures/numba.md", "assets"), "lectures/numba.md's `assets` is not a list"),
    (("lectures/numba.md", "switched_at"), "lectures/numba.md's `switched_at` is not a mapping"),
    (("lectures/numba.md", "rewrites"), "lectures/numba.md's `rewrites` is not a list"),
    (("assets", "_static/numba/notes.pdf"), "the file record _static/numba/notes.pdf is not a mapping"),
    (("assets", "_static/numba/notes.pdf", "sources"), "_static/numba/notes.pdf's `sources` is not a list"),
    (("assets", "_static/numba/notes.pdf", "old_paths"), "_static/numba/notes.pdf's `old_paths` is not a list"),
])
def test_a_ledger_of_the_wrong_shape_is_a_clear_error_and_nothing_is_copied(make_repo, where, said):
    # YAML, but not a ledger where old paths read it: an error naming the
    # part, as for a ledger that is not YAML, not a traceback. numba is
    # switched from programming, so its rewrites are read.
    repo = old_paths_repo(make_repo)
    before = staged(repo)
    ledger = repo.ledger()
    ledger["lectures/numba.md"]["switched_at"] = {"series": "programming", "pin": "0" * 40, "date": "2026-12-10"}
    repo.ledger_path.write_text(yaml.safe_dump(shape(ledger, where, 5), sort_keys=False), encoding="utf-8")

    res = repo.stage_site("programming")

    assert res.returncode == 2, res.stdout + res.stderr
    assert res.stderr == f"error: sync/ledger.yml is not shaped as a ledger: {said}\n"
    assert staged(repo) == before
    assert not (repo.root / "_build" / "stage-site.json").exists()


def test_a_missing_ledger_is_a_warning(make_repo):
    repo = old_paths_repo(make_repo)
    repo.ledger_path.unlink()

    res = repo.stage_site("programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.splitlines()[1:] == [
        "  [no ledger] sync/ledger.yml is not there, so nothing records a move and nothing is copied",
        "stage-site programming: old paths (site.yml old_paths): 0 file(s) copied to the series' old paths, 0 skipped "
        "as already present, 0 missing",
    ]


# Each site's old-path map on the real ledger, sites and pool: its size, and
# a digest of the map itself (each old path and the pool path it is copied
# from, map_digest), so a rename that keeps the size fails too (5 December
# 2026). The size is what the build copies while nothing is present,
# missing, ambiguous or blocked.
REAL_MAPS = {
    "programming": (51, "0a41dcf6e4e5"),
    "intro": (16, "9a2b418ce9c4"),
    "intermediate": (26, "e863ce8c6e3f"),
    "advanced": (46, "05ba8642ec6b"),
    "jax": (9, "6a457b609a07"),
}


def real_map(tool, key, ledger):
    site = REAL_SITES / key
    url = yaml.safe_load((site / "site.yml").read_text(encoding="utf-8"))["url"]
    return tool.old_path_map(key, url, tool.listed_lectures(site, tool.read_yaml(site / "_toc.yml")), ledger)


def map_lines(found):
    return [f"{old} -> {new}" for old in sorted(found) for new in sorted(found[old])]


def map_digest(found):
    return hashlib.sha256("".join(line + "\n" for line in map_lines(found)).encode("utf-8")).hexdigest()[:12]


def test_each_sites_old_path_map_on_the_real_ledger_is_the_one_pinned_here():
    """A map that shrinks is silent at build time (the copies just stop), so
    each real map is pinned here, its size and a digest of its paths. This
    test fails when a change to sync/ledger.yml, a site's _toc.yml or
    tools/stage-site adds, drops or renames an old path a site's build
    copies; tests.yml runs on all three. The failure prints each changed
    site's map as it is now.

    When it fails, see what came or went: diff the printed map with the same
    on main (`old_path_map`, as `real_map` here calls it), or compare
    `tools/stage-site <key>`'s old-paths line (then `--clean`) on both. If a
    lecture or a file was added, promoted, renamed or retired upstream and the
    change is meant, update its entry in REAL_MAPS (`map_digest` of the new
    map) in the same pull request, saying why in its body. On the
    drift-check's refresh pull request (`drift/refresh`), which the nightly
    run force-pushes, a commit to the bot's branch is lost at the next run:
    review the change there, and update REAL_MAPS in a follow-up pull request
    to main, not on the bot's branch. If an old path a reader may hold was
    dropped (a release's notebook names it), stop and have it decided first:
    sites/README.md, "Files at the series' old paths"."""
    tool = stage_site_module()
    ledger = yaml.safe_load((REAL / "sync" / "ledger.yml").read_text(encoding="utf-8"))
    on = {p.parent.name for p in REAL_SITES.glob("*/site.yml")
          if yaml.safe_load(p.read_text(encoding="utf-8")).get("old_paths") is True}
    assert on == set(REAL_MAPS)
    maps = {key: real_map(tool, key, ledger) for key in REAL_MAPS}
    got = {key: (len(found), map_digest(found)) for key, found in maps.items()}
    changed = [key for key in REAL_MAPS if got[key] != REAL_MAPS[key]]
    assert got == REAL_MAPS, "\n".join(f"{key} now {got[key]}:\n  " + "\n  ".join(map_lines(maps[key]))
                                       for key in changed)


@pytest.mark.parametrize("key", list(REAL_MAPS))
def test_on_the_real_ledger_a_series_switch_keeps_its_map(make_repo, key):
    """The series switched alone by tools/promote's own switch
    (`--switch`), on a copy of the real ledger and pool: the switch keeps
    what stage-site reads after it (each switched lecture's `rewrites`,
    unchanged, and `switched_at.series`, and each removed row's path in the
    file record's `old_paths`), and the site's map is unchanged. Among it is
    intermediate's `pandas_panel/venn_diag.png`, which intermediate
    publishes as a watched copy of programming's lecture: no rewrite of
    intermediate's names it, and only `old_paths` keeps its path.

    It simulates a switch that has not run. The series' copies are not in the
    checkout, so `real_switch` gives the scratch mirrors what the switch
    checks, from the pool, and the switch runs as at a cutover. Once a series
    has cut over for real (its `cutover:` mark in sync/manifest.yml, which the
    switch writes last), its lectures are the pool's and there is nothing to
    simulate, so its case is skipped, saying so; the pinned map (above) then
    holds what its switch left, and the other series' cases still run. If a
    case fails at a cutover all the same (a switch that left no mark, or one
    that changed another series' map), read the failure before changing the
    expectation here: it is an old path lost."""
    manifest = yaml.safe_load((REAL / "sync" / "manifest.yml").read_text(encoding="utf-8"))["series"]
    if (manifest.get(key) or {}).get("cutover"):
        pytest.skip(f"{key} has cut over (its cutover: mark in sync/manifest.yml): its switch ran for real, so "
                    "there is nothing to simulate; the pinned map holds what it left")
    tool = stage_site_module()
    repo = make_repo(list(manifest), consumers=[k for k, v in manifest.items() if v.get("class") == "consumer"])
    # The real cut-over marks: the switch checks every record against them
    # first, so once a series that owns lectures has cut over, its
    # `switched_at` lectures need its mark here too.
    repo.write_manifest(repo.consumers, {k: v["cutover"] for k, v in manifest.items() if v.get("cutover")})
    # The pool's lectures and files: the switch reads each switched lecture's
    # assets from its text, and checks the files it hands to the pool.
    shutil.copytree(REAL / "lectures", repo.root / "lectures", dirs_exist_ok=True)
    real_text = (REAL / "sync" / "ledger.yml").read_text(encoding="utf-8")
    real = yaml.safe_load(real_text)
    repo.ledger_path.write_text(real_text, encoding="utf-8")

    after = real_switch(repo, key)

    owned = [k for k, e in real.items() if k != "assets" and e.get("canonical") == key]
    assert owned
    assert all(after[k]["switched_at"]["series"] == key and after[k]["rewrites"] == real[k]["rewrites"] for k in owned)
    assert all(i["series"] != key for meta in after["assets"].values() for i in meta.get("sources") or [])
    before_map, after_map = real_map(tool, key, real), real_map(tool, key, after)
    # Each old path the switch drops, adds or maps elsewhere.
    changed = sorted(o for o in set(before_map) | set(after_map) if before_map.get(o) != after_map.get(o))
    assert changed == []
