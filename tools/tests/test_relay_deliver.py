"""tools/relay deliver: the relay's delivery into a checkout of the series
(QuantEcon/project-monorepo#81; A9 to A11), before the workflow commits it.

A scratch series is promoted into the pool with the real ``tools/promote``,
its repository is a git checkout of its mirror (the ``main`` a delivery is
made on), and ``deliver`` overlays the relay of the pool on it. The commit is
then made as ``relay.yml`` makes it, so the check after the delivery
(``diff --delivered``) reads what a merged delivery holds."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from conftest import GIT_ID, git, lecture_text
from test_relay import FIG, FIG2, classes, diff, load_relay, pool_head, relay, relay_repo, site, promoted, tree, transformed

BOT = ("quantecon-lectures[bot]", "1+quantecon-lectures[bot]@users.noreply.github.com")
# GitHub's closing reference: a keyword, a colon or not, then a reference.
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+(?:[\w.-]+/[\w.-]+)?#\d+", re.I)


def series_checkout(repo, key):
    """The series' repository before its first delivery: its mirror's files,
    with a README beside lectures/, committed on main. Returns (checkout, M)."""
    series = repo.root / f"{key}-main"
    shutil.copytree(repo.root / "mirror" / key, series)
    (series / ".pin").unlink(missing_ok=True)
    (series / "README.md").write_text("# The series\n", encoding="utf-8")
    git(series, "init", "-q", "-b", "main")
    git(series, "add", "-A")
    git(series, *GIT_ID, "commit", "-q", "-m", "the series at its cutover")
    return series, git(series, "rev-parse", "HEAD").strip()


def deliver(repo, key, series, at, *args):
    plan = repo.root / "plan.json"
    plan.unlink(missing_ok=True)
    res = relay(repo, "deliver", key, "--into", str(series), "--at", at, "--plan", str(plan), *args)
    return res, (json.loads(plan.read_text(encoding="utf-8")) if plan.is_file() else None)


def commit_delivery(series, plan):
    """Commit the delivery as relay.yml does: the files under lectures/ and
    the record, the plan's message verbatim, its author and date, the App as
    committer. Returns the new commit."""
    git(series, "add", "-A", "--", "lectures", ".relay")
    message = series.parent / "message.txt"
    message.write_text(plan["message"], encoding="utf-8")
    env = {**os.environ, "GIT_AUTHOR_NAME": plan["author"]["name"], "GIT_AUTHOR_EMAIL": plan["author"]["email"],
           "GIT_AUTHOR_DATE": plan["author"]["date"], "GIT_COMMITTER_NAME": BOT[0], "GIT_COMMITTER_EMAIL": BOT[1]}
    subprocess.run(["git", "-C", str(series), "-c", "commit.gpgsign=false", "commit", "-q", "--cleanup=verbatim",
                    "-F", str(message)], env=env, check=True, capture_output=True)
    return git(series, "rev-parse", "HEAD").strip()


def files_of(folder):
    """Every file under ``folder`` but .git's, with its bytes."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(folder).parts}


def status(series):
    return git(series, "status", "--porcelain")


def dp_repo(make_repo, extra=()):
    """test_relay's consumer_repo, with ``extra`` lectures in intermediate,
    dp and both sites, and in dp's own repository a page its contents do not
    list and a file no delivered page names."""
    repo = relay_repo(make_repo)
    repo.lecture("intermediate", "kalman", lecture_text("Kalman", "![k](/_static/lecture_specific/kalman/k.png)"))
    repo.lecture("intermediate", "lqcontrol", lecture_text("LQ", "See {doc}`kalman`.\n\nNew text."))
    repo.mirror_file("intermediate", "_static/lecture_specific/kalman/k.png", FIG2)
    repo.lecture("dp", "kalman", lecture_text("Kalman", "![k](/_static/lecture_specific/kalman/k.png)"))
    repo.mirror_file("dp", "_static/lecture_specific/kalman/k.png", FIG)
    repo.lecture("dp", "lqcontrol", lecture_text("LQ", "See {doc}`intermediate:kalman`.\n\nOld text."))
    for slug in extra:
        for key in ("intermediate", "dp"):
            repo.lecture(key, slug, lecture_text(slug.title()))
    site(repo, "intermediate", ["kalman", "lqcontrol", *extra])
    site(repo, "dp", ["kalman", "lqcontrol", *extra], local_links=True)
    promoted(repo, "intermediate", "dp")
    repo.lecture("dp", "old_page", lecture_text("An old page"))
    repo.mirror_file("dp", "_static/lecture_specific/unused.png", FIG)
    return repo


