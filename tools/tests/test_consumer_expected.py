"""tools/consumer-expected: a consumer site's expected differences, from its
sources (QuantEcon/project-monorepo#26)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import subprocess
import sys

import pytest
import yaml

from conftest import TOOLS_DIR

TOOL = TOOLS_DIR / "consumer-expected"
COMPARE = TOOLS_DIR / "site-compare"
REPO = TOOLS_DIR.parent


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


CE = load(TOOL, "consumer_expected")
SC = load(COMPARE, "site_compare")
MANIFEST = "series:\n  intro: {}\n  intermediate: {}\n  dp: {class: consumer}\n"


def toc(*chapters, root="intro", numbered=True):
    return yaml.safe_dump({"format": "jb-book", "root": root,
                           "parts": [{"caption": "Part", "numbered": numbered,
                                      "chapters": [{"file": c} for c in chapters]}]})


def lecture(slug, body="Text.\n"):
    return f"(sec-{slug})=\n# Lecture {slug}\n\n{body}"


def repo(tmp_path, series=("a", "b", "c"), site=("a", "b", "c"), pool=None, copies=None, numbered=True):
    """A site `dp` whose series lists `series` and the site `site`; the pool's
    and the series' copies of each lecture (the same unless given)."""
    (tmp_path / "sync").mkdir(parents=True)
    (tmp_path / "sync" / "manifest.yml").write_text(MANIFEST)
    (tmp_path / "sites" / "dp").mkdir(parents=True)
    (tmp_path / "sites" / "dp" / "_toc.yml").write_text(toc(*site, numbered=numbered))
    (tmp_path / "sites" / "dp" / "intro.md").write_text("# Intro\n")
    (tmp_path / "sites" / "dp" / "site.yml").write_text("url: https://quantecon.github.io/lecture-dp/\n")
    (tmp_path / "sites" / "dp" / "_config.yml").write_text(yaml.safe_dump({"sphinx": {"config": {
        "intersphinx_mapping": {"intro": ["https://intro.quantecon.org/", None],
                                "intermediate": ["https://python.quantecon.org/", None]}}}}))
    mirror = tmp_path / "mirror" / "dp" / "lectures"
    mirror.mkdir(parents=True)
    (mirror / "_toc.yml").write_text(toc(*series, numbered=numbered))
    (tmp_path / "lectures").mkdir()
    for s in set(series) | set(site):
        (tmp_path / "lectures" / f"{s}.md").write_text((pool or {}).get(s, lecture(s)))
        if s in series:
            (mirror / f"{s}.md").write_text((copies or {}).get(s, lecture(s)))
    return tmp_path


def by_reason(entries, word):
    return [e for e in entries if word in e["reason"]]


def test_identical_copies_and_contents_need_no_entry(tmp_path):
    assert CE.entries("dp", repo(tmp_path)) == []


@pytest.mark.parametrize("series, pool", [
    # the forms the pool really uses (ifp_discrete, amss, short_path)
    ("```{include} _admonition/gpu.md\n```\n", "```{include} _static/_shared/_admonition/gpu.md\n```\n"),
    (":load: _static/lecture_specific/opt_tax_recur/crra.py\n", ":load: _static/_shared/opt_tax_recur/crra.py\n"),
    ("```{figure} /_static/lecture_specific/b/fig.png\n```\n", "```{figure} _static/b/fig.png\n```\n"),
    # a front matter or comment change, and line endings, reach no check
    ("---\njupytext_version: 1.0\n---\n", "---\njupytext_version: 1.1\n---\n"),
    ("% old note\n", "% new note\n"),
    ("Text.\n", "Text.\r\n"),
])
def test_a_difference_the_monorepo_makes_or_no_build_shows_is_no_lag(tmp_path, series, pool):
    root = repo(tmp_path, copies={"b": series + lecture("b")}, pool={"b": pool + lecture("b")})
    assert CE.entries("dp", root) == []


def test_an_unknown_prefix_is_not_set_aside():
    prefixes = ("intro", "intermediate")
    assert CE.normalise("{doc}`x <foo:bar>`", prefixes) == "{doc}`x <foo:bar>`"
    assert CE.normalise("{doc}`x <intro:bar>`", prefixes) == "{doc}`x <bar>`"


def test_a_prefix_is_set_aside_in_doc_and_ref_roles_only():
    prefixes = ("intro", "programming")
    assert CE.normalise("{doc}`intro:bar` {ref}`here <programming:lab>`", prefixes) == "{doc}`bar` {ref}`here <lab>`"
    for code in ('value = "<intro:bar>"', "`intro:bar`", "<programming:lab>"):
        assert CE.normalise(code, prefixes) == code


