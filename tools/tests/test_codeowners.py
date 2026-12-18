"""tools/codeowners: CODEOWNERS generated from the ledger and the manifest,
and its stale-check in pool-check.yml (QuantEcon/project-monorepo#83,
acceptance criterion 3).

Two tests read this checkout: its CODEOWNERS is the tool's output, and
programming's owners are the owner's answer. The rest run a copy of the
tool against scratch records of their own, fixed and before programming's
cutover (a manifest, a ledger, the lectures' names, the sites' contents,
and the CODEOWNERS the tool writes for them), with scratch owners
(``SCRATCH_OWNERS``: a team for programming, so its block's lines differ
from the default owner's), so they hold whatever this repository's records
and owners become, programming's switch included, and then change a record
the way a cutover, a refresh or an author would."""

import importlib.machinery
import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REAL = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = REAL / ".github" / "workflows"
TEAM = "@QuantEcon/python-lectures"
BIB = "/lectures/_static/quant-econ.bib"
PIN = "0123456789abcdef0123456789abcdef01234567"


def run(root, *args):
    return subprocess.run(
        [sys.executable, str(root / "tools" / "codeowners"), *args],
        capture_output=True, text=True, cwd=str(root),
    )


# The scratch records: each series' lectures, before programming's cutover.
LECTURES = {
    "intro": ["business_cycle", "long_run_growth"],
    "programming": ["about_py", "autodiff", "numba", "pandas", "pandas_panel", "polars", "writing_good_code"],
    "intermediate": ["kalman"],
    "jax": ["jax_intro"],
}
N = len(LECTURES["programming"])
# Folders some lectures have (the file names one whether it exists or not).
FOLDERS = ["about_py", "pandas", "kalman"]
MANIFEST = """\
defaults:
  branch: main
  paths:
    - lectures/
series:
  intro:
    repo: QuantEcon/lecture-python-intro
  programming:
    repo: QuantEcon/lecture-python-programming
  intermediate:
    repo: QuantEcon/lecture-python.myst
  dp:
    repo: QuantEcon/lecture-dp
    class: consumer
    cutover: {date: '2026-12-07', pin: 7bc75d37c8acf2a014cd6bb99a937ce0f5e20e88}
  jax:
    repo: QuantEcon/lecture-jax
"""


# The scratch copy's SERIES_OWNERS, in place of this repository's.
SCRATCH_OWNERS = f"""\
SERIES_OWNERS = {{
    "programming": {{
        "owners": ["{TEAM}"],
        "issue": "QuantEcon/project-monorepo#86",
        "noted": "2026-12-09",
        "placeholder": True,
    }},
}}
"""
SERIES_OWNERS_RE = re.compile(r"^SERIES_OWNERS = \{\n.*?^\}\n", re.M | re.S)


def toc(slugs):
    return {"format": "jb-book", "root": "intro",
            "parts": [{"caption": "Lectures", "numbered": True, "chapters": [{"file": s} for s in slugs]}]}


