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


def load():
    loader = importlib.machinery.SourceFileLoader("consumer_expected", str(TOOL))
    spec = importlib.util.spec_from_loader("consumer_expected", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


CE = load()


def toc(*chapters, root="intro"):
    return yaml.safe_dump({"format": "jb-book", "root": root,
                           "parts": [{"caption": "Part", "numbered": True,
                                      "chapters": [{"file": c} for c in chapters]}]})


def repo(tmp_path, series=("a", "b", "c"), site=("a", "b", "c"), pool=None, copies=None):
    """A site `dp` whose series lists `series`, the site `site`; the pool's and
    the series' copies of each lecture (the same unless given)."""
    (tmp_path / "sites" / "dp").mkdir(parents=True)
    (tmp_path / "sites" / "dp" / "_toc.yml").write_text(toc(*site))
    (tmp_path / "sites" / "dp" / "intro.md").write_text("# Intro\n")
    mirror = tmp_path / "mirror" / "dp" / "lectures"
    mirror.mkdir(parents=True)
    (mirror / "_toc.yml").write_text(toc(*series))
    (tmp_path / "lectures").mkdir()
    for s in set(series) | set(site):
        text = f"(sec-{s})=\n# Lecture {s}\n\nText.\n"
        (tmp_path / "lectures" / f"{s}.md").write_text((pool or {}).get(s, text))
        if s in series:
            (mirror / f"{s}.md").write_text((copies or {}).get(s, text))
    return tmp_path


def by_reason(entries, word):
    return [e for e in entries if word in e["reason"]]


def test_identical_copies_and_contents_need_no_entry(tmp_path):
    assert CE.entries("dp", repo(tmp_path)) == []


def test_a_differing_copy_covers_its_page_on_the_source_checks_alone(tmp_path):
    root = repo(tmp_path, copies={"b": "(sec-b)=\n# Lecture b\n\nOld text.\n\n(old-label)=\n"})
    found = CE.entries("dp", root)
    [entry] = by_reason(found, "copy of b differs")
    assert entry["pages"] == ["b.html", "_notebooks/b.ipynb"]
    assert set(entry["checks"]) == set(CE.SOURCE_CHECKS)
    for blocking in ("warnings", "inventory", "targets", "canonical", "redirects", "source-link"):
        assert blocking not in entry["checks"]
    [labels] = by_reason(found, "labels")
    pattern = re.compile(labels["lines"])
    assert pattern.search("std:label old-label") and pattern.search("std:label sec-b")
    assert pattern.search("std:label b-solution-1")
    assert not pattern.search("std:label sec-a") and not pattern.search("std:label a-solution-1")


def test_an_added_lecture_moves_the_chapters_after_it(tmp_path):
    root = repo(tmp_path, series=("a", "b", "c"), site=("a", "new", "b", "c"))
    found = CE.entries("dp", root)
    [inventory] = by_reason(found, "new: the site lists it")
    assert inventory["checks"] == ["inventory"] and inventory["pages"] == ["new.html", "_notebooks/new.ipynb"]
    [nav] = by_reason(found, "navigation")
    assert re.search(nav["lines"], "new.html") and not re.search(nav["lines"], "b.html")
    assert by_reason(found, "root page")[0]["pages"] == ["intro.html", "_notebooks/intro.ipynb"]
    assert by_reason(found, "general index")[0]["pages"] == ["genindex.html"]
    moved = {e["pages"][0]: e["normalise"] for e in by_reason(found, "is chapter")}
    assert set(moved) == {"b.html", "c.html"}  # a keeps chapter 1
    b = re.compile(moved["b.html"])
    assert b.sub("~", "2.1.") == "~.1." and b.sub("~", "3.1.") == "~.1." and b.sub("~", "(3.7)") == "(~.7)"
    assert b.sub("~", "4.1.") == "4.1." and b.sub("~", "0.25") == "0.25" and b.sub("~", "12.3") == "12.3"
    [refs] = by_reason(found, "reference to an equation")
    r = re.compile(refs["normalise"])
    assert r.sub("~", "see (3.2) and (4.1)") == "see (~.2) and (~.1)"
    assert r.sub("~", "(1.2)") == "(1.2)" and r.sub("~", "a 3.2 value") == "a 3.2 value"


def test_without_the_mirror_it_says_to_sync_first(tmp_path):
    root = repo(tmp_path)
    (root / "mirror" / "dp" / "lectures" / "_toc.yml").unlink()
    with pytest.raises(FileNotFoundError, match="tools/sync dp"):
        CE.entries("dp", root)
    res = subprocess.run([sys.executable, str(TOOL), "--site", "no-such-site"], capture_output=True, text=True)
    assert res.returncode == 2 and "consumer-expected:" in res.stderr


def page(text, outputs=()):
    body = "".join(f"<p>{t}</p>" for t in text) + "".join(
        f'<div class="cell_output"><pre>{o}</pre></div>' for o in outputs)
    return f"<html><body><main><article>{body}</article></main></body></html>"


def test_with_site_compare_a_differing_copy_is_expected_but_a_new_warning_still_blocks(tmp_path):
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
    # The new output block is structure, which the source difference explains;
    # the warning in it is not.
    assert got == [("outputs", "reported"), ("structure", "expected"), ("text", "expected"),
                   ("warnings", "defect")], got
    assert res.returncode == 1
