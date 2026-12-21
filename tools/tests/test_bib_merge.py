"""tools/bib-merge: the pool's one bibliography, edited by pull request, fed
each night by the series that have not cut over (QuantEcon/project-monorepo#163)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import re
import subprocess
from pathlib import Path

import pytest
import yaml

SERIES = ["intro", "intermediate"]
TOOLS = Path(__file__).resolve().parent.parent
BIB = "lectures/_static/quant-econ.bib"
GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]


def load_tool(path=TOOLS / "bib-merge"):
    loader = importlib.machinery.SourceFileLoader("bib_merge_under_test", str(path))
    spec = importlib.util.spec_from_loader("bib_merge_under_test", loader)
    tool = importlib.util.module_from_spec(spec)
    loader.exec_module(tool)
    return tool


HEADER = load_tool().HEADER


def entry(key, fields, etype="article"):
    body = ",\n".join(f"  {name} = {value}" for name, value in fields)
    return f"@{etype}{{{key},\n{body}\n}}\n"


SMITH = [("author", "{Smith, Jane}"), ("title", "{A Title}"), ("journal", "{Econometrica}"), ("year", "{2000}")]
SMITH_DOI = SMITH + [("doi", "{10.1/abc}")]
JONES = [("author", "{Jones, Al}"), ("title", "{Another}"), ("journal", "{JPE}"), ("year", "{2001}")]


def repo_with(make_repo, intro, intermediate, rulings=None, series=SERIES):
    """Two series feeding an empty pool file (its header alone)."""
    repo = make_repo(list(series))
    repo.bib("intro", intro)
    repo.bib("intermediate", intermediate)
    repo.bib_rulings(SERIES, rulings)
    repo.pool("_static").mkdir(parents=True, exist_ok=True)
    repo.pool("_static/quant-econ.bib").write_text(HEADER, encoding="utf-8")
    (repo.root / ".gitignore").write_text("/mirror/\n", encoding="utf-8")
    return repo


def pool_text(repo):
    return repo.pool("_static/quant-econ.bib").read_text(encoding="utf-8")


def body(repo):
    """The pool's file without its header."""
    text = pool_text(repo)
    assert text.startswith(HEADER)
    return text[len(HEADER):]


def record(repo):
    return yaml.safe_load((repo.root / "sync" / "bib-ledger.yml").read_text(encoding="utf-8"))


def night(repo, tmp_path, *args):
    """The refresh job's run: ``--write --summary``; (result, summary)."""
    path = tmp_path / "summary.md"
    path.unlink(missing_ok=True)
    res = repo.bib_merge("--write", "--summary", str(path), *args)
    return res, path.read_text(encoding="utf-8") if path.exists() else ""


def section(summary, title):
    """The keys a summary lists under ``title``."""
    m = re.search(rf"\*\*{re.escape(title)}[^*]*\*\*\n\n((?:- .*\n)+)", summary)
    return [re.match(r"- `([^`]+)`", line).group(1) for line in m.group(1).splitlines()] if m else []


def set_pool_entry(repo, key, text):
    """A merged pull request that replaces ``key``'s entry with ``text`` (None deletes it)."""
    path = repo.pool("_static/quant-econ.bib")
    current = path.read_text(encoding="utf-8")
    new, n = re.subn(rf"\n@\w+\{{{re.escape(key)},\n(?:.*\n)*?\}}\n", "\n" + (text or ""), current)
    assert n == 1, key
    path.write_text(new, encoding="utf-8")


def stubs(repo):
    """{key: stub} from --propose, read as the YAML it is."""
    out = repo.bib_merge("--propose").stdout
    return yaml.safe_load("rulings:\n" + out)["rulings"] or {}


def outputs(tmp_path, repo, *args):
    """(result, {name: value}) with $GITHUB_OUTPUT captured."""
    path = tmp_path / "github_output"
    path.write_text("", encoding="utf-8")
    res = repo.bib_merge(*args, env={"GITHUB_OUTPUT": str(path)})
    values = dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return res, values


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo.root), *args], capture_output=True, text=True, check=True).stdout


def commit(repo, message="a commit"):
    if not (repo.root / ".git").exists():
        git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, *GIT_ID, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


# --------------------------------------------------------------------------- #
# The import: normalising what it takes                                        #
# --------------------------------------------------------------------------- #
def test_identical_copies_are_added_once_and_the_next_night_is_quiet(make_repo, tmp_path):
    repo = repo_with(make_repo, entry("Smith2000", SMITH), entry("Smith2000", SMITH))
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert body(repo).count("@article{Smith2000,") == 1
    assert section(summary, "Added") == ["Smith2000"]
    assert record(repo)["keys"]["Smith2000"].keys() == {"pool", "intro", "intermediate"}
    # The next night: nothing to do, nothing to write.
    before = pool_text(repo), (repo.root / "sync/bib-ledger.yml").read_text(encoding="utf-8")
    res = repo.bib_merge()
    assert res.returncode == 0, res.stdout
    assert "[refresh]" not in res.stdout
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0 and "In all: nothing." in summary
    assert (pool_text(repo), (repo.root / "sync/bib-ledger.yml").read_text(encoding="utf-8")) == before


def test_normalising_applies_the_mechanical_rules_and_nothing_else(make_repo, tmp_path):
    raw = (
        "@Article{Lee1999,\n"
        "  Author = {Lee, Kim and {{World Bank}}},\n"
        "  title = {A {Markov}\n      Model of \\'{E}conomies},\n"
        "  journal = \"Journal of Things\",\n"
        "  year = 1999,\n"
        "  month = may,\n"
        "  pages = {1 - 68},\n"
        "  doi = {https://doi.org/10.1000/xyz},\n"
        "  abstract = {Never shown.},\n"
        "  issn = {1234},\n"
        "  note = {}\n"
        "}\n"
        "@book{Ray2001,\n  author = {Ray, Al},\n  title = {T},\n  publisher = {P},\n  pages = {225\u2013287},\n  year = {2001}\n}\n"
    )
    repo = repo_with(make_repo, raw, "")
    assert night(repo, tmp_path)[0].returncode == 0
    assert body(repo) == (
        "\n@article{Lee1999,\n"
        "  author  = {Lee, Kim and {{World Bank}}},\n"
        "  title   = {A {Markov} Model of \\'{E}conomies},\n"
        "  journal = {Journal of Things},\n"
        "  pages   = {1--68},\n"
        "  year    = {1999},\n"
        "  doi     = {10.1000/xyz}\n"
        "}\n"
        "\n@book{Ray2001,\n"
        "  author    = {Ray, Al},\n"
        "  title     = {T},\n"
        "  pages     = {225--287},\n"
        "  publisher = {P},\n"
        "  year      = {2001}\n"
        "}\n"
    )


@pytest.mark.parametrize(
    "pages, expected",
    [
        ("S1-S20", "S1--S20"),
        ("1491 \u2212 1518", "1491--1518"),
        ("1-5,7-9", "1--5, 7--9"),
        ("1--68", "1--68"),
        ("1-1--1-20", "1-1--1-20"),
        ("A-1 to A-20", "A-1 to A-20"),
        ("123", "123"),
    ],
)
def test_a_page_range_is_rewritten_only_when_it_is_plainly_one(make_repo, tmp_path, pages, expected):
    repo = repo_with(make_repo, entry("P2000", SMITH + [("pages", f"{{{pages}}}")]), "")
    assert night(repo, tmp_path)[0].returncode == 0
    assert f"pages   = {{{expected}}}" in body(repo)


@pytest.mark.parametrize("doi", ["doi:10.1/x", "https://www.doi.org/10.1/x", "dx.doi.org/10.1/x", "http://dx.doi.org/10.1/x"])
def test_a_doi_is_reduced_to_the_bare_doi(make_repo, tmp_path, doi):
    repo = repo_with(make_repo, entry("D2000", SMITH + [("doi", f"{{{doi}}}")]), "")
    assert night(repo, tmp_path)[0].returncode == 0
    assert "doi     = {10.1/x}" in body(repo)