def test_a_prefix_changed_in_code_is_a_code_difference(tmp_path):
    cell = '```{{code-cell}} ipython3\nvalue = "<{}bar>"\n```\n'
    root = repo(tmp_path, copies={"b": lecture("b", cell.format("intro:"))}, pool={"b": lecture("b", cell.format(""))})
    [main] = [e for e in by_reason(CE.entries("dp", root), "lags") if "code" in e["checks"]]
    assert "code-cell" in main["reason"]


def test_a_link_taking_a_prefix_the_lecture_already_uses_is_seen(tmp_path):
    # c and intro:c become intro:c twice: a set of (prefix, target) wouldn't show it.
    old = lecture("b", "See {doc}`c` and {doc}`intro:c`.\n")
    new = lecture("b", "See {doc}`intro:c` and {doc}`intro:c`.\n")
    [entry] = by_reason(CE.entries("dp", repo(tmp_path, copies={"b": old}, pool={"b": new})), "series prefix")
    assert "(intro)" in entry["reason"] and entry["pages"] == ["b.html", "_notebooks/b.ipynb"]


def test_addresses_end_in_a_slash(tmp_path):
    root = repo(tmp_path)
    (root / "sites" / "dp" / "site.yml").write_text("url: https://quantecon.github.io/lecture-dp\n")
    (root / "sites" / "dp" / "_config.yml").write_text(yaml.safe_dump({"sphinx": {"config": {
        "intersphinx_mapping": {"intro": "https://intro.quantecon.org"}}}}))
    assert CE.addresses("dp", root) == ("https://quantecon.github.io/lecture-dp/", {"intro": "https://intro.quantecon.org/"})


def test_a_prefix_on_a_link_the_site_carries_sets_aside_its_two_addresses_only(tmp_path):
    # dp's copy links c, which the site carries; the pool's links intro:c.
    root = repo(tmp_path, copies={"b": lecture("b", "See {doc}`the lecture <c>`.\n")},
                pool={"b": lecture("b", "See {doc}`the lecture <intro:c>`.\n")})
    found = CE.entries("dp", root)
    [entry] = found
    assert "series prefix" in entry["reason"] and entry["checks"] == ["links", "notebooks"]
    assert entry["pages"] == ["b.html", "_notebooks/b.ipynb"]
    n = re.compile(entry["normalise"])
    seen = {n.sub("~", s) for s in ("c.html", "https://intro.quantecon.org/c.html",
                                    "https://quantecon.github.io/lecture-dp/c.html")}
    assert seen == {"~c.html"}
    # the wrong series, or another lecture, is still a difference
    assert n.sub("~", "https://python.quantecon.org/c.html") == "https://python.quantecon.org/c.html"
    assert n.sub("~", "https://intro.quantecon.org/other.html") == "https://intro.quantecon.org/other.html"


def test_a_prefix_on_a_link_the_site_doesnt_carry_needs_no_entry(tmp_path):
    # Both builds send it to the same home site.
    root = repo(tmp_path, copies={"b": lecture("b", "See {doc}`x <intermediate:elsewhere>`.\n")},
                pool={"b": lecture("b", "See {doc}`x <elsewhere>`.\n")})
    assert CE.entries("dp", root) == []


@pytest.mark.parametrize("change, checks, structure, cells", [
    ("```{code-cell} ipython3\nx = 2\n```\n", ["code", "figures"], "cell_output", "code"),
    ("Other prose.\n", ["text", "links", "figures"], "all", "markdown"),
    ("```python\nstatic = 2\n```\n", ["code"], None, "markdown"),
    ("```{code-block} python\nstatic = 2\n```\n", ["code"], None, "markdown"),
])
def test_a_lagging_copy_is_covered_on_the_checks_its_change_reaches(tmp_path, change, checks, structure, cells):
    root = repo(tmp_path, copies={"b": lecture("b", "Text.\n" + change.replace("2", "1").replace("Other", "Old"))},
                pool={"b": lecture("b", "Text.\n" + change)})
    found = CE.entries("dp", root)
    lag = by_reason(found, "lags")
    [main] = [e for e in lag if e["checks"] != ["structure"] and e["checks"] != ["notebooks"]]
    assert sorted(main["checks"]) == sorted(checks) and main["pages"] == ["b.html"]
    for entry in found:
        for blocking in ("warnings", "inventory", "targets", "canonical", "redirects", "source-link", "launch-links"):
            assert blocking not in entry["checks"]
    shape = [e for e in lag if e["checks"] == ["structure"]]
    if structure is None:
        assert not shape
    elif structure == "all":
        assert shape == [{"reason": shape[0]["reason"], "checks": ["structure"], "pages": ["b.html"]}]
    else:
        assert re.search(shape[0]["lines"], "cell_output: 1 -> 2") and not re.search(shape[0]["lines"], "dropdown: 1 -> 0")
    [nb] = by_reason(found, "notebook follows")
    assert nb["pages"] == ["_notebooks/b.ipynb"]
    assert not re.search(nb["lines"], "[kernelspec] python3 python3")
    assert bool(re.search(nb["lines"], "[code] x = 1")) == (cells == "code")
    assert bool(re.search(nb["lines"], "[markdown] Some prose.")) == (cells == "markdown")