# --------------------------------------------------------------------------- #
# The overlay, and deletion from the record (A5, A9; E1, E11)                 #
# --------------------------------------------------------------------------- #
def test_the_first_delivery_writes_the_tree_and_its_record_and_leaves_the_rest(make_repo):
    repo = dp_repo(make_repo)
    series, made_on = series_checkout(repo, "dp")
    before = files_of(series)
    at = pool_head(repo)

    res, plan = deliver(repo, "dp", series, at, "--base-at", made_on)

    assert res.returncode == 0, res.stdout + res.stderr
    expected = tree(transformed(repo, "dp", "--at", at, "--base", str(series), "--base-at", made_on))
    after = files_of(series)
    assert {rel: after[f"lectures/{rel}"] for rel in expected} == expected
    # The series' files outside the tree are as they were.
    for rel in ("README.md", "lectures/old_page.md", "lectures/_static/lecture_specific/unused.png"):
        assert after[rel] == before[rel]
    assert plan["changed"] and plan["record"] and plan["deleted"] == []
    assert plan["paths"] == sorted(plan["written"] + [".relay/delivered.json"])
    assert "lectures/lqcontrol.md" in plan["written"] and "lectures/kalman.md" not in plan["written"]
    assert plan["unchanged"] == len(expected) - len(plan["written"])
    record = json.loads((series / ".relay" / "delivered.json").read_text(encoding="utf-8"))
    assert record["site"] == "dp" and record["files"] == sorted(f"lectures/{rel}" for rel in expected)
    assert set(after) - set(before) == {".relay/delivered.json"}
    # Committed as the workflow commits it, the check after the delivery is clean.
    commit_delivery(series, plan)
    res, report = diff(repo, "dp", "--at", at, "--against", str(series), "--delivered", made_on, "--strict")
    assert res.returncode == 0, res.stdout
    assert classes(report) == [("unlisted", "lectures/old_page.md"),
                               ("unused", "lectures/_static/lecture_specific/unused.png")]


def test_a_delivery_deletes_only_what_the_last_record_lists_and_the_tree_lacks(make_repo):
    """E11: a lecture dropped from the site's contents is deleted, and only
    it: a page or file the series has that no delivery wrote stays, and a
    recorded file someone already removed is no error."""
    repo = dp_repo(make_repo, extra=("gone",))
    series, made_on = series_checkout(repo, "dp")
    res, plan = deliver(repo, "dp", series, pool_head(repo), "--base-at", made_on)
    assert res.returncode == 0, res.stderr
    first = commit_delivery(series, plan)
    (series / "lectures" / "gone.md").unlink()
    git(series, *GIT_ID, "commit", "-q", "-am", "a person removes a delivered file")
    made_on = git(series, "rev-parse", "HEAD").strip()
    assert first != made_on

    toc = repo.root / "sites" / "dp" / "_toc.yml"
    toc.write_text(toc.read_text(encoding="utf-8").replace("  - file: lqcontrol\n", "").replace("  - file: gone\n", ""),
                   encoding="utf-8")
    at = pool_head(repo)
    res, plan = deliver(repo, "dp", series, at, "--base-at", made_on)

    assert res.returncode == 0, res.stdout + res.stderr
    assert plan["deleted"] == ["lectures/lqcontrol.md"] and plan["changed"]
    assert plan["paths"] == sorted(plan["written"] + plan["deleted"] + [".relay/delivered.json"])
    assert not (series / "lectures" / "lqcontrol.md").exists()
    for rel in ("old_page.md", "_static/lecture_specific/unused.png", "kalman.md", "intro.md"):
        assert (series / "lectures" / rel).is_file(), rel
    record = json.loads((series / ".relay" / "delivered.json").read_text(encoding="utf-8"))
    assert "lectures/lqcontrol.md" not in record["files"] and "lectures/gone.md" not in record["files"]
    assert "lectures/kalman.md" in record["files"]
    commit_delivery(series, plan)
    res, _ = diff(repo, "dp", "--at", at, "--against", str(series), "--delivered", made_on, "--strict")
    assert res.returncode == 0, res.stdout