def test_the_output_does_not_depend_on_locale_or_hash_seed(make_repo):
    keys = ["beta", "Alpha", "gamma2", "Gamma1", "delta:2020/x+y"]
    text = "".join(entry(k, SMITH[:1] + [("title", "{Szőke and Borovička}")] + SMITH[2:]) for k in keys)
    repo = repo_with(make_repo, text, "")
    assert repo.bib_merge("--write", env={"LC_ALL": "C", "PYTHONHASHSEED": "1"}).returncode == 0
    first = pool_text(repo), (repo.root / "sync/bib-ledger.yml").read_text(encoding="utf-8")
    repo.pool("_static/quant-econ.bib").write_text(HEADER, encoding="utf-8")
    (repo.root / "sync/bib-ledger.yml").unlink()
    assert repo.bib_merge("--write", env={"LC_ALL": "en_US.UTF-8", "PYTHONHASHSEED": "987"}).returncode == 0
    assert (pool_text(repo), (repo.root / "sync/bib-ledger.yml").read_text(encoding="utf-8")) == first
    order = re.findall(r"^@article\{([^,]+),", first[0], flags=re.M)
    assert order == ["Alpha", "beta", "delta:2020/x+y", "Gamma1", "gamma2"]


@pytest.mark.parametrize(
    "text, message",
    [
        (entry("Smith2000", SMITH) + entry("Smith2000", SMITH), "Duplicate"),
        ("@article{Smith2000,\n  title = {A},\n  title = {B}\n}\n", "Duplicate"),
        ("@article{Smith2000,\n  title = {A},\n  Title = {B}\n}\n", "field `title` appears twice"),
        ("@string{jpe = {Journal of Political Economy}}\n" + entry("Smith2000", SMITH), "@string"),
        (entry("Smith2000", SMITH[:2] + [("journal", "jpe")]), "field `journal` is the bare macro 'jpe'"),
        (entry("Smith2000", SMITH[:2] + [("journal", '{Journal of} # " Things"')]), "field `journal` is a concatenation"),
        ("@article{Smith2000,\n  title = {T},\n  % year = {1999},\n  journal = {J}\n}\n", "is not a field name"),
        ("@article{Smith2000,\n  title = {unbalanced\n}\n", "cannot be read exactly"),
        (entry("Smith2000", SMITH) + "@comment{@book{Hidden2020, title = {H}, publisher = {P}, year = {2020}}}\n", "find different keys"),
    ],
)
def test_a_series_file_it_cannot_read_exactly_stops_the_run_and_nothing_is_written(make_repo, text, message):
    repo = repo_with(make_repo, text, entry("Jones2001", JONES))
    res = repo.bib_merge("--write")
    assert res.returncode == 2
    ours = [line for line in res.stderr.splitlines() if line.startswith("bib-merge: intro")]
    assert ours and message in ours[0], res.stderr
    assert pool_text(repo) == HEADER and not (repo.root / "sync/bib-ledger.yml").exists()


def test_a_series_file_that_is_not_utf8_is_refused(make_repo):
    repo = repo_with(make_repo, "", "")
    repo.mirror_file("intro", "_static/quant-econ.bib", "@article{K, title = {Caf\xe9}, journal = {J}}\n".encode("latin-1"))
    res = repo.bib_merge("--write")
    assert res.returncode == 2 and "is not UTF-8" in res.stderr


def test_unusual_but_valid_input_survives(make_repo, tmp_path):
    text = (
        "@online{site2020,\n  title = {A Site},\n  url = {https://example.org/a%20b},\n  year = {2020}\n}\n"
        "@misc{bare,\n}\n"
        '@article{quote2001,\n  title = "The {"}Quote{"} Paper",\n  journal = {J},\n  year = {2001}\n}\n'
        "@article{odd:key/2002+x,\n  title = {Braces \\{inside\\} and # @ =},\n  journal = {J},\n  year = {2002}\n}\n"
    )
    repo = repo_with(make_repo, text, "")
    res, _ = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    out = body(repo)
    assert "@online{site2020," in out and "@misc{bare," in out
    assert 'title   = {The {"}Quote{"} Paper}' in out
    assert "@article{odd:key/2002+x," in out
    assert repo.bib_merge("--check-pr").returncode == 0


def test_a_month_pybtex_does_not_know_is_read_and_dropped(make_repo):
    repo = repo_with(make_repo, entry("Smith2000", SMITH + [("month", "sept")]), "")
    res = repo.bib_merge("--write")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "month" not in body(repo) and "[info:pybtex] intro:" in res.stdout


@pytest.mark.parametrize(
    "field, raw, expected",
    [("pages", "{1-3,}", "1--3,"), ("doi", "{https://doi.org/doi:10.1/x}", "10.1/x"), ("doi", "{doi: https://doi.org/10.1/x}", "10.1/x")],
)
def test_the_normalising_is_idempotent(make_repo, field, raw, expected):
    repo = repo_with(make_repo, entry("Smith2000", SMITH + [(field, raw)]), "")
    res = repo.bib_merge("--write")
    assert res.returncode == 0, res.stdout
    assert f"= {{{expected}}}" in body(repo)
    assert repo.bib_merge().returncode == 0


# --------------------------------------------------------------------------- #
# The nightly cases (criterion 5)                                              #
# --------------------------------------------------------------------------- #
@pytest.fixture
def fed(make_repo, tmp_path):
    """Smith2000, held by both series alike, and Jones2001, intro's alone,
    imported once; a pool lecture, lake, cites Smith2000."""
    repo = repo_with(make_repo, entry("Smith2000", SMITH) + entry("Jones2001", JONES), entry("Smith2000", SMITH))
    repo.pool("lake.md").write_text("# Lake\n\nSee {cite:t}`Smith2000`.\n", encoding="utf-8")
    res, _ = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    return repo


def test_added(fed, tmp_path):
    fed.bib("intermediate", entry("Smith2000", SMITH) + entry("New2026", JONES[:2] + [("journal", "{J}"), ("year", "{2026}")]))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Added") == ["New2026"]
    assert "@article{New2026," in body(fed)
    assert record(fed)["keys"]["New2026"] == {"pool": record(fed)["keys"]["New2026"]["intermediate"],
                                             "intermediate": record(fed)["keys"]["New2026"]["intermediate"]}


def test_updated(fed, tmp_path):
    # A correction to an entry the pool has not changed and the owner has
    # not ruled on is taken, though another series holds the key.
    fed.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Updated") == ["Smith2000"]
    assert "doi     = {10.1/abc}" in body(fed)
    # intermediate's copy, unchanged, differs from the pool's now, and is no change.
    assert fed.bib_merge().returncode == 0


def test_converged(fed, tmp_path):
    # A pull request corrects the pool's entry; intro then makes the same correction.
    set_pool_entry(fed, "Smith2000", "@article{Smith2000,\n  author  = {Smith, Jane},\n  title   = {A Title},\n"
                   "  journal = {Econometrica},\n  year    = {2000},\n  doi     = {10.1/abc}\n}\n")
    assert fed.bib_merge().returncode == 0
    fed.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES))
    before = pool_text(fed)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Converged (recorded only)") == ["Smith2000"]
    assert pool_text(fed) == before


def test_held_after_a_pool_change(fed, tmp_path):
    set_pool_entry(fed, "Smith2000", entry("Smith2000", SMITH[:1] + [("title", "{A Title, Corrected}")] + SMITH[2:]))
    fed.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES))
    before_record = record(fed)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2, res.stdout
    assert section(summary, "Held, for a maintainer") == ["Smith2000"]
    assert "a pull request changed it since the import last took it, and intro changed its copy" in summary
    assert "A Title, Corrected" in body(fed) and "10.1/abc" not in body(fed)
    assert record(fed)["keys"]["Smith2000"] == before_record["keys"]["Smith2000"]
    # Still held the next night: nothing was taken.
    assert fed.bib_merge().returncode == 2