@pytest.fixture
def repo(tmp_path):
    """Scratch records of its own (``LECTURES``, ``MANIFEST``), the tool
    (with ``SCRATCH_OWNERS``) and tools/promote it reads them with, and the
    CODEOWNERS it writes."""
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    for name in ("promote", "codeowners"):
        shutil.copy(REAL / "tools" / name, root / "tools" / name)
    tool = root / "tools" / "codeowners"
    source, n = SERIES_OWNERS_RE.subn(lambda _: SCRATCH_OWNERS, tool.read_text(encoding="utf-8"))
    assert n == 1, "SERIES_OWNERS not found in tools/codeowners"
    tool.write_text(source, encoding="utf-8")
    (root / "sync").mkdir()
    (root / "sync" / "manifest.yml").write_text(MANIFEST, encoding="utf-8")
    ledger = {}
    (root / "lectures" / "_static").mkdir(parents=True)
    for series, slugs in LECTURES.items():
        for slug in slugs:
            ledger[f"lectures/{slug}.md"] = {
                "canonical": series,
                "sources": [{"series": series, "path": f"{slug}.md", "digest": "0" * 64}],
                "promoted_at": {series: PIN}, "assets": [], "rewrites": [],
            }
            (root / "lectures" / f"{slug}.md").write_text(f"# {slug}\n", encoding="utf-8")
    ledger["assets"] = {}
    (root / "sync" / "ledger.yml").write_text(yaml.safe_dump(dict(sorted(ledger.items())), sort_keys=False),
                                              encoding="utf-8")
    for slug in FOLDERS:
        (root / "lectures" / "_static" / slug).mkdir()
    sites = {**LECTURES, "dp": ["numba", "kalman"]}
    for key, slugs in sites.items():
        (root / "sites" / key).mkdir(parents=True)
        (root / "sites" / key / "_toc.yml").write_text(yaml.safe_dump(toc(slugs), sort_keys=False), encoding="utf-8")
    res = run(root, "--write")
    assert res.returncode == 0, res.stdout + res.stderr
    return root


def text(root):
    return (root / "CODEOWNERS").read_text(encoding="utf-8")


def mark(root, series, date="2027-01-04"):
    """Write ``series``' cutover mark, as tools/promote --switch does: one
    line at the end of its stanza."""
    path = root / "sync" / "manifest.yml"
    manifest = path.read_text(encoding="utf-8")
    stanza = re.search(rf"^  {series}:\n    repo: [^\n]+\n", manifest, re.M)
    assert stanza, series
    line = f"    cutover: {{date: '{date}', pin: {PIN}}}\n"
    path.write_text(manifest[:stanza.end()] + line + manifest[stanza.end():], encoding="utf-8")


def switch_ledger(root, series, date="2027-01-04"):
    """The ledger as the switch leaves it: each lecture canonical in
    ``series`` becomes the pool's, with ``switched_at``."""
    path = root / "sync" / "ledger.yml"
    ledger = yaml.safe_load(path.read_text(encoding="utf-8"))
    n = 0
    for key, entry in ledger.items():
        if key != "assets" and entry.get("canonical") == series:
            entry["canonical"] = "pool"
            entry["switched_at"] = {"series": series, "pin": PIN, "date": date, "digest": "", "pool": ""}
            n += 1
    path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    return n


def commented_block(body, series):
    """The paths of ``series``' commented block, in order."""
    start = body.index(f"# {series} (")
    return [line[2:].split()[0] for line in body[start:].splitlines() if line.startswith("# /")]


def flat(body):
    """The comments' text with their line breaks undone."""
    return body.replace("\n# ", " ")


def live_lines(body):
    """Every line GitHub reads: neither a comment nor blank."""
    return [line for line in body.splitlines() if line.strip() and not line.startswith("#")]


# --------------------------------------------------------------------------- #
# Today's file                                                                  #
# --------------------------------------------------------------------------- #
def test_the_committed_file_is_the_one_it_writes():
    """The generator reproduces CODEOWNERS as committed, byte for byte."""
    res = run(REAL)
    assert res.returncode == 0, res.stderr
    assert res.stdout == (REAL / "CODEOWNERS").read_text(encoding="utf-8")
    res = run(REAL, "--check")
    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.startswith("clean:")


def test_programming_s_owners_are_the_owner_s_answer():
    """His answer of 2026-12-18 (QuantEcon/project-monorepo#181): @mmcky
    alone for now, with no placeholder, so its commented block names him
    once on each line."""
    module = load_module(REAL)
    assert module.SERIES_OWNERS["programming"]["owners"] == ["@mmcky"]
    assert not module.SERIES_OWNERS["programming"].get("placeholder")
    body = (REAL / "CODEOWNERS").read_text(encoding="utf-8")
    block = [line for line in body.splitlines() if line.startswith("# /")]
    assert block and all(line.split()[2:] == ["@mmcky"] for line in block)
    assert "placeholder" not in body