@pytest.mark.parametrize("record, error", [
    ({"site": "intro", "files": []}, "records deliveries of 'intro', not dp"),
    ({"site": "dp", "files": ["README.md"]}, "lists 'README.md', which is not under lectures/"),
    ({"site": "dp", "files": ["lectures/../README.md"]}, "is not a relative path inside its folder"),
    ({"site": "dp", "files": ["lectures/"]}, "which is not under lectures/"),
    ({"site": "dp", "files": "lectures/kalman.md"}, "holds no list of files"),
    ({"site": "dp"}, "holds no list of files"),
    ("not JSON", "is not JSON"),
])
def test_a_record_that_is_not_this_sites_stops_the_delivery_before_anything_is_written(make_repo, record, error):
    repo = dp_repo(make_repo)
    series, made_on = series_checkout(repo, "dp")
    (series / ".relay").mkdir()
    (series / ".relay" / "delivered.json").write_text(record if isinstance(record, str) else json.dumps(record),
                                                     encoding="utf-8")
    git(series, "add", "-A")
    git(series, *GIT_ID, "commit", "-q", "-m", "a record")
    made_on = git(series, "rev-parse", "HEAD").strip()

    res, plan = deliver(repo, "dp", series, pool_head(repo), "--base-at", made_on)

    assert res.returncode == 2 and error in res.stderr, res.stderr
    assert status(series) == "" and plan is None


@pytest.mark.parametrize("where", ["a delivered file", "a folder on the way", "the record's folder",
                                   "the record's folder, holding no record", "the record", "a recorded file to delete"])
def test_a_link_in_the_way_stops_the_delivery_before_anything_is_written(make_repo, tmp_path, where):
    """The relay never writes, or deletes, through a link: a link planted in
    the checkout could otherwise send a write outside it."""
    repo = dp_repo(make_repo)
    series, made_on = series_checkout(repo, "dp")
    if where == "a recorded file to delete":
        (series / ".relay").mkdir()
        (series / ".relay" / "delivered.json").write_text(
            json.dumps({"site": "dp", "files": ["lectures/planted.md"]}), encoding="utf-8")
        git(series, "add", "-A")
        git(series, *GIT_ID, "commit", "-q", "-m", "a record")
        made_on = git(series, "rev-parse", "HEAD").strip()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "lqcontrol.md").write_text("outside\n", encoding="utf-8")
    (outside / "delivered.json").write_text(json.dumps({"site": "dp", "files": []}), encoding="utf-8")
    (tmp_path / "empty").mkdir()
    link, to = {
        "a delivered file": ("lectures/lqcontrol.md", outside / "lqcontrol.md"),
        "a folder on the way": ("lectures/_static", outside),
        "the record's folder": (".relay", outside),
        # read_record finds no record there; only the overlay's check stops the write through the link.
        "the record's folder, holding no record": (".relay", tmp_path / "empty"),
        "the record": (".relay/delivered.json", outside / "delivered.json"),
        "a recorded file to delete": ("lectures/planted.md", outside / "lqcontrol.md"),
    }[where]
    path = series / link
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(to)
    before, outside_before, empty_before = files_of(series), files_of(outside), files_of(tmp_path / "empty")

    res, plan = deliver(repo, "dp", series, pool_head(repo), "--base-at", made_on)

    assert res.returncode == 2 and "is a link, or is reached through one" in res.stderr, res.stderr
    assert files_of(outside) == outside_before and files_of(series) == before and plan is None
    assert files_of(tmp_path / "empty") == empty_before


