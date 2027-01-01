"""tools/site-compare: a monorepo site build against a series' own build,
every difference classified (QuantEcon/project-monorepo#26).

The fixtures are two small HTML builds written here: pages with prose, cell
outputs, static figures and executed plots, links and a "View Source" link;
an objects.inv; a redirects file; notebooks. Each test plants one difference in the candidate and checks
how it is classified. No build is run.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from conftest import TOOLS_DIR

TOOL = TOOLS_DIR / "site-compare"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def page(prose=("A paragraph.", "Another paragraph."), outputs=("[1. 2. 3.]",), figures=1,
         links=("other.html",), ext=("https://example.org/",),
         source="https://github.com/QuantEcon/lecture-dp/blob/main/lectures/page.md", plots=0):
    """A lecture's page: ``figures`` static figures (a figure directive's
    image, outside any output) and ``plots`` executed plots (each in a cell's
    output)."""
    body = "".join(f"<p>{p}</p>" for p in prose)
    body += "".join(f'<div class="cell_output"><pre>{o}</pre></div>' for o in outputs)
    body += "".join(f'<div class="cell_output"><img src="_images/plot{i}.png"></div>' for i in range(plots))
    body += "".join(f'<img src="_images/fig{i}.png">' for i in range(figures))
    body += "".join(f'<a class="reference internal" href="{l}">x</a>' for l in links)
    body += "".join(f'<a class="reference external" href="{l}">y</a>' for l in ext)
    header = f'<header><a href="{source}">View Source</a></header>' if source else ""
    return f"<html><body>{header}<main><article>{body}</article></main></body></html>"


def objects_inv(labels):
    head = b"# Sphinx inventory version 2\n# Project: x\n# Version: \n# The remainder of this file is compressed using zlib.\n"
    body = "".join(f"{l} std:label -1 page.html#{l} {l}\n" for l in labels).encode()
    return head + zlib.compress(body)


def notebook(*sources):
    cells = [{"cell_type": "code", "id": f"{i:08x}", "metadata": {}, "source": [s], "outputs": [],
              "execution_count": None} for i, s in enumerate(sources)]
    return json.dumps({"cells": cells, "metadata": {"date": 1.0}, "nbformat": 4, "nbformat_minor": 5})


def build(root: Path, pages=None, labels=("a", "b", "c"), redirects=None, notebooks=None, figure_bytes=PNG,
          plot_bytes=PNG):
    root.mkdir(parents=True)
    for name, html in (pages if pages is not None else {"page.html": page(), "other.html": page(figures=0)}).items():
        (root / name).write_text(html, encoding="utf-8")
    (root / "_images").mkdir()
    for i in range(3):
        (root / "_images" / f"fig{i}.png").write_bytes(figure_bytes)
        (root / "_images" / f"plot{i}.png").write_bytes(plot_bytes)
    (root / "objects.inv").write_bytes(objects_inv(labels))
    (root / "_rediraffe_redirected.json").write_text(json.dumps(redirects if redirects is not None else {"old.md": "page.md"}))
    (root / "_notebooks").mkdir()
    for name, nb in (notebooks if notebooks is not None else {"page.ipynb": notebook("x = 1", "print(x)")}).items():
        (root / "_notebooks" / name).write_text(nb, encoding="utf-8")
    return root


def run(ref, cand, tmp_path, *extra):
    out = tmp_path / "out"
    res = subprocess.run([sys.executable, str(TOOL), str(ref), str(cand), "--site", "dp", "--out", str(out), *extra],
                         capture_output=True, text=True)
    report = json.loads((out / "report.json").read_text()) if (out / "report.json").exists() else None
    return res, report


def classes(report):
    return sorted((d["page"], d["check"], d["class"]) for d in report["differences"])


def test_two_identical_builds_have_no_difference(tmp_path):
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b"), tmp_path)
    assert res.returncode == 0, res.stderr
    assert report["differences"] == []


def test_ids_and_metadata_of_a_notebook_are_set_aside(tmp_path):
    nb = json.loads(notebook("x = 1", "print(x)"))
    nb["metadata"]["date"] = 2.0
    for i, c in enumerate(nb["cells"]):
        c["id"] = f"content{i}"
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", notebooks={"page.ipynb": json.dumps(nb)}), tmp_path)
    assert res.returncode == 0 and report["differences"] == []


@pytest.mark.parametrize("planted, check", [
    ({"pages": {"page.html": page(prose=("A paragraph.",)), "other.html": page(figures=0)}}, "text"),
    ({"pages": {"page.html": page(figures=0), "other.html": page(figures=0)}}, "figures"),
    ({"pages": {"page.html": page(links=("missing.html",)), "other.html": page(figures=0)}}, "links"),
    ({"notebooks": {}}, "inventory"),
    ({"labels": ("a", "b")}, "labels"),
    ({"pages": {"page.html": page(outputs=("UserWarning: something",)), "other.html": page(figures=0)}}, "warnings"),
    ({"redirects": {"elsewhere.md": "page.md"}}, "redirects"),
    ({"notebooks": {"page.ipynb": notebook("x = 2", "print(x)")}}, "notebooks"),
    ({"pages": {"page.html": page(source="https://github.com/QuantEcon/lectures/blob/main/page.md"),
                "other.html": page(figures=0)}}, "source-link"),
])
def test_each_planted_defect_is_a_defect(tmp_path, planted, check):
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", **planted), tmp_path)
    assert res.returncode == 1
    assert any(d["check"] == check and d["class"] == "defect" for d in report["differences"]), classes(report)
    assert "::error::site-compare dp: defect" in res.stdout


def test_the_view_source_repository_is_normalised_but_the_path_is_not(tmp_path):
    same_path = {"page.html": page(source="https://github.com/QuantEcon/lectures/blob/main/lectures/page.md"),
                 "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", pages=same_path), tmp_path)
    assert res.returncode == 0 and report["differences"] == []


def test_output_values_and_executed_plots_pixels_are_reported_not_blocking(tmp_path):
    ref = {"page.html": page(plots=1), "other.html": page(figures=0)}
    pages = {"page.html": page(outputs=("[1. 2. 3.0000001]",), plots=1), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=ref), build(tmp_path / "b", pages=pages, plot_bytes=PNG + b"x"),
                      tmp_path)
    assert res.returncode == 0, classes(report)
    assert classes(report) == [("page.html", "figure-bytes", "reported"), ("page.html", "outputs", "reported")]


def test_a_new_label_is_reported_and_a_lost_one_blocks(tmp_path):
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", labels=("a", "b", "c", "d")), tmp_path)
    assert res.returncode == 0
    assert classes(report) == [("objects.inv", "labels", "reported")]


def test_an_expected_entry_classifies_a_difference_with_its_reason(tmp_path):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: dp's copy says one paragraph less\n  checks: [text]\n  pages: ['page.html']\n")
    pages = {"page.html": page(prose=("A paragraph.",)), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", pages=pages), tmp_path, "--expected", str(expected))
    assert res.returncode == 0
    [d] = report["differences"]
    assert d["class"] == "expected" and d["reason"] == "dp's copy says one paragraph less"
    assert d["entry"].endswith("expected.yml#1")


def test_an_entry_with_a_lines_pattern_covers_only_matching_lines(tmp_path):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: renumbered\n  checks: [text]\n  lines: '^(1|2)\\. '\n")
    a = {"page.html": page(prose=("1. Job Search", "Text.")), "other.html": page(figures=0)}
    renumbered = {"page.html": page(prose=("2. Job Search", "Text.")), "other.html": page(figures=0)}
    reworded = {"page.html": page(prose=("2. Job Search", "Other text.")), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=a), build(tmp_path / "b", pages=renumbered), tmp_path,
                      "--expected", str(expected))
    assert res.returncode == 0 and classes(report) == [("page.html", "text", "expected")]
    res, report = run(build(tmp_path / "c", pages=a), build(tmp_path / "d", pages=reworded), tmp_path,
                      "--expected", str(expected))
    # The renumbering is expected; the reworded line is classified on, as a defect.
    assert res.returncode == 1
    assert classes(report) == [("page.html", "text", "defect"), ("page.html", "text", "expected")]
    defect = next(d for d in report["differences"] if d["class"] == "defect")
    assert defect["lines"] == ["-Text.", "+Other text."]


def test_a_normalise_entry_sets_a_pattern_aside_and_is_counted(tmp_path):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: the merged bibliography numbers its anchors\n"
                        "  checks: [links, notebooks]\n  normalise: 'zreferences\\.html#id\\d+'\n")
    a = {"page.html": page(links=("zreferences.html#id12",)), "other.html": page(figures=0)}
    b = {"page.html": page(links=("zreferences.html#id99",)), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=a, notebooks={"page.ipynb": notebook("see zreferences.html#id12")}),
                      build(tmp_path / "b", pages=b, notebooks={"page.ipynb": notebook("see zreferences.html#id99")}),
                      tmp_path, "--expected", str(expected))
    assert res.returncode == 0 and report["differences"] == []
    [n] = report["normalised"]
    assert n["pages"] == 2 and n["reason"] == "the merged bibliography numbers its anchors"


RENUMBER = "(?<=\\()(?:2|3|4)(?=\\.\\d+\\))"


def renumber_entry(mapping, pages="['*']"):
    return (f"- reason: 'the site renumbers chapter(s) {mapping}'\n  checks: [text, notebooks]\n  pages: {pages}\n"
            f"  normalise: '{RENUMBER}'\n  renumber: {mapping}\n")


@pytest.mark.parametrize("ref_text, cand_text, blocks", [
    ("(2.7)", "(3.7)", False),  # renumbered as the site numbers it
    ("(2.7)", "(2.7)", True),   # a page left with its old number
    ("(2.7)", "(4.7)", True),   # the wrong chapter
    ("(3.7)", "(3.7)", True),   # the candidate's 3 is the new number, which the reference's 3 isn't
    ("(5.7)", "(5.7)", False),  # a number no entry finds is compared as it is
    ("(4.7)", "(4.7)", False),  # found, but neither an old nor a new number: left as it is on both sides
])
def test_a_renumber_entry_expects_the_new_number_and_nothing_else(tmp_path, ref_text, cand_text, blocks):
    expected = tmp_path / "expected.yml"
    expected.write_text(renumber_entry("{2: 3}"))
    a = {"page.html": page(prose=(ref_text,)), "other.html": page(figures=0)}
    b = {"page.html": page(prose=(cand_text,)), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=a), build(tmp_path / "b", pages=b), tmp_path,
                      "--expected", str(expected))
    assert res.returncode == (1 if blocks else 0), report["differences"]
    if blocks:
        assert classes(report) == [("page.html", "text", "defect")]


@pytest.mark.parametrize("order", [("{2: 3}", "{2: 3, 3: 4}"), ("{2: 3, 3: 4}", "{2: 3}")])
def test_a_number_one_entry_renumbered_isnt_renumbered_again(tmp_path, order):
    # A moved page's own entry and the entry for every reference both find its
    # number; whichever applies first, 2 becomes 3 once, not 4.
    expected = tmp_path / "expected.yml"
    expected.write_text("".join(renumber_entry(m) for m in order))
    a = {"page.html": page(prose=("(2.7)", "(3.1)")), "other.html": page(figures=0)}
    nb = {"page.ipynb": notebook("see [(2.7)](#equation-x)", "and [(3.1)](#equation-y)")}
    res, report = run(build(tmp_path / "a", pages=a, notebooks=nb),
                      build(tmp_path / "b", pages={**a, "page.html": page(prose=("(3.7)", "(4.1)"))},
                            notebooks={"page.ipynb": notebook("see [(3.7)](#equation-x)", "and [(4.1)](#equation-y)")}),
                      tmp_path, "--expected", str(expected))
    assert res.returncode == 0 and report["differences"] == [], report["differences"]
    assert report["normalised"][0]["pages"] == 2  # the page and its notebook
    # The notebook, too, must show the new number.
    res, report = run(build(tmp_path / "c", pages=a, notebooks=nb), build(tmp_path / "d", pages=a, notebooks=nb),
                      tmp_path, "--expected", str(expected))
    assert res.returncode == 1
    assert classes(report) == [("_notebooks/page.ipynb", "notebooks", "defect"), ("page.html", "text", "defect")]


@pytest.mark.parametrize("loose", [False, True])
def test_a_loose_pattern_over_a_chain_still_renumbers_once(tmp_path, loose):
    # A pattern that could match straight after a `~` (no `(` before the
    # number), in two overlapping entries over the chain 44 -> 45 -> 46 -> 47.
    pattern = "\\b(?:44|45|46|47)\\b(?=\\.\\d)" if loose else "(?<=\\()(?:44|45|46|47)(?=\\.\\d)"
    entry = (f"- reason: chain\n  checks: [text]\n  normalise: '{pattern}'\n"
             "  renumber: {44: 45, 45: 46, 46: 47}\n")
    expected = tmp_path / "expected.yml"
    expected.write_text(entry + entry)
    a = {"page.html": page(prose=("(44.1)",)), "other.html": page(figures=0)}
    for cand, blocks in (("(45.1)", False), ("(46.1)", True), ("(44.1)", True)):
        out = tmp_path / cand
        res, report = run(build(out / "a", pages=a), build(out / "b", pages={**a, "page.html": page(prose=(cand,))}),
                          out, "--expected", str(expected))
        assert res.returncode == (1 if blocks else 0), (cand, report["differences"])


@pytest.mark.parametrize("ref_text, cand_text, blocks", [
    ("approx ~45.1", "approx ~46.1", False),  # a `~` in the text stops nothing
    ("approx ~45.1", "approx ~45.1", True),
    ("Chapter 45.1", "Chapter 46.1", False),  # nor one a plain normalise left
    ("Chapter 45.1", "Chapter 45.1", True),
    ("(45.1) and (46.2)", "(46.1) and (47.2)", False),  # two numbers on a line, each renumbered once
    ("(45.1) and (46.2)", "(46.1) and (46.2)", True),
])
def test_a_tilde_already_there_doesnt_stop_a_renumbering(tmp_path, ref_text, cand_text, blocks):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: plain\n  checks: [text]\n  normalise: '^Chapter '\n"
                        "- reason: chain\n  checks: [text]\n  normalise: '\\b(?:45|46|47)\\b(?=\\.\\d)'\n"
                        "  renumber: {45: 46, 46: 47}\n")
    a = {"page.html": page(prose=(ref_text,)), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=a),
                      build(tmp_path / "b", pages={**a, "page.html": page(prose=(cand_text,))}),
                      tmp_path, "--expected", str(expected))
    assert res.returncode == (1 if blocks else 0), report["differences"]
    # The marker never reaches a report: a set-aside number shows as `~`.
    lines = [line for d in report["differences"] for line in d["lines"]]
    assert not any("\x00" in line for line in lines), lines
    if blocks:
        assert any("~4" in line for line in lines), lines


def test_a_second_entry_renumbers_a_number_after_the_firsts_mark(tmp_path):
    # The first entry renumbers only 45; the second must still renumber the
    # 46 that follows 45's mark on the same line, and leave 45's alone.
    loose = "'\\b(?:45|46|47)\\b(?=\\.\\d)'"
    expected = tmp_path / "expected.yml"
    expected.write_text(f"- reason: one\n  checks: [text]\n  normalise: {loose}\n  renumber: {{45: 46}}\n"
                        f"- reason: two\n  checks: [text]\n  normalise: {loose}\n  renumber: {{45: 46, 46: 47}}\n")
    a = {"page.html": page(prose=("(45.1) and (46.2)",)), "other.html": page(figures=0)}
    for cand, blocks in (("(46.1) and (47.2)", False), ("(46.1) and (46.2)", True)):
        out = tmp_path / cand.replace(" ", "")
        res, report = run(build(out / "a", pages=a), build(out / "b", pages={**a, "page.html": page(prose=(cand,))}),
                          out, "--expected", str(expected))
        assert res.returncode == (1 if blocks else 0), (cand, report["differences"])


def test_a_renumber_entry_applies_to_links_too(tmp_path):
    # Every paired check marks the reference's side; links stands in for the
    # ones the text and notebook tests don't reach.
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: r\n  checks: [links]\n  normalise: '(?<=v)\\d(?=\\.html)'\n  renumber: {2: 3}\n")
    # External addresses, so the targets check (a link to a missing file) stays out of it.
    a = {"page.html": page(ext=("https://example.org/v2.html",)), "other.html": page(figures=0)}
    for cand, blocks in (("v3.html", False), ("v2.html", True)):
        out = tmp_path / cand
        res, report = run(build(out / "a", pages=a),
                          build(out / "b", pages={**a, "page.html": page(ext=("https://example.org/" + cand,))}),
                          out, "--expected", str(expected))
        assert res.returncode == (1 if blocks else 0), (cand, report["differences"])
        if blocks:
            assert classes(report) == [("page.html", "links", "defect")]


@pytest.mark.parametrize("bad", ["  renumber: {2: 3}\n", "  normalise: '\\d'\n  renumber: [2, 3]\n",
                                 # not one to one, not numbers
                                 "  normalise: '\\d'\n  renumber: {2: 3, 4: 3}\n", "  normalise: '\\d'\n  renumber: {2: }\n",
                                 "  normalise: '\\d'\n  renumber: {'2': 3}\n", "  normalise: '\\d'\n  renumber: {2: [3]}\n",
                                 "  normalise: '\\d'\n  renumber: {true: 3}\n", "  normalise: '\\d'\n  renumber: {-1: 2}\n",
                                 # a key with no value, not read as no renumbering
                                 "  normalise: '\\d'\n  renumber:\n", "  normalise: '\\d'\n  renumber: null\n",
                                 "  normalise: '\\d'\n  renumber: {}\n"])
def test_a_renumber_entry_needs_its_pattern_and_a_map(tmp_path, bad):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: r\n  checks: [text]\n" + bad)
    res, _ = run(build(tmp_path / "a"), build(tmp_path / "b"), tmp_path, "--expected", str(expected))
    assert res.returncode == 2 and "renumber" in res.stderr


def test_iteration_messages_are_not_warnings(tmp_path):
    a = {"page.html": page(outputs=("Error at iteration 10 is 0.1",)), "other.html": page(figures=0)}
    b = {"page.html": page(outputs=("Error at iteration 11 is 0.01",)), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=a), build(tmp_path / "b", pages=b), tmp_path)
    assert res.returncode == 0
    assert classes(report) == [("page.html", "outputs", "reported")]


def test_a_traceback_in_an_output_is_a_defect(tmp_path):
    b = {"page.html": page(outputs=("Traceback (most recent call last):", "ValueError: bad")),
         "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", pages=b), tmp_path)
    assert res.returncode == 1
    assert ("page.html", "warnings", "defect") in classes(report)


def test_a_page_whose_lecture_moved_since_the_reference_is_lag(tmp_path):
    pages = {"page.html": page(prose=("A paragraph.",)), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", pages=pages), tmp_path, "--lag", "page,unrelated")
    assert res.returncode == 0
    assert classes(report) == [("page.html", "text", "lag")]


@pytest.mark.parametrize("text", ["- checks: [text]\n", "- reason: x\n  checks: [nonsense]\n", "a: mapping\n"])
def test_a_bad_expected_list_is_a_usage_error(tmp_path, text):
    expected = tmp_path / "expected.yml"
    expected.write_text(text)
    res, _ = run(build(tmp_path / "a"), build(tmp_path / "b"), tmp_path, "--expected", str(expected))
    assert res.returncode == 2
    assert "site-compare:" in res.stderr


def test_the_report_is_written_as_markdown_too(tmp_path):
    pages = {"page.html": page(prose=("A paragraph.",)), "other.html": page(figures=0)}
    res, _ = run(build(tmp_path / "a"), build(tmp_path / "b", pages=pages), tmp_path)
    md = (tmp_path / "out" / "report.md").read_text()
    assert "| defect | 1 |" in md and "`page.html` · text" in md


# ── The review's false negatives (QuantEcon/lectures#129), each a defect now ──

def raw_page(main="", toolbar="", head=""):
    return f"<html><head>{head}</head><body><header>{toolbar}</header><main><article>{main}</article></main></body></html>"


def two(tmp_path, a, b, **kw):
    return (build(tmp_path / "a", pages={"page.html": a, "other.html": page(figures=0)}, **kw),
            build(tmp_path / "b", pages={"page.html": b, "other.html": page(figures=0)}, **kw))


@pytest.mark.parametrize("before, after", [
    ("Prices rose in the 1970s.", "Prices rose in the 1980s."),
    ("The sample starts in 1959-02-01.", "The sample starts in 1969-02-01."),
    ("A step of 0.2 s.", "A step of 0.3 s."),
])
def test_dates_decades_and_numbers_in_prose_are_compared(tmp_path, before, after):
    ref, cand = two(tmp_path, raw_page(f"<p>{before}</p>"), raw_page(f"<p>{after}</p>"))
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("page.html", "text", "defect") in classes(report)


def test_indentation_in_a_code_block_is_compared(tmp_path):
    a = raw_page('<div class="highlight"><pre>for i in range(3):\n    x = i\n    ax.text(x)\n</pre></div>')
    b = raw_page('<div class="highlight"><pre>for i in range(3):\n    x = i\nax.text(x)\n</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert res.returncode == 1 and ("page.html", "code", "defect") in classes(report)


def test_indentation_and_dates_in_a_notebook_are_compared(tmp_path):
    a = {"page.ipynb": notebook("for i in range(3):\n    f(i)\n", "start = '1959-02-01'")}
    b = {"page.ipynb": notebook("for i in range(3):\nf(i)\n", "start = '1969-02-01'")}
    res, report = run(build(tmp_path / "a", notebooks=a), build(tmp_path / "b", notebooks=b), tmp_path)
    assert res.returncode == 1
    [d] = [d for d in report["differences"] if d["check"] == "notebooks"]
    assert d["class"] == "defect" and d["count"] == 4


def test_a_kernel_change_in_a_notebook_is_compared(tmp_path):
    nb = json.loads(notebook("x = 1"))
    nb["metadata"]["kernelspec"] = {"name": "julia-1.9", "language": "julia"}
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", notebooks={"page.ipynb": json.dumps(nb)}), tmp_path)
    assert res.returncode == 1 and ("_notebooks/page.ipynb", "notebooks", "defect") in classes(report)


@pytest.mark.parametrize("output", [
    # IPython's SyntaxError: no traceback header, the error split from its colon.
    '<div class="output traceback highlight-ipythontb"><pre><span>  Cell In[3], line 1</span>\n<span class="ne">SyntaxError</span><span>:</span> invalid syntax</pre></div>',
    '<div class="cell_output"><pre>Warning: Maximum number of iterations has been exceeded.</pre></div>',
    '<div class="cell_output"><pre>WARNING:jax._src.xla_bridge:An NVIDIA GPU may be present</pre></div>',
    '<div class="output stderr"><pre>something on stderr</pre></div>',
])
def test_errors_and_warnings_in_any_shape_block(tmp_path, output):
    a = raw_page('<div class="cell_output"><pre>[1. 2.]</pre></div>')
    b = raw_page('<div class="cell_output"><pre>[1. 2.]</pre></div>' + output)
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert res.returncode == 1 and ("page.html", "warnings", "defect") in classes(report), classes(report)


def test_a_figure_file_the_page_names_but_lacks_is_a_defect(tmp_path):
    ref = build(tmp_path / "a")
    cand = build(tmp_path / "b")
    (cand / "_images" / "fig0.png").unlink()
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("page.html", "figures", "defect") in classes(report)


def test_a_lost_link_target_is_a_defect(tmp_path):
    a = raw_page('<a class="reference download internal" href="_downloads/abc/notes.pdf">notes</a>')
    ref, cand = two(tmp_path, a, a)
    (ref / "_downloads" / "abc").mkdir(parents=True)
    (ref / "_downloads" / "abc" / "notes.pdf").write_bytes(b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("page.html", "targets", "defect") in classes(report)


def test_a_redirect_stubs_target_is_compared(tmp_path):
    stub = '<meta http-equiv="refresh" content="0; url=https://intro.quantecon.org/{}.html" />'
    ref, cand = two(tmp_path, raw_page(head=stub.format("ar1_processes")), raw_page(head=stub.format("wrong")))
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("page.html", "redirects", "defect") in classes(report)


def test_the_toolbars_launch_links_are_compared(tmp_path):
    colab = '<a href="https://colab.research.google.com/github/QuantEcon/lecture-dp.notebooks/blob/main/{}.ipynb">Colab</a>'
    ref, cand = two(tmp_path, raw_page(toolbar=colab.format("page")), raw_page(toolbar=colab.format("other")))
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("page.html", "launch-links", "defect") in classes(report)


def sections(pane, menu=None):
    """A page with the theme's right-hand section list (``pane``) and, on
    quantecon-book-theme 0.24.0, the toolbar menu that repeats it."""
    def toc(hrefs):
        return "<ul>" + "".join(f'<li><a class="reference internal nav-link" href="{h}">'
                                f'<span class="math notranslate">x</span></a></li>' for h in hrefs) + "</ul>"
    html = page().replace("<main>", f'<nav class="qe-page__toc-nav">{toc(pane)}</nav><main>')
    if menu is None:
        return html
    return html.replace("</main>", '</main><div class="qe-toolbar"><ul><li class="btn__on-this-page" hidden>'
                        '<button type="button"><i data-feather="list"></i><span>On this page</span></button>'
                        f'<nav class="on-this-page__menu">{toc(menu)}</nav></li></ul></div>')


@pytest.mark.parametrize("menu_in", ["cand", "ref"])
def test_the_toolbar_menu_that_repeats_the_section_list_is_not_read(tmp_path, menu_in):
    # One build on quantecon-book-theme 0.24.0, the other on an older theme:
    # the menu's links and the maths in its titles are the pane's, again.
    without, with_menu = sections(["#a", "#b"]), sections(["#a", "#b"], ["#a", "#b"])
    ref, cand = (without, with_menu) if menu_in == "cand" else (with_menu, without)
    res, report = run(build(tmp_path / "a", pages={"page.html": ref, "other.html": page(figures=0)}),
                      build(tmp_path / "b", pages={"page.html": cand, "other.html": page(figures=0)}), tmp_path)
    assert res.returncode == 0, res.stderr
    assert report["differences"] == []


def test_a_section_link_the_pane_lost_is_a_defect_though_the_menu_has_it(tmp_path):
    ref, cand = sections(["#a", "#b"]), sections(["#a"], ["#a", "#b"])
    res, report = run(build(tmp_path / "a", pages={"page.html": ref, "other.html": page(figures=0)}),
                      build(tmp_path / "b", pages={"page.html": cand, "other.html": page(figures=0)}), tmp_path)
    assert res.returncode == 1
    assert [(d["page"], d["check"], d["lines"]) for d in report["differences"] if d["check"] == "links"] == [
        ("page.html", "links", ["-#b"])]


def test_a_github_link_in_the_prose_is_compared_in_full(tmp_path):
    link = '<a class="reference external" href="https://github.com/{}/blob/main/quantecon/lss.py">lss.py</a>'
    ref, cand = two(tmp_path, raw_page(link.format("QuantEcon/QuantEcon.py")), raw_page(link.format("someone/fork")))
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("page.html", "links", "defect") in classes(report)


def test_an_external_link_difference_is_a_defect(tmp_path):
    res, report = run(*two(tmp_path, page(ext=("https://a.org/",)), page(ext=("https://b.org/",))), tmp_path)
    assert res.returncode == 1 and ("page.html", "links", "defect") in classes(report)


def test_a_structure_difference_is_a_defect(tmp_path):
    a = raw_page('<div class="exercise admonition"><p>Do it.</p></div>')
    b = raw_page('<div class="admonition"><p>Do it.</p></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert res.returncode == 1 and ("page.html", "structure", "defect") in classes(report)


def test_lag_never_covers_a_new_traceback_or_a_lost_file(tmp_path):
    a = raw_page('<p>Old text.</p>')
    b = raw_page('<p>New text.</p><div class="output traceback"><pre>Traceback (most recent call last):\nValueError: x</pre></div>')
    ref, cand = two(tmp_path, a, b, notebooks={"page.ipynb": notebook("x = 1")})
    (cand / "_notebooks" / "page.ipynb").unlink()
    res, report = run(ref, cand, tmp_path, "--lag", "page")
    got = classes(report)
    assert ("page.html", "text", "lag") in got
    assert ("page.html", "warnings", "defect") in got
    assert ("_notebooks/page.ipynb", "inventory", "defect") in got
    assert res.returncode == 1


def test_lag_matches_top_level_pages_and_notebooks_only(tmp_path):
    a = {"page.html": page(), "other.html": page(figures=0), "sub/page.html": page(prose=("Old.",))}
    b = {"page.html": page(), "other.html": page(figures=0), "sub/page.html": page(prose=("New.",))}
    for root, pages in ((tmp_path / "a", a), (tmp_path / "b", b)):
        build(root, pages={k: v for k, v in pages.items() if "/" not in k})
        (root / "sub").mkdir()
        (root / "sub" / "page.html").write_text(pages["sub/page.html"])
    res, report = run(tmp_path / "a", tmp_path / "b", tmp_path, "--lag", "page")
    assert ("sub/page.html", "text", "defect") in classes(report)


def test_a_normalise_entry_applies_only_to_the_checks_it_names(tmp_path):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: anchors\n  checks: [links]\n  normalise: 'id\\d+'\n")
    res, report = run(*two(tmp_path, raw_page("<p>see id12</p>"), raw_page("<p>see id99</p>")), tmp_path,
                      "--expected", str(expected))
    assert res.returncode == 1 and ("page.html", "text", "defect") in classes(report)


SHARED = Path(__file__).resolve().parent.parent.parent / "sites" / "compare-expected.yml"


@pytest.mark.parametrize("ref_href, cand_href, defect", [
    # The pair the shared list expects: the live site's _static/ against _downloads/.
    ("https://python.quantecon.org/_static/lecture_specific/linear_algebra/course_notes.pdf",
     "_downloads/0123456789abcdef0123456789abcdef/course_notes.pdf", False),
    # A different PDF, or none, is still a defect.
    ("https://python.quantecon.org/_static/lecture_specific/linear_algebra/course_notes.pdf",
     "_downloads/0123456789abcdef0123456789abcdef/other_notes.pdf", True),
    ("https://python.quantecon.org/_static/lecture_specific/linear_algebra/course_notes.pdf", None, True),
])
def test_the_shared_lists_pdf_entry_keeps_the_file_name(tmp_path, ref_href, cand_href, defect):
    link = '<a class="reference {}" href="{}">notes</a>'
    a = raw_page(link.format("external", ref_href))
    b = raw_page(link.format("internal", cand_href) if cand_href else "")
    ref, cand = two(tmp_path, a, b)
    if cand_href:
        (cand / cand_href).parent.mkdir(parents=True)
        (cand / cand_href).write_bytes(b"%PDF")
    res, report = run(ref, cand, tmp_path, "--expected", str(SHARED))
    assert (res.returncode == 1) == defect, classes(report)


def test_a_crash_is_not_a_defect(tmp_path):
    ref, cand = build(tmp_path / "a"), build(tmp_path / "b")
    (cand / "objects.inv").write_bytes(b"not an inventory")
    res, _ = run(ref, cand, tmp_path)
    assert res.returncode == 3 and "not a finding" in res.stderr


# ── The delta review's gaps (QuantEcon/lectures#129), each pinned ──

def test_a_different_message_of_the_same_warning_class_blocks(tmp_path):
    a = raw_page('<div class="cell_output"><pre>UserWarning: Out-of-support values were dropped.</pre></div>')
    b = raw_page('<div class="cell_output"><pre>UserWarning: Something else went wrong.</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert res.returncode == 1 and ("page.html", "warnings", "defect") in classes(report), classes(report)


def test_a_warnings_timing_and_date_are_not_a_new_message(tmp_path):
    a = raw_page('<div class="cell_output"><pre>RuntimeWarning: took 1.2 s on 2026-11-30</pre></div>')
    b = raw_page('<div class="cell_output"><pre>RuntimeWarning: took 3.4 s on 2026-12-03</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert not any(d["check"] == "warnings" for d in report["differences"]), classes(report)


def test_a_traceback_header_alone_blocks(tmp_path):
    a = raw_page('<div class="cell_output"><pre>[1. 2.]</pre></div>')
    b = raw_page('<div class="cell_output"><pre>[1. 2.]\nTraceback (most recent call last):\n  File "x.py"</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert res.returncode == 1
    [d] = [d for d in report["differences"] if d["check"] == "warnings"]
    assert d["class"] == "defect" and any("Traceback" in l for l in d["lines"])


def test_a_lost_link_target_on_a_lag_page_still_blocks(tmp_path):
    a = raw_page('<p>Old.</p><a class="reference download internal" href="_downloads/abc/notes.pdf">notes</a>')
    b = raw_page('<p>New.</p><a class="reference download internal" href="_downloads/abc/notes.pdf">notes</a>')
    ref, cand = two(tmp_path, a, b)
    (ref / "_downloads" / "abc").mkdir(parents=True)
    (ref / "_downloads" / "abc" / "notes.pdf").write_bytes(b"%PDF")
    res, report = run(ref, cand, tmp_path, "--lag", "page")
    got = classes(report)
    assert ("page.html", "text", "lag") in got and ("page.html", "targets", "defect") in got
    assert res.returncode == 1


def test_a_kernel_change_alone_in_a_notebook_is_compared(tmp_path):
    nb = json.loads(notebook("x = 1", "print(x)"))
    nb["metadata"]["kernelspec"] = {"name": "julia-1.9", "language": "julia"}
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", notebooks={"page.ipynb": json.dumps(nb)}), tmp_path)
    assert res.returncode == 1
    [d] = report["differences"]
    assert d["check"] == "notebooks" and d["lines"] == ["-[kernelspec]", "+[kernelspec] julia-1.9 julia"]


def test_a_lost_image_outside_images_is_a_lost_target(tmp_path):
    a = raw_page('<p>Text.</p><img src="_static/lecture_specific/page/graph.png">')
    ref, cand = two(tmp_path, a, a)
    (ref / "_static" / "lecture_specific" / "page").mkdir(parents=True)
    (ref / "_static" / "lecture_specific" / "page" / "graph.png").write_bytes(PNG)
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1
    [d] = [d for d in report["differences"] if d["check"] == "targets"]
    assert d["lines"] == ["+broken: _static/lecture_specific/page/graph.png"]


def test_a_root_absolute_link_is_resolved_in_the_build(tmp_path):
    a = raw_page(toolbar='<a href="/_notebooks/page.ipynb">ipynb</a>',
                 main='<a class="reference download internal" href="/_downloads/abc/notes.pdf">notes</a>')
    ref, cand = two(tmp_path, a, a)
    (ref / "_downloads" / "abc").mkdir(parents=True)
    (ref / "_downloads" / "abc" / "notes.pdf").write_bytes(b"%PDF")
    res, report = run(ref, cand, tmp_path)
    # The notebook the toolbar names is in both builds; the PDF only in the reference.
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [["+broken: _downloads/abc/notes.pdf"]]
    assert res.returncode == 1


def test_a_file_a_notebook_names_at_the_sites_own_address_must_be_in_the_candidate(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    url = "https://python.quantecon.org/_static/lecture_specific/page/graph.png"
    nbs = {"page.ipynb": notebook(f"![graph]({url})", "print(1)")}
    ref, cand = two(tmp_path, raw_page(head=canon), raw_page(head=canon), notebooks=nbs)
    for root in (ref, cand):
        (root / "_static" / "lecture_specific" / "page").mkdir(parents=True)
        (root / "_static" / "lecture_specific" / "page" / "graph.png").write_bytes(PNG)
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 0 and report["differences"] == []
    (cand / "_static" / "lecture_specific" / "page" / "graph.png").unlink()
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1
    assert classes(report) == [("_notebooks/page.ipynb", "targets", "defect")]


def test_a_link_to_another_site_is_not_resolved_in_this_build(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    link = '<a class="reference external" href="https://intro.quantecon.org/_static/x.pdf">x</a>'
    ref, cand = two(tmp_path, raw_page(link, head=canon), raw_page(link, head=canon))
    # A file at the same path in this site's reference alone: another site's
    # address must not be read as this build's file.
    (ref / "_static").mkdir()
    (ref / "_static" / "x.pdf").write_bytes(b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 0 and report["differences"] == []


def test_a_redirect_stubs_script_target_is_compared(tmp_path):
    stub = ('<meta http-equiv="refresh" content="0; url=https://intro.quantecon.org/ar1.html" />'
            '<script>var target = "https://intro.quantecon.org/{}.html"; window.location.replace(target);</script>')
    ref, cand = two(tmp_path, raw_page(head=stub.format("ar1")), raw_page(head=stub.format("wrong")))
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("page.html", "redirects", "defect") in classes(report)


@pytest.mark.parametrize("cand_href", [
    "https://github.com/QuantEcon/lectures/commits/main/page.md",  # lectures/ dropped
    None,  # no history link at all
])
def test_the_headers_history_link_is_compared_by_path(tmp_path, cand_href):
    hist = '<a href="{}">history</a>'
    a = raw_page(toolbar=hist.format("https://github.com/QuantEcon/lecture-python.myst/commits/main/lectures/page.md"))
    b = raw_page(toolbar=hist.format(cand_href) if cand_href else "")
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert res.returncode == 1 and ("page.html", "source-link", "defect") in classes(report)


def test_the_history_links_repository_is_set_aside(tmp_path):
    hist = '<a href="https://github.com/QuantEcon/{}/commits/main/lectures/page.md">history</a>'
    res, report = run(*two(tmp_path, raw_page(toolbar=hist.format("lecture-python.myst")),
                           raw_page(toolbar=hist.format("lectures"))), tmp_path)
    assert res.returncode == 0 and report["differences"] == []


def test_a_new_code_block_does_not_count_against_the_blocks_after_it(tmp_path):
    blocks = lambda *bs: raw_page("".join(f'<div class="highlight"><pre>{b}</pre></div>' for b in bs))
    res, report = run(*two(tmp_path, blocks("x = 1", "y = 2", "z = 3"), blocks("w = 0", "x = 1", "y = 2", "z = 3")),
                      tmp_path)
    [d] = report["differences"]
    assert d["check"] == "code" and d["count"] == 2, d["lines"]


# ── The second delta review (QuantEcon/lectures#129): a site under a path ──

DP_CANON = '<link rel="canonical" href="https://quantecon.github.io/lecture-dp/page.html" />'


def add_file(root, rel, data=PNG):
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)


def test_a_site_served_under_a_path_finds_a_lost_notebook_figure(tmp_path):
    url = "https://quantecon.github.io/lecture-dp/_static/page/graph.png"
    nbs = {"page.ipynb": notebook(f"![graph]({url})")}
    ref, cand = two(tmp_path, raw_page(head=DP_CANON), raw_page(head=DP_CANON), notebooks=nbs)
    add_file(ref, "_static/page/graph.png")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1
    [d] = report["differences"]
    assert (d["check"], d["lines"]) == ("targets", ["+broken: _static/page/graph.png"])


def test_a_site_served_under_a_path_lets_a_figure_move_with_the_pools_layout(tmp_path):
    base = "https://quantecon.github.io/lecture-dp/_static/"
    ref, cand = two(tmp_path, raw_page(head=DP_CANON), raw_page(head=DP_CANON),
                    notebooks={"page.ipynb": notebook(f"![graph]({base}lecture_specific/page/graph.png)")})
    (cand / "_notebooks" / "page.ipynb").write_text(notebook(f"![graph]({base}page/graph.png)"), encoding="utf-8")
    add_file(ref, "_static/lecture_specific/page/graph.png")
    add_file(cand, "_static/page/graph.png")
    res, report = run(ref, cand, tmp_path, "--expected", str(SHARED))
    assert res.returncode == 0, classes(report)
    assert not any(d["check"] == "targets" for d in report["differences"])


def test_a_self_site_link_on_a_page_in_a_folder_resolves_from_the_site_root(tmp_path):
    for root in (tmp_path / "a", tmp_path / "b"):
        build(root)
        canon = '<link rel="canonical" href="https://python.quantecon.org/sub/page.html" />'
        link = '<a class="reference external" href="https://python.quantecon.org/_static/notes.pdf">notes</a>'
        add_file(root, "sub/page.html", raw_page(link, head=canon).encode())
    add_file(tmp_path / "a", "_static/notes.pdf", b"%PDF")
    res, report = run(tmp_path / "a", tmp_path / "b", tmp_path)
    assert res.returncode == 1
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [["+broken: _static/notes.pdf"]]


def test_a_self_site_link_in_a_page_is_resolved_http_or_https(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    for scheme in ("https", "http"):
        link = f'<a class="reference external" href="{scheme}://python.quantecon.org/_static/notes.pdf">notes</a>'
        ref, cand = two(tmp_path / scheme, raw_page(link, head=canon), raw_page(link, head=canon))
        add_file(ref, "_static/notes.pdf", b"%PDF")
        res, report = run(ref, cand, tmp_path / scheme)
        assert res.returncode == 1, scheme
        assert ("page.html", "targets", "defect") in classes(report), scheme


def test_without_a_canonical_in_the_candidate_the_references_is_used_and_the_loss_shows(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    url = "https://python.quantecon.org/_static/lecture_specific/page/graph.png"
    nbs = {"page.ipynb": notebook(f"![graph]({url})")}
    ref, cand = two(tmp_path, raw_page(head=canon), raw_page(), notebooks=nbs)
    add_file(ref, "_static/lecture_specific/page/graph.png")
    res, report = run(ref, cand, tmp_path)
    got = classes(report)
    assert ("_notebooks/page.ipynb", "targets", "defect") in got
    [c] = [d for d in report["differences"] if d["check"] == "canonical"]
    assert c["lines"] == ["-https://python.quantecon.org/page.html"] and c["class"] == "defect"
    assert res.returncode == 1


def test_a_url_broken_in_both_notebooks_is_no_difference(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    nbs = {"page.ipynb": notebook("see https://python.quantecon.org/.html")}
    res, report = run(*two(tmp_path, raw_page(head=canon), raw_page(head=canon), notebooks=nbs), tmp_path)
    assert res.returncode == 0 and report["differences"] == []


def test_a_notebook_url_inside_an_html_attribute_is_checked(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    url = "https://python.quantecon.org/_static/lecture_specific/page/graph.png"
    nbs = {"page.ipynb": notebook(f'<img src="{url}" width="60%">')}
    ref, cand = two(tmp_path, raw_page(head=canon), raw_page(head=canon), notebooks=nbs)
    add_file(ref, "_static/lecture_specific/page/graph.png")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1
    assert classes(report) == [("_notebooks/page.ipynb", "targets", "defect")]


@pytest.mark.parametrize("before, after", [
    ("RuntimeWarning: overflow in object at 0x7f3a2b1c9d40", "RuntimeWarning: overflow in object at 0x7f00aa11bb22"),
    ("LinAlgWarning: Ill-conditioned matrix (rcond=1.17e-17)", "LinAlgWarning: Ill-conditioned matrix (rcond=2.3e-18)"),
    ("Warning: stopped at 500 iterations with error 1.2e-05", "Warning: stopped at 512 iterations with error 9.8e-06"),
    ("UserWarning: cache written to /tmp/tmpab12cd/x.npz at 10:41:07", "UserWarning: cache written to /tmp/tmpzz99yy/x.npz at 11:02:59"),
    # A value that ends a sentence, or carries a unit.
    ("UserWarning: Failed to converge, error = 3.2e-05.", "UserWarning: Failed to converge, error = 3.2e-06."),
    ("OptimizeWarning: maxfev = 600.", "OptimizeWarning: maxfev = 601."),
    ("ResourceWarning: allocation of 512MB exceeds 10% of free memory", "ResourceWarning: allocation of 1024MB exceeds 10% of free memory"),
    ("UserWarning: finished at 12:34:56.", "UserWarning: finished at 12:34:57."),
    ("UserWarning: took -3.5 units at 45% load", "UserWarning: took -3.4 units at 46% load"),
])
def test_a_warnings_values_addresses_and_paths_are_not_a_new_message(tmp_path, before, after):
    a = raw_page(f'<div class="cell_output"><pre>{before}</pre></div>')
    b = raw_page(f'<div class="cell_output"><pre>{after}</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert not any(d["check"] == "warnings" for d in report["differences"]), classes(report)


def test_a_script_that_does_not_redirect_has_no_redirect_target(tmp_path):
    plotly = '<script>function f(e){e.target="_blank";return e}</script>'
    res, report = run(*two(tmp_path, raw_page("<p>x</p>"), raw_page("<p>x</p>" + plotly)), tmp_path)
    assert not any(d["check"] == "redirects" for d in report["differences"]), classes(report)


def test_without_pyyaml_the_tool_fails_and_reports_no_finding(tmp_path):
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "yaml.py").write_text("raise ImportError('no pyyaml here')\n")
    res = subprocess.run([sys.executable, str(TOOL), str(build(tmp_path / "a")), str(build(tmp_path / "b")),
                          "--site", "dp", "--out", str(tmp_path / "out")],
                         capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(fake)})
    assert res.returncode == 3 and "pyyaml" in res.stderr


# ── The third delta review's nits (QuantEcon/lectures#129), each pinned ──

def test_a_root_absolute_link_on_a_site_under_a_path_resolves_under_it(tmp_path):
    link = '<a class="reference download internal" href="/lecture-dp/_downloads/abc/notes.pdf">notes</a>'
    ref, cand = two(tmp_path, raw_page(link, head=DP_CANON), raw_page(link, head=DP_CANON))
    add_file(ref, "_downloads/abc/notes.pdf", b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [["+broken: _downloads/abc/notes.pdf"]]


def test_a_root_absolute_link_outside_a_site_under_a_path_names_no_file_of_it(tmp_path):
    link = '<a class="reference internal" href="/_downloads/abc/notes.pdf">notes</a>'
    ref, cand = two(tmp_path, raw_page(link, head=DP_CANON), raw_page(link, head=DP_CANON))
    add_file(ref, "_downloads/abc/notes.pdf", b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert not any(d["check"] == "targets" for d in report["differences"]), classes(report)


def test_another_site_on_the_same_host_is_not_this_build(tmp_path):
    # quantecon.github.io serves dp, the test double and others, each under
    # its own path. Neither address is under /lecture-dp/; the first is as long
    # as it, the second at the host's root, so reading either as this build's
    # would name the reference's _static/page/graph.png.
    urls = ("https://quantecon.github.io/lecture-xx/_static/page/graph.png",
            "https://quantecon.github.io/_static/page/graph.png")
    nbs = {"page.ipynb": notebook(*(f"![graph]({u})" for u in urls))}
    ref, cand = two(tmp_path, raw_page(head=DP_CANON), raw_page(head=DP_CANON), notebooks=nbs)
    add_file(ref, "_static/page/graph.png")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 0 and report["differences"] == [], classes(report)


def test_a_pages_targets_use_the_references_canonical_when_the_candidate_has_none(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    link = '<a class="reference external" href="https://python.quantecon.org/_static/notes.pdf">notes</a>'
    ref, cand = two(tmp_path, raw_page(link, head=canon), raw_page(link))
    add_file(ref, "_static/notes.pdf", b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [["+broken: _static/notes.pdf"]]


@pytest.mark.parametrize("href", [
    "https://PYTHON.QuanteCon.org/_static/notes.pdf",
    "https://python.quantecon.org:443/_static/notes.pdf",
    "//python.quantecon.org/_static/notes.pdf",
    "https://python.quantecon.org//_static/notes.pdf",
])
def test_the_sites_own_address_in_any_spelling(tmp_path, href):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    link = f'<a class="reference external" href="{href}">notes</a>'
    ref, cand = two(tmp_path, raw_page(link, head=canon), raw_page(link, head=canon))
    add_file(ref, "_static/notes.pdf", b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [["+broken: _static/notes.pdf"]]


@pytest.mark.parametrize("canonical", ["ftp://python.quantecon.org/page.html", "https://python.quantecon.org/xpage.html"])
def test_a_canonical_that_does_not_name_the_page_gives_no_wrong_address(tmp_path, canonical):
    # ftp is no site address; xpage.html is not page.html, so the site is at its folder.
    canon = f'<link rel="canonical" href="{canonical}" />'
    link = '<a class="reference external" href="https://python.quantecon.org/_static/notes.pdf">notes</a>'
    ref, cand = two(tmp_path, raw_page(link, head=canon), raw_page(link, head=canon))
    add_file(ref, "_static/notes.pdf", b"%PDF")
    res, report = run(ref, cand, tmp_path)
    got = [d["lines"] for d in report["differences"] if d["check"] == "targets"]
    assert got == ([] if canonical.startswith("ftp") else [["+broken: _static/notes.pdf"]])


@pytest.mark.parametrize("href, target", [("/", "index.html"), ("/sub/", "sub/index.html"), ("sub/", "sub/index.html")])
def test_a_folder_link_names_its_index_page(tmp_path, href, target):
    link = f'<a class="reference internal" href="{href}">home</a>'
    ref, cand = two(tmp_path, raw_page(link), raw_page(link))
    add_file(ref, target, b"<html></html>")
    res, report = run(ref, cand, tmp_path)
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [[f"+broken: {target}"]]


def test_a_directory_style_canonical_gives_the_sites_address(tmp_path):
    for root in (tmp_path / "a", tmp_path / "b"):
        build(root)
        canon = '<link rel="canonical" href="https://quantecon.github.io/lecture-dp/sub/" />'
        link = '<a class="reference external" href="https://quantecon.github.io/lecture-dp/_static/notes.pdf">n</a>'
        add_file(root, "sub/index.html", raw_page(link, head=canon).encode())
    add_file(tmp_path / "a", "_static/notes.pdf", b"%PDF")
    res, report = run(tmp_path / "a", tmp_path / "b", tmp_path)
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [["+broken: _static/notes.pdf"]]


def test_plotlys_bundle_is_not_a_redirect_script(tmp_path):
    # Like plotly.min.js: a `target="_blank"` and reads of location.href, no redirect.
    bundle = '<script>function f(t){t.target="_blank";var u=window.location.href;return u}</script>'
    res, report = run(*two(tmp_path, raw_page("<p>x</p>"), raw_page("<p>x</p>" + bundle)), tmp_path)
    assert not any(d["check"] == "redirects" for d in report["differences"]), classes(report)


@pytest.mark.parametrize("before, after", [
    ("UserWarning: casting float64 to float32", "UserWarning: casting float32 to float16"),
    ("RuntimeWarning: divide by zero encountered in log10", "RuntimeWarning: divide by zero encountered in log2"),
    ("ImportWarning: 'h5py' is slow", "ImportWarning: 'h6py' is slow"),
    # A version is kept whole.
    ("DeprecationWarning: removed in 1.2.3", "DeprecationWarning: removed in 1.9.3"),
    ("DeprecationWarning: removed in 1.10.0", "DeprecationWarning: removed in 1.20.0"),
    ("UserWarning: numpy 1.26.4 found", "UserWarning: numpy 2.16.4 found"),
    ("UserWarning: Expected 2D array, got 1D array", "UserWarning: Expected 2D array, got 3D array"),
    ("UnicodeWarning: 'utf-8' codec", "UnicodeWarning: 'utf-16' codec"),
    ("UserWarning: needs a 64bit build", "UserWarning: needs a 32bit build"),
])
def test_digits_inside_a_name_in_a_warning_are_part_of_its_message(tmp_path, before, after):
    a = raw_page(f'<div class="cell_output"><pre>{before}</pre></div>')
    b = raw_page(f'<div class="cell_output"><pre>{after}</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert res.returncode == 1 and ("page.html", "warnings", "defect") in classes(report), classes(report)


def test_a_canonical_change_on_a_lag_page_is_never_lag(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/{}.html" />'
    ref, cand = two(tmp_path, raw_page("<p>Old.</p>", head=canon.format("page")),
                    raw_page("<p>New.</p>", head=canon.format("elsewhere")))
    res, report = run(ref, cand, tmp_path, "--lag", "page")
    got = classes(report)
    assert ("page.html", "text", "lag") in got and ("page.html", "canonical", "defect") in got


def test_a_normalise_entry_can_set_a_canonical_aside(tmp_path):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: the staging copy's address\n  checks: [canonical]\n  normalise: '^https://[^/]+/'\n")
    canon = '<link rel="canonical" href="https://{}/page.html" />'
    ref, cand = two(tmp_path, raw_page("<p>x</p>", head=canon.format("python.quantecon.org")),
                    raw_page("<p>x</p>", head=canon.format("staging.example.org")))
    res, report = run(ref, cand, tmp_path, "--expected", str(expected))
    assert res.returncode == 0 and report["differences"] == [], classes(report)
    assert report["normalised"][0]["pages"] == 1


def test_a_changed_canonical_is_reported_once_under_canonical_alone(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/{}.html" />'
    res, report = run(*two(tmp_path, raw_page("<p>x</p>", head=canon.format("page")),
                           raw_page("<p>x</p>", head=canon.format("other"))), tmp_path)
    assert classes(report) == [("page.html", "canonical", "defect")]


def test_a_double_slash_under_a_sites_path_resolves_in_the_build(tmp_path):
    link = '<a class="reference download internal" href="/lecture-dp//_downloads/abc/notes.pdf">notes</a>'
    ref, cand = two(tmp_path, raw_page(link, head=DP_CANON), raw_page(link, head=DP_CANON))
    add_file(ref, "_downloads/abc/notes.pdf", b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert [d["lines"] for d in report["differences"] if d["check"] == "targets"] == [["+broken: _downloads/abc/notes.pdf"]]


@pytest.mark.parametrize("redirect", ["window.location = target;", "window.location.href = target;",
                                      "window.location.replace(target);", "location.assign(target);"])
def test_a_redirect_stubs_script_target_in_any_form_is_compared(tmp_path, redirect):
    stub = '<script>var target = "https://intro.quantecon.org/{}.html"; ' + redirect + '</script>'
    ref, cand = two(tmp_path, raw_page(head=stub.format("ar1")), raw_page(head=stub.format("wrong")))
    res, report = run(ref, cand, tmp_path)
    assert ("page.html", "redirects", "defect") in classes(report), classes(report)


def test_a_root_absolute_figure_under_a_sites_path_is_found(tmp_path):
    img = '<img src="/lecture-dp/_images/fig0.png">'
    res, report = run(*two(tmp_path, raw_page(img, head=DP_CANON), raw_page(img, head=DP_CANON)), tmp_path)
    assert not any(d["check"] == "figures" for d in report["differences"]), classes(report)


def test_a_port_is_a_default_only_for_its_own_scheme(tmp_path):
    # :443 is https's default, not http's: http://host:443/ is another address.
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    link = '<a class="reference external" href="http://python.quantecon.org:443/_static/notes.pdf">notes</a>'
    ref, cand = two(tmp_path, raw_page(link, head=canon), raw_page(link, head=canon))
    add_file(ref, "_static/notes.pdf", b"%PDF")
    res, report = run(ref, cand, tmp_path)
    assert not any(d["check"] == "targets" for d in report["differences"]), classes(report)


def test_a_figure_at_an_absolute_address_missing_from_both_builds_is_no_difference(tmp_path):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    img = '<img src="https://python.quantecon.org/_images/remote.png">'
    res, report = run(*two(tmp_path, raw_page(img, head=canon), raw_page(img, head=canon)), tmp_path)
    assert res.returncode == 0 and report["differences"] == [], classes(report)


@pytest.mark.parametrize("cand, defect", [("_static/x/notes.pdf", False), ("_static/x/other.pdf", True)])
def test_the_shared_lists_layout_entry_covers_launch_links(tmp_path, cand, defect):
    link = '<a href="{}">PDF</a>'
    ref, cand = two(tmp_path, raw_page(toolbar=link.format("_static/lecture_specific/x/notes.pdf")),
                    raw_page(toolbar=link.format(cand)))
    res, report = run(ref, cand, tmp_path, "--expected", str(SHARED))
    assert any(d["check"] == "launch-links" and d["class"] == "defect" for d in report["differences"]) == defect


@pytest.mark.parametrize("name, cls", [("intro.html", "expected"), ("page.html", "defect")])
def test_the_shared_lists_site_pages_entry_covers_only_those_pages(tmp_path, name, cls):
    hist = '<a href="https://github.com/QuantEcon/lecture-python.myst/commits/main/lectures/x.md">history</a>'
    root_a, root_b = build(tmp_path / "a"), build(tmp_path / "b")
    (root_a / name).write_text(raw_page(toolbar=hist))
    (root_b / name).write_text(raw_page())
    res, report = run(root_a, root_b, tmp_path, "--expected", str(SHARED))
    assert (name, "source-link", cls) in classes(report), classes(report)


@pytest.mark.parametrize("cand_path, present, defect", [
    ("_static/_shared/x/fig.png", True, False),   # the pool's shared folder
    ("_static/_shared/y/fig.png", True, True),    # another folder under it
    ("_static/_shared/x/other.png", True, True),  # another file
    ("_static/_shared/x/fig.png", False, True),   # a file the candidate lacks (targets)
])
def test_the_shared_lists_layout_entry_covers_the_shared_folder(tmp_path, cand_path, present, defect):
    canon = '<link rel="canonical" href="https://python.quantecon.org/page.html" />'
    site = "https://python.quantecon.org/"
    ref, cand = two(tmp_path, raw_page(head=canon), raw_page(head=canon),
                    notebooks={"page.ipynb": notebook(f"![fig]({site}_static/lecture_specific/x/fig.png)")})
    (cand / "_notebooks" / "page.ipynb").write_text(notebook(f"![fig]({site}{cand_path})"), encoding="utf-8")
    add_file(ref, "_static/lecture_specific/x/fig.png")
    if present:
        add_file(cand, cand_path)
    res, report = run(ref, cand, tmp_path, "--expected", str(SHARED))
    assert (res.returncode == 1) == defect, classes(report)


# --- The sites' own lists (sites/<key>/compare-expected.yml) ---------------

SITES = SHARED.parent


def site_list(key):
    return ("--expected", str(SHARED), "--expected", str(SITES / key / "compare-expected.yml"))


def defects(report):
    return sorted((d["page"], d["check"]) for d in report["differences"] if d["class"] == "defect")


@pytest.mark.parametrize("path", sorted(SITES.glob("*/compare-expected.yml")), ids=lambda p: p.parent.name)
def test_every_sites_list_loads_and_expects_nothing_of_two_identical_builds(tmp_path, path):
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b"), tmp_path,
                      "--expected", str(SHARED), "--expected", str(path))
    assert res.returncode == 0 and report["differences"] == [], res.stderr


def test_programmings_list_expects_the_gpu_include_page_and_nothing_else_lost(tmp_path):
    def inv(names):
        head = b"# Sphinx inventory version 2\n# Project: x\n# Version: \n# The remainder of this file is compressed using zlib.\n"
        return head + zlib.compress("".join(f"{n} std:doc -1 {n}.html {n}\n" for n in names).encode())
    ref, cand = build(tmp_path / "a"), build(tmp_path / "b")
    for name in ("_admonition/gpu.html", "_admonition/cpu.html"):
        add_file(ref, name, page().encode())
    (ref / "objects.inv").write_bytes(inv(["page", "other", "_admonition/gpu"]))
    (cand / "objects.inv").write_bytes(inv(["page"]))
    res, report = run(ref, cand, tmp_path, *site_list("programming"))
    assert ("_admonition/gpu.html", "inventory", "expected") in classes(report)
    assert [d["lines"] for d in report["differences"] if d["class"] == "expected" and d["check"] == "labels"] == [
        ["-std:doc _admonition/gpu"]]
    # Another page, or another label, lost still blocks.
    assert defects(report) == [("_admonition/cpu.html", "inventory"), ("objects.inv", "labels")], classes(report)
    assert res.returncode == 1


@pytest.mark.parametrize("cand_line, defect", [
    ('plt.savefig("_static/long_run_growth/tooze_ch1_graph.png", dpi=300,', False),
    ('plt.savefig("_static/long_run_growth/other_graph.png", dpi=300,', True),
    ('plt.savefig("_static/long_run_growth/tooze_ch1_graph.png", dpi=150,', True),
])
def test_intros_list_sets_aside_only_the_folder_of_long_run_growths_savefig(tmp_path, cand_line, defect):
    ref_line = 'plt.savefig("./_static/lecture_specific/long_run_growth/tooze_ch1_graph.png", dpi=300,'

    def make(root, line):
        return build(root, pages={"long_run_growth.html": raw_page(f"<pre>{line}</pre>"), "other.html": page(figures=0)},
                     notebooks={"long_run_growth.ipynb": notebook(line)})
    res, report = run(make(tmp_path / "a", ref_line), make(tmp_path / "b", cand_line), tmp_path, *site_list("intro"))
    want = [("_notebooks/long_run_growth.ipynb", "notebooks"), ("long_run_growth.html", "code")] if defect else []
    assert defects(report) == want, classes(report)


@pytest.mark.parametrize("slug, name, defect", [
    ("long_run_growth", "tooze_ch1_graph.png", False),
    ("long_run_growth", "other_graph.png", True),
    ("other_lecture", "tooze_ch1_graph.png", True),
])
def test_intros_list_sets_aside_only_long_run_growths_saved_figure(tmp_path, slug, name, defect):
    html = raw_page(f'<figure><img src="_images/{name}"></figure>')

    def make(root, data):
        add_file(build(root, pages={f"{slug}.html": html, "other.html": page(figures=0)}), f"_images/{name}", data)
        return root
    res, report = run(make(tmp_path / "a", PNG), make(tmp_path / "b", PNG + b"x"), tmp_path, *site_list("intro"))
    assert defects(report) == ([(f"{slug}.html", "static-figures")] if defect else []), classes(report)
    assert res.returncode == int(defect)


STDERR = ('<div class="cell_output"><div class="output stderr"><pre>`polytope` failed to import `cvxopt.glpk`. '
          'will use `scipy.optimize.linprog`</pre></div></div>')


@pytest.mark.parametrize("extra, want", [
    ("", []),
    ('<div class="cell_output"><pre>UserWarning: something new</pre></div>', [("chang_credible.html", "warnings")]),
])
def test_advanceds_list_expects_chang_credibles_lost_notice_but_not_a_new_warning(tmp_path, extra, want):
    outputs = "".join('<div class="cell_output"><pre>[1. 2.]</pre></div>' for _ in range(5))
    ref = build(tmp_path / "a", pages={"chang_credible.html": raw_page(outputs + STDERR), "other.html": page(figures=0)})
    cand = build(tmp_path / "b", pages={"chang_credible.html": raw_page(outputs + extra), "other.html": page(figures=0)})
    res, report = run(ref, cand, tmp_path, *site_list("advanced"))
    assert defects(report) == want, classes(report)
    assert ("chang_credible.html", "warnings", "expected") in classes(report)


@pytest.mark.parametrize("n_outputs, notice, want", [
    # The notice lost and one more output: a second block lost still blocks.
    (4, False, [("chang_credible.html", "structure")]),
    # The notice kept and a text output lost: one block lost is expected on
    # this page, as the entry's reason says (the two lines can't be required
    # together). Pinned so the behaviour stays visible.
    (4, True, []),
])
def test_advanceds_list_takes_one_block_lost_on_chang_credible_and_no_more(tmp_path, n_outputs, notice, want):
    def outputs(n):
        return "".join('<div class="cell_output"><pre>[1. 2.]</pre></div>' for _ in range(n))
    ref = build(tmp_path / "a", pages={"chang_credible.html": raw_page(outputs(5) + STDERR), "other.html": page(figures=0)})
    cand = build(tmp_path / "b", pages={"chang_credible.html": raw_page(outputs(n_outputs) + (STDERR if notice else "")),
                                        "other.html": page(figures=0)})
    res, report = run(ref, cand, tmp_path, *site_list("advanced"))
    assert defects(report) == want, classes(report)


LRG = "_pdf/quantecon-python-intro.pdf#long_run_growth"
TOOZE = "pltsavefigstaticlecturespecificlongrungrowthtoozechgraphpngdpi"


@pytest.mark.parametrize("page_, ref, cand, same", [
    (LRG, TOOZE, "pltsavefigstaticlongrungrowthtoozechgraphpngdpi", True),
    # Another file name still differs.
    (LRG, TOOZE, "pltsavefigstaticlongrungrowthothergraphpngdpi", False),
    # Another file's folder, moved the same way, is not set aside: only the one file's.
    (LRG, "pltsavefigstaticlecturespecificlongrungrowthothergraphpngdpi",
     "pltsavefigstaticlongrungrowthothergraphpngdpi", False),
    # Another lecture's section is not touched.
    ("_pdf/quantecon-python-intro.pdf#lp_intro", TOOZE, "pltsavefigstaticlongrungrowthtoozechgraphpngdpi", False),
])
def test_intros_list_sets_aside_only_the_folder_in_long_run_growths_pdf_section(page_, ref, cand, same):
    sc = load_tool()
    entries = [e for e in sc.load_expected([SHARED, SITES / "intro" / "compare-expected.yml"]) if e.normalise is not None]

    def n(text, ref):
        for e in entries:
            if e.applies(page_, "pdf"):
                text = e.normalise.sub(e.replacement(ref), text)
        return text
    assert (n(ref, True) == n(cand, False)) is same


@pytest.mark.parametrize("slug, file, cand_file, defect", [
    ("arma", "time_series_book.pdf", "time_series_book.pdf", False),
    ("stationary_densities", "ECTA6180.pdf", "ECTA6180.pdf", False),
    ("arma", "time_series_book.pdf", "other.pdf", True),
])
def test_advanceds_list_lets_a_lectures_own_pdf_link_become_relative(tmp_path, slug, file, cand_file, defect):
    link = '<a href={} download>this paper</a>'
    ref = build(tmp_path / "a", pages={f"{slug}.html": raw_page(link.format(f"/_static/lecture_specific/{slug}/{file}")),
                                       "other.html": page(figures=0)})
    cand = build(tmp_path / "b", pages={f"{slug}.html": raw_page(link.format(f"_static/{slug}/{cand_file}")),
                                        "other.html": page(figures=0)})
    add_file(ref, f"_static/lecture_specific/{slug}/{file}", b"%PDF")
    add_file(cand, f"_static/{slug}/{cand_file}", b"%PDF")
    res, report = run(ref, cand, tmp_path, *site_list("advanced"))
    assert defects(report) == ([(f"{slug}.html", "launch-links")] if defect else []), classes(report)


@pytest.mark.parametrize("cand_url, defect", [
    ("https://python-advanced.quantecon.org/_static/entropy/MyGraph5.png", False),
    ("https://python-advanced.quantecon.org/_static/entropy/Other.png", True),
    ("https://python-advanced.quantecon.org/_static/other/MyGraph5.png", True),
])
def test_advanceds_list_lets_entropys_figures_take_the_sites_address(tmp_path, cand_url, defect):
    ref = build(tmp_path / "a", notebooks={"entropy.ipynb": notebook("![MyGraph5.png](MyGraph5.png)")})
    cand = build(tmp_path / "b", notebooks={"entropy.ipynb": notebook(f"![{cand_url}]({cand_url})")})
    res, report = run(ref, cand, tmp_path, *site_list("advanced"))
    assert defects(report) == ([("_notebooks/entropy.ipynb", "notebooks")] if defect else []), classes(report)


def test_advanceds_list_takes_only_the_warnings_fragments_in_armas_pdf_section():
    sc = load_tool()
    entries = sc.load_expected([SHARED, SITES / "advanced" / "compare-expected.yml"])
    lines = ["-imaginarypartimaginarypartimaginarypart", "+part", "-Thelostsentenceabouttheimaginarypart"]
    got = [(d["class"], d["lines"]) for d in sc.classify(
        [{"page": "_pdf/quantecon-python-advanced.pdf#arma", "check": "pdf", "lines": lines}], entries, set())]
    assert got == [("expected", lines[:2]), ("defect", lines[2:])]
    # On another lecture's section the same fragments still block.
    got = sc.classify([{"page": "_pdf/quantecon-python-advanced.pdf#estspec", "check": "pdf", "lines": lines[:2]}],
                      entries, set())
    assert [d["class"] for d in got] == ["defect"]


def test_advanceds_list_takes_only_the_warnings_fragment_in_discrete_dps_pdf_section():
    sc = load_tool()
    entries = sc.load_expected([SHARED, SITES / "advanced" / "compare-expected.yml"])
    lines = ["+point", "-Thelostsentenceaboutthefixedpoint", "+points"]
    got = [(d["class"], d["lines"]) for d in sc.classify(
        [{"page": "_pdf/quantecon-python-advanced.pdf#discrete_dp", "check": "pdf", "lines": lines}], entries, set())]
    assert got == [("expected", lines[:1]), ("defect", lines[1:])]
    # On another lecture's section the same fragment still blocks.
    got = sc.classify([{"page": "_pdf/quantecon-python-advanced.pdf#estspec", "check": "pdf", "lines": lines[:1]}],
                      entries, set())
    assert [d["class"] for d in got] == ["defect"]


@pytest.mark.parametrize("cand_path, defect", [
    ("_static/schelling_python/fig/columbus.webp", False),
    ("_static/schelling_python/fig/other.webp", True),
    ("_static/other/fig/columbus.webp", True),
])
def test_jaxs_list_lets_schellings_maps_move_into_the_lectures_folder(tmp_path, cand_path, defect):
    site = "https://jax.quantecon.org/"
    ref = build(tmp_path / "a", notebooks={"schelling_python.ipynb": notebook(f"![map]({site}_static/fig/columbus.webp)")})
    cand = build(tmp_path / "b", notebooks={"schelling_python.ipynb": notebook(f"![map]({site}{cand_path})")})
    res, report = run(ref, cand, tmp_path, *site_list("jax"))
    assert defects(report) == ([("_notebooks/schelling_python.ipynb", "notebooks")] if defect else []), classes(report)


# --- The PDF book (pdf) ---------------------------------------------------

def make_pdf(path, pages, outline=(), title="Book"):
    """A small PDF book: each page a list of text lines (Helvetica), an
    outline of (title, page index) or (title, page index, children)."""
    objs, n = {}, len(pages)
    page_ids = [6 + 2 * i for i in range(n)]
    content_ids = [7 + 2 * i for i in range(n)]
    nxt = [6 + 2 * n]

    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    for i, lines in enumerate(pages):
        stream = "BT /F1 11 Tf 14 TL 72 760 Td " + " ".join(f"({esc(l)}) Tj T*" for l in lines) + " ET"
        objs[content_ids[i]] = f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream"
        objs[page_ids[i]] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                             f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_ids[i]} 0 R >>")

    def items(entries, parent):
        ids = list(range(nxt[0], nxt[0] + len(entries)))
        nxt[0] += len(entries)
        for k, e in enumerate(entries):
            d = f"<< /Title ({esc(e[0])}) /Parent {parent} 0 R /Dest [{page_ids[e[1]]} 0 R /Fit]"
            d += f" /Prev {ids[k - 1]} 0 R" if k else ""
            d += f" /Next {ids[k + 1]} 0 R" if k < len(ids) - 1 else ""
            if len(e) > 2 and e[2]:
                kids = items(e[2], ids[k])
                d += f" /First {kids[0]} 0 R /Last {kids[-1]} 0 R /Count {len(kids)}"
            objs[ids[k]] = d + " >>"
        return ids
    top = items(list(outline), 5)
    objs[5] = (f"<< /Type /Outlines /First {top[0]} 0 R /Last {top[-1]} 0 R /Count {len(top)} >>" if top
               else "<< /Type /Outlines /Count 0 >>")
    objs[1] = "<< /Type /Catalog /Pages 2 0 R /Outlines 5 0 R >>"
    objs[2] = f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {n} >>"
    objs[3] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    objs[4] = f"<< /Title ({esc(title)}) >>"
    out, offsets = bytearray(b"%PDF-1.4\n"), {}
    for i in sorted(objs):
        offsets[i] = len(out)
        out += f"{i} 0 obj\n{objs[i]}\nendobj\n".encode("latin-1")
    xref, size = len(out), max(objs) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offsets[i]:010d} 00000 n \n" for i in range(1, size)).encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R /Info 4 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))


LECTURE = raw_page("<h1><span class='section-number'>1. </span>Lecture One<a class='headerlink' href='#x'>#</a></h1>"
                   "<p>Some prose.</p><div class='cell_output'><pre>Iteration 25 converged at error 0.001</pre></div>")
# As pypdf reads a Sphinx book: every page headed by the book's title, a content
# page's last line its footer ("4 Chapter1. LectureOne" even, "1.2. Section 5" odd).
H = "TheBook"
BOOK = [[H, "Contents"], [H, "I Part One"],
        [H, "Lecture One", "Some prose here, about 1.5 things.", "CPU times: user 2 s", "4 Chapter1. LectureOne"],
        [H, "More prose.", "Iteration 25 converged at error 0.001", "1.2. ASection 5"],
        [H, "Bibliography", "An entry. Econometrica, September 2020."]]
OUTLINE = [("I Part One", 1, [("Lecture One", 2)]), ("Bibliography", 4)]


def books(tmp_path, ref_pages=BOOK, cand_pages=BOOK, ref_outline=OUTLINE, cand_outline=OUTLINE, page_html=LECTURE,
          cand_html=None):
    ref, cand = two(tmp_path, page_html, cand_html or page_html)
    make_pdf(ref / "_pdf" / "book.pdf", ref_pages, ref_outline)
    make_pdf(cand / "_pdf" / "book.pdf", cand_pages, cand_outline)
    return ref, cand


def changed(pages, page, line, new):
    out = [list(p) for p in pages]
    if new is None:
        del out[page][line]
    elif line is None:
        out[page].insert(len(out[page]) - 1, new)
    else:
        out[page][line] = new
    return out


def pdf_rows(report):
    return [(d["page"], d["class"], d["lines"]) for d in report["differences"] if d["check"] == "pdf"]


def test_two_identical_pdf_books_have_no_difference(tmp_path):
    res, report = run(*books(tmp_path), tmp_path)
    assert res.returncode == 0 and report["differences"] == [], (res.stderr, report and classes(report))


@pytest.mark.parametrize("outline, line", [
    ([("I Part One", 1, [("Lecture One", 2)])], "-section: Bibliography"),
    # Typeset twice, or moved: the outline is compared in order.
    (OUTLINE + [("Lecture One", 3)], "+section: Lecture One"),
    ([("Bibliography", 4), ("I Part One", 1, [("Lecture One", 2)])], "section: Bibliography"),
])
def test_a_lost_added_or_moved_pdf_section_blocks(tmp_path, outline, line):
    res, report = run(*books(tmp_path, cand_outline=outline), tmp_path)
    assert res.returncode == 1
    rows = [r for r in pdf_rows(report) if r[0] == "_pdf/book.pdf" and r[1] == "defect"]
    assert rows and any(l.endswith(line) for l in rows[0][2]), rows


@pytest.mark.parametrize("change, lines", [
    ((3, 1, "Other prose."), ["-Moreprose", "+Otherprose"]),
    # A paragraph lost, or added, inside a section.
    ((3, 1, None), ["-Moreprose"]),
    ((3, None, "An extra paragraph."), ["+Anextraparagraph"]),
    # Letters of any script are text (maths italic and Greek in a real book; é is what this writer can type).
    ((2, 2, "Some prose here, about 1.5 things, é."), ["-Someprosehereaboutthings", "+Someprosehereaboutthingsé"]),
])
def test_a_pdf_sections_changed_prose_is_on_its_lectures_page_and_can_be_lag(tmp_path, change, lines):
    ref, cand = books(tmp_path, cand_pages=changed(BOOK, *change))
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and ("_pdf/book.pdf#page", "defect", lines) in pdf_rows(report), pdf_rows(report)
    res, report = run(ref, cand, tmp_path, "--lag", "page")
    assert res.returncode == 0 and ("_pdf/book.pdf#page", "lag", lines) in pdf_rows(report)


def test_a_title_that_comes_twice_is_compared_by_occurrence(tmp_path):
    # Both books have two "Notes" sections: each is compared with its own counterpart.
    pages = [[H, "Contents"], [H, "Notes", "First notes."], [H, "Notes", "Second notes."]]
    outline = [("Notes", 1), ("Notes", 2)]
    res, report = run(*books(tmp_path, ref_pages=pages, cand_pages=pages, ref_outline=outline, cand_outline=outline),
                      tmp_path)
    assert not pdf_rows(report), pdf_rows(report)
    # And a change in the second is found.
    res, report = run(*books(tmp_path / "c", ref_pages=pages, cand_pages=changed(pages, 2, 2, "Other notes."),
                             ref_outline=outline, cand_outline=outline), tmp_path / "c")
    assert pdf_rows(report) == [("_pdf/book.pdf#notes", "defect", ["-Secondnotes", "+Othernotes"])], pdf_rows(report)


def test_a_lecture_typeset_twice_keeps_its_lecture_page(tmp_path):
    # The second "Lecture One" is still the lecture's page, so it can be lag.
    outline = [("I Part One", 1, [("Lecture One", 2)]), ("Lecture One", 3), ("Bibliography", 4)]
    res, report = run(*books(tmp_path, cand_pages=changed(BOOK, 3, 1, "Other prose."), ref_outline=outline,
                             cand_outline=outline), tmp_path)
    assert [(r[0], r[1]) for r in pdf_rows(report)] == [("_pdf/book.pdf#page", "defect")], pdf_rows(report)


def test_a_title_starting_with_a_year_keeps_its_lecture_page(tmp_path):
    # Only the h1's chapter number goes: "1993 Prospects" stays.
    html = raw_page("<h1><span class='section-number'>1. </span>1993 Prospects</h1><p>Some prose.</p>")
    outline = [("I Part One", 1, [("1993 Prospects", 2)]), ("Bibliography", 4)]
    res, report = run(*books(tmp_path, cand_pages=changed(BOOK, 3, 1, "Other prose."), ref_outline=outline,
                             cand_outline=outline, page_html=html), tmp_path)
    assert [(r[0], r[1]) for r in pdf_rows(report)] == [("_pdf/book.pdf#page", "defect")], pdf_rows(report)


def test_letters_are_any_scripts_maths_italic_and_greek_included():
    module = load_tool()
    assert module.letters("𝑓(𝑥) = 𝜎 α, 2 x") == "𝑓𝑥𝜎αx"
    assert module.section_changes([module.letters("We set 𝜇 𝜎")], [module.letters("We set 𝜇 𝜆")]) == \
        module.changed_lines(["Weset𝜇𝜎"], ["Weset𝜇𝜆"])


def test_a_moved_chunk_is_one_deleted_and_one_inserted_whole():
    # A chunk replaced in one place and inserted in another is no move: both show.
    module = load_tool()
    x, y = ["Aaa", "Bbb", "Ccc", "Ddd"], ["Aaa", "Xxx", "Ccc", "Ddd", "Bbb"]
    assert [o[0] for o in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes()] == \
        ["equal", "replace", "equal", "insert"]
    assert module.section_changes(x, y)[-1] == "+Bbb"


def test_a_chunk_moved_once_but_lost_once_is_a_change():
    # Two deletions of a caption and one insertion: one is a move, the other a loss.
    module = load_tool()
    assert module.section_changes(["Para", "Cap", "Mid", "Cap", "End"], ["Cap", "Para", "Mid", "End"]) == ["-Cap"]


def test_the_same_letters_broken_differently_are_no_change():
    # Line breaks alone, however difflib aligns the lines.
    module = load_tool()
    x, y = ["baa", "b", "b", "a", "aa"], ["baabbaa", "a"]
    assert module.section_changes(x, y) == []


def test_a_chunk_moved_once_but_inserted_twice_shows_the_second():
    module = load_tool()
    x, y = ["Aaa", "Bbb", "Cap", "Ccc", "Ddd"], ["Cap", "Aaa", "Bbb", "Ccc", "Ddd", "Cap"]
    assert [o[0] for o in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes() if o[0] != "equal"] == \
        ["insert", "delete", "insert"]
    assert module.section_changes(x, y) == ["+Cap"]


def test_an_output_line_cannot_anchor_the_alignment():
    # Copilot on #140: set aside after alignment, the output line split the same prose into a change.
    module = load_tool()
    x, y = ["Intro", "Stateemployed", "Conclusion"], ["IntroConclusion", "Stateemployed"]
    assert module.section_changes(x, y, outputs=["Stateemployed"], prose="IntroConclusion") == []
    assert module.section_changes(x, ["IntroEnd", "Stateemployed"], outputs=["Stateemployed"],
                                  prose="IntroConclusion") == ["-IntroConclusion", "+IntroEnd"]


def test_only_the_outlines_top_two_levels_are_sections(tmp_path):
    # A lecture's own sections, the third level, are its text, not sections: retitling one is no difference.
    ref = [("I Part One", 1, [("Lecture One", 2, [("A Section", 3)])]), ("Bibliography", 4)]
    cand = [("I Part One", 1, [("Lecture One", 2, [("A Sectio", 3)])]), ("Bibliography", 4)]
    res, report = run(*books(tmp_path, ref_outline=ref, cand_outline=cand), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)


def test_two_sections_starting_on_one_page_each_read_it(tmp_path):
    outline = [("I Part One", 1, [("Lecture One", 2)]), ("Lecture Two", 2), ("Bibliography", 4)]
    res, report = run(*books(tmp_path, cand_pages=changed(BOOK, 2, 2, "Other prose here."), ref_outline=outline,
                             cand_outline=outline), tmp_path)
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)


def test_same_titled_sections_are_each_compared(tmp_path):
    # advanced's "How to Pay for a War: Part 1/2/3": a number keeps them apart.
    pages = [[H, "Contents"], [H, "War Part 1", "First."], [H, "War Part 2", "Second."], [H, "War Part 3", "Third."]]
    outline = [("How to Pay for a War: Part 1", 1), ("How to Pay for a War: Part 2", 2), ("How to Pay for a War: Part 3", 3)]
    res, report = run(*books(tmp_path, ref_pages=pages, cand_pages=changed(pages, 2, 2, "Changed."),
                             ref_outline=outline, cand_outline=outline), tmp_path)
    assert [r[0] for r in pdf_rows(report)] == ["_pdf/book.pdf#howtopayforawarpart2"], pdf_rows(report)


@pytest.mark.parametrize("pages", [
    # Digits, spacing and line breaks aren't the text.
    changed(BOOK, 2, 2, "Some  prose here,about 2.7 things."),
    [BOOK[0], BOOK[1], [H, "Lecture One", "Some prose", "here, about 1.5 things.", "CPU times: user 2 s",
                        "4 Chapter1. LectureOne"], BOOK[3], BOOK[4]],
    # Timings, memory addresses and environment paths.
    changed(BOOK, 2, 3, "CPU times: user 2 s, sys: 1 ms, total: 3 ms"),
    changed(BOOK, 3, None, "Progress 45.2it/s"),
    changed(changed(BOOK, 3, None, "<Model object at 0x7f3a2b>"), 3, None, "/opt/conda/lib/x.py:1: note"),
    # A page break more: the section runs on with the book's header, a footer and a continuation note.
    [BOOK[0], BOOK[1], [H, "Lecture One", "Some prose here, about 1.5 things.", "6 Chapter1. LectureOne"],
     [H, "(continuedfrompreviouspage)", "CPU times: user 2 s", "(continuesonnextpage)", "1.1. ASection 7"], BOOK[3],
     BOOK[4]],
    # A chunk moved, as a float's caption is by a page break.
    [BOOK[0], BOOK[1], [H, "Lecture One", "Fig. 1: A caption.", "Some prose here, about 1.5 things.",
                        "CPU times: user 2 s", "4 Chapter1. LectureOne"], BOOK[3], BOOK[4]],
])
def test_what_isnt_a_pdf_sections_text_is_set_aside(tmp_path, pages):
    moved = any("Fig. 1: A caption." in p for p in pages)
    ref_pages = changed(BOOK, 2, None, "Fig. 1: A caption.") if moved else BOOK
    if any("0x7f3a2b" in l for p in pages for l in p):
        ref_pages = changed(changed(BOOK, 3, None, "<Model object at 0x7f00aa>"), 3, None,
                            "/home/runner/work/lectures/x.py:1: note")
    if len(pages) == 6:  # the page break more: the outline moves on a page
        res, report = run(*books(tmp_path, cand_pages=pages,
                                 cand_outline=[("I Part One", 1, [("Lecture One", 2)]), ("Bibliography", 5)]), tmp_path)
        assert [r[1] for r in pdf_rows(report)] == ["reported"], pdf_rows(report)
        return
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=pages), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)


@pytest.mark.parametrize("ref_line, cand_line", [
    # Lines that look like a header, a timing or a continuation are prose.
    ("Chapter 6 of the book is its chapter on experiments.", None),
    ("Some time has elapsed.", None),
    ("Wall time is what a clock on the wall shows.", None),
    ("We print Wall time: the clock's reading.", None),
    ("The story continued from previous page ten.", None),
    # A date inside prose is prose: only a line that is a date and nothing else is set aside.
    ("We met on Mon Nov 9 03:15:37 2026", None),
    ("Mon Nov 9 03:15:37 2026 was the day.", None),
])
def test_prose_that_looks_like_noise_is_compared(tmp_path, ref_line, cand_line):
    ref_pages = changed(BOOK, 3, None, ref_line)
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=BOOK), tmp_path)
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)


@pytest.mark.parametrize("ref_line, cand_line", [
    # nvidia-smi's first line, the date of the run: noise in the PDF, whatever the date.
    ("Mon Nov 9 03:15:37 2026", "Fri Nov 27 00:53:22 2026"),
    ("Wed Nov 11 03:15:37 2026", "Sat Dec 5 23:53:10 2026"),
])
def test_a_run_date_line_is_set_aside(tmp_path, ref_line, cand_line):
    res, report = run(*books(tmp_path, ref_pages=changed(BOOK, 3, 1, ref_line),
                             cand_pages=changed(BOOK, 3, 1, cand_line)), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)


def test_a_run_date_is_any_weekday_and_month_with_or_without_spaces_or_seconds():
    module = load_tool()
    for day in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"):
        for month in ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"):
            assert module.PDF_DATE.match(f"{day} {month}  9 03:15:37 2026"), (day, month)
    assert module.PDF_DATE.match("MonNov903:15:372026") and module.PDF_DATE.match("Mon Nov 9 03:15 2026")
    for line in ("Mon Nov 9 03:15:37", "Mon Nov 9 2026", "Mon  Nov 9 03:15:37 2026 Tesla", "Monday Nov 9 03:15:37 2026"):
        assert not module.PDF_DATE.match(line), line


@pytest.mark.parametrize("prefix", ["/home/runner/work", "/opt/conda/lib", "/usr/share/miniconda/envs", "/__w/lectures"])
def test_an_environment_path_is_set_aside(tmp_path, prefix):
    res, report = run(*books(tmp_path, ref_pages=changed(BOOK, 3, None, f"{prefix}/aaa/one.py:1: note"),
                             cand_pages=changed(BOOK, 3, None, f"{prefix}/bbb/two.py:1: note")), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)


def test_letters_glued_to_a_memory_address_are_text(tmp_path):
    # The address goes, whatever its digits; a word pypdf glued to it stays.
    ref_pages = changed(BOOK, 3, 1, "Its <Model object at 0x7f3a2bwhich we read>.")
    cand_pages = changed(BOOK, 3, 1, "Its <Model object at 0x7f00a1where we read>.")
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages), tmp_path)
    assert [(r[0], r[1]) for r in pdf_rows(report)] == [("_pdf/book.pdf#page", "defect")], pdf_rows(report)


@pytest.mark.parametrize("ref_line, cand_line", [
    # Copilot on #140: a size's x is text, not the start of an address ("0x800").
    ("A figure of size 1000x800 here.", "A figure of size 1024x768 here."),
    ("<Figuresize1000x800with1Axes>", "<Figuresize1920x1080with1Axes>"),
    # A full address glued to a number still goes.
    ("Its object 1400x7f3a2b1c00 here.", "Its object 1400x7f00aa11bb here."),
])
def test_a_size_in_the_pdf_is_values_and_a_full_address_still_goes(tmp_path, ref_line, cand_line):
    ref_pages = changed(BOOK, 3, 1, ref_line)
    cand_pages = changed(BOOK, 3, 1, cand_line)
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)


@pytest.mark.parametrize("ref_last, cand_last", [
    # A page's last line is a footer only in a footer's shape.
    ("2 apples are here.", "2 pears are here."),
    ("1.2. A list of 5 items.", "1.2. A list of 5 things."),
    ("As Chapter 3 shows.", "As Chapter 3 says."),
    ("3 Chapter 5 shows this.", "3 Chapter 5 says this."),
    ("1.2. We use Python 3.10", "1.2. We used Python 3.10"),
])
def test_a_last_line_that_isnt_a_footer_is_compared(tmp_path, ref_last, cand_last):
    ref_pages, cand_pages = [list(p) for p in BOOK], [list(p) for p in BOOK]
    ref_pages[4].append(ref_last)
    cand_pages[4].append(cand_last)
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages), tmp_path)
    assert [(r[0], r[1]) for r in pdf_rows(report)] == [("_pdf/book.pdf#bibliography", "defect")], pdf_rows(report)


@pytest.mark.parametrize("ref_pages", [
    # A heading in a footer's shape, inside a page.
    changed(BOOK, 3, 1, "1.3.3 Solution when x = 0"),
    # The book's title as prose inside a page.
    changed(BOOK, 3, 1, "The Book"),
])
def test_only_a_pages_own_header_and_footer_lines_are_set_aside(tmp_path, ref_pages):
    ref_pages = [list(p) for p in ref_pages]
    ref_pages[3].insert(1, "More prose.")
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=BOOK), tmp_path)
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)


@pytest.mark.parametrize("glued", ["x.block_until_ready()4 Chapter1. LectureOne", "plt.show()1.2. ASection 5"])
def test_a_footer_glued_to_a_pages_last_line_is_set_aside(tmp_path, glued):
    # A page break moved: the footer is glued to a different line, as pypdf can give it.
    ref_pages = [list(p) for p in BOOK]
    ref_pages[3][-1:] = ["x.block_until_ready()", "1.2. ASection 5"] if "block" in glued else ["plt.show()", "1.2. ASection 5"]
    cand_pages = [list(p) for p in BOOK]
    cand_pages[3][-1:] = [glued]
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)


def test_a_glued_footers_shape_inside_a_page_is_text(tmp_path):
    # Only a page's last line is read for a glued footer, here on a page with no footer of its own.
    ref_pages = [list(p) for p in BOOK]
    ref_pages[4].insert(2, ")4 Chapter1. LectureOne")
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=BOOK), tmp_path)
    assert [(r[0], r[1]) for r in pdf_rows(report)] == [("_pdf/book.pdf#bibliography", "defect")], pdf_rows(report)


def test_a_last_line_ending_in_a_number_after_a_space_is_prose(tmp_path):
    ref_pages, cand_pages = [list(p) for p in BOOK], [list(p) for p in BOOK]
    ref_pages[4].append("As in 1.2. Notes we saw 5")
    cand_pages[4].append("As in 1.2. Notes they saw 5")
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages), tmp_path)
    assert [(r[0], r[1]) for r in pdf_rows(report)] == [("_pdf/book.pdf#bibliography", "defect")], pdf_rows(report)


def test_a_change_of_case_alone_is_a_change():
    module = load_tool()
    assert module.section_changes(["RootFinding"], ["Rootfinding"]) == module.changed_lines(["RootFinding"],
                                                                                           ["Rootfinding"])


def test_a_first_line_that_starts_with_the_title_is_prose(tmp_path):
    ref_pages, cand_pages = [list(p) for p in BOOK], [list(p) for p in BOOK]
    ref_pages[4] = ["TheBook of entries is here.", "Bibliography"]
    cand_pages[4] = ["TheBook of entries is there.", "Bibliography"]
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages), tmp_path)
    assert [(r[0], r[1]) for r in pdf_rows(report)] == [("_pdf/book.pdf#bibliography", "defect")], pdf_rows(report)


def test_a_first_line_on_fewer_than_half_the_pages_is_prose(tmp_path):
    # "Alpha" opens two of five pages: no running header, so its loss shows.
    ref_pages = [["Alpha", "Contents"], ["I Part One"], ["Lecture One", "Some prose."], ["Alpha", "More prose."],
                 ["Bibliography", "An entry."]]
    cand_pages = changed(ref_pages, 3, 0, None)
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages), tmp_path)
    assert pdf_rows(report) == [("_pdf/book.pdf#page", "defect", ["-Alpha"])], pdf_rows(report)


def test_executed_output_the_html_page_shows_is_set_aside_unless_it_is_prose(tmp_path):
    html = raw_page("<h1>Lecture One</h1><p>{prose}</p><div class='cell_output'><pre>{out}</pre></div>")
    ref_pages = changed(BOOK, 3, 1, "State: unemployed then employed")
    cand_pages = changed(BOOK, 3, 1, "State: employed then unemployed")
    # Output, as the lecture's HTML pages show it, is reported there, not here.
    res, report = run(*books(tmp_path, ref_pages=ref_pages, cand_pages=cand_pages,
                             page_html=html.format(prose="x", out="State: unemployed then employed"),
                             cand_html=html.format(prose="x", out="State: employed then unemployed")), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)
    # A line the page's prose has too is prose.
    res, report = run(*books(tmp_path / "p", ref_pages=ref_pages, cand_pages=cand_pages,
                             page_html=html.format(prose="State: unemployed then employed",
                                                   out="State: unemployed then employed"),
                             cand_html=html.format(prose="State: employed then unemployed",
                                                   out="State: employed then unemployed")), tmp_path / "p")
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)


@pytest.mark.parametrize("ref_prose, cand_prose", [
    # The prose is either build's: the old line in the reference's, or the new one in the candidate's.
    ("x", "State: employed then unemployed"),
    ("State: unemployed then employed", "x"),
])
def test_a_line_is_prose_if_either_builds_page_has_it(tmp_path, ref_prose, cand_prose):
    html = raw_page("<h1>Lecture One</h1><p>{prose}</p><div class='cell_output'><pre>{out}</pre></div>")
    res, report = run(*books(tmp_path, ref_pages=changed(BOOK, 3, 1, "State: unemployed then employed"),
                             cand_pages=changed(BOOK, 3, 1, "State: employed then unemployed"),
                             page_html=html.format(prose=ref_prose, out="State: unemployed then employed"),
                             cand_html=html.format(prose=cand_prose, out="State: employed then unemployed")), tmp_path)
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)


def test_an_output_line_inside_a_longer_output_is_set_aside(tmp_path):
    html = raw_page("<h1>Lecture One</h1><div class='cell_output'><pre>Error at iteration 5 is large\n"
                    "Error at iteration 25 is small\nConverged</pre></div>")
    res, report = run(*books(tmp_path, ref_pages=changed(BOOK, 3, None, "Error at iteration 25 is small"),
                             page_html=html), tmp_path)
    assert not pdf_rows(report), pdf_rows(report)


def test_an_output_line_the_html_page_doesnt_show_or_too_short_is_text(tmp_path):
    res, report = run(*books(tmp_path, cand_pages=changed(BOOK, 3, 2, "Iteration converged after all")), tmp_path)
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)]
    # A line under eight letters isn't matched against the outputs.
    html = raw_page("<h1>Lecture One</h1><div class='cell_output'><pre>Done ok</pre></div>")
    res, report = run(*books(tmp_path / "s", ref_pages=changed(BOOK, 3, None, "Done ok"), page_html=html),
                      tmp_path / "s")
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)
    # Seven letters is not enough; eight is.
    html = raw_page("<h1>Lecture One</h1><div class='cell_output'><pre>Done oka</pre></div>")
    res, report = run(*books(tmp_path / "7", ref_pages=changed(BOOK, 3, None, "Done oka"), page_html=html),
                      tmp_path / "7")
    assert ("_pdf/book.pdf#page", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)
    html = raw_page("<h1>Lecture One</h1><div class='cell_output'><pre>Done okay</pre></div>")
    res, report = run(*books(tmp_path / "e", ref_pages=changed(BOOK, 3, None, "Done okay"), page_html=html),
                      tmp_path / "e")
    assert not pdf_rows(report), pdf_rows(report)


def test_a_pdf_page_count_is_reported(tmp_path):
    res, report = run(*books(tmp_path, cand_pages=BOOK + [[H]]), tmp_path)
    assert res.returncode == 0 and classes(report) == [("_pdf/book.pdf", "pdf", "reported")]
    assert report["differences"][0]["lines"] == ["pages: 5 -> 6"]


@pytest.mark.parametrize("change", [(3, 1, "Other prose."), (0, 1, "Contents page")])
def test_a_book_with_no_outline_is_one_section_from_its_first_page(tmp_path, change):
    res, report = run(*books(tmp_path, cand_pages=changed(BOOK, *change), ref_outline=[], cand_outline=[]), tmp_path)
    assert ("_pdf/book.pdf#thewholebook", "defect") in [(r[0], r[1]) for r in pdf_rows(report)], pdf_rows(report)


def test_a_pdf_section_with_no_lecture_page_is_keyed_by_its_title(tmp_path):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: the merged bibliography\n  checks: [pdf]\n  pages: ['_pdf/*#bibliography']\n")
    ref, cand = books(tmp_path, cand_pages=changed(BOOK, 4, 2, "An entry. Econometrica, 2020."))
    res, report = run(ref, cand, tmp_path)
    assert ("_pdf/book.pdf#bibliography", "pdf", "defect") in classes(report)
    res, report = run(ref, cand, tmp_path, "--expected", str(expected))
    assert res.returncode == 0 and ("_pdf/book.pdf#bibliography", "pdf", "expected") in classes(report)


def load_tool():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("site_compare_module", str(TOOL))
    spec = importlib.util.spec_from_loader("site_compare_module", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_without_pypdf_a_pdf_book_is_a_failure_not_a_finding(tmp_path):
    module = load_tool()
    module.pypdf = None
    make_pdf(tmp_path / "book.pdf", BOOK, OUTLINE)
    with pytest.raises(RuntimeError, match="pypdf"):
        module.pdf_book(tmp_path / "book.pdf")


# --- A CPU fallback on a GPU site (gpu) ------------------------------------

JAX_FALLBACK = ("An NVIDIA GPU may be present on this machine, but a CUDA-enabled jaxlib is not installed. "
                "Falling back to cpu.")


@pytest.mark.parametrize("ref_out, cand_out", [
    ("[1. 2.]", JAX_FALLBACK),
    ("[1. 2.]", "An NVIDIA GPU may be present, but a CUDA-enabled jaxlib is not installed."),
    ("[1. 2.]", "WARNING: Falling back to cpu."),
    ("[1. 2.]", "No GPU/TPU found."),
    ("NVIDIA-SMI 580.105.08 Driver Version: 580.105.08", "[1. 2.]"),
    ("[1. 2.]", "RuntimeError: Unable to initialize backend 'cuda': no GPU"),
    ("[1. 2.]", "RuntimeError: Unable to initialize backend 'gpu': no GPU"),
    ("[1. 2.]", "RuntimeError: Unable to initialise backend 'rocm': no GPU"),
    ("[1. 2.]", "sh: 1: nvidia-smi: not found"),
    ("[1. 2.]", "E external/xla: CUDA backend failed to initialize: no driver"),
    ("[1. 2.]", "Failed to initialize NVML: Driver/library version mismatch"),
    ("[1. 2.]", "No devices were found"),
    ("[1. 2.]", "zsh: command not found: nvidia-smi"),
    ("[cuda(id=0)]", "[cpu(id=0)]"),
    ("[gpu(id=0)]", "[cpu(id=0)]"),
    ("[GpuDevice(id=0)]", "[CpuDevice(id=0)]"),
    ("device: cuda:0", "device: cpu"),
    ("JAX backend: gpu", "JAX backend: cpu"),
    ("[1. 2.]", "No GPU/TPU found, falling back to CPU."),
    ("NVIDIA-SMI 580.105.08 Driver Version: 580.105.08", "NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver."),
    ("[1. 2.]", "NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver."),
    ("[1. 2.]", "/bin/bash: line 1: nvidia-smi: command not found"),
    ("[CudaDevice(id=0)]", "[CpuDevice(id=0)]"),
    # The reference fell back too: the candidate's fallback still blocks.
    (JAX_FALLBACK, JAX_FALLBACK),
])
def test_a_cpu_fallback_on_a_gpu_site_blocks_and_is_never_lag(tmp_path, ref_out, cand_out):
    a = raw_page(f'<div class="cell_output"><pre>{ref_out}</pre></div>')
    b = raw_page(f'<div class="cell_output"><pre>{cand_out}</pre></div>')
    ref, cand = two(tmp_path, a, b)
    res, report = run(ref, cand, tmp_path, "--gpu", "--lag", "page")
    assert res.returncode == 1 and ("page.html", "gpu", "defect") in classes(report), classes(report)
    res, report = run(ref, cand, tmp_path)
    assert not [d for d in report["differences"] if d["check"] == "gpu"]


def test_each_fallback_line_is_reported_on_its_own(tmp_path):
    a = raw_page('<div class="cell_output"><pre>[1. 2.]</pre></div>')
    b = raw_page('<div class="cell_output"><pre>[1. 2.]\nNo GPU/TPU found, falling back to CPU.\nDone.</pre></div>'
                 '<div class="cell_output"><pre>sh: 1: nvidia-smi: not found</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path, "--gpu")
    [d] = [d for d in report["differences"] if d["check"] == "gpu"]
    assert d["lines"] == ["fell back to the CPU: No GPU/TPU found, falling back to CPU.",
                          "fell back to the CPU: sh: #: nvidia-smi: not found"], d["lines"]


def test_a_fallback_printed_in_several_cells_is_one_line(tmp_path):
    a = raw_page('<div class="cell_output"><pre>[1. 2.]</pre></div>')
    b = raw_page('<div class="cell_output"><pre>No GPU/TPU found, falling back to CPU.</pre></div>'
                 '<div class="cell_output"><pre>No GPU/TPU found, falling back to CPU.</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path, "--gpu")
    [d] = [d for d in report["differences"] if d["check"] == "gpu"]
    assert d["lines"] == ["fell back to the CPU: No GPU/TPU found, falling back to CPU."], d["lines"]


def test_a_page_on_the_gpu_has_no_gpu_difference(tmp_path):
    out = '<div class="cell_output"><pre>[CudaDevice(id=0)]</pre></div><div class="cell_output"><pre>Tesla T4</pre></div>'
    res, report = run(*two(tmp_path, raw_page(out), raw_page(out)), tmp_path, "--gpu")
    assert res.returncode == 0 and report["differences"] == []


# --- #131's review: malformed addresses, sizes, units, fractional seconds --

def test_a_malformed_figure_address_is_no_failure(tmp_path):
    bad = raw_page('<img src="http://[/_images/fig0.png">')
    res, report = run(*two(tmp_path, bad, bad), tmp_path)
    assert res.returncode == 0, res.stderr


@pytest.mark.parametrize("before, after", [
    ("UserWarning: figure 1000x800 is large", "UserWarning: figure 1024x768 is large"),
    ("UserWarning: figure is 1000x800.", "UserWarning: figure is 1024x768."),
    ("UserWarning: read 12kB", "UserWarning: read 15kB"),
    ("UserWarning: clock 3.1GHz", "UserWarning: clock 2.9GHz"),
    ("UserWarning: took 1.2h", "UserWarning: took 0.8h"),
    ("UserWarning: step 15μs", "UserWarning: step 17μs"),
    ("UserWarning: step 1.5e-3s", "UserWarning: step 2.5e-3s"),
    ("UserWarning: 12.5it/s", "UserWarning: 14.1it/s"),
    ("UserWarning: limit 512M", "UserWarning: limit 640M"),
    ("UserWarning: wrote 100B", "UserWarning: wrote 200B"),
    ("UserWarning: wrote 1KiB", "UserWarning: wrote 2KiB"),
    ("UserWarning: wrote 1PB", "UserWarning: wrote 2PB"),
    ("UserWarning: grew 2.5x", "UserWarning: grew 3.5x"),
    ("UserWarning: moved +3 units", "UserWarning: moved -3 units"),
    ("UserWarning: at 2026-12-03 10:41:07.123456", "UserWarning: at 2026-12-03 11:02:59.1"),
])
def test_a_warnings_glued_units_sizes_and_fractional_seconds_are_values(tmp_path, before, after):
    a = raw_page(f'<div class="cell_output"><pre>{before}</pre></div>')
    b = raw_page(f'<div class="cell_output"><pre>{after}</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert not any(d["check"] == "warnings" for d in report["differences"]), classes(report)


def test_an_address_starts_a_token(tmp_path):
    # "0x5f" inside a name isn't an address: the name is part of the message.
    a = raw_page('<div class="cell_output"><pre>UserWarning: node a0x5f at 0x7f3a2b</pre></div>')
    b = raw_page('<div class="cell_output"><pre>UserWarning: node a0x6f at 0x7f00aa</pre></div>')
    res, report = run(*two(tmp_path, a, b), tmp_path)
    assert ("page.html", "warnings", "defect") in classes(report), classes(report)


# --- Static figures (QuantEcon/lecture-python-intro#884) --------------------
# A figure directive's image is a file of the lecture's own, the same bytes in
# any environment, so a change blocks; an executed plot's is only reported.

def short(data):
    return hashlib.sha256(data).hexdigest()[:12]


@pytest.mark.parametrize("changed, want, rc", [
    ({"figure_bytes": PNG + b"x"}, [("page.html", "static-figures", "defect")], 1),
    ({"plot_bytes": PNG + b"x"}, [("page.html", "figure-bytes", "reported")], 0),
])
def test_a_changed_static_figure_blocks_and_a_changed_plot_is_reported(tmp_path, changed, want, rc):
    pages = {"page.html": page(figures=1, plots=1), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=pages), build(tmp_path / "b", pages=pages, **changed), tmp_path)
    assert res.returncode == rc and classes(report) == want, classes(report)
    if rc:
        [d] = report["differences"]
        assert d["lines"] == [f"figure 1 of 1: _images/fig0.png {short(PNG)} -> _images/fig0.png {short(PNG + b'x')}"]


def test_the_static_figure_that_changed_is_named_by_its_place(tmp_path):
    pages = {"page.html": page(figures=2), "other.html": page(figures=0)}
    ref, cand = build(tmp_path / "a", pages=pages), build(tmp_path / "b", pages=pages)
    add_file(cand, "_images/fig1.png", PNG + b"x")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and [d["lines"] for d in report["differences"]] == [
        [f"figure 2 of 2: _images/fig1.png {short(PNG)} -> _images/fig1.png {short(PNG + b'x')}"]]


def test_two_static_figures_swapped_block_though_the_page_has_the_same_files(tmp_path):
    pages = {"page.html": page(figures=2), "other.html": page(figures=0)}
    ref, cand = build(tmp_path / "a", pages=pages), build(tmp_path / "b", pages=pages)
    for root, first, second in ((ref, PNG, PNG + b"x"), (cand, PNG + b"x", PNG)):
        add_file(root, "_images/fig0.png", first)
        add_file(root, "_images/fig1.png", second)
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and [line.split(":")[0] for d in report["differences"] for line in d["lines"]] == [
        "figure 1 of 2", "figure 2 of 2"], classes(report)


def test_two_static_figures_swapped_in_the_pages_order_block(tmp_path):
    # The same two files on each side, placed the other way round: figures
    # are paired by their place on the page, not by their files' names.
    two_figures = '<figure><img src="_images/{}.png"></figure><figure><img src="_images/{}.png"></figure>'
    ref, cand = two(tmp_path, raw_page(two_figures.format("graph2", "graph4")),
                    raw_page(two_figures.format("graph4", "graph2")))
    for root in (ref, cand):
        add_file(root, "_images/graph2.png", PNG)
        add_file(root, "_images/graph4.png", PNG + b"x")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and [(d["check"], d["lines"]) for d in report["differences"]] == [("static-figures", [
        f"figure 1 of 2: _images/graph2.png {short(PNG)} -> _images/graph4.png {short(PNG + b'x')}",
        f"figure 2 of 2: _images/graph4.png {short(PNG + b'x')} -> _images/graph2.png {short(PNG)}"])], classes(report)


@pytest.mark.parametrize("lines, want, rc", [
    # An entry with a lines pattern sets aside the figure it names, and no other.
    ("\n  lines: '^figure \\d+ of \\d+: _images/fig0\\.png '",
     {("expected", "figure 1 of 2"), ("defect", "figure 2 of 2")}, 1),
    ("", {("expected", "figure 1 of 2"), ("expected", "figure 2 of 2")}, 0),
])
def test_an_expected_entry_sets_a_static_figure_aside(tmp_path, lines, want, rc):
    expected = tmp_path / "expected.yml"
    expected.write_text("- reason: the lecture's own code rewrites it\n  checks: [static-figures]\n"
                        f"  pages: ['page.html']{lines}\n")
    pages = {"page.html": page(figures=2), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=pages), build(tmp_path / "b", pages=pages, figure_bytes=PNG + b"x"),
                      tmp_path, "--expected", str(expected))
    got = {(d["class"], line.split(":")[0]) for d in report["differences"] for line in d["lines"]}
    assert res.returncode == rc and got == want, classes(report)


def test_a_changed_static_figure_on_a_lag_page_is_lag(tmp_path):
    res, report = run(build(tmp_path / "a"), build(tmp_path / "b", figure_bytes=PNG + b"x"), tmp_path, "--lag", "page")
    assert res.returncode == 0 and classes(report) == [("page.html", "static-figures", "lag")], classes(report)


def test_a_static_figure_lost_for_a_plot_blocks_though_the_number_of_images_is_the_same(tmp_path):
    a = {"page.html": page(figures=2), "other.html": page(figures=0)}
    b = {"page.html": page(figures=1, plots=1), "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=a), build(tmp_path / "b", pages=b), tmp_path)
    assert not any(d["check"] == "figures" for d in report["differences"]), classes(report)
    assert [(d["class"], d["lines"]) for d in report["differences"] if d["check"] == "static-figures"] == [
        ("defect", ["static figures: 2 -> 1"])]


def test_a_plot_placed_again_outside_its_output_is_not_a_static_figure(tmp_path):
    # myst-nb's glue:figure shows a cell's output again, in a figure.
    glued = raw_page('<div class="cell_output"><img src="_images/plot0.png"></div>'
                     '<figure><img src="_images/plot0.png"></figure>')
    pages = {"page.html": glued, "other.html": page(figures=0)}
    res, report = run(build(tmp_path / "a", pages=pages), build(tmp_path / "b", pages=pages, plot_bytes=PNG + b"x"),
                      tmp_path)
    assert res.returncode == 0 and classes(report) == [("page.html", "figure-bytes", "reported")], classes(report)


def test_a_glued_plot_whose_cell_shows_no_output_is_not_a_static_figure(tmp_path):
    # myst-nb names an image a cell outputs after its content's SHA-256, so a
    # plot that renders differently has another name in the other build.
    def make(root, data):
        name = f"_images/{hashlib.sha256(data).hexdigest()}.png"
        add_file(build(root, pages={"page.html": raw_page(f'<figure><img src="{name}"></figure>'),
                                    "other.html": page(figures=0)}), name, data)
        return root
    res, report = run(make(tmp_path / "a", PNG), make(tmp_path / "b", PNG + b"x"), tmp_path)
    assert res.returncode == 0 and classes(report) == [("page.html", "figure-bytes", "reported")], classes(report)


HASH = "0123456789abcdef" * 4


@pytest.mark.parametrize("name, check, cls", [
    (f"_images/{HASH}.png", "figure-bytes", "reported"),
    (f"_images/{HASH}.svg", "figure-bytes", "reported"),
    # Not a SHA-256 name, or not myst-nb's folder: a figure directive's file.
    (f"_images/{HASH[:63]}.png", "static-figures", "defect"),
    (f"_images/{HASH}0.png", "static-figures", "defect"),
    (f"_images/{HASH.upper()}.png", "static-figures", "defect"),
    (f"_images/a{HASH}.png", "static-figures", "defect"),
    (f"_static/{HASH}.png", "static-figures", "defect"),
    (f"_static/my_images/{HASH}.png", "static-figures", "defect"),
    (f"_images/{HASH}.png.orig", "static-figures", "defect"),
])
def test_only_an_image_named_by_its_hash_in_images_is_executed_wherever_it_is(tmp_path, name, check, cls):
    html = raw_page(f'<figure><img src="{name}"></figure>')
    ref, cand = two(tmp_path, html, html)
    add_file(ref, name, PNG)
    add_file(cand, name, PNG + b"x")
    res, report = run(ref, cand, tmp_path)
    assert classes(report) == [("page.html", check, cls)], classes(report)


def test_an_image_in_the_pages_chrome_is_not_a_static_figure(tmp_path):
    html = raw_page('<header><img src="_images/fig1.png"></header><figure><img src="_images/fig0.png"></figure>')
    ref, cand = two(tmp_path, html, html)
    add_file(cand, "_images/fig1.png", PNG + b"x")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 0 and classes(report) == [("page.html", "figure-bytes", "reported")], classes(report)


def test_a_static_figure_one_build_lacks_is_the_figures_checks_not_its_bytes(tmp_path):
    ref, cand = build(tmp_path / "a"), build(tmp_path / "b")
    (cand / "_images" / "fig0.png").unlink()
    res, report = run(ref, cand, tmp_path)
    assert ("page.html", "figures", "defect") in classes(report)
    assert not any(d["check"] == "static-figures" for d in report["differences"]), classes(report)


def test_an_image_at_another_address_does_not_shift_the_static_figures(tmp_path):
    figure = '<figure><img src="_images/fig0.png"></figure>'
    ref, cand = two(tmp_path, raw_page('<img src="https://assets.example.org/logo.svg">' + figure), raw_page(figure))
    add_file(cand, "_images/fig0.png", PNG + b"x")
    res, report = run(ref, cand, tmp_path)
    assert [d["lines"] for d in report["differences"] if d["check"] == "static-figures"] == [
        [f"figure 1 of 1: _images/fig0.png {short(PNG)} -> _images/fig0.png {short(PNG + b'x')}"]], classes(report)


def test_a_static_figure_at_the_sites_own_address_is_compared(tmp_path):
    html = raw_page('<figure><img src="https://example.org/site/_images/fig0.png"></figure>',
                    head='<link rel="canonical" href="https://example.org/site/page.html">')
    ref, cand = two(tmp_path, html, html)
    add_file(cand, "_images/fig0.png", PNG + b"x")
    res, report = run(ref, cand, tmp_path)
    assert res.returncode == 1 and classes(report) == [("page.html", "static-figures", "defect")], classes(report)


# A cut-over series' page shows its history from two repositories
# (QuantEcon/project-monorepo#84): its own history link, and its earlier
# history in the series' repository at the frozen pin.
OWN = "https://github.com/QuantEcon/lecture-dp/commits/main/lectures/page.md"
BUILD = "https://github.com/QuantEcon/lectures/commits/main/lectures/page.md"
EARLIER = "https://github.com/QuantEcon/lecture-dp/commits/7bc75d37c8acf2a014cd6bb99a937ce0f5e20e88/lectures/page.md"
SHARED_LIST = TOOLS_DIR.parent / "sites" / "compare-expected.yml"


def history(*links):
    return raw_page("<p>A paragraph.</p>", toolbar="".join(f'<h4><a href="{h}">history</a></h4>' for h in links))


@pytest.mark.parametrize("links, found, left", [
    # Both histories: the earlier link alone is new, and the shared list expects it.
    ((BUILD, EARLIER), ["+earlier: lectures/page.md"], []),
    # The page's own history link lost, or at another path: still a defect.
    ((EARLIER,), ["+earlier: lectures/page.md", "-lectures/page.md"], ["-lectures/page.md"]),
    (("https://github.com/QuantEcon/lectures/commits/main/page.md", EARLIER),
     ["+earlier: lectures/page.md", "+page.md", "-lectures/page.md"], ["+page.md", "-lectures/page.md"]),
    # An earlier link that is not at a lecture's path in the series' repository.
    ((BUILD, EARLIER.replace("lectures/page.md", "page.md")), ["+earlier: page.md"], ["+earlier: page.md"]),
])
def test_an_earlier_history_link_is_compared_apart_and_expected(tmp_path, links, found, left):
    ref, cand = two(tmp_path, history(OWN), history(*links))

    res, report = run(ref, cand, tmp_path)

    assert res.returncode == 1
    assert sorted(line for d in report["differences"] for line in d["lines"]) == sorted(found)
    assert {d["check"] for d in report["differences"]} == {"source-link"}

    res, report = run(ref, cand, tmp_path, "--expected", str(SHARED_LIST))

    assert sorted(line for d in report["differences"] if d["class"] == "defect" for line in d["lines"]) == sorted(left)
    assert res.returncode == (1 if left else 0)