def test_the_scratch_copy_starts_clean(repo):
    res = run(repo, "--check")
    assert res.returncode == 0, res.stdout + res.stderr


def test_programming_s_block_is_its_ledger_entries_commented(repo):
    body = text(repo)
    ledger = yaml.safe_load((repo / "sync" / "ledger.yml").read_text(encoding="utf-8"))
    slugs = sorted(k[len("lectures/"):-3] for k, e in ledger.items() if k != "assets" and e.get("canonical") == "programming")
    expected = ["/sites/programming/"]
    for slug in slugs:
        # Its folder whether it has one or not: the file never reads the tree's folders.
        expected += [f"/lectures/{slug}.md", f"/lectures/_static/{slug}/"]
    assert commented_block(body, "programming") == expected
    assert f"({len(slugs)} lectures, each with a line for its own folder)" in flat(body)
    for line in body.splitlines():
        if line.startswith("# /"):
            assert line.endswith(f" {TEAM} @mmcky"), line
    # Nothing but @mmcky's lines is live, and the series with no owners named have no block.
    assert {line.split()[-1] for line in live_lines(body)} == {"@mmcky"}
    assert all(len(line.split()) == 2 for line in live_lines(body))
    assert f"{BIB} @mmcky\n" in body
    assert "# /lectures/business_cycle.md" not in body and "/sites/intro/" not in body


def test_dp_s_sentence_comes_from_its_mark(repo):
    body = text(repo)
    assert "# dp cut over on 2026-12-07; it owns no lecture, and sites/dp/ stays with the\n# default owner.\n" in body
    assert body.index("# dp cut over") < body.index("# programming (")


# --------------------------------------------------------------------------- #
# A hand edit                                                                   #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("edit", [
    # an owner added by hand to the bibliography's line
    lambda t: t.replace(f"{BIB} @mmcky\n", f"{BIB} {TEAM} @mmcky\n"),
    # programming's block uncommented by hand, line by line, before its mark
    lambda t: t.replace(f"# /lectures/numba.md {TEAM} @mmcky", f"/lectures/numba.md {TEAM} @mmcky"),
    # a lecture's line removed
    lambda t: t.replace(f"# /lectures/polars.md {TEAM} @mmcky\n", ""),
    # a comment reworded
    lambda t: t.replace("# Default owner for everything", "# The default owner for everything"),
    # a trailing blank line
    lambda t: t + "\n",
])
def test_a_hand_edit_fails_the_check(repo, edit):
    before = text(repo)
    after = edit(before)
    assert after != before
    (repo / "CODEOWNERS").write_text(after, encoding="utf-8")
    res = run(repo, "--check")
    assert res.returncode == 1, res.stdout + res.stderr
    assert "CODEOWNERS is stale" in res.stdout
    assert "run tools/codeowners --write" in res.stdout.replace("Run", "run")
    assert "--- CODEOWNERS (committed)" in res.stdout and "+++ CODEOWNERS (tools/codeowners)" in res.stdout
    # The check writes nothing; --write puts the file back.
    assert text(repo) == after
    assert run(repo, "--write").returncode == 0
    assert text(repo) == before
    assert run(repo, "--check").returncode == 0


def test_a_missing_file_fails_the_check(repo):
    before = text(repo)
    (repo / "CODEOWNERS").unlink()
    res = run(repo, "--check")
    assert res.returncode == 1
    assert "CODEOWNERS is missing" in res.stdout
    assert run(repo, "--write").returncode == 0
    assert text(repo) == before


def test_write_on_a_current_file_writes_nothing(repo):
    res = run(repo, "--write")
    assert res.returncode == 0
    assert "nothing written" in res.stdout