# --------------------------------------------------------------------------- #
# The lint (#81's safeguards; E8)                                             #
# --------------------------------------------------------------------------- #
CONFIG = (
    "title: dp\n"
    "sphinx:\n"
    "  config:\n"
    "    intersphinx_mapping:\n"
    "      intermediate:\n"
    "        - https://python.quantecon.org/\n"
    "        - null\n"
)


def hand_tree(pages, files=(), toc=None, unresolved=()):
    """A tree as the transform makes one: ``pages`` (name -> text) at the top
    of lectures/, ``files`` beside them, its contents (listing every page
    unless ``toc`` is given) and its configuration."""
    RELAY = load_relay()
    t = RELAY.Tree("dp")
    names = [name[:-3] for name in pages if name != "intro.md"]
    toc = toc if toc is not None else "format: jb-book\nroot: intro\nchapters:\n" + "".join(
        f"  - file: {n}\n" for n in names)
    t.put("_toc.yml", toc.encode(), "toc", "test")
    t.put("_config.yml", CONFIG.encode(), "config", "test")
    t.put("intro.md", b"# dp\n", "page", "test")
    for name, text in pages.items():
        t.put(name, text.encode(), "lecture", "test")
    for rel in files:
        t.put(rel, b"x", "file", "test")
    t.unresolved = list(unresolved)
    t.bib_path = "_static/quant-econ.bib"
    return RELAY, t


def rules(problems):
    return sorted({(rule, path) for rule, path, _ in problems})


@pytest.mark.parametrize("text, files, found", [
    ("```{include} _admonition/gpu.md\n```\n", (), [("missing", "lec.md")]),
    ("```{include} _admonition/gpu.md\n```\n", ("_admonition/gpu.md",), []),
    ("```{include} ../outside.md\n```\n", (), [("missing", "lec.md")]),
    ("```{figure} /_static/lecture_specific/lec/f.png\n```\n", (), [("missing", "lec.md")]),
    ("![a figure](_static/lecture_specific/lec/f.png)\n", ("_static/lecture_specific/lec/f.png",), []),
    ("{download}`notes <_static/lecture_specific/lec/n.pdf>`\n", (), [("missing", "lec.md")]),
    # Found by pattern alone, and in neither the tree nor the series: not a file.
    ("```{code-cell} ipython3\nsave('_static/lecture_specific/lec/out.csv')\n```\n", (), []),
    ("[a page](other.html)\n", (), []),
    ("See {doc}`kalman` and {doc}`intermediate:kalman`.\n", (), []),
    ("See {doc}`nowhere:kalman`.\n", (), [("prefix", "lec.md")]),
    ("See {doc}`the filter <nowhere:kalman>`.\n", (), [("prefix", "lec.md")]),
    ("See {ref}`intermediate:a-label` and {ref}`a label <intermediate:a-label>`.\n", (), []),
    ("See {ref}`nowhere:a-label`.\n", (), [("prefix", "lec.md")]),
    # A label with a colon that a delivered page defines is a label, not a prefix.
    ("(heavy-tail:defn)=\n## A section\n\nSee {ref}`below <heavy-tail:defn>`.\n", (), []),
    # A prefix in code or an inline literal is not a link.
    ("```{code-cell} ipython3\nx = '{doc}`nowhere:kalman`'\n```\n\n``{doc}`nowhere:k` ``\n", (), []),
    ("![a figure](_static/_shared/f.png)\n", ("_static/_shared/f.png",), [("shared", "_static/_shared/f.png"),
                                                                          ("shared", "lec.md")]),
    ("![a figure](_static/_shared/f.png)\n", (), [("missing", "lec.md"), ("shared", "lec.md")]),
])
def test_the_lint_refuses_a_missing_file_an_unknown_prefix_and_a_shared_path(text, files, found):
    RELAY, t = hand_tree({"lec.md": lecture_text("A lecture", text)}, files)
    assert rules(RELAY.lint(t)) == found