def test_a_kernel_the_copies_declare_differently_is_covered(tmp_path):
    front = "---\nkernelspec:\n  name: {}\n---\n"
    root = repo(tmp_path, copies={"b": front.format("python3") + lecture("b", "Old.\n")},
                pool={"b": front.format("julia") + lecture("b", "New.\n")})
    found = CE.entries("dp", root)
    [nb] = by_reason(found, "another kernel")
    assert nb["checks"] == ["notebooks"] and nb["pages"] == ["_notebooks/b.ipynb"]
    # Only the kernel line: a dropped or changed cell still blocks, unless the copies' cells
    # of that kind differ, which the entry by kind of cell covers.
    assert re.search(nb["lines"], "[kernelspec] python3 julia")
    assert not re.search(nb["lines"], "[markdown] New.") and not re.search(nb["lines"], "[code] x = 1")
    [by_kind] = by_reason(found, "notebook follows")
    assert re.search(by_kind["lines"], "[markdown] New.") and not re.search(by_kind["lines"], "[code] x = 1")


def test_only_the_labels_the_lagging_copy_alone_defines_are_expected(tmp_path):
    old = lecture("b", "Old.\n\n(a.b)=\n\n(amss_foc;a)=\n\n```{solution-start} b_ex1\n:class: dropdown\n```\n")
    new = lecture("b", "New.\n\n```{solution-start} b_ex1\n:class: dropdown\n:label: b_ex1_solution\n```\n")
    [labels] = by_reason(CE.entries("dp", repo(tmp_path, copies={"b": old}, pool={"b": new})), "labels")
    pattern = re.compile(labels["lines"])
    assert pattern.search("std:label a.b") and pattern.search("std:label amss_foc;a")
    # dp's copy leaves its one solution unlabelled, the pool's labels it: sphinx-exercise's
    # name for it, counting from 0, is the one name expected to go.
    assert pattern.search("std:label b-solution-0")
    for kept in ("std:label sec-b", "std:label axb", "std:label b-solutionx-0", "std:label bb-solution-0",
                 "std:label a.b.c", "std:label x a.b", "std:label b-solution-1", "std:label b-solution-01"):
        assert not pattern.search(kept), kept


def test_a_generated_name_both_copies_give_still_blocks(tmp_path):
    # The pool's copy adds a second unlabelled solution: b-solution-1 is in both builds, so
    # losing it is a defect, and nothing is lost by the change itself.
    ex = "```{exercise}\n:label: b_exN\n```\n\n```{solution-start} b_exN\n:class: dropdown\n```\n"
    one, two = ex.replace("N", "1"), ex.replace("N", "2")
    old, new = lecture("b", "Old.\n" + one), lecture("b", "New.\n" + one + two)
    assert CE.generated_names(old, "b") == {"b-solution-1"}
    assert CE.generated_names(new, "b") == {"b-solution-1", "b-solution-3"}
    # sphinx-proof's statements share the serial number, a proof doesn't take one, and a colon fence counts
    # (dp's os_stochastic: a theorem, then a labelled exercise, makes its solution os_stochastic-solution-2).
    proof = "```{prf:theorem}\nT.\n```\n\n```{prf:proof}\nP.\n```\n\n"
    assert CE.generated_names(lecture("b", proof + one), "b") == {"b-solution-2"}
    assert CE.generated_names(lecture("b", ":::{exercise}\n:::\n\n" + one), "b") == {"b-exercise-0", "b-solution-2"}
    # Directive names are case-blind (intro's eigen_I has {prf:Theorem}), and may be indented up to three spaces.
    upper = "```{prf:Theorem}\nT.\n```\n\n```{prf:Proof}\nP.\n```\n\n   ```{prf:lemma}\nL.\n   ```\n\n"
    assert CE.generated_names(lecture("b", upper + one), "b") == {"b-solution-3"}
    # A name is lower case; an indented directive's options are read; four spaces is no directive.
    assert CE.generated_names(lecture("b", "```{Exercise}\n```\n"), "b") == {"b-exercise-0"}
    assert CE.generated_names(lecture("b", "  ```{exercise}\n  :label: x\n  ```\n"), "b") == set()
    assert CE.generated_names(lecture("b", "    ```{exercise}\n    ```\n"), "b") == set()
    assert not by_reason(CE.entries("dp", repo(tmp_path, copies={"b": old}, pool={"b": new})), "labels")