def test_a_ruled_key_moved_to_an_unsealed_copy_is_held_and_settled_by_a_seal(fed, tmp_path):
    seal = {s: record(fed)["keys"]["Smith2000"][s] for s in SERIES}
    fed.bib_rulings(SERIES, {"Smith2000": {"because": "the owner's ruling (test)", "seal": seal}})
    assert fed.bib_merge().returncode == 0
    fed.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES))
    before = pool_text(fed)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2
    assert section(summary, "Held, for a maintainer") == ["Smith2000"]
    assert "ruled in sync/bib.yml, and intro's copy is not one its seal records" in summary
    assert pool_text(fed) == before
    # Settled by a seal: the stub --propose prints, with a reason.
    stub = stubs(fed)["Smith2000"]
    assert stub["because"].startswith("TODO (re-sealed; it was: the owner's ruling (test))")
    fed.bib_rulings(SERIES, {"Smith2000": {"because": "re-sealed (test)", "seal": stub["seal"]}})
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Converged (recorded only)") == ["Smith2000"]
    assert pool_text(fed) == before


def test_a_new_key_equal_to_a_pool_key_but_for_case_is_held(fed, tmp_path):
    # One file cannot hold both either (it is refused whole), so another series adds it.
    fed.bib("intermediate", entry("SMITH2000", JONES))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2
    assert section(summary, "Held, for a maintainer") == ["SMITH2000"]
    assert "the pool holds `Smith2000`, equal but for case" in summary
    assert "SMITH2000" not in body(fed)


def test_two_series_adding_one_key_differently(fed, tmp_path):
    # The first, in sync/bib.yml's order, is added provisionally and the key
    # is held, while the lectures' refresh still lands.
    fed.lecture("intro", "cobweb", "# Cobweb\n\nSee {cite}`Hog1938`.\n")
    assert fed.promote("cobweb").returncode == 0
    fed.lecture("intro", "cobweb", "# Cobweb\n\nSee {cite}`Hog1938` and {cite}`Ezekiel1938`.\n")
    fed.move_pin("intro")
    hog = [("author", "{Hog, A}"), ("title", "{Hogs}"), ("journal", "{J}"), ("year", "{1938}")]
    fed.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES) + entry("Hog1938", hog)
            + entry("Ezekiel1938", hog))
    fed.bib("intermediate", entry("Smith2000", SMITH) + entry("Ezekiel1938", hog[:3] + [("year", "{1939}")]))
    assert fed.promote("--refresh").returncode == 0
    assert "Ezekiel1938" in fed.pool("cobweb.md").read_text(encoding="utf-8")

    res, summary = night(fed, tmp_path)

    assert res.returncode == 2
    assert section(summary, "Added") == ["Ezekiel1938", "Hog1938"]
    assert "`Ezekiel1938`: from intro, provisionally" in summary
    assert section(summary, "Held, for a maintainer") == ["Ezekiel1938"]
    assert "{1938}" in re.search(r"@article\{Ezekiel1938,(?:.*\n)*?\}", body(fed)).group(0)
    # The next night, it is held again, and nothing changes.
    before = pool_text(fed)
    assert night(fed, tmp_path)[0].returncode == 2
    assert pool_text(fed) == before


def test_two_series_changing_one_key_differently_the_same_night_is_held(fed, tmp_path):
    fed.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES))
    fed.bib("intermediate", entry("Smith2000", SMITH[:3] + [("year", "{2001}")]))
    before = pool_text(fed)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2
    assert section(summary, "Held, for a maintainer") == ["Smith2000"]
    assert "intro, intermediate changed it differently the same night" in summary
    assert pool_text(fed) == before


def test_dropped_and_removed(fed, tmp_path):
    fed.bib("intro", entry("Smith2000", SMITH))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Removed") == ["Jones2001"]
    assert "Jones2001" not in body(fed) and "Jones2001" not in record(fed)["keys"]


def test_a_drop_removes_an_entry_only_while_it_is_what_the_series_fed(make_repo, tmp_path):
    # Both hold K; a pull request changes it; intermediate drops it, then
    # intro: kept, the pool's own, as the entry is not the copy intro fed.
    repo = repo_with(make_repo, entry("K", SMITH), entry("K", SMITH))
    assert night(repo, tmp_path)[0].returncode == 0
    set_pool_entry(repo, "K", entry("K", SMITH[:1] + [("title", "{A Title, Corrected}")] + SMITH[2:]))
    repo.bib("intermediate", "")
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout
    repo.bib("intro", "")
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Kept as the pool's own") == ["K"]
    assert "its entry is not the copy intro fed it" in summary
    assert "A Title, Corrected" in body(repo)
    # No edit: dropped by one, then the other, it is removed.
    repo = repo_with(make_repo, entry("K", SMITH), entry("K", SMITH))
    assert night(repo, tmp_path)[0].returncode == 0
    repo.bib("intermediate", "")
    assert night(repo, tmp_path)[0].returncode == 0
    repo.bib("intro", "")
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Removed") == ["K"] and "@article{K," not in body(repo)
    # intro corrects K and drops it; intermediate, whose copy is older than
    # the entry, drops it later: kept.
    repo = repo_with(make_repo, entry("K", SMITH), entry("K", SMITH))
    assert night(repo, tmp_path)[0].returncode == 0
    repo.bib("intro", entry("K", SMITH_DOI))
    assert night(repo, tmp_path)[0].returncode == 0
    repo.bib("intro", "")
    assert night(repo, tmp_path)[0].returncode == 0
    repo.bib("intermediate", "")
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Kept as the pool's own") == ["K"] and "10.1/abc" in body(repo)


def test_dropped_and_kept_while_a_pool_lecture_cites_it(fed, tmp_path):
    # What --refresh-follows was for: a series drops a key, and a pool
    # lecture still cites it. The key stays, the pool's own.
    fed.pool("lake.md").write_text("# Lake\n\nSee {cite:t}`Smith2000` and {cite}`Jones2001`.\n", encoding="utf-8")
    fed.bib("intro", entry("Smith2000", SMITH))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Kept as the pool's own") == ["Jones2001"]
    assert "a pool lecture or site page cites it" in summary
    assert "@article{Jones2001," in body(fed) and "Jones2001" not in record(fed)["keys"]
    assert "[closure]" not in res.stdout


# A change is taken only from a series whose recorded copy is the pool's
# entry as the import last took it (the pool has not diverged from what that
# series fed it); otherwise it is held, whatever happened on the nights
# between. The first four are the routes by which a pull request's or a
# ruling's entry was once overwritten.
CORRECTED = entry("Smith2000", SMITH[:1] + [("title", "{A Title, Corrected}")] + SMITH[2:])
HELD_STALE = "was not the pool's entry when the import last took it"


def intro_adds_a_doi(repo):
    repo.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES))


def assert_held_stale(repo, tmp_path, key="Smith2000"):
    res, summary = night(repo, tmp_path)
    assert res.returncode == 2, res.stdout
    assert section(summary, "Held, for a maintainer") == [key]
    assert HELD_STALE in summary
    return summary


def test_a_drop_does_not_settle_a_pull_requests_change(fed, tmp_path):
    set_pool_entry(fed, "Smith2000", CORRECTED)
    fed.bib("intermediate", "")
    res, _ = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    intro_adds_a_doi(fed)
    assert_held_stale(fed, tmp_path)
    assert "A Title, Corrected" in body(fed) and "10.1/abc" not in body(fed)


def test_another_series_converging_does_not_settle_it(fed, tmp_path):
    set_pool_entry(fed, "Smith2000", CORRECTED)
    fed.bib("intermediate", CORRECTED)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Converged (recorded only)") == ["Smith2000"]
    intro_adds_a_doi(fed)
    assert_held_stale(fed, tmp_path)
    assert "A Title, Corrected" in body(fed) and "10.1/abc" not in body(fed)