def test_a_file_found_by_pattern_that_the_series_holds_and_the_tree_lacks_is_refused(tmp_path):
    """The check after the delivery reads such a file as ``used``, an
    unexplained difference: the lint refuses it before the merge."""
    text = "```{code-cell} ipython3\ndf = read('_static/lecture_specific/lec/data.csv')\n```\n"
    RELAY, t = hand_tree({"lec.md": lecture_text("A lecture", text)})
    series = tmp_path / "lectures"
    assert RELAY.lint(t, series) == []
    (series / "_static" / "lecture_specific" / "lec").mkdir(parents=True)
    (series / "_static" / "lecture_specific" / "lec" / "data.csv").write_text("a\n", encoding="utf-8")
    problems = RELAY.lint(t, series)
    assert rules(problems) == [("missing", "lec.md")] and "the series holds a copy" in problems[0][2]


def test_the_delivery_lints_against_the_series_it_is_made_on(make_repo):
    """deliver gives the lint the checkout's lectures/: a pool lecture that
    names, by pattern alone, a file the series holds and the tree lacks is
    refused before anything is written."""
    repo = relay_repo(make_repo)
    repo.lecture("intermediate", "kalman", lecture_text("Kalman"))
    site(repo, "intermediate", ["kalman"])
    promoted(repo, "intermediate")
    lecture = repo.pool("kalman.md")
    lecture.write_text(lecture.read_text(encoding="utf-8")
                       + "```{code-cell} ipython3\ndf = read('_static/lecture_specific/kalman/data.csv')\n```\n",
                       encoding="utf-8")
    series, _ = series_checkout(repo, "intermediate")
    (series / "lectures" / "_static" / "lecture_specific" / "kalman").mkdir(parents=True)
    (series / "lectures" / "_static" / "lecture_specific" / "kalman" / "data.csv").write_text("a\n", encoding="utf-8")
    git(series, "add", "-A")
    git(series, *GIT_ID, "commit", "-q", "-m", "a file the pool does not hold")
    made_on = git(series, "rev-parse", "HEAD").strip()

    res, plan = deliver(repo, "intermediate", series, pool_head(repo), "--base-at", made_on)

    assert res.returncode == 1, res.stdout + res.stderr
    assert [(p["rule"], p["path"]) for p in plan["lint"]] == [("missing", "lectures/kalman.md")]
    assert "the series holds a copy" in plan["lint"][0]["detail"] and status(series) == ""


def test_the_lint_refuses_a_contents_entry_with_no_file_and_an_unresolved_citation():
    toc = "format: jb-book\nroot: intro\nchapters:\n  - file: lec\n  - file: nofile\n"
    RELAY, t = hand_tree({"lec.md": lecture_text("A lecture")}, toc=toc)
    assert rules(RELAY.lint(t)) == [("contents", "_toc.yml")]
    RELAY, t = hand_tree({"lec.md": lecture_text("A lecture")}, toc=toc.replace("root: intro", "root: home"))
    assert rules(RELAY.lint(t)) == [("contents", "_toc.yml")]
    RELAY, t = hand_tree({"lec.md": lecture_text("A lecture", "{cite}`nokey`")}, unresolved=["nokey"])
    assert rules(RELAY.lint(t)) == [("cite", "_static/quant-econ.bib")]


@pytest.mark.parametrize("plant, rule", [
    ("```{include} _admonition/missing.md\n```\n", "missing"),
    ("See {doc}`nowhere:kalman`.\n", "prefix"),
])
def test_a_lint_refusal_writes_nothing(make_repo, plant, rule):
    """E8, by the tool: a planted case in a pool lecture is refused, and the
    checkout is left as it was (the workflow then fails before any token)."""
    repo = relay_repo(make_repo)
    repo.lecture("intermediate", "kalman", lecture_text("Kalman"))
    site(repo, "intermediate", ["kalman"])
    promoted(repo, "intermediate")
    lecture = repo.pool("kalman.md")
    lecture.write_text(lecture.read_text(encoding="utf-8") + plant, encoding="utf-8")
    series, made_on = series_checkout(repo, "intermediate")

    res, plan = deliver(repo, "intermediate", series, pool_head(repo), "--base-at", made_on)

    assert res.returncode == 1, res.stdout + res.stderr
    assert "Refused by the lint (nothing written)" in res.stdout and f"[{rule}] lectures/kalman.md" in res.stdout
    assert [p["rule"] for p in plan["lint"]] == [rule] and plan["changed"] is False and plan["written"] == []
    assert status(series) == ""