# --------------------------------------------------------------------------- #
# The cutover                                                                   #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("ledger_switched", [True, False], ids=["switched", "mark-alone"])
def test_programming_s_mark_uncomments_its_block(repo, ledger_switched):
    before = text(repo)
    paths = commented_block(before, "programming")
    assert len(paths) == 1 + 2 * N
    mark(repo, "programming")
    if ledger_switched:
        assert switch_ledger(repo, "programming") == N
    res = run(repo, "--check")
    assert res.returncode == 1, res.stdout + res.stderr
    assert run(repo, "--write").returncode == 0
    body = text(repo)
    # The same paths, now live, each the team's and @mmcky's, in the same order.
    block = [line for line in live_lines(body) if TEAM in line and not line.startswith(BIB)]
    assert [line.split()[0] for line in block] == paths
    assert all(line.split()[1:] == [TEAM, "@mmcky"] for line in block)
    assert not [line for line in body.splitlines() if line.startswith("# /")]
    # The team is added to the bibliography's line; the default lines stay.
    assert f"{BIB} {TEAM} @mmcky\n" in body
    for line in ("* @mmcky", "/.github/ @mmcky", "/CODEOWNERS @mmcky", "/sync/ @mmcky", "/lectures/ @mmcky"):
        assert line + "\n" in body
    # The note gives way to the cutover's, after dp's sentence.
    assert "# programming (QuantEcon/project-monorepo#86): the block below" not in body
    assert (f"# programming cut over on 2027-01-04 (QuantEcon/project-monorepo#86): {N} lectures, each with a "
            "line for its own folder, and its site's folder, sites/programming/.") in flat(body)
    assert body.index("# dp cut over") < body.index("# programming cut over")
    # The block's lines come last, so they win over /lectures/ @mmcky (the last match wins).
    assert body.rstrip("\n").splitlines()[-1] == f"/lectures/_static/writing_good_code/ {TEAM} @mmcky"
    # Everything before the bibliography's line is as it was.
    cut = before.index(BIB)
    assert body[:cut] == before[:cut]
    assert run(repo, "--check").returncode == 0


def test_the_default_owner_alone_is_named_once(repo):
    """A series whose owners are the default owner alone: each line of its
    block names @mmcky once, commented before the switch and live after
    it, and so does the bibliography's line."""
    module = load_module(repo)
    config = {"programming": {"owners": ["@mmcky"], "issue": "QuantEcon/project-monorepo#86", "noted": "2026-12-09"}}
    before = module.render(config)
    paths = commented_block(before, "programming")
    assert len(paths) == 1 + 2 * N
    assert [line for line in before.splitlines() if line.startswith("# /")] == [f"# {p} @mmcky" for p in paths]
    assert "placeholder" not in before
    mark(repo, "programming")
    switch_ledger(repo, "programming")
    after = module.render(config)
    assert after.splitlines()[-len(paths):] == [f"{p} @mmcky" for p in paths]
    assert f"{BIB} @mmcky" in after.splitlines()
    assert all(len(line.split()) == 2 for line in live_lines(after))


def test_a_cut_over_series_with_no_owners_named_is_an_error(repo):
    mark(repo, "intro")
    res = run(repo, "--check")
    assert res.returncode == 2
    assert "intro has cut over" in res.stderr and "SERIES_OWNERS" in res.stderr