def test_a_lecture_the_site_drops_takes_its_labels_with_it(tmp_path):
    gone = lecture("gone", "(gone-eq)=\n\n```{solution-start} gone_ex1\n```\n")
    found = CE.entries("dp", repo(tmp_path, series=("a", "gone", "b"), site=("a", "b"), copies={"gone": gone}))
    [labels] = by_reason(found, "labels")
    for name in ("std:label sec-gone", "std:label gone-eq", "std:doc gone", "std:label gone-solution-0"):
        assert re.search(labels["lines"], name), name
    assert not re.search(labels["lines"], "std:label sec-a")


def test_no_unlabelled_name_when_the_copies_leave_the_same_number_unlabelled(tmp_path):
    sol = "```{solution-start} b_ex1\n:class: dropdown\n```\n"
    root = repo(tmp_path, copies={"b": lecture("b", "Old.\n\n(gone)=\n" + sol)}, pool={"b": lecture("b", "New.\n" + sol)})
    [labels] = by_reason(CE.entries("dp", root), "labels")
    assert labels["lines"] == r"^\S+ (?:gone)$"


def test_an_added_lecture_moves_the_chapters_after_it(tmp_path):
    root = repo(tmp_path, series=("a", "b", "c"), site=("a", "new", "b", "c"))
    found = CE.entries("dp", root)
    [inventory] = by_reason(found, "new: the site lists it")
    assert inventory["checks"] == ["inventory"] and inventory["pages"] == ["new.html", "_notebooks/new.ipynb"]
    [nav] = by_reason(found, "navigation")
    for link, hit in (("new.html", True), ("new.html#s", True), ("xnew.html", False), ("new.htmlx", False),
                      ("b.html", False)):
        assert bool(re.search(nav["lines"], link)) == hit, link
    [contents] = by_reason(found, "numbered contents")
    assert contents["pages"] == ["intro.html"] and contents["checks"] == ["text"]
    assert re.search(contents["lines"], "6. Job Search V") and not re.search(contents["lines"], "Some prose.")
    [nb] = by_reason(found, "each part's lectures")
    assert re.search(nb["lines"], "[markdown] # Part - [Lecture a](https://x/a.html)")
    assert not re.search(nb["lines"], "[markdown] Some prose.")
    assert not by_reason(found, "general index")  # no index entries in these copies
    moved = {e["pages"][0]: e["normalise"] for e in by_reason(found, "is chapter")}
    assert set(moved) == {"b.html", "c.html"}  # a keeps chapter 1
    b = re.compile(moved["b.html"])
    # Where a chapter's number shows: a section number's line, an equation's, its tag or link in
    # the notebook, a caption.
    for one, other in (("2.1.", "3.1."), ("2.", "3."), ("2.1.4.", "3.1.4."), ("(2.7)", "(3.7)"),
                       ("[(2.7)](#equation-x)", "[(3.7)](#equation-x)"), ("$$ x \\tag{2.7} $$", "$$ x \\tag{3.7} $$"),
                       ("Fig. 2.1 shows", "Fig. 3.1 shows"), ("**Theorem 2.1** If", "**Theorem 3.1** If"),
                       ("Exercise 2.2", "Exercise 3.2")):
        assert b.sub("~", one) == b.sub("~", other), (one, other)
    # Another book's section, cited in prose, is a number in prose (dp's os_stochastic: "Section 12.2 of [EDTC]").
    assert b.sub("~", "Section 2.2 of [EDTC]") != b.sub("~", "Section 3.2 of [EDTC]")
    assert b.sub("~", "Listing 2.1") != b.sub("~", "Listing 3.1")  # no listing is captioned
    # Never a number in prose or code, nor another chapter's.
    for one, other in (("The value is 2.5.", "The value is 3.5."), ("[code] x = 2.5", "[code] x = 3.5"),
                       ("2.5 is", "3.5 is"), ("see (2.7) above", "see (3.7) above"), ("4.1.", "2.1.")):
        assert b.sub("~", one) != b.sub("~", other), (one, other)
    assert b.sub("~", "0.25") == "0.25" and b.sub("~", "12.3") == "12.3"
    [refs] = by_reason(found, "reference to an equation")
    r = re.compile(refs["normalise"])
    assert r.sub("~", "(3.2)") == "(~.2)" and r.sub("~", "[(4.1)](#equation-x)") == "[(~.1)](#equation-x)"
    for kept in ("(1.2)", "a 3.2 value", "3.2)", "see (3.2) and", "(3.2) and", "see (3.2)"):
        assert r.sub("~", kept) == kept, kept
    # Each maps the series' number to the site's, for site-compare to apply to the reference's side.
    assert {e["pages"][0]: e["renumber"] for e in by_reason(found, "is chapter")} == {"b.html": {2: 3},
                                                                                     "c.html": {3: 4}}
    assert refs["renumber"] == {2: 3, 3: 4}


