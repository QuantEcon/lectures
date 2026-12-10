"""tools/notebook-links: a notebook's links to the site's own files, in full
(QuantEcon/lectures#45)."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from conftest import TOOLS_DIR

TOOL = TOOLS_DIR / "notebook-links"
URL = "https://python.quantecon.org/"


def notebook(*cells):
    return {"cells": [{"cell_type": kind, "id": f"c{i}", "metadata": {}, "source": src,
                       **({"outputs": [], "execution_count": None} if kind == "code" else {})}
                      for i, (kind, src) in enumerate(cells)],
            "metadata": {}, "nbformat": 4, "nbformat_minor": 5}


def write(path, nb, raw=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw if raw is not None else json.dumps(nb, indent=1, sort_keys=True, ensure_ascii=False),
                    encoding="utf-8")
    return path


def run(*args):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True)


def sources(path):
    nb = json.loads(path.read_text(encoding="utf-8"))
    return ["".join(c["source"]) if isinstance(c["source"], list) else c["source"] for c in nb["cells"]]


@pytest.mark.parametrize("before, after", [
    # sphinx-tojupyter's download link (QuantEcon/lectures#45's two): back to
    # the markdown link it was, as the series' notebooks have it
    ("see <a href=_static/linear_algebra/course_notes.pdf download>these notes</a>.",
     "see [these notes](https://python.quantecon.org/_static/linear_algebra/course_notes.pdf)."),
    ('<a href="_static/x/n.pdf" download>notes</a>', "[notes](https://python.quantecon.org/_static/x/n.pdf)"),
    # with other attributes or markup inside, only the address changes
    ('<a href=_static/x/n.pdf download class="x">notes</a>',
     '<a href=https://python.quantecon.org/_static/x/n.pdf download class="x">notes</a>'),
    ("<a href=_static/x/n.pdf download><b>notes</b></a>",
     "<a href=https://python.quantecon.org/_static/x/n.pdf download><b>notes</b></a>"),
    ('<a href="_static/x/notes.pdf">notes</a>', '<a href="https://python.quantecon.org/_static/x/notes.pdf">notes</a>'),
    ("<img src='./_static/x/fig.png'>", "<img src='https://python.quantecon.org/_static/x/fig.png'>"),
    ("[these notes](_static/x/notes.pdf)", "[these notes](https://python.quantecon.org/_static/x/notes.pdf)"),
    ("[n](./_static/x/n.pdf)", "[n](https://python.quantecon.org/_static/x/n.pdf)"),
    # brackets in a download link's text: only the address changes
    ("<a href=_static/x/n.pdf download>notes [PDF]</a>",
     "<a href=https://python.quantecon.org/_static/x/n.pdf download>notes [PDF]</a>"),
])
def test_a_relative_link_to_the_sites_files_is_written_in_full(tmp_path, before, after):
    nb = write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", before)))
    res = run("--url", URL, tmp_path / "nbs")
    assert res.returncode == 0, res.stderr
    assert sources(nb) == [after]
    assert "1 with links" in res.stdout


@pytest.mark.parametrize("text", [
    "[these notes](https://python.quantecon.org/_static/lecture_specific/x/notes.pdf)",
    "[another lecture](other.html)",
    '<a href="#section">here</a>',
    "[data](https://example.org/_static/data.csv)",
    "a path in prose: _static/x/notes.pdf",
    '<a href="https://example.org/_static/x.pdf">x</a>',
    '<img src="foo/_static/x.png">',
    '<img xsrc="_static/x.png">',
])
def test_anything_else_is_left_byte_for_byte(tmp_path, text):
    nb = write(tmp_path / "nbs" / "page.ipynb", None, raw=json.dumps(notebook(("markdown", text)), indent=2))
    before = nb.read_bytes()
    res = run("--url", URL, tmp_path / "nbs")
    assert res.returncode == 0 and nb.read_bytes() == before


def test_a_code_cell_is_not_touched(tmp_path):
    code = 'open("_static/x/data.csv")  # <a href=_static/x/notes.pdf>'
    nb = write(tmp_path / "nbs" / "page.ipynb", notebook(("code", code), ("markdown", "[n](_static/x/n.pdf)")))
    run("--url", URL, tmp_path / "nbs")
    assert sources(nb) == [code, "[n](https://python.quantecon.org/_static/x/n.pdf)"]


def test_a_source_kept_as_lines_stays_lines(tmp_path):
    nb = write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", ["Read\n", "[n](_static/x/n.pdf).\n"])))
    run("--url", URL, tmp_path / "nbs")
    cell = json.loads(nb.read_text())["cells"][0]
    assert cell["source"] == ["Read\n", "[n](https://python.quantecon.org/_static/x/n.pdf).\n"]


def test_a_second_run_changes_nothing(tmp_path):
    nb = write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    run("--url", URL, tmp_path / "nbs")
    first = nb.read_bytes()
    res = run("--url", URL, tmp_path / "nbs")
    assert nb.read_bytes() == first and "0 with links" in res.stdout


def test_the_address_comes_from_the_sites_site_yml():
    # dp's notebooks link its own address, the url in its site.yml.
    res = subprocess.run([sys.executable, "-c",
                          "import importlib.machinery,importlib.util,sys;"
                          f"l=importlib.machinery.SourceFileLoader('nl', r'{TOOL}');"
                          "s=importlib.util.spec_from_loader('nl', l);m=importlib.util.module_from_spec(s);l.exec_module(m);"
                          "print(m.site_url('dp'))"], capture_output=True, text=True)
    assert res.stdout.strip() == "https://dynamic-programming.quantecon.org/", res.stderr


def test_a_site_named_by_its_key_takes_its_site_yml_address(tmp_path):
    nb = write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    run("--site", "dp", tmp_path / "nbs")
    assert sources(nb) == ["[n](https://dynamic-programming.quantecon.org/_static/x/n.pdf)"]


def test_a_site_under_a_path_keeps_its_path(tmp_path):
    # As dp was served before its move, and a test double still is.
    nb = write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    run("--url", "https://quantecon.github.io/lecture-dp/", tmp_path / "nbs")
    assert sources(nb) == ["[n](https://quantecon.github.io/lecture-dp/_static/x/n.pdf)"]


@pytest.mark.parametrize("args, code", [
    (["--url", "python.quantecon.org", "DIR"], 2),
    # An http address, or none with no host, is no site's address.
    (["--url", "http://python.quantecon.org/", "DIR"], 2),
    (["--url", "https:///x/", "DIR"], 2),
    (["--url", "https://python quantecon.org/", "DIR"], 2),
    (["--site", "no-such-site", "DIR"], 2),
    (["--url", URL, "MISSING"], 2),
])
def test_a_usage_error_exits_2(tmp_path, args, code):
    (tmp_path / "nbs").mkdir()
    args = [str(tmp_path / "nbs") if a == "DIR" else str(tmp_path / "nope") if a == "MISSING" else a for a in args]
    res = run(*args)
    assert res.returncode == code and "notebook-links:" in res.stderr


def test_a_file_that_is_not_a_notebook_exits_1(tmp_path):
    write(tmp_path / "nbs" / "bad.ipynb", None, raw="not json")
    res = run("--url", URL, tmp_path / "nbs")
    assert res.returncode == 1 and "::error::notebook-links:" in res.stderr


def test_an_address_without_its_last_slash_is_given_one(tmp_path):
    nb = write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    run("--url", "https://quantecon.github.io/lecture-dp", tmp_path / "nbs")
    assert sources(nb) == ["[n](https://quantecon.github.io/lecture-dp/_static/x/n.pdf)"]


def test_a_notebook_in_a_folder_is_rewritten_too(tmp_path):
    nb = write(tmp_path / "nbs" / "sub" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    run("--url", URL, tmp_path / "nbs")
    assert sources(nb) == ["[n](https://python.quantecon.org/_static/x/n.pdf)"]


def test_what_it_cannot_rewrite_is_a_warning_and_the_build_goes_on(tmp_path):
    write(tmp_path / "nbs" / "page.ipynb", notebook(
        ("code", 'pd.read_csv("_static/x/data.csv")'),
        ("markdown", "[n](../_static/x/n.pdf)"),
        ("markdown", "[ok](_static/x/n.pdf) and [ok](https://python.quantecon.org/_static/x/n.pdf)")))
    res = run("--url", URL, tmp_path / "nbs")
    assert res.returncode == 0
    warnings = [l for l in res.stdout.splitlines() if l.startswith("::warning::")]
    assert len(warnings) == 2, res.stdout
    assert "code cell" in warnings[0] and "_static/x/data.csv" in warnings[0]
    assert "markdown cell" in warnings[1] and "../_static/x/n.pdf" in warnings[1]
    assert "relative _static/ reference" in warnings[0]


def test_a_reference_repeated_in_one_kind_of_cell_warns_once(tmp_path):
    write(tmp_path / "nbs" / "page.ipynb", notebook(
        ("code", 'a = "_static/x/data.csv"'), ("code", 'b = "_static/x/data.csv"'),
        ("markdown", "see _static/x/data.csv")))
    res = run("--url", URL, tmp_path / "nbs")
    warnings = [l for l in res.stdout.splitlines() if l.startswith("::warning::")]
    assert len(warnings) == 2 and "code cell" in warnings[0] and "markdown cell" in warnings[1], res.stdout


def test_a_site_ymls_url_is_checked_as_urls_are(tmp_path):
    # One rule for both: site_url passes site.yml's url through address(), as main does --url.
    probe = ("import importlib.machinery,importlib.util,sys,pathlib;"
             f"l=importlib.machinery.SourceFileLoader('nl', r'{TOOL}');"
             "s=importlib.util.spec_from_loader('nl', l);m=importlib.util.module_from_spec(s);l.exec_module(m);"
             f"m.ROOT=pathlib.Path(r'{tmp_path}');sys.exit(m.main(['--site','x',r'{tmp_path}']))")
    site = tmp_path / "sites" / "x"
    site.mkdir(parents=True)
    named = str(site / "site.yml") + ": "
    for url, code, says in (
            ("https://example.org/a", 0, "at https://example.org/a/\n"),
            ("https://example.org", 0, "at https://example.org/\n"),
            (" https://example.org/a/ ", 0, "at https://example.org/a/\n"),
            ("http://example.org/a/", 2, named + "'http://example.org/a/' is not"),
            ("", 2, named + "no url"),
            (123, 2, named + "url is not a string")):
        (site / "site.yml").write_text(f"url: '{url}'\n" if isinstance(url, str) else f"url: {url}\n")
        res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
        assert res.returncode == code and says in (res.stdout if code == 0 else res.stderr), (url, res.stdout, res.stderr)
    # A site.yml that isn't YAML, or isn't UTF-8, is a usage error naming it, and for YAML the
    # line, not a traceback; PyYAML's plain ValueError (an impossible date) names it too.
    for raw, says in ((b"url: https://example.org/\nkey: [unclosed\n", "not valid YAML (line 3: expected ',' or ']'"),
                      (b"url: https://example.org/\n  bad: indent\n",
                       "not valid YAML (line 2: mapping values are not allowed here)"),
                      (b"url: '\xff'\n", "not UTF-8 ("),
                      # A control character: YAML gives a reason, not a problem and its line.
                      (b"url: \x07\n", "not valid YAML (special characters are not allowed)"),
                      # Python's own wording of the date error differs between versions (3.13, 3.14).
                      (b"url: https://example.org/\ndate: 2026-02-30\n", "not valid YAML (ValueError: day "),
                      (b"url: !!bool foo\n", "not valid YAML (KeyError: ")):
        (site / "site.yml").write_bytes(raw)
        res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
        assert res.returncode == 2 and named + says in res.stderr and "Traceback" not in res.stderr, (raw, res.stderr)


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads any file")
def test_an_unreadable_site_yml_is_a_usage_error_naming_it(tmp_path):
    probe = ("import importlib.machinery,importlib.util,sys,pathlib;"
             f"l=importlib.machinery.SourceFileLoader('nl', r'{TOOL}');"
             "s=importlib.util.spec_from_loader('nl', l);m=importlib.util.module_from_spec(s);l.exec_module(m);"
             f"m.ROOT=pathlib.Path(r'{tmp_path}');sys.exit(m.main(['--site','x',r'{tmp_path}']))")
    site = tmp_path / "sites" / "x"
    site.mkdir(parents=True)
    (site / "site.yml").write_text("url: https://example.org/\n")
    # The file unreadable, then its folder unsearchable.
    for target, mode in ((site / "site.yml", 0o644), (site, 0o755)):
        target.chmod(0)
        try:
            res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
        finally:
            target.chmod(mode)
        assert res.returncode == 2 and str(site / "site.yml") + ": not readable (" in res.stderr, (target, res.stderr)
        assert "Traceback" not in res.stderr


@pytest.mark.parametrize("url", [
    "http://example.org/", "https:///x", "https://", "https://example.org/a b/", "see https://example.org/",
    "https://example.org/?q=1", "https://example.org/#top",
    # A query or fragment straight after the host.
    "https://example.org?q=1", "https://example.org#top",
    # What would end the notebook's markdown link or an HTML attribute, in the path or the host.
    "https://example.org/a)b/", "https://example.org/a(b/", 'https://example.org/a"b/', "https://example.org/a'b/",
    "https://example.org/a<b/", "https://example.org/a>b/", "https://example.org/a\\b/",
    "https://exa)mple.org/", "https://exa(mple.org/", 'https://exa"mple.org/', "https://exa'mple.org/",
    "https://exa<mple.org/", "https://exa>mple.org/", "https://exa\\mple.org/",
])
def test_an_address_that_isnt_a_sites_is_refused_naming_url(tmp_path, url):
    (tmp_path / "nbs").mkdir()
    res = run("--url", url, tmp_path / "nbs")
    assert res.returncode == 2 and f"notebook-links: --url: {url!r} is not a site's address" in res.stderr, res.stderr
    assert "no space, query, fragment, parenthesis, quote, angle bracket or backslash" in res.stderr


@pytest.mark.parametrize("given, used", [("https://example.org//", "https://example.org/"),
                                         ("https://example.org/a///", "https://example.org/a/")])
def test_trailing_slashes_become_one(tmp_path, given, used):
    write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    res = run("--url", given, tmp_path / "nbs")
    assert res.returncode == 0 and f"written at {used}\n" in res.stdout, (res.stdout, res.stderr)
    assert f"]({used}_static/x/n.pdf)" in (tmp_path / "nbs" / "page.ipynb").read_text()


def test_a_percent_encoded_parenthesis_is_allowed(tmp_path):
    write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    res = run("--url", "https://example.org/a%28b%29/", tmp_path / "nbs")
    assert res.returncode == 0 and "written at https://example.org/a%28b%29/\n" in res.stdout, res.stderr


def test_spaces_around_a_url_are_dropped_as_site_ymls_are(tmp_path):
    write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](_static/x/n.pdf)")))
    res = run("--url", " https://python.quantecon.org ", tmp_path / "nbs")
    assert res.returncode == 0, res.stderr
    assert "https://python.quantecon.org/_static/x/n.pdf" in (tmp_path / "nbs" / "page.ipynb").read_text()


def test_a_clean_notebook_gives_no_warning(tmp_path):
    write(tmp_path / "nbs" / "page.ipynb", notebook(("markdown", "[n](https://python.quantecon.org/_static/x/n.pdf)")))
    res = run("--url", URL, tmp_path / "nbs")
    assert "::warning::" not in res.stdout