def test_a_lecture_written_in_the_pool_takes_a_line_in_its_site_s_block(repo):
    mark(repo, "programming")
    switch_ledger(repo, "programming")
    assert run(repo, "--write").returncode == 0
    # An author adds a lecture and lists it in programming's site: the same
    # pull request carries its line, before the refresh records it.
    (repo / "lectures" / "pandas_new.md").write_text("", encoding="utf-8")
    toc_path = repo / "sites" / "programming" / "_toc.yml"
    toc = yaml.safe_load(toc_path.read_text(encoding="utf-8"))
    toc["parts"][-1]["chapters"].append({"file": "pandas_new"})
    toc_path.write_text(yaml.safe_dump(toc, sort_keys=False), encoding="utf-8")
    assert run(repo, "--check").returncode == 1
    assert run(repo, "--write").returncode == 0
    body = text(repo)
    lines = live_lines(body)
    i = lines.index(f"/lectures/pandas_new.md {TEAM} @mmcky")
    assert lines[i - 1] == f"/lectures/_static/pandas/ {TEAM} @mmcky"
    assert lines[i + 1] == f"/lectures/_static/pandas_new/ {TEAM} @mmcky"
    assert lines[i + 2] == f"/lectures/pandas_panel.md {TEAM} @mmcky"
    assert f"{N + 1} lectures, each with a line for its own folder" in flat(body)
    # The refresh then records it (`added_at`): the file does not change.
    ledger_path = repo / "sync" / "ledger.yml"
    ledger = yaml.safe_load(ledger_path.read_text(encoding="utf-8"))
    ledger["lectures/pandas_new.md"] = {"canonical": "pool", "added_at": {"date": "2027-01-05"}, "sources": [],
                                        "promoted_at": {}, "assets": [], "rewrites": []}
    ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    assert run(repo, "--check").returncode == 0


def test_a_lecture_no_cut_over_site_lists_takes_no_line(repo):
    mark(repo, "programming")
    switch_ledger(repo, "programming")
    assert run(repo, "--write").returncode == 0
    (repo / "lectures" / "stray.md").write_text("", encoding="utf-8")
    # The drift-check reports it (pool-unrecorded); it stays with the default owner.
    assert run(repo, "--check").returncode == 0


@pytest.mark.parametrize("marked", [False, True], ids=["before-cutover", "after-cutover"])
def test_a_folder_added_or_removed_changes_nothing(repo, marked):
    """A pull request that gives a lecture its first figure, or removes its
    last, need not touch CODEOWNERS (which only @mmcky may approve); nor
    does a folder left in a working tree, whatever its name."""
    if marked:
        mark(repo, "programming")
        switch_ledger(repo, "programming")
        assert run(repo, "--write").returncode == 0
    before = text(repo)
    assert f"/lectures/_static/autodiff/ {TEAM} @mmcky\n" in before
    assert not (repo / "lectures" / "_static" / "autodiff").exists()
    (repo / "lectures" / "_static" / "autodiff").mkdir()
    shutil.rmtree(repo / "lectures" / "_static" / "pandas")
    (repo / "lectures" / "_static" / "Autodiff_old").mkdir()
    assert run(repo, "--check").returncode == 0
    assert run(repo, "--write").returncode == 0 and text(repo) == before


@pytest.mark.parametrize("name", ["*", "my lecture", "[x]", "a?b", ".hidden", "-dash", "a#b", "ü"])
def test_a_lecture_whose_name_is_not_plain_stops_the_run(repo, name):
    """A name GitHub would read as a pattern (``*``, ``?``, ``[x]``), or a
    line it would skip (a space): after the cutover, a lecture written in
    the pool and listed in programming's site."""
    mark(repo, "programming")
    switch_ledger(repo, "programming")
    assert run(repo, "--write").returncode == 0
    before = text(repo)
    (repo / "lectures" / f"{name}.md").write_text("", encoding="utf-8")
    toc_path = repo / "sites" / "programming" / "_toc.yml"
    toc = yaml.safe_load(toc_path.read_text(encoding="utf-8"))
    toc["parts"][-1]["chapters"].append({"file": name})
    toc_path.write_text(yaml.safe_dump(toc, sort_keys=False), encoding="utf-8")
    for args in (["--check"], ["--write"], []):
        res = run(repo, *args)
        assert res.returncode == 2, res.stdout + res.stderr
        assert f"programming's lecture {name!r} is not a plain name" in res.stderr
    assert text(repo) == before


def test_a_ledger_entry_whose_name_is_not_plain_stops_the_run(repo):
    """Before the cutover too: the commented block would carry the line."""
    path = repo / "sync" / "ledger.yml"
    ledger = yaml.safe_load(path.read_text(encoding="utf-8"))
    ledger["lectures/*.md"] = dict(ledger["lectures/numba.md"])
    path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    res = run(repo, "--check")
    assert res.returncode == 2 and "programming's lecture '*' is not a plain name" in res.stderr


