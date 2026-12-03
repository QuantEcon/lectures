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


def test_a_difference_only_in_the_pools_asset_layout_is_no_lag(tmp_path):
    root = repo(tmp_path, copies={"b": lecture("b", "```{figure} /_static/lecture_specific/b/fig.png\n```\n"
                                               "```{include} _admonition/gpu.md\n```\n")},
                pool={"b": lecture("b", "```{figure} _static/b/fig.png\n```\n```{include} _static/_admonition/gpu.md\n```\n")})
    assert CE.entries("dp", root) == []


def test_a_difference_only_in_a_cross_references_prefix_sets_the_links_site_aside(tmp_path):
    root = repo(tmp_path, copies={"b": lecture("b", "See {doc}`the lecture <short_path>`.\n")},
                pool={"b": lecture("b", "See {doc}`the lecture <intro:short_path>`.\n")})
    found = CE.entries("dp", root)
    [entry] = found[:1]
    assert "series prefix" in entry["reason"] and entry["checks"] == ["links", "notebooks"]
    assert entry["pages"] == ["b.html", "_notebooks/b.ipynb"]
    n = re.compile(entry["normalise"])
    seen = {n.sub("~", s) for s in ("short_path.html", "https://intro.quantecon.org/short_path.html",
                                    "https://quantecon.github.io/lecture-dp/short_path.html")}
    assert seen == {"~short_path.html"}
    assert n.sub("~", "https://intro.quantecon.org/other.html") == "https://intro.quantecon.org/other.html"
    assert not by_reason(found, "lags")


@pytest.mark.parametrize("change, checks", [
    ("```{code-cell} ipython3\nx = 2\n```\n", ["code", "structure", "figures"]),
    ("Other prose.\n", ["text", "structure", "links", "figures"]),
    ("```python\nstatic = 2\n```\n", ["code"]),
])
def test_a_lagging_copy_is_covered_on_the_checks_its_change_reaches(tmp_path, change, checks):
    root = repo(tmp_path, copies={"b": lecture("b", "Text.\n" + change.replace("2", "1").replace("Other", "Old"))},
                pool={"b": lecture("b", "Text.\n" + change)})
    found = CE.entries("dp", root)
    [entry] = by_reason(found, "lags")
    assert sorted(entry["checks"]) == sorted(checks) and entry["pages"] == ["b.html"]
    for blocking in ("warnings", "inventory", "targets", "canonical", "redirects", "source-link", "launch-links"):
        assert blocking not in entry["checks"]
    [nb] = by_reason(found, "kernel does not")
    assert nb["pages"] == ["_notebooks/b.ipynb"]
    assert not re.search(nb["lines"], "[kernelspec] python3 python3") and re.search(nb["lines"], "[code] x = 1")


def test_a_kernel_the_copies_declare_differently_is_covered(tmp_path):
    front = "---\nkernelspec:\n  name: {}\n---\n"
    root = repo(tmp_path, copies={"b": front.format("python3") + lecture("b", "Old.\n")},
                pool={"b": front.format("julia") + lecture("b", "New.\n")})
    [entry] = by_reason(CE.entries("dp", root), "lags")
    assert "notebooks" in entry["checks"] and entry["pages"] == ["b.html", "_notebooks/b.ipynb"]


def test_only_the_labels_the_lagging_copy_alone_defines_are_expected(tmp_path):
    old = lecture("b", "Old.\n\n(a.b)=\n\n(amss_foc;a)=\n\n```{solution-start} b_ex1\n:class: dropdown\n```\n")
    new = lecture("b", "New.\n\n```{solution-start} b_ex1\n:class: dropdown\n:label: b_ex1_solution\n```\n")
    [labels] = by_reason(CE.entries("dp", repo(tmp_path, copies={"b": old}, pool={"b": new})), "labels")
    pattern = re.compile(labels["lines"])
    assert pattern.search("std:label a.b") and pattern.search("std:label amss_foc;a")
    assert pattern.search("std:label b-solution-1") and pattern.search("std:label b-solution-12")
    for kept in ("std:label sec-b", "std:label axb", "std:label b-solutionx-1", "std:label bb-solution-1",
                 "std:label a.b.c", "std:label x a.b"):
        assert not pattern.search(kept), kept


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
    assert by_reason(found, "general index")[0] == {"reason": by_reason(found, "general index")[0]["reason"],
                                                   "checks": ["text"], "pages": ["genindex.html"]}
    moved = {e["pages"][0]: e["normalise"] for e in by_reason(found, "is chapter")}
    assert set(moved) == {"b.html", "c.html"}  # a keeps chapter 1
    b = re.compile(moved["b.html"])
    assert b.sub("~", "2.1.") == "~.1." and b.sub("~", "3.1.") == "~.1." and b.sub("~", "(3.7)") == "(~.7)"
    assert b.sub("~", "4.1.") == "4.1." and b.sub("~", "0.25") == "0.25" and b.sub("~", "12.3") == "12.3"
    [refs] = by_reason(found, "reference to an equation")
    r = re.compile(refs["normalise"])
    assert r.sub("~", "see (3.2) and (4.1)") == "see (~.2) and (~.1)"
    assert r.sub("~", "(1.2)") == "(1.2)" and r.sub("~", "a 3.2 value") == "a 3.2 value"


def test_a_lecture_the_site_drops_is_in_the_inventory_too(tmp_path):
    found = CE.entries("dp", repo(tmp_path, series=("a", "gone", "b"), site=("a", "b")))
    assert by_reason(found, "gone: the series' own contents list it")[0]["checks"] == ["inventory"]
    assert re.search(by_reason(found, "navigation")[0]["lines"], "gone.html")


def test_the_sites_own_pages_are_left_alone(tmp_path):
    root = repo(tmp_path, series=("a", "intro"), site=("a", "intro"))
    (root / "lectures" / "intro.md").write_text("# Pool's\n")
    (root / "mirror" / "dp" / "lectures" / "intro.md").write_text("# Series'\n")
    assert CE.entries("dp", root) == []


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
