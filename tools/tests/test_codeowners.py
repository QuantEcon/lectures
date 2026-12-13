"""tools/codeowners: CODEOWNERS generated from the ledger and the manifest,
and its stale-check in pool-check.yml (QuantEcon/project-monorepo#83,
acceptance criterion 3).

Most tests run a copy of the tool against a scratch copy of this
repository's own records (``sync/manifest.yml``, ``sync/ledger.yml``, the
names under ``lectures/`` and ``sites/``, the sites' ``_toc.yml`` files and
``CODEOWNERS``), so they test the file as it is, and then change a record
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


@pytest.fixture
def repo(tmp_path):
    """A scratch copy of the records the tool reads, and of CODEOWNERS."""
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    for name in ("promote", "codeowners"):
        shutil.copy(REAL / "tools" / name, root / "tools" / name)
    (root / "sync").mkdir()
    for name in ("manifest.yml", "ledger.yml"):
        shutil.copy(REAL / "sync" / name, root / "sync" / name)
    shutil.copy(REAL / "CODEOWNERS", root / "CODEOWNERS")
    (root / "lectures" / "_static").mkdir(parents=True)
    for p in (REAL / "lectures").glob("*.md"):
        (root / "lectures" / p.name).write_text("", encoding="utf-8")
    for p in (REAL / "lectures" / "_static").iterdir():
        if p.is_dir():
            (root / "lectures" / "_static" / p.name).mkdir()
    for site in (REAL / "sites").iterdir():
        if site.is_dir():
            (root / "sites" / site.name).mkdir(parents=True)
            if (site / "_toc.yml").is_file():
                shutil.copy(site / "_toc.yml", root / "sites" / site.name / "_toc.yml")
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


def test_the_scratch_copy_starts_clean(repo):
    res = run(repo, "--check")
    assert res.returncode == 0, res.stdout + res.stderr


def test_programming_s_block_is_its_ledger_entries_commented(repo):
    body = text(repo)
    ledger = yaml.safe_load((repo / "sync" / "ledger.yml").read_text(encoding="utf-8"))
    slugs = sorted(k[len("lectures/"):-3] for k, e in ledger.items() if k != "assets" and e.get("canonical") == "programming")
    expected = ["/sites/programming/"]
    for slug in slugs:
        expected.append(f"/lectures/{slug}.md")
        if (repo / "lectures" / "_static" / slug).is_dir():
            expected.append(f"/lectures/_static/{slug}/")
    assert commented_block(body, "programming") == expected
    n_folders = sum(1 for p in expected if p.startswith("/lectures/_static/"))
    assert f"({len(slugs)} lectures, {n_folders} with a folder of\n# their own)" in body
    for line in body.splitlines():
        if line.startswith("# /"):
            assert line.endswith(f" {TEAM} @mmcky"), line
    # Nothing but @mmcky's lines is live, and the series with no owners named have no block.
    assert {line.split()[-1] for line in live_lines(body)} == {"@mmcky"}
    assert all(len(line.split()) == 2 for line in live_lines(body))
    assert f"{BIB} @mmcky\n" in body
    assert "# /lectures/about.md" not in body and "/sites/intro/" not in body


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
    assert len(paths) == 33
    mark(repo, "programming")
    if ledger_switched:
        assert switch_ledger(repo, "programming") == 24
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
    assert ("# programming cut over on 2027-01-04 (QuantEcon/project-monorepo#86): 24 lectures, 8 with a folder "
            "of their own, and its site's folder, sites/programming/.") in body.replace("\n# ", " ")
    assert body.index("# dp cut over") < body.index("# programming cut over")
    # The block's lines come last, so they win over /lectures/ @mmcky (the last match wins).
    assert body.rstrip("\n").splitlines()[-1] == f"/lectures/writing_good_code.md {TEAM} @mmcky"
    # Everything before the bibliography's line is as it was.
    cut = before.index(BIB)
    assert body[:cut] == before[:cut]
    assert run(repo, "--check").returncode == 0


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
    (repo / "lectures" / "_static" / "pandas_new").mkdir()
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
    assert "25 lectures, 9 with a folder of their own" in body.replace("\n# ", " ")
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


def test_a_lecture_s_first_folder_takes_a_line(repo):
    """A refresh that gives a programming lecture its first figure adds its
    folder to the block, commented until the cutover."""
    assert not (repo / "lectures" / "_static" / "autodiff").exists()
    (repo / "lectures" / "_static" / "autodiff").mkdir()
    assert run(repo, "--check").returncode == 1
    assert run(repo, "--write").returncode == 0
    body = text(repo)
    assert f"# /lectures/autodiff.md {TEAM} @mmcky\n# /lectures/_static/autodiff/ {TEAM} @mmcky\n" in body
    assert "(24 lectures, 9 with a folder of" in body


def test_the_owners_are_checked(repo):
    loader = importlib.machinery.SourceFileLoader("qe_codeowners", str(repo / "tools" / "codeowners"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    order, consumers = ["intro", "programming", "dp"], {"dp"}
    good = {"owners": [TEAM], "issue": "QuantEcon/project-monorepo#86", "noted": "2026-12-09"}
    module.checked_config({"programming": good}, order, consumers)
    for config, why in [
        ({"nope": good}, "not a series"),
        ({"dp": good}, "consumer series owns no lecture"),
        ({"programming": {**good, "owners": []}}, "`owners`"),
        ({"programming": {**good, "owners": ["QuantEcon/python-lectures"]}}, "`owners`"),
        ({"programming": {**good, "issue": ""}}, "`issue`"),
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
    (i,) = [n for n, s in enumerate(steps) if "tools/codeowners" in s.get("run", "")]
    assert steps[i]["run"].strip() == "uv run --script tools/codeowners --write"
    assert i > names.index("Refresh the pool entries whose canonical source moved")
    opened = names.index("Open or update the refresh pull request")
    assert i < opened
    assert "git add lectures sync/ledger.yml CODEOWNERS" in steps[opened]["run"]