def test_a_new_holder_equal_to_the_pull_requests_entry_does_not_settle_it(fed, tmp_path):
    # Jones2001 is intro's alone; a pull request changes it, and intermediate
    # starts holding a copy equal to the pull request's entry.
    edited = entry("Jones2001", JONES + [("volume", "{3}")])
    set_pool_entry(fed, "Jones2001", edited)
    fed.bib("intermediate", entry("Smith2000", SMITH) + edited)
    res, _ = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    fed.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES[:3] + [("year", "{2002}")]))
    assert_held_stale(fed, tmp_path, "Jones2001")
    assert "volume  = {3}" in body(fed) and "2002" not in body(fed)


def test_a_removed_ruling_leaves_a_differing_copy_held(fed, tmp_path):
    # The owner rules intro's copy in, and seals intermediate's different one.
    tool = load_tool()
    other = entry("Smith2000", SMITH[:3] + [("year", "{2001}")])
    digest = lambda text: tool.digest(tool.parse_bib_text("t", text)["Smith2000"])  # noqa: E731
    fed.bib("intermediate", other)
    fed.bib_rulings(SERIES, {"Smith2000": {"because": "the owner's ruling (test)",
                                           "seal": {"intro": digest(entry("Smith2000", SMITH)), "intermediate": digest(other)}}})
    res, _ = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    # The ruling is removed: no entry changes.
    fed.bib_rulings(SERIES, {})
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0 and "In all: nothing." in summary, res.stdout
    # intermediate's copy was never the entry: its change is held.
    fed.bib("intermediate", entry("Smith2000", SMITH[:3] + [("year", "{2001}"), ("volume", "{9}")]))
    assert_held_stale(fed, tmp_path)
    assert "year    = {2000}" in body(fed) and "volume" not in body(fed)
    # intro's was the entry the ruling took: it may still correct it.
    fed.bib("intermediate", other)
    intro_adds_a_doi(fed)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Updated") == ["Smith2000"] and "10.1/abc" in body(fed)


def test_a_ruling_that_set_the_entry_leaves_every_copy_held_once_removed(fed, tmp_path):
    # A ruling with `set` (or `drop`) made an entry no series' copy equals,
    # with each copy sealed: the record the flip wrote for such a key.
    tool = load_tool()
    other = entry("Smith2000", SMITH[:3] + [("year", "{2001}")])
    digest = lambda text: tool.digest(tool.parse_bib_text("t", text)["Smith2000"])  # noqa: E731
    fed.bib_rulings(SERIES, {"Smith2000": {"because": "the owner's ruling (test)",
                                           "seal": {"intro": digest(entry("Smith2000", SMITH)), "intermediate": digest(other)}}})
    set_pool_entry(fed, "Smith2000", CORRECTED)
    fed.bib("intermediate", other)
    res, _ = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert record(fed)["keys"]["Smith2000"]["pool"] == digest(CORRECTED)
    fed.bib_rulings(SERIES, {})
    for series in SERIES:
        if series == "intro":
            intro_adds_a_doi(fed)
        else:
            fed.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES))
            fed.bib("intermediate", entry("Smith2000", SMITH[:3] + [("year", "{2001}"), ("volume", "{9}")]))
        assert_held_stale(fed, tmp_path)
        assert "A Title, Corrected" in body(fed) and "10.1/abc" not in body(fed) and "volume" not in body(fed)


def test_a_series_corrects_an_entry_twice_while_another_lags(fed, tmp_path):
    # intro corrects Smith2000, then corrects it again; intermediate's copy
    # never moves. Both corrections are taken: the pool is what intro fed it.
    intro_adds_a_doi(fed)
    res, _ = night(fed, tmp_path)
    assert res.returncode == 0 and "10.1/abc" in body(fed), res.stdout
    fed.bib("intro", entry("Smith2000", SMITH_DOI + [("volume", "{68}")]) + entry("Jones2001", JONES))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Updated") == ["Smith2000"] and "volume  = {68}" in body(fed)


def test_two_series_making_one_correction_is_taken_if_one_fed_the_entry(fed, tmp_path):
    # After intro's correction, intro's copy is the pool's entry and
    # intermediate's is not; both then make the same change: taken.
    intro_adds_a_doi(fed)
    assert night(fed, tmp_path)[0].returncode == 0
    both = entry("Smith2000", SMITH_DOI + [("volume", "{68}")])
    fed.bib("intro", both + entry("Jones2001", JONES))
    fed.bib("intermediate", both)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Updated") == ["Smith2000"] and "volume  = {68}" in body(fed)


def test_two_series_disagreeing_on_different_nights_is_held(fed, tmp_path):
    intro_adds_a_doi(fed)
    res, _ = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    fed.bib("intermediate", entry("Smith2000", SMITH[:3] + [("year", "{1999}")]))
    assert_held_stale(fed, tmp_path)
    assert "10.1/abc" in body(fed) and "1999" not in body(fed)


def test_a_series_that_took_up_a_pull_requests_entry_may_correct_it(fed, tmp_path):
    # intermediate's copy comes to equal a pull request's entry: from then on
    # its corrections are taken, as the entry is what it holds. intro, whose
    # copy is still the old one, is held.
    set_pool_entry(fed, "Smith2000", CORRECTED)
    fed.bib("intermediate", CORRECTED)
    res, _ = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    fed.bib("intermediate", entry("Smith2000", SMITH[:1] + [("title", "{A Title, Corrected}")] + SMITH[2:]
                                  + [("doi", "{10.1/xyz}")]))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Updated") == ["Smith2000"] and "10.1/xyz" in body(fed)
    intro_adds_a_doi(fed)
    assert_held_stale(fed, tmp_path)


def test_a_held_key_keeps_its_record(fed, tmp_path):
    # Decision 7: neither the key's record nor the series' file digest moves
    # while a key is held, so the cutover check refuses the series.
    set_pool_entry(fed, "Smith2000", CORRECTED)
    before = record(fed)
    intro_adds_a_doi(fed)
    for _ in range(2):
        res, _ = night(fed, tmp_path)
        assert res.returncode == 2, res.stdout
        assert record(fed)["keys"]["Smith2000"] == before["keys"]["Smith2000"]
        assert record(fed)["files"]["intro"] == before["files"]["intro"]
    assert fed.bib_merge("--cutover-check", "intro").returncode == 1


def test_a_key_the_tidy_holds_keeps_its_record(fed, tmp_path):
    # Jones2001 twice in the pool, differently (two pull requests merged):
    # the tidy holds it, and intro's change to its copy is not recorded.
    fed.pool("_static/quant-econ.bib").write_text(
        pool_text(fed) + "\n" + entry("Jones2001", JONES + [("volume", "{3}")]), encoding="utf-8")
    before = record(fed)
    fed.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES + [("number", "{2}")]))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2, res.stdout
    assert section(summary, "Held, for a maintainer") == ["Jones2001"]
    assert record(fed)["keys"]["Jones2001"] == before["keys"]["Jones2001"]
    assert record(fed)["files"]["intro"] == before["files"]["intro"]


def test_a_copy_that_breaks_the_house_style_is_held_not_added(fed, tmp_path):
    # intro adds an @article with no journal: taking it would fail the
    # refresh pull request's own check.
    bad = entry("Bad2001", [("author", "{X, Y}"), ("title", "{T}"), ("year", "{2001}")])
    fed.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES) + bad)
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2, res.stdout
    assert section(summary, "Held, for a maintainer") == ["Bad2001"]
    assert "intro's copy cannot be taken: it breaks the house style (@article needs `journal` (rule 2))" in summary
    assert "Bad2001" not in body(fed) and "[style]" not in res.stdout