@pytest.mark.parametrize("key", ["*", "pro gramming", "[p]", ".hidden"])
def test_a_series_whose_name_is_not_plain_stops_the_run(repo, key):
    """A series' key names its site's folder, /sites/<key>/: one GitHub
    would read as a pattern, or skip, is refused like a lecture's name."""
    module = load_module(repo)
    with pytest.raises(module.CodeownersError, match=f"the series {re.escape(repr(key))} is not a plain name"):
        module.block_lines(key, [], lambda slug: [TEAM])
    assert module.block_lines("programming", [], lambda slug: [TEAM]) == [f"/sites/programming/ {TEAM} @mmcky"]


@pytest.mark.parametrize("old, new", [
    # A cut-over consumer's key: its sentence is written, not a block.
    ("  dp:\n", '  "dp\\n/lectures/ @unexpected\\n#":\n'),
    # A series named in no block at all.
    ("  jax:\n", '  "jax series":\n'),
])
def test_a_manifest_key_that_is_not_plain_stops_the_run(repo, old, new):
    """Every series key is checked before any is written: a line break in a
    consumer's would otherwise start lines GitHub reads
    (``/lectures/ @unexpected``)."""
    path = repo / "sync" / "manifest.yml"
    manifest = path.read_text(encoding="utf-8")
    assert manifest.count(old) == 1
    path.write_text(manifest.replace(old, new), encoding="utf-8")
    before = text(repo)
    for args in (["--check"], ["--write"], []):
        res = run(repo, *args)
        assert res.returncode == 2, res.stdout + res.stderr
        assert "is not a plain name" in res.stderr and "@unexpected\n" not in res.stdout
    assert text(repo) == before


def test_a_switched_lecture_is_its_series_whatever_its_site_lists(repo):
    """``switched_at.series`` names the series: a switched lecture the site
    no longer lists keeps its line in that series' block."""
    mark(repo, "programming")
    switch_ledger(repo, "programming")
    toc_path = repo / "sites" / "programming" / "_toc.yml"
    toc = yaml.safe_load(toc_path.read_text(encoding="utf-8"))
    for part in toc["parts"]:
        part["chapters"] = [c for c in part["chapters"] if c.get("file") != "polars"]
    toc_path.write_text(yaml.safe_dump(toc, sort_keys=False), encoding="utf-8")
    assert run(repo, "--write").returncode == 0
    assert f"/lectures/polars.md {TEAM} @mmcky\n" in text(repo)


def test_a_site_page_in_the_pool_takes_no_line(repo):
    """A site page staged into lectures/ for a build (``intro``, the root of
    programming's contents) is no pool lecture."""
    mark(repo, "programming")
    switch_ledger(repo, "programming")
    assert run(repo, "--write").returncode == 0
    for page in ("intro", "status"):
        (repo / "lectures" / f"{page}.md").write_text("", encoding="utf-8")
    assert run(repo, "--check").returncode == 0