def test_with_site_compare_a_renumbered_chapter_must_show_its_new_number(tmp_path):
    root = repo(tmp_path / "repo", series=("a", "b", "c"), site=("a", "new", "b", "c"))
    listed = tmp_path / "dp-generated.yml"
    listed.write_text(yaml.safe_dump(CE.entries("dp", root), sort_keys=False))
    ref = {"b.html": ["2.1.", "(2.7)", "(3.1)"], "c.html": ["3.", "(3.1)", "(2.7)"]}
    right = {"b.html": ["3.1.", "(3.7)", "(4.1)"], "c.html": ["4.", "(4.1)", "(3.7)"]}

    def compare(name, cand):
        builds = []
        for side, pages in (("ref", ref), (name, cand)):
            d = tmp_path / side
            d.mkdir(exist_ok=True)
            for p, text in pages.items():
                (d / p).write_text(page(text))
            builds.append(d)
        out = tmp_path / f"out-{name}"
        res = subprocess.run([sys.executable, str(COMPARE), *map(str, builds), "--site", "dp",
                              "--expected", str(listed), "--out", str(out)], capture_output=True, text=True)
        report = json.loads((out / "report.json").read_text())
        return res.returncode, sorted((d["page"], d["check"], d["class"]) for d in report["differences"])

    assert compare("right", right) == (0, [])
    # b left with its old number; c's reference to b's equation naming c's own chapter.
    assert compare("stale", {**right, "b.html": ["2.1.", "(2.7)", "(4.1)"]}) == (1, [("b.html", "text", "defect")])
    # Its section number alone left behind, which only b's own entry finds.
    assert compare("heading", {**right, "b.html": ["2.1.", "(3.7)", "(4.1)"]}) == (1, [("b.html", "text", "defect")])
    assert compare("wrong", {**right, "c.html": ["4.", "(4.1)", "(4.7)"]}) == (1, [("c.html", "text", "defect")])


def test_a_reordered_contents_covers_the_root_page(tmp_path):
    found = CE.entries("dp", repo(tmp_path, series=("a", "b"), site=("b", "a")))
    assert by_reason(found, "numbered contents") and by_reason(found, "each part's lectures")
    assert not by_reason(found, "navigation") and not by_reason(found, "the site lists it")


def test_the_general_index_sets_aside_only_the_terms_that_differ(tmp_path):
    title = "# {{index}}`Job Search {} <single: Job Search {}>`\n\n```{{index}} single: Models; Career Choice\n```\n"
    old, new = "(sec-b)=\n" + title.format("VII", "VII") + "Old.\n", "(sec-b)=\n" + title.format("VIII", "VIII") + "New.\n"
    found = CE.entries("dp", repo(tmp_path, copies={"b": old}, pool={"b": new}))
    [index] = by_reason(found, "general index")
    assert index["pages"] == ["genindex.html"] and index["checks"] == ["text"]
    for line, hit in (("Job Search VII", True), ("Job Search VIII", True), ("J", True), ("Career Choice", False),
                      ("Models", False), ("C", False), ("Job Search VII and more", False)):
        assert bool(re.search(index["lines"], line)) == hit, line
    # A term both copies have, however often, is no change.
    twice = "(sec-b)=\n" + title.format("VII", "VII") + "```{index} single: Models; Career Choice\n```\n"
    assert not by_reason(CE.entries("dp", repo(tmp_path / "y", copies={"b": twice + "Old.\n"},
                                                pool={"b": "(sec-b)=\n" + title.format("VII", "VII") + "New.\n"})),
                         "general index")
    # A lagging copy whose index entries agree gets no entry.
    same = "(sec-b)=\n" + title.format("VII", "VII")
    assert not by_reason(CE.entries("dp", repo(tmp_path / "x", copies={"b": same + "Old.\n"},
                                                pool={"b": same + "New.\n"})), "general index")