def test_a_consumer_or_a_cut_over_series_is_never_unlisted(make_repo, tmp_path):
    # dp (a consumer) and jax (cut over) hold files and are not listed: no
    # notice, and their cutover checks pass. programming, listed nowhere and
    # holding a file, is noted and refused until its file goes.
    repo = make_repo(["intro", "intermediate", "programming", "dp", "jax"], consumers=("dp",))
    repo.write_manifest(consumers=("dp",), marks={"jax": {"date": "2026-12-10", "pin": repo.pin("jax")}})
    for series in ("intro", "intermediate", "programming", "dp", "jax"):
        repo.bib(series, entry("Smith2000", SMITH))
    repo.bib_rulings(SERIES)
    repo.pool("_static").mkdir(parents=True, exist_ok=True)
    repo.pool("_static/quant-econ.bib").write_text(HEADER, encoding="utf-8")
    res = repo.bib_merge()
    assert re.findall(r"^\[info:series-unlisted\] (\w+):", res.stdout, re.M) == ["programming"], res.stdout
    res = repo.bib_merge("--cutover-check", "dp")
    assert res.returncode == 0 and "it is a consumer series" in res.stdout, res.stdout
    res = repo.bib_merge("--cutover-check", "jax")
    assert res.returncode == 0 and "it is marked cut over" in res.stdout, res.stdout
    assert repo.bib_merge("--cutover-check", "programming").returncode == 1
    (repo.root / "mirror" / "programming" / "lectures" / "_static" / "quant-econ.bib").unlink()
    res = repo.bib_merge("--cutover-check", "programming")
    assert res.returncode == 0 and "its mirror holds no bibliography" in res.stdout, res.stdout


@pytest.mark.parametrize("ledger", ["- a\n- b\n", "keys: [1]\n", "files: {intro: zz}\n", "{{{"])
def test_a_malformed_record_stops_the_run(fed, ledger):
    (fed.root / "sync" / "bib-ledger.yml").write_text(ledger, encoding="utf-8")
    for args in ([], ["--write"], ["--cutover-check", "intro"]):
        res = fed.bib_merge(*args)
        assert res.returncode == 2, (args, res.stdout)
        assert "sync/bib-ledger.yml" in res.stderr and "internal error" not in res.stderr


def test_the_summary_lists_at_most_fifty_converged_or_unfed(make_repo, tmp_path):
    many = "".join(entry(f"Key{i:03d}", SMITH) for i in range(120))
    repo = repo_with(make_repo, many, "")
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0 and len(section(summary, "Added")) == 120, res.stdout
    repo.bib("intermediate", many)
    res, summary = night(repo, tmp_path)
    assert "In all: 120 converged." in summary
    assert len(section(summary, "Converged (recorded only)")) == 50 and "and 70 more" in summary
    repo.bib_rulings(["intermediate"])
    res, summary = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout
    assert len(section(summary, "No longer fed")) == 50 and "and 70 more" in summary


def test_dropped_and_kept_when_the_pool_changed_it(fed, tmp_path):
    set_pool_entry(fed, "Jones2001", entry("Jones2001", JONES + [("volume", "{3}")]))
    fed.bib("intro", entry("Smith2000", SMITH))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0
    assert section(summary, "Kept as the pool's own") == ["Jones2001"]
    assert "a pull request changed it" in summary


def test_deleted_in_the_pool(fed, tmp_path):
    set_pool_entry(fed, "Jones2001", None)
    # The series' copy is unchanged: not added back.
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert "Jones2001" not in body(fed) and "In all: nothing." in summary
    # The series then changes its copy: held.
    fed.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES + [("volume", "{3}")]))
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2
    assert "a pull request deleted it since the import last took it" in summary
    assert "Jones2001" not in body(fed)


def test_a_marked_series_is_not_read(fed, tmp_path):
    fed.write_manifest(marks={"intro": {"date": "2026-12-10", "pin": fed.pin("intro")}})
    fed.bib("intro", "@article{broken")  # not read at all
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert section(summary, "No longer fed") == ["Jones2001", "Smith2000"]
    assert "@article{Jones2001," in body(fed)  # not dropped: intro feeds nothing
    assert set(record(fed)["files"]) == {"intermediate"}
    assert all("intro" not in r for r in record(fed)["keys"].values())
    assert "Jones2001" not in record(fed)["keys"]
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0 and "In all: nothing." in summary


# --------------------------------------------------------------------------- #
# The tidy                                                                     #
# --------------------------------------------------------------------------- #
def test_a_hand_edit_is_tidied(fed, tmp_path):
    text = pool_text(fed).replace(
        "\n@article{Smith2000,", "\n@Article{Added2026, author = {Ng, Al}, title = {T}, journal = {J},\n"
        "   year = 2026, month = jan, pages = {1-2}}\n\n@article{Smith2000,")
    fed.pool("_static/quant-econ.bib").write_text(text, encoding="utf-8")
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Tidied") == ["Added2026"]
    assert "drops `month`; writes pages `1-2` as `1--2`; the layout" in summary
    assert ("@article{Added2026,\n  author  = {Ng, Al},\n  title   = {T},\n  journal = {J},\n  pages   = {1--2},\n"
            "  year    = {2026}\n}\n") in body(fed)
    # Not a series' key: no record.
    assert "Added2026" not in record(fed)["keys"]


def test_a_key_twice_is_collapsed_when_the_same_and_held_when_not(fed, tmp_path):
    path = fed.pool("_static/quant-econ.bib")
    clean = path.read_text(encoding="utf-8")
    path.write_text(clean + "\n" + entry("Smith2000", SMITH), encoding="utf-8")
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0, res.stdout
    assert section(summary, "Collapsed") == ["Smith2000"]
    assert pool_text(fed) == clean
    twice = clean + "\n" + entry("Smith2000", SMITH_DOI)
    path.write_text(twice, encoding="utf-8")
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2
    assert section(summary, "Held, for a maintainer") == ["Smith2000"]
    assert "holds it 2 times" in summary
    assert pool_text(fed).count("@article{Smith2000,") == 2


def test_a_comment_is_not_kept(fed, tmp_path):
    path = fed.pool("_static/quant-econ.bib")
    clean = path.read_text(encoding="utf-8")
    path.write_text(clean + "\n% a note for later\n", encoding="utf-8")
    res, summary = night(fed, tmp_path)
    assert res.returncode == 0
    assert "`(comment)`: line" in summary and "a comment is not kept" in summary
    assert pool_text(fed) == clean


def test_the_equivalence_check_names_an_entry_pybtex_reads_differently():
    tool = load_tool()
    text = entry("Smith2000", SMITH)
    view = tool.pybtex_view_of("Smith2000", text)
    normalised = tool.parse_bib_text("t", text)["Smith2000"]
    assert tool.equivalence_problem("Smith2000", view, normalised) is None
    tampered = (normalised[0], {**normalised[1], "author": "Smith, J."})
    assert tool.equivalence_problem("Smith2000", view, tampered) == "pybtex reads the tidied entry differently in author"


# --------------------------------------------------------------------------- #
# The pull request's check (criteria 3 and 4)                                   #
# --------------------------------------------------------------------------- #
@pytest.fixture
def pr(fed):
    """The base, committed: the pool's file after one night, and lake citing Smith2000."""
    return fed, commit(fed, "base")


def check(repo, base=None, env=None):
    """``--check-pr``, read as plain lines: not as annotations, which it writes
    under GitHub Actions (the tests job's own environment), unless ``env`` asks."""
    res = repo.bib_merge("--check-pr", *(["--base", base] if base else []), env={"GITHUB_ACTIONS": "false", **(env or {})})
    errors = [line for line in res.stdout.splitlines() if line.startswith("error:")]
    notices = [line for line in res.stdout.splitlines() if line.startswith("notice:")]
    return res, errors, notices


NEW = entry("Ng2026", [("author", "{Ng, Al}"), ("title", "{New}"), ("journal", "{J}"), ("year", "{2026}")])


def add_to_pool(repo, text):
    path = repo.pool("_static/quant-econ.bib")
    path.write_text(path.read_text(encoding="utf-8") + "\n" + text, encoding="utf-8")


def test_a_new_entry_with_its_citation_is_green(pr):
    # On today's main the same head fails: the closure check (the key is in no
    # series' file) and the violation (a hand edit to a generated file).
    repo, base = pr
    add_to_pool(repo, NEW)
    repo.pool("lake.md").write_text("# Lake\n\nSee {cite:t}`Smith2000` and {cite}`Ng2026`.\n", encoding="utf-8")
    res, errors, notices = check(repo, base)
    assert res.returncode == 0, res.stdout + res.stderr
    assert errors == []
    assert "0 problem(s) the change introduced" in res.stdout