def test_the_lint_is_clean_on_the_round_trip_of_every_series(make_repo):
    """A tree the transform makes of promoted series, with an include, a
    figure, a shared figure moved back and a prefixed link, passes."""
    repo = relay_repo(make_repo)
    for key in ("intro", "intermediate"):
        repo.lecture(key, "lec", lecture_text("A lecture", "```{include} _admonition/gpu.md\n```\n\n"
                                              "![f](/_static/lecture_specific/lec/f.png)\n\n"
                                              "See {doc}`intro:lec`.\n"))
        repo.mirror_file(key, "_admonition/gpu.md", "GPU\n")
        repo.mirror_file(key, "_static/lecture_specific/lec/f.png", FIG)
        site(repo, key, ["lec"])
    promoted(repo, "intro", "intermediate")
    RELAY = load_relay()
    for key in ("intro", "intermediate"):
        t = RELAY.transform(key, repo.root, repo.root / "mirror" / key)
        assert RELAY.lint(t, repo.root / "mirror" / key / "lectures") == [], key


# --------------------------------------------------------------------------- #
# The title, the trailer and the author (A11)                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("title, neutral", [
    ("Fix #12: a typo in kalman (#34)", "QuantEcon/lectures#12: a typo in kalman (QuantEcon/lectures#34)"),
    ("fixes a typo", "A typo"),
    ("Fix: a typo", "A typo"),
    ("FIXED : a typo", "A typo"),
    ("kalman: closes #3, resolves: #4", "kalman: QuantEcon/lectures#3, QuantEcon/lectures#4"),
    ("Close #1 Closed #2 resolve #3 Resolved #4 fix #5 fixed #6", ("QuantEcon/lectures#1 QuantEcon/lectures#2 "
     "QuantEcon/lectures#3 QuantEcon/lectures#4 QuantEcon/lectures#5 QuantEcon/lectures#6")),
    ("Cause and fix: QuantEcon/workspace-lectures#41", "Cause and QuantEcon/workspace-lectures#41"),
    ("Lecture (fixes #9)", "Lecture (QuantEcon/lectures#9)"),
    # Words that only hold a keyword, paths, and references already qualified stay as they are.
    ("closed-form prefix fixed-point fixture enclosed", "closed-form prefix fixed-point fixture enclosed"),
    ("QuantEcon/lectures#5 and other/repo#6 at path#7 &#39;", "QuantEcon/lectures#5 and other/repo#6 at path#7 &#39;"),
    # After a slash, GitHub may still read a keyword, so it goes too.
    ("tools/fix: #5", "tools/ QuantEcon/lectures#5"),
    ("Update kalman", "Update kalman"),
    # A keyword ending a hyphenated word goes, with its hyphen, before a reference; elsewhere it stays.
    ("hot-fix #12", "hot QuantEcon/lectures#12"),
    ("re-fix: #12 and auto-close #5", "re QuantEcon/lectures#12 and auto QuantEcon/lectures#5"),
    ("bug-fix QuantEcon/lecture-dp#3", "bug QuantEcon/lecture-dp#3"),
    ("a hot-fix for kalman", "a hot-fix for kalman"),
    ("fix-up #3", "fix-up QuantEcon/lectures#3"),
])
def test_the_title_is_neutralised(title, neutral):
    RELAY = load_relay()
    assert RELAY.neutralise(title) == neutral
    assert RELAY.neutralise(neutral) == neutral
    assert not CLOSES.search(neutral)