def test_index_terms():
    text = ("# {index}`Title, with a comma <single: Title, with a comma>`\n\n{index}`Bellman equation`\n\n"
            "```{index} single: Models; On-the-Job Search\n```\n\n```{index} pair: A; B\n```\n\n"
            "```{index} BNF, grammar\n:name: x\nsingle: Dropped\n```\n")
    assert CE.index_terms(text) == {"Title, with a comma", "Bellman equation", "Models", "On-the-Job Search", "A", "B",
                                    "BNF", "grammar"}


@pytest.mark.parametrize("entry, terms", [
    # Sphinx splits each type on ";" so many times: the rest is one sub-entry.
    ("single: Hyperinflation; Cagan model; Rational expectations", {"Hyperinflation", "Cagan model; Rational expectations"}),
    ("pair: A; B; C", {"A", "B; C"}),
    ("double: A; B; C", {"A", "B; C"}),
    ("triple: A; B; C", {"A", "B", "C", "B C", "C, A", "A B"}),
    # The lines the general index shows: a triple's sub-entries, a see entry's "see ...".
    ("see: A; B; C", {"A", "see B; C"}),
    ("seealso: A; B; C", {"A", "see also B; C"}),
    # Untyped: split by commas, each a single entry; "!" marks a main entry.
    ("BNF, !grammar; rules", {"BNF", "grammar", "rules"}),
    ("!single: M; S", {"M", "S"}),
    ("single:Tight; Sub", {"Tight", "Sub"}),
    # One "!" marks a main entry, spaces after it allowed; a second is the term's.
    ("! single: M; S", {"M", "S"}),
    ("!!x", {"!x"}),
    ("!!single: x", {"!single: x"}),
    # Malformed: the tool sets aside the parts (Sphinx drops the entry with a warning, which blocks anyway).
    ("triple: A; B", {"A", "B"}),
    ("see: A", {"A"}),
    ("single: A;", {"A"}),
    # A deprecated type is a pair of the type and the value.
    ("module: ModX", {"module", "ModX"}),
    # A type is case-sensitive, and its colon follows at once: otherwise the entry is untyped.
    ("single : x", {"single : x"}),
    ("Single: A; B", {"Single: A", "B"}),
])
def test_index_entries_split_as_sphinx_splits_them(entry, terms):
    assert CE.index_terms(f"```{{index}} {entry}\n```\n") == terms
    # A plain role's text is one single entry, split once too; an indented directive counts.
    assert CE.index_terms("{index}`A; B; C`") == {"A", "B; C"} and CE.index_terms("{index}`A, B`") == {"A, B"}
    assert CE.index_terms(" ```{index} single: Indented\n ```\n") == {"Indented"}
    # Four spaces make a code block, not a directive; a plain role's "!" marks it main.
    assert CE.index_terms("    ```{index} single: Code\n    ```\n") == set()
    assert CE.index_terms("{index}`!Foo`") == {"Foo"}
    # Only a target at the end, after some text, makes an explicit one; a plain role takes one "!".
    assert CE.index_terms("{index}`a <b> c`") == {"a <b> c"}
    assert CE.index_terms("{index}`<single: X>`") == {"<single: X>"}
    assert CE.index_terms("{index}`T < single: X>`") == {"X"}
    assert CE.index_terms("{index}`T <single: X> `") == {"T <single: X>"}
    assert CE.index_terms("{index}`!!Foo`") == {"!Foo"}
    # A directive with no argument indexes nothing (MyST: an error), and a colon fence is one too.
    assert CE.index_terms("```{index}\nsingle: X\n```\n") == set()
    assert CE.index_terms(":::{index} single: ColonFence\n:::\n") == {"ColonFence"}