@pytest.mark.parametrize("change, message", [
    (lambda r: add_to_pool(r, entry("Smith2000", SMITH_DOI)),
     "`Smith2000` is in the file 2 times (lines "),
    (lambda r: add_to_pool(r, entry("JONES2001", JONES)),
     "`JONES2001` and `Jones2001` are equal but for case, which one file cannot hold (rule 12): rename one"),
    (lambda r: add_to_pool(r, "% see the publisher's page\n"),
     "a comment, `% see the publisher's page`: the nightly tidy keeps no comment but the header, so it would be lost"),
    (lambda r: add_to_pool(r, entry("Ng2026", [("title", "{New}"), ("year", "{2026}")])),
     "Ng2026: @article needs `journal` (rule 2): add the field"),
    # A key pybtex, the build's reader, reads as two words: the tidy cannot write it as it reads.
    (lambda r: add_to_pool(r, entry("Ng 2026", [("title", "{New}"), ("journal", "{J}"), ("year", "{2026}")])),
     "Ng 2026: the nightly tidy could not rewrite this entry as it reads (pybtex does not find `Ng 2026`)"),
    (lambda r: set_pool_entry(r, "Smith2000", None),
     "error: lectures/lake.md:3: `Smith2000` is cited here but is not in lectures/_static/quant-econ.bib: add its entry"),
])
def test_what_a_pull_request_introduces_fails_with_its_remedy(pr, change, message):
    repo, base = pr
    change(repo)
    res, errors, notices = check(repo, base)
    assert res.returncode == 1, res.stdout + res.stderr
    assert any(message in e for e in errors), errors


@pytest.mark.parametrize("change, message", [
    (lambda r: add_to_pool(r, entry("Ng2026", [("title", "{New}"), ("journal", "{J}"), ("year", "{2026}"), ("month", "jan")])),
     "Ng2026: the nightly tidy will rewrite this entry (drops `month`; the layout)"),
    (lambda r: set_pool_entry(r, "Smith2000", entry("Smith2000", SMITH_DOI)),
     "Smith2000: intro, intermediate also holds this key; the nightly keeps this change"),
    (lambda r: add_to_pool(r, entry("Smith2000b", SMITH)),
     "Smith2000b: its DOI, or its title and year, match `Smith2000`'s: if it is the same work, cite `Smith2000` instead"),
])
def test_what_is_a_note_only(pr, change, message):
    repo, base = pr
    change(repo)
    res, errors, notices = check(repo, base)
    assert res.returncode == 0, res.stdout + res.stderr
    assert errors == []
    assert any(message in n for n in notices), notices


def test_a_problem_elsewhere_or_already_on_main_does_not_fail(pr):
    repo, _ = pr
    # On main already: a style problem and a comment.
    set_pool_entry(repo, "Jones2001", entry("Jones2001", JONES[:2] + [("year", "{2001}")]))
    add_to_pool(repo, "% an old comment\n")
    base = commit(repo, "main with problems")
    # The pull request adds an unrelated, good entry.
    add_to_pool(repo, NEW)
    res, errors, notices = check(repo, base)
    assert res.returncode == 0, res.stdout
    assert any("already on the base" in n and "Jones2001: @article needs `journal`" in n for n in notices)
    assert any("already on the base" in n and "a comment" in n for n in notices)
    # The same file with no base (a push to main) fails on both.
    res, errors, _ = check(repo)
    assert res.returncode == 1 and len(errors) == 2


def test_findings_are_annotations_under_github_actions(pr):
    repo, base = pr
    add_to_pool(repo, entry("Ng2026", [("title", "{New}"), ("year", "{2026}")]))
    res, _, _ = check(repo, base, env={"GITHUB_ACTIONS": "true"})
    assert res.returncode == 1
    assert re.search(r"^::error file=lectures/_static/quant-econ\.bib,line=\d+::Ng2026: @article needs `journal`",
                     res.stdout, re.M), res.stdout


def test_a_ruling_the_validator_refuses_fails_the_pull_request(pr):
    repo, base = pr
    repo.bib_rulings(SERIES, {"Smith2000": {"take": "intro", "because": "x", "seal": {"intro": "0" * 16}}})
    res, errors, _ = check(repo, base)
    assert res.returncode == 1
    assert any("sync/bib.yml" in e and "fields a ruling no longer takes: take" in e for e in errors), errors


@pytest.mark.parametrize("same", [True, False])
def test_two_pull_requests_that_merge_into_a_duplicate_key(pr, tmp_path, same):
    # Each is green on its own base; merged, main holds the key twice.
    repo, base = pr
    first = NEW
    second = NEW if same else entry("Ng2026", [("author", "{Ng, Al}"), ("title", "{Newer}"), ("journal", "{J}"), ("year", "{2026}")])
    add_to_pool(repo, first)
    assert check(repo, base)[0].returncode == 0
    git(repo, "checkout", "-q", "--", ".")
    add_to_pool(repo, second)
    assert check(repo, base)[0].returncode == 0
    add_to_pool(repo, first)
    merged = commit(repo, "both merged")
    # The run on main fails.
    res, errors, _ = check(repo)
    assert res.returncode == 1 and any("`Ng2026` is in the file 2 times" in e for e in errors)
    # The next author's pull request shows it as a note.
    add_to_pool(repo, entry("Other2027", JONES[:2] + [("journal", "{J}"), ("year", "{2027}")]))
    res, errors, notices = check(repo, merged)
    assert res.returncode == 0 and errors == []
    assert any("already on the base" in n and "`Ng2026` is in the file 2 times" in n for n in notices)
    # The nightly collapses the key if the two are the same, and holds it if not.
    git(repo, "checkout", "-q", "--", ".")
    res, summary = night(repo, tmp_path)
    if same:
        assert res.returncode == 0 and section(summary, "Collapsed") == ["Ng2026"]
        assert body(repo).count("@article{Ng2026,") == 1
    else:
        assert res.returncode == 2 and section(summary, "Held, for a maintainer") == ["Ng2026"]
        assert body(repo).count("@article{Ng2026,") == 2


# --------------------------------------------------------------------------- #
# The cutover check (criterion 6) and the rulings                              #
# --------------------------------------------------------------------------- #
def test_the_cutover_check(fed, tmp_path):
    res = fed.bib_merge("--cutover-check", "intro")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "no held key, and the record was written from its file" in res.stdout
    # A change in intro's file the import has not taken.
    fed.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES + [("volume", "{3}")]))
    res = fed.bib_merge("--cutover-check", "intro")
    assert res.returncode == 1
    assert "its file at the pin being frozen" in res.stdout
    assert "is not the one sync/bib-ledger.yml was written from" in res.stdout
    assert night(fed, tmp_path)[0].returncode == 0
    assert fed.bib_merge("--cutover-check", "intro").returncode == 0
    # A held key.
    set_pool_entry(fed, "Smith2000", entry("Smith2000", SMITH[:3] + [("year", "{1999}")]))
    fed.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES + [("volume", "{3}")]))
    assert night(fed, tmp_path)[0].returncode == 2
    res = fed.bib_merge("--cutover-check", "intro")
    assert res.returncode == 1
    assert "`Smith2000` is held for a maintainer" in res.stdout
    # A series that feeds nothing passes; a check that cannot run is exit 2.
    assert fed.bib_merge("--cutover-check", "jax").returncode == 0
    (fed.root / "mirror" / "intermediate" / "lectures" / "_static" / "quant-econ.bib").unlink()
    res = fed.bib_merge("--cutover-check", "intro")
    assert res.returncode == 2 and "the check cannot run" in res.stderr