def load_module(repo):
    loader = importlib.machinery.SourceFileLoader("qe_codeowners", str(repo / "tools" / "codeowners"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_a_lecture_several_cut_over_sites_list_takes_the_owners_of_each(repo):
    """With intro and programming cut over under different owners, a lecture
    written in the pool that both sites list goes in the first block, with
    both series' owners; the bibliography's line names both too."""
    intro_team = "@QuantEcon/intro-lectures"
    mark(repo, "programming")
    mark(repo, "intro", date="2027-02-01")
    switch_ledger(repo, "programming")
    switch_ledger(repo, "intro", date="2027-02-01")
    (repo / "lectures" / "shared_new.md").write_text("", encoding="utf-8")
    for key in ("programming", "intro"):
        toc_path = repo / "sites" / key / "_toc.yml"
        toc = yaml.safe_load(toc_path.read_text(encoding="utf-8"))
        toc["parts"][-1]["chapters"].append({"file": "shared_new"})
        toc_path.write_text(yaml.safe_dump(toc, sort_keys=False), encoding="utf-8")
    module = load_module(repo)
    config = {**module.SERIES_OWNERS,
              "intro": {"owners": [intro_team], "issue": "QuantEcon/project-monorepo#7", "noted": "2027-01-10"}}
    body = module.render(config)
    lines = body.splitlines()
    line = f"/lectures/shared_new.md {TEAM} {intro_team} @mmcky"
    assert line in lines and f"/lectures/_static/shared_new/ {TEAM} {intro_team} @mmcky" in lines
    assert lines.index(line) < lines.index(f"/sites/intro/ {intro_team} @mmcky")
    assert f"{BIB} {TEAM} {intro_team} @mmcky" in lines
    # Intro's own lectures are its team's alone.
    assert f"/lectures/long_run_growth.md {intro_team} @mmcky" in lines


def test_the_owners_are_checked(repo):
    module = load_module(repo)
    order, consumers = ["intro", "programming", "dp"], {"dp"}
    good = {"owners": [TEAM], "issue": "QuantEcon/project-monorepo#86", "noted": "2026-12-09"}
    module.checked_config({"programming": good}, order, consumers)
    for config, why in [
        ({"nope": good}, "not a series"),
        ({"dp": good}, "consumer series owns no lecture"),
        ({"programming": {**good, "owners": []}}, "`owners`"),
        ({"programming": {**good, "owners": ["QuantEcon/python-lectures"]}}, "`owners`"),
        ({"programming": {**good, "owners": [f"{TEAM}\n* @someone"]}}, "`owners`"),
        ({"programming": {**good, "owners": [f"{TEAM} @someone"]}}, "`owners`"),
        ({"programming": {**good, "issue": ""}}, "`issue`"),
        ({"programming": {**good, "noted": ""}}, "`noted`"),
        ({"programming": {k: v for k, v in good.items() if k != "noted"}}, "`noted`"),
    ]:
        with pytest.raises(module.CodeownersError, match=why):
            module.checked_config(config, order, consumers)


# --------------------------------------------------------------------------- #
# The workflows                                                                 #
# --------------------------------------------------------------------------- #
def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_pool_check_runs_the_stale_check():
    wf = workflow("pool-check.yml")
    paths = wf[True]["pull_request"]["paths"]
    for path in ("CODEOWNERS", "tools/codeowners", "tools/promote", "sync/manifest.yml", "sync/ledger.yml",
                 "lectures/**", "sites/**"):
        assert path in paths, path
    steps = wf["jobs"]["check"]["steps"]
    (step,) = [s for s in steps if "tools/codeowners" in s.get("run", "")]
    assert step["run"].strip() == "uv run --script tools/codeowners --check"
    # It reports even when an earlier step failed.
    assert step["if"] == "success() || failure()"


def test_the_refresh_writes_it_with_the_pool():
    steps = workflow("drift-check.yml")["jobs"]["refresh"]["steps"]
    names = [s.get("name") for s in steps]
    (i,) = [n for n, s in enumerate(steps) if s.get("run", "").strip() == "uv run --script tools/codeowners --write"]
    assert steps[i]["name"] == "Regenerate CODEOWNERS"
    assert i > names.index("Refresh the pool entries whose canonical source moved")
    opened = names.index("Open or update the refresh pull request")
    assert i < opened
    script = steps[opened]["run"]
    assert "git add lectures sync/ledger.yml CODEOWNERS" in script
    # A refresh whose only change is CODEOWNERS is titled as one, not as the bibliography's.
    assert "owners=$(git diff --cached --name-only -- CODEOWNERS | grep -c . || true)" in script
    assert script.index('elif [ "$bib" -gt 0 ]; then') < script.index(
        'title="codeowners: regenerate CODEOWNERS from the ledger"')