def test_an_added_or_dropped_lectures_index_terms_are_set_aside(tmp_path):
    entry = "(sec-{0})=\n# {{index}}`Lecture {0} <single: Lecture {0}>`\n\nText.\n"
    found = CE.entries("dp", repo(tmp_path, series=("a", "gone", "b"), site=("a", "new", "b"),
                                  copies={"gone": entry.format("gone")}, pool={"new": entry.format("new")}))
    [index] = by_reason(found, "general index")
    for line, hit in (("Lecture gone", True), ("Lecture new", True), ("L", True), ("Lecture a", False)):
        assert bool(re.search(index["lines"], line)) == hit, line


def test_a_lecture_the_site_drops_is_in_the_inventory_too(tmp_path):
    found = CE.entries("dp", repo(tmp_path, series=("a", "gone", "b"), site=("a", "b")))
    assert by_reason(found, "gone: the series' own contents list it")[0]["checks"] == ["inventory"]
    assert re.search(by_reason(found, "navigation")[0]["lines"], "gone.html")


def test_the_sites_own_pages_are_left_alone(tmp_path):
    root = repo(tmp_path, series=("a", "intro"), site=("a", "intro"))
    (root / "lectures" / "intro.md").write_text("# Pool's\n")
    (root / "mirror" / "dp" / "lectures" / "intro.md").write_text("# Series'\n")
    assert CE.entries("dp", root) == []


def test_a_toc_with_sections_gets_no_numbering(tmp_path):
    root = repo(tmp_path, series=("a", "b"), site=("a", "new", "b"))
    toc_data = yaml.safe_load((root / "sites" / "dp" / "_toc.yml").read_text())
    toc_data["parts"][0]["chapters"][0]["sections"] = [{"file": "a_part"}]
    (root / "sites" / "dp" / "_toc.yml").write_text(yaml.safe_dump(toc_data))
    warnings = []
    found = CE.entries("dp", root, warn=warnings.append)
    assert not by_reason(found, "is chapter") and warnings


def test_the_header_names_the_pin(tmp_path):
    root = repo(tmp_path)
    (root / "sync" / "state.yml").write_text("dp:\n  sha: abc123\n")
    assert CE.provenance("dp", root) == ("unknown", "abc123")


@pytest.mark.parametrize("text, kinds", [
    ("---\na: 1\n---\nProse.", ["front-matter"] * 3 + ["prose"]),
    ("% note\nProse.", ["comment", "prose"]),
    ("```{code-cell} ipython3\nx\n````\nAfter.", ["code-cell"] * 3 + ["prose"]),
    ("````{exercise}\n```python\nz\n```\n````", ["prose", "code-block", "code-block", "code-block", "prose"]),
    ("```{literalinclude} f.py\n```", ["code-block", "code-block"]),
    ("  ```python\n  x\n  ```", ["code-block"] * 3),
    # A cell magic inside a code cell is code, not a % comment.
    ("```{code-cell} ipython3\n%%time\nx\n```", ["code-cell"] * 4),
    # A shorter fence, or the other fence character, doesn't close a block.
    ("````{code-cell} ipython3\n```\nx\n````\nAfter.", ["code-cell"] * 4 + ["prose"]),
    ("```{code-cell} ipython3\n~~~\nx\n```\nAfter.", ["code-cell"] * 4 + ["prose"]),
    # A bare fence inside a directive's longer fence opens a static block.
    ("````{exercise}\n```\nz\n```\n````", ["prose", "code-block", "code-block", "code-block", "prose"]),
    # A fence indented four spaces isn't one, so it can't swallow what follows.
    ("Prose.\n\n    ```\n    x\n\n```{code-cell} ipython3\ny\n```",
     ["prose"] * 5 + ["code-cell"] * 3),
])
def test_regions(text, kinds):
    assert CE.regions(text) == kinds


def test_a_toc_that_isnt_numbered_throughout_gets_no_numbering(tmp_path):
    warnings = []
    found = CE.entries("dp", repo(tmp_path, series=("a", "b"), site=("a", "new", "b"), numbered=False),
                       warn=warnings.append)
    assert not by_reason(found, "is chapter") and not by_reason(found, "reference to an equation")
    assert warnings and "numbering" in warnings[0]


def test_without_the_mirror_it_says_to_sync_first(tmp_path):
    root = repo(tmp_path)
    (root / "mirror" / "dp" / "lectures" / "_toc.yml").unlink()
    with pytest.raises(FileNotFoundError, match="tools/sync dp"):
        CE.entries("dp", root)
    res = subprocess.run([sys.executable, str(TOOL), "--site", "no-such-site"], capture_output=True, text=True)
    assert res.returncode == 2 and "consumer-expected:" in res.stderr