def test_a_seal_may_name_a_series_no_longer_listed(make_repo, tmp_path):
    repo = repo_with(make_repo, entry("Smith2000", SMITH), entry("Smith2000", SMITH), series=["intro", "intermediate", "jax"])
    assert night(repo, tmp_path)[0].returncode == 0
    repo.write_manifest(marks={"jax": {"date": "2026-12-10", "pin": repo.pin("jax")}})
    seal = {**{s: record(repo)["keys"]["Smith2000"][s] for s in SERIES}, "jax": "fedcba9876543210"}
    repo.bib_rulings(SERIES, {"Smith2000": {"because": "a ruling of before jax's cutover (test)", "seal": seal}})
    res, _ = night(repo, tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert repo.bib_merge("--check-pr").returncode == 0


@pytest.mark.parametrize("ruling, message", [
    ({"take": "intro", "because": "x", "seal": {"intro": "0" * 16}}, "fields a ruling no longer takes: take"),
    ({"because": "x", "seal": {"intro": "0" * 16}, "set": {"note": "y"}}, "fields a ruling no longer takes: set"),
    ({"seal": {"intro": "0" * 16}}, "needs `because`"),
    ({"because": "TODO", "seal": {"intro": "0" * 16}}, "`because` must say why"),
    ({"because": "x", "seal": {"intro": "xyz"}}, "16-hex digest"),
    ({"because": "x", "seal": {"programming": "0" * 16}}, "is not a series of sync/manifest.yml"),
])
def test_a_malformed_ruling_stops_the_run(make_repo, tmp_path, ruling, message):
    repo = repo_with(make_repo, entry("Smith2000", SMITH), "", {"Smith2000": ruling})
    res, out = outputs(tmp_path, repo)
    assert res.returncode == 2
    assert message in res.stderr, res.stderr
    assert out == {"bib_state": "error", "bib_failed": "true", "bib_refresh": "false"}


def test_a_consumer_series_is_never_a_source(make_repo):
    repo = repo_with(make_repo, entry("Smith2000", SMITH), "", series=["intro", "intermediate", "dp"])
    repo.write_manifest(consumers=("dp",))
    repo.bib_rulings(["intro", "dp"])
    res = repo.bib_merge()
    assert res.returncode == 2
    assert "lists consumer series (class: consumer in sync/manifest.yml): dp" in res.stderr


# --------------------------------------------------------------------------- #
# Outputs, reports and failures                                                #
# --------------------------------------------------------------------------- #
def test_the_outputs_the_workflow_reads(tmp_path, make_repo):
    repo = repo_with(make_repo, entry("Smith2000", SMITH), "")
    res, out = outputs(tmp_path, repo)
    assert res.returncode == 1 and out == {"bib_state": "refresh", "bib_failed": "false", "bib_refresh": "true"}
    repo.bib_merge("--write")
    res, out = outputs(tmp_path, repo)
    assert res.returncode == 0 and out == {"bib_state": "clean", "bib_failed": "false", "bib_refresh": "false"}
    # Held, with nothing to write: red, and no refresh.
    repo.bib("intermediate", entry("Smith2000", SMITH_DOI))
    res, out = outputs(tmp_path, repo)
    assert res.returncode == 2 and out == {"bib_state": "failed", "bib_failed": "true", "bib_refresh": "false"}
    # Held, beside a key to add: red, and a refresh.
    repo.bib("intro", entry("Smith2000", SMITH) + entry("Jones2001", JONES))
    res, out = outputs(tmp_path, repo)
    assert res.returncode == 2 and out == {"bib_state": "refresh", "bib_failed": "true", "bib_refresh": "true"}


def test_every_key_a_pool_lecture_or_site_page_cites_must_resolve(fed, tmp_path):
    fed.pool("lake.md").write_text("See {cite:t}`Smith2000` and {cite}`Smith2000, Gone2001`.\n", encoding="utf-8")
    page = fed.root / "sites" / "intro" / "about.md"
    page.parent.mkdir(parents=True)
    page.write_text("See {cite}`Elsewhere1`.\n", encoding="utf-8")
    res, summary = night(fed, tmp_path)
    assert res.returncode == 2
    assert f"[closure] Gone2001: cited by lectures/lake.md but not in {BIB}" in res.stdout
    assert f"[closure] Elsewhere1: cited by sites/intro/about.md but not in {BIB}" in res.stdout
    assert "**Not settled**" in summary


@pytest.mark.parametrize(
    "text, message",
    [
        (entry("Ch1", [("author", "{A, B}"), ("title", "{T}"), ("booktitle", "{Book}"), ("year", "{1}")], "incollection"), "@incollection needs `publisher` (rule 2)"),
        (entry("Amp", [("author", "{Hu, Y. & Guo, Y.}"), ("title", "{T}"), ("journal", "{J}"), ("year", "{1}")]), "joins names with `&` or `;`"),
        (entry("Commas", [("author", "{Hu, Y., Guo, Y.}"), ("title", "{T}"), ("journal", "{J}"), ("year", "{1}")]), "separates names with commas"),
        (entry("Stray", [("author", "{Kydland, Finn E., and Edward C. Prescott}"), ("title", "{T}"), ("journal", "{J}"), ("year", "{1}")]), "an empty name or a stray comma"),
        (entry("Doi", SMITH + [("doi", "{https://example.org/paper}")]), "is not a bare DOI starting `10.`"),
    ],
)
def test_style_rules_the_normalising_cannot_apply_fail_the_nightly(make_repo, text, message):
    repo = repo_with(make_repo, text, "")
    res = repo.bib_merge("--write")
    assert res.returncode == 2
    assert message in res.stdout, res.stdout


def test_what_is_reported_but_not_failed(make_repo):
    text = (
        entry("Szoke2022", [("author", "{Sz{\\H{o}}ke, B{\\'a}lint and {{Ernst \\& Young}}}"), ("title", "{\\emph{Robust} Estimation}"), ("journal", "{JET}"), ("year", "{2022}")])
        + entry("CS1988", [("author", "{John Y. Campbell, Robert J. Shiller}"), ("title", "{T}"), ("journal", "{J}"), ("year", "{1988}")])
    )
    repo = repo_with(make_repo, text, "")
    res = repo.bib_merge("--write")
    assert res.returncode == 0, res.stdout
    assert "[info:latex-escape] Szoke2022" in res.stdout
    assert "[info:style-name] CS1988" in res.stdout


def test_the_report_goes_to_stdout_and_the_rest_to_stderr(fed):
    fed.bib("intro", entry("Smith2000", SMITH_DOI) + entry("Jones2001", JONES))
    fed.bib("intermediate", entry("Smith2000", SMITH[:3] + [("year", "{2001}")]))
    res = fed.bib_merge("--report")
    assert res.stdout.startswith("## Held bibliography keys (1)")
    assert "### `Smith2000`:" in res.stdout and "| doi | — | `10.1/abc` | — |" in res.stdout
    assert "| year | `2000` | `2000` | `2001` |" in res.stdout
    assert "[held] Smith2000" in res.stderr and "[held]" not in res.stdout


def test_an_unforeseen_error_fails_and_reports_an_error_state(tmp_path, make_repo):
    repo = repo_with(make_repo, entry("Smith2000", SMITH), "")
    bib = repo.root / "mirror" / "intermediate" / "lectures" / "_static" / "quant-econ.bib"
    bib.unlink()
    bib.mkdir()  # a directory where the file should be
    res, out = outputs(tmp_path, repo)
    assert res.returncode == 2 and "internal error" in res.stderr
    assert out == {"bib_state": "error", "bib_failed": "true", "bib_refresh": "false"}


def test_a_pool_file_it_cannot_read_stops_the_nightly(fed):
    add_to_pool(fed, "@article{Broken,\n  title = {unbalanced\n}\n")
    res = fed.bib_merge("--write")
    assert res.returncode == 2 and f"{BIB} cannot be read" in res.stderr


# --------------------------------------------------------------------------- #
# The workflows                                                                #
# --------------------------------------------------------------------------- #
def workflow(name):
    data = yaml.safe_load((TOOLS.parent / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    return data, data.get("on", data.get(True))


def test_a_pull_request_is_checked_against_its_base_and_main_on_every_push():
    data, on = workflow("pool-check.yml")
    assert data["permissions"] == {"contents": "read"}
    assert on["push"]["branches"] == ["main"]
    for event in ("pull_request", "push"):
        for path in ("lectures/**", "sites/**", "tools/bib-merge", "sync/bib.yml", "sync/bib-ledger.yml"):
            assert path in on[event]["paths"], (event, path)
    assert data["jobs"]["check"]["if"] == "github.event_name != 'push'"
    steps = data["jobs"]["bibliography"]["steps"]
    assert "permissions" not in data["jobs"]["bibliography"]
    # The base is the merge commit's first parent, which the checkout holds:
    # never the event's base.sha, which lags main, and so nothing is fetched.
    assert steps[0]["with"] == {"fetch-depth": 2, "persist-credentials": False}
    assert "base.sha" not in str(data["jobs"]["bibliography"])
    assert not any("git fetch" in s.get("run", "") for s in steps)
    run = bibliography_step()
    assert run["env"] == {"EVENT": "${{ github.event_name }}", "PR_HEAD": "${{ github.event.pull_request.head.sha }}"}
    assert "merged=$(git rev-parse --verify --quiet 'HEAD^2^{commit}')" in run["run"]
    assert "base=$(git rev-parse --verify --quiet 'HEAD^1^{commit}')" in run["run"]
    assert 'tools/bib-merge --check-pr --base "$base"' in run["run"]
    assert "${{" not in run["run"]


def bibliography_step():
    steps = workflow("pool-check.yml")[0]["jobs"]["bibliography"]["steps"]
    return next(s for s in steps if s.get("name") == "Check the bibliography")


@pytest.fixture
def merged(pr):
    """A pull request's checkout, as pool-check.yml's has it: ``opened`` is
    main when the pull request was opened (what the event's base.sha still
    names); main has since gained Ng2026 twice, a problem of its own; the
    pull request adds an unrelated, good entry; and HEAD is the merge of
    the two, main first. Returns (repo, opened, main, head), ``head`` the
    pull request's (the event's head.sha)."""
    repo, opened = pr
    add_to_pool(repo, NEW + "\n" + NEW)
    main = commit(repo, "main, since: a key twice")
    git(repo, "checkout", "-q", "-b", "change", opened)
    path = repo.pool("_static/quant-econ.bib")
    path.write_text(path.read_text(encoding="utf-8").replace(
        HEADER, HEADER + "\n" + entry("Other2027", JONES[:2] + [("journal", "{J}"), ("year", "{2027}")]), 1), encoding="utf-8")
    head = commit(repo, "the pull request")
    git(repo, "checkout", "-q", "main")
    git(repo, *GIT_ID, "merge", "-q", "--no-ff", "-m", "the merge commit", "change")
    assert git(repo, "rev-parse", "HEAD^1", "HEAD^2").split() == [main, head]
    return repo, opened, main, head


def test_a_problem_that_landed_on_main_since_the_pull_request_opened_is_not_its_own(merged, run_script):
    repo, opened, main, head = merged
    # Against a base behind the merge's, the check blames the pull request ...
    res, errors, _ = check(repo, opened)
    assert res.returncode == 1 and any("`Ng2026` is in the file 2 times" in e for e in errors)
    # ... so the step reads the merge commit's first parent, whatever the event holds.
    env = {"EVENT": "pull_request", "BASE": opened, "PR_HEAD": head, "GITHUB_ACTIONS": "false"}
    res, _ = run_script(bibliography_step()["run"], repo.root, env)
    assert res.returncode == 0, res.stdout
    assert f"bib-merge --check-pr against {main[:12]}: 0 problem(s) the change introduced" in res.stdout
    assert re.search(r"^notice: .*already on the base.*`Ng2026` is in the file 2 times", res.stdout, re.M), res.stdout


def test_the_step_still_fails_what_the_pull_request_introduces_and_a_checkout_without_the_base(merged, run_script, tmp_path):
    repo, opened, _, head = merged
    env = {"EVENT": "pull_request", "BASE": opened, "PR_HEAD": head, "GITHUB_ACTIONS": "false"}
    add_to_pool(repo, entry("Bad2028", [("title", "{New}"), ("year", "{2028}")]))
    res, _ = run_script(bibliography_step()["run"], repo.root, env)
    assert res.returncode == 1 and "error: " in res.stdout and "Bad2028: @article needs `journal`" in res.stdout
    # A checkout whose head has no parent cannot tell the base: an error, not a whole-file check.
    git(repo, "checkout", "-q", "--", ".")
    git(repo, "checkout", "-q", "--orphan", "alone")
    commit(repo, "no parent")
    res, _ = run_script(bibliography_step()["run"], repo.root, env)
    assert res.returncode == 2 and "::error::the checkout is not the pull request's merge commit" in res.stdout
    assert "bib-merge --check-pr" not in res.stdout


def test_a_checkout_of_the_pull_request_s_head_is_an_error_not_a_check_of_its_last_commit(merged, run_script):
    """Were the checkout given ``ref:`` the pull request's head, HEAD^1 would
    exist: the pull request's commit before, so that a second commit would be
    checked against the first, and what the first introduced never."""
    repo, opened, _, _ = merged
    git(repo, "checkout", "-q", "change")
    add_to_pool(repo, entry("Bad2028", [("title", "{New}"), ("year", "{2028}")]))
    first = commit(repo, "the pull request's second commit: a problem of its own")
    add_to_pool(repo, entry("Fine2029", JONES[:2] + [("journal", "{J}"), ("year", "{2029}")]))
    head = commit(repo, "its third: fine")
    # Read against its first parent, the head is green: the problem is "already on the base".
    res, errors, _ = check(repo, first)
    assert res.returncode == 0 and errors == []
    for event_head in (head, ""):
        env = {"EVENT": "pull_request", "BASE": opened, "PR_HEAD": event_head, "GITHUB_ACTIONS": "false"}
        res, _ = run_script(bibliography_step()["run"], repo.root, env)
        assert res.returncode == 2 and "::error::the checkout is not the pull request's merge commit" in res.stdout
        assert "bib-merge --check-pr" not in res.stdout
    # Nor a merge commit of some other head.
    git(repo, "checkout", "-q", "main")
    env = {"EVENT": "pull_request", "BASE": opened, "PR_HEAD": head, "GITHUB_ACTIONS": "false"}
    assert run_script(bibliography_step()["run"], repo.root, env)[0].returncode == 2


def test_a_push_to_main_still_checks_the_whole_file(merged, run_script):
    repo, _, _, _ = merged
    res, _ = run_script(bibliography_step()["run"], repo.root, {"EVENT": "push", "PR_HEAD": "", "GITHUB_ACTIONS": "false"})
    assert res.returncode == 1, res.stdout
    assert "bib-merge --check-pr (the whole file): 1 problem(s)" in res.stdout


def test_the_nightly_writes_the_record_and_lists_what_it_did_and_a_pull_request_only_reports():
    data, _ = workflow("drift-check.yml")
    check = next(s for s in data["jobs"]["check"]["steps"] if s.get("id") == "bib")
    assert "uv run --script tools/bib-merge --reconstruct\n" in check["run"]
    assert "refresh-follows" not in check["run"]
    assert "github.event_name != 'pull_request'" in data["jobs"]["bibliography"]["if"]
    steps = data["jobs"]["refresh"]["steps"]
    names = [s.get("name") for s in steps]
    bib = names.index("Import into the bibliography and tidy it")
    assert names.index("Refresh the pool entries whose canonical source moved") < bib
    assert "tools/bib-merge --write --summary bib-summary.md" in steps[bib]["run"]
    opened = steps[names.index("Open or update the refresh pull request")]["run"]
    assert "git add lectures sync/ledger.yml sync/bib-ledger.yml CODEOWNERS" in opened
    assert "cat bib-summary.md" in opened
    assert "-- lectures/_static/quant-econ.bib sync/bib-ledger.yml" in opened
    assert data["jobs"]["refresh"]["environment"] == "lectures-app"
    assert data["jobs"]["refresh"]["permissions"] == {"contents": "read"}
