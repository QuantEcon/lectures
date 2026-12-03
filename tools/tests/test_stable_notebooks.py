"""tools/stable-notebooks: the same notebook from the same lecture, every build
(QuantEcon/project-monorepo#149).

The fixtures stand in for sphinx-tojupyter's output: nbformat 4.5 notebooks,
written as nbformat writes them, with random cell ids and a build date. No
build is run.
"""

from __future__ import annotations

import copy
import importlib.machinery
import importlib.util
import json
import re
import subprocess
import sys
import uuid

import pytest

from conftest import TOOLS_DIR

TOOL = TOOLS_DIR / "stable-notebooks"
# nbformat 4.5's rule for a cell id.
VALID_ID = re.compile(r"^[a-zA-Z0-9-_]{1,64}$")


def load():
    loader = importlib.machinery.SourceFileLoader("stable_notebooks", str(TOOL))
    spec = importlib.util.spec_from_loader("stable_notebooks", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def cell(kind, *lines):
    c = {"cell_type": kind, "id": uuid.uuid4().hex[:8], "metadata": {}, "source": list(lines)}
    if kind == "code":
        c.update(execution_count=None, outputs=[])
    return c


def build(cells, minor=5, date=1764720000.123):
    """One build of a notebook: fresh random ids, as sphinx-tojupyter gives."""
    cells = copy.deepcopy(cells)
    for c in cells:
        if minor >= 5:
            c["id"] = uuid.uuid4().hex[:8]
        else:
            c.pop("id", None)
    metadata = {"filename": "page.md", "kernelspec": {"display_name": "Python", "language": "python3", "name": "python3"},
                "title": "A page"}
    if date is not None:
        metadata["date"] = date
    return {"cells": cells, "metadata": metadata, "nbformat": 4, "nbformat_minor": minor}


def write(path, nb):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(nb, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    return path


def run(*dirs):
    return subprocess.run([sys.executable, str(TOOL), *map(str, dirs)], capture_output=True, text=True)


PAGE = [
    cell("markdown", "# A page\n", "\n", "Some text with an é."),
    cell("code", "import numpy as np\n", "x = np.ones(3)"),
    cell("markdown", "More text."),
    cell("code", "print(x)"),
]


def test_two_builds_of_the_same_lecture_become_byte_identical(tmp_path):
    a = write(tmp_path / "a" / "lectures" / "page.ipynb", build(PAGE))
    b = write(tmp_path / "b" / "lectures" / "page.ipynb", build(PAGE, date=1764723600.5))
    assert a.read_bytes() != b.read_bytes()

    res = run(tmp_path / "a", tmp_path / "b")

    assert res.returncode == 0, res.stderr
    assert a.read_bytes() == b.read_bytes()
    assert "2 notebook(s) read, 2 given content ids" in res.stdout


def test_only_the_ids_and_the_build_date_change(tmp_path):
    original = build(PAGE)
    path = write(tmp_path / "page.ipynb", original)

    assert run(tmp_path).returncode == 0
    after = json.loads(path.read_text(encoding="utf-8"))

    assert "date" not in after["metadata"]
    expected = copy.deepcopy(original)
    del expected["metadata"]["date"]
    for c, e in zip(after["cells"], expected["cells"]):
        e["id"] = c["id"]
    assert after == expected
    # Written as nbformat writes it, non-ASCII text kept as it is.
    assert path.read_text(encoding="utf-8") == json.dumps(after, indent=1, sort_keys=True, ensure_ascii=False)
    assert "é" in path.read_text(encoding="utf-8")


def test_ids_are_valid_and_unique_and_a_repeated_cell_is_numbered(tmp_path):
    cells = PAGE + [cell("code", "print(x)"), cell("code", "print(x)"), cell("markdown", "print(x)")]
    path = write(tmp_path / "page.ipynb", build(cells))

    assert run(tmp_path).returncode == 0
    ids = [c["id"] for c in json.loads(path.read_text(encoding="utf-8"))["cells"]]

    assert all(VALID_ID.match(i) for i in ids)
    assert len(set(ids)) == len(ids)
    # The fourth cell's source comes twice more as code, and once as markdown,
    # which is another cell type, so another id.
    assert ids[4] == ids[3] + "-2"
    assert ids[5] == ids[3] + "-3"
    assert "-" not in ids[6] and ids[6] != ids[3]


def test_inserting_a_cell_moves_no_other_id():
    tool = load()
    before = [c["id"] for c in tool.stabilise(build(PAGE))["cells"]]
    changed = build(PAGE)
    changed["cells"].insert(1, cell("markdown", "A new paragraph."))

    after = [c["id"] for c in tool.stabilise(changed)["cells"]]

    assert after[:1] + after[2:] == before


def test_editing_a_cell_changes_its_id_alone():
    tool = load()
    before = [c["id"] for c in tool.stabilise(build(PAGE))["cells"]]
    edited = build(PAGE)
    edited["cells"][2]["source"] = ["Changed text."]

    after = [c["id"] for c in tool.stabilise(edited)["cells"]]

    assert [a == b for a, b in zip(after, before)] == [True, True, False, True]


def test_the_id_is_the_same_for_a_source_stored_as_one_string_or_as_lines():
    tool = load()
    as_lines = {"cell_type": "code", "source": ["a = 1\n", "b = 2"]}
    as_string = {"cell_type": "code", "source": "a = 1\nb = 2"}

    assert tool.content_id(as_lines) == tool.content_id(as_string)


def test_a_notebook_before_nbformat_4_5_gets_no_ids(tmp_path):
    path = write(tmp_path / "page.ipynb", build(PAGE, minor=4))

    assert run(tmp_path).returncode == 0
    after = json.loads(path.read_text(encoding="utf-8"))

    assert all("id" not in c for c in after["cells"])
    assert "date" not in after["metadata"]


def test_a_stable_notebook_is_left_as_it_is(tmp_path):
    path = write(tmp_path / "page.ipynb", build(PAGE))
    assert run(tmp_path).returncode == 0
    first = path.read_bytes()
    mtime = path.stat().st_mtime_ns

    res = run(tmp_path)

    assert res.returncode == 0
    assert path.read_bytes() == first
    assert path.stat().st_mtime_ns == mtime
    assert "1 notebook(s) read, 0 given content ids" in res.stdout


def test_a_notebook_written_with_unsorted_keys_is_written_back_sorted(tmp_path):
    nb = build(PAGE)
    path = tmp_path / "page.ipynb"
    path.write_text(json.dumps({"nbformat_minor": nb["nbformat_minor"], "cells": nb["cells"],
                                "nbformat": 4, "metadata": nb["metadata"]}, indent=1, ensure_ascii=False),
                    encoding="utf-8")

    assert run(tmp_path).returncode == 0
    text = path.read_text(encoding="utf-8")

    assert text == json.dumps(json.loads(text), indent=1, sort_keys=True, ensure_ascii=False)


def test_a_file_that_is_not_utf8_fails_the_step_and_names_it(tmp_path):
    (tmp_path / "bad.ipynb").write_bytes(b"\xff\xfe{}")

    res = run(tmp_path)

    assert res.returncode == 1
    assert "bad.ipynb: not UTF-8" in res.stderr


@pytest.mark.parametrize("text", ["not json", json.dumps({"metadata": {}})])
def test_a_file_that_is_not_a_notebook_fails_the_step(tmp_path, text):
    (tmp_path / "bad.ipynb").write_text(text, encoding="utf-8")

    res = run(tmp_path)

    assert res.returncode == 1
    assert "::error::stable-notebooks:" in res.stderr


def test_a_missing_directory_is_an_error(tmp_path):
    res = run(tmp_path / "nowhere")

    assert res.returncode == 2
    assert "is not a directory" in res.stderr