def test_the_lists_load_as_site_compare_reads_them(tmp_path):
    # The shared list, dp's own and a generated one: every entry well formed.
    root = repo(tmp_path / "repo", series=("a", "b"), site=("a", "new", "b"),
                copies={"b": lecture("b", "Old.\n")})
    generated = tmp_path / "generated.yml"
    generated.write_text(yaml.safe_dump(CE.entries("dp", root)))
    entries = SC.load_expected([REPO / "sites" / "compare-expected.yml", REPO / "sites" / "dp" / "compare-expected.yml",
                                generated])
    assert len(entries) > 5


def page(text, outputs=()):
    body = "".join(f"<p>{t}</p>" for t in text) + "".join(
        f'<div class="cell_output"><pre>{o}</pre></div>' for o in outputs)
    return f"<html><body><main><article>{body}</article></main></body></html>"


def test_with_site_compare_a_lagging_copy_is_expected_but_a_new_warning_still_blocks(tmp_path):
    root = repo(tmp_path / "repo", copies={"b": "# Lecture b\n\nOld text.\n"})
    listed = tmp_path / "dp-generated.yml"
    listed.write_text(yaml.safe_dump(CE.entries("dp", root)))
    builds = {}
    for side, (text, outputs) in {"ref": (["Old text."], ()), "cand": (["Text."], ("UserWarning: new",))}.items():
        d = tmp_path / side
        d.mkdir()
        (d / "b.html").write_text(page(text, outputs))
        builds[side] = d
    out = tmp_path / "out"
    res = subprocess.run([sys.executable, str(COMPARE), str(builds["ref"]), str(builds["cand"]), "--site", "dp",
                          "--expected", str(listed), "--out", str(out)], capture_output=True, text=True)
    report = json.loads((out / "report.json").read_text())
    got = sorted((d["check"], d["class"]) for d in report["differences"])
    # The new output block is structure, which the prose change explains; the
    # warning in it is not.
    assert got == [("outputs", "reported"), ("structure", "expected"), ("text", "expected"),
                   ("warnings", "defect")], got
    assert res.returncode == 1


# --- Static figures (QuantEcon/lectures#155) -----------------------------------
# A lag entry follows the lecture's markdown, but a static figure's bytes are
# its file's, which a markdown diff never sees, and the entries cover whole
# checks: one naming static-figures would set aside every figure on a lagging
# page, as short_path's two wrong graphs would have been had it lagged
# (QuantEcon/lecture-python-intro#884). So none does, and a changed static
# figure blocks until a list names it, with its evidence.

def test_no_generated_entry_names_static_figures(tmp_path):
    figure = "```{{figure}} {}\n```\n\n```{{code-cell}} ipython3\nx = {}\n```\n"
    old = lecture("b", "Old prose.\n\n" + figure.format("_static/lecture_specific/b/old.png", 1))
    new = lecture("b", "New prose.\n\n" + figure.format("_static/b/new.png", 2))
    found = CE.entries("dp", repo(tmp_path, series=("a", "b"), site=("a", "new", "b"), copies={"b": old},
                                  pool={"b": new}))
    assert {c for e in by_reason(found, "lags") for c in e["checks"]} >= {"text", "code", "figures"}
    assert not any("static-figures" in e["checks"] for e in found), found


def test_with_site_compare_a_lagging_copys_changed_static_figure_still_blocks(tmp_path):
    root = repo(tmp_path / "repo", copies={"b": "# Lecture b\n\nOld text.\n"})
    listed = tmp_path / "dp-generated.yml"
    listed.write_text(yaml.safe_dump(CE.entries("dp", root)))
    builds = {}
    for side, (text, data) in {"ref": ("Old text.", b"old"), "cand": ("Text.", b"new")}.items():
        d = tmp_path / side
        (d / "_images").mkdir(parents=True)
        (d / "_images" / "graph.png").write_bytes(data)
        (d / "b.html").write_text(f'<html><body><main><article><p>{text}</p>'
                                  f'<figure><img src="_images/graph.png"></figure></article></main></body></html>')
        builds[side] = d
    out = tmp_path / "out"
    res = subprocess.run([sys.executable, str(COMPARE), str(builds["ref"]), str(builds["cand"]), "--site", "dp",
                          "--expected", str(listed), "--out", str(out)], capture_output=True, text=True)
    report = json.loads((out / "report.json").read_text())
    got = sorted((d["check"], d["class"]) for d in report["differences"])
    assert got == [("static-figures", "defect"), ("text", "expected")], got
    assert res.returncode == 1