def pool_commit_as(repo, subject):
    """Commit the pool as a merged pull request lands: its author, the date
    it was written, GitHub as committer."""
    if not (repo.root / ".git").exists():
        git(repo.root, "init", "-q", "-b", "main")
    git(repo.root, "add", "-A", "lectures", "sites", "sync")
    env = {**os.environ, "GIT_AUTHOR_NAME": "Ada Author", "GIT_AUTHOR_EMAIL": "ada@example.org",
           "GIT_AUTHOR_DATE": "2026-12-01T10:00:00+11:00", "GIT_COMMITTER_NAME": "GitHub",
           "GIT_COMMITTER_EMAIL": "noreply@github.com"}
    subprocess.run(["git", "-C", str(repo.root), "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty",
                    "-m", subject], env=env, check=True, capture_output=True)
    return git(repo.root, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("subject, title, pr", [
    ("Fixes: #12, closes QuantEcon/lectures#13 and resolve #14 (#34)",
     "QuantEcon/lectures#12, QuantEcon/lectures#13 and QuantEcon/lectures#14 (QuantEcon/lectures#34)", 34),
    ("Merge pull request #35 from someone/fix-kalman", "Merge pull request QuantEcon/lectures#35 from someone/fix-kalman",
     35),
    ("A commit pushed to main", "A commit pushed to main", None),
    ("fix", None, None),
])
def test_one_commit_as_the_monorepo_commits_author_with_the_trailer(make_repo, subject, title, pr):
    repo = dp_repo(make_repo)
    series, made_on = series_checkout(repo, "dp")
    at = pool_commit_as(repo, subject)

    res, plan = deliver(repo, "dp", series, at, "--base-at", made_on)

    assert res.returncode == 0, res.stderr
    title = title or f"Relay of QuantEcon/lectures@{at[:7]}"
    marker = f"Relayed-from: QuantEcon/lectures@{at}" + (f" (QuantEcon/lectures#{pr})" if pr else "")
    assert plan["title"] == title and plan["pr"] == pr and plan["pool_commit"] == at
    assert plan["message"] == f"{title}\n\n{marker}\n"
    assert plan["author"] == {"name": "Ada Author", "email": "ada@example.org", "date": "2026-12-01T10:00:00+11:00"}
    delivered = commit_delivery(series, plan)
    assert git(series, "rev-list", "--count", f"{made_on}..{delivered}").strip() == "1"
    log = git(series, "log", "-1", "--format=%an <%ae>%n%aI%n%cn%n%s%n%(trailers:key=Relayed-from,valueonly)")
    assert log.strip().splitlines() == ["Ada Author <ada@example.org>", "2026-12-01T10:00:00+11:00", BOT[0], title,
                                marker[len("Relayed-from: "):]]
    assert not CLOSES.search(git(series, "log", "-1", "--format=%B"))


# --------------------------------------------------------------------------- #
# Nothing to deliver (E5)                                                     #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("base_at", [True, False])
def test_a_second_delivery_of_the_same_commit_changes_nothing(make_repo, base_at):
    repo = dp_repo(make_repo)
    series, made_on = series_checkout(repo, "dp")
    at = pool_head(repo)
    res, plan = deliver(repo, "dp", series, at, "--base-at", made_on)
    assert res.returncode == 0 and plan["changed"]
    made_on = commit_delivery(series, plan)
    record = (series / ".relay" / "delivered.json").stat().st_mtime_ns

    res, plan = deliver(repo, "dp", series, at, *(["--base-at", made_on] if base_at else []))

    assert res.returncode == 0, res.stderr
    assert "nothing to deliver: the series already holds the tree" in res.stdout
    assert (plan["changed"], plan["written"], plan["deleted"], plan["record"], plan["paths"]) == (False, [], [], False, [])
    assert status(series) == ""
    assert (series / ".relay" / "delivered.json").stat().st_mtime_ns == record


def test_deliver_needs_the_pool_commit(make_repo):
    repo = dp_repo(make_repo)
    series, _ = series_checkout(repo, "dp")
    res = relay(repo, "deliver", "dp", "--into", str(series))
    assert res.returncode == 2 and "the following arguments are required: --at" in res.stderr
    res, _ = deliver(repo, "dp", series, " ")
    assert res.returncode == 2 and "--at is empty: it needs a commit" in res.stderr
    res, _ = deliver(repo, "dp", repo.root / "nowhere", pool_head(repo))
    assert res.returncode == 2 and "has no lectures/ folder of its own" in res.stderr
