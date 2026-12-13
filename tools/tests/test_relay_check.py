"""tools/relay-check: the relay's daily diff for each series not cut over, and
the watch after a cutover (QuantEcon/project-monorepo#81 and #82; the cutover
checklist's E1).

Each test runs a copy of the tool in a scratch repository, with the real
``tools/promote`` (which reads the manifest's classes and marks) and a
stand-in ``tools/relay`` that writes the report a test gives it. GitHub is a
stand-in ``gh`` on PATH that keeps the repository's issues in a file and
answers the API reads a test gives it. The watch reads a series from a local
git repository (``--checkout``), so nothing reaches the network."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GIT_ID, TOOLS_DIR, git

PIN_DATE = "2027-01-04"
APP = "quantecon-lectures[bot]"
APP_EMAIL = "338340370+quantecon-lectures[bot]@users.noreply.github.com"
TRAILER = "Relayed-from: QuantEcon/lectures@" + "a" * 40 + " (QuantEcon/lectures#200)"

FAKE_RELAY = r'''
import json, os, sys
args = sys.argv[1:]
assert args[0] == "diff" and args[2] == "--strict" and args[3] == "--json", args
plan = json.loads(os.environ["FAKE_RELAY"]).get(args[1], {"rc": 0})
print(f"fake relay diff {args[1]}")
if plan.get("report", True) is not None:
    diffs = plan.get("differences", [])
    shown = [d for d in diffs if d["class"] not in ("unlisted", "unused")]
    unexplained = sum(1 for d in shown if d["class"] in ("content", "spelling", "added"))
    report = {"site": args[1], "pool": "b" * 40, "series_pin": "c" * 40, "strict": True, "files": 10,
              "equal": 10 - len(shown), "unexplained": unexplained, "explained": len(shown) - unexplained,
              "differences": diffs}
    open(args[4], "w").write(json.dumps(report))
sys.exit(plan.get("rc", 0))
'''

FAKE_GH = r'''
import json, os, sys
store = os.environ["FAKE_GH_STORE"]
args = sys.argv[1:]
data = json.load(open(store)) if os.path.exists(store) else {"issues": [], "log": []}
data["log"].append(args)

def arg(name):
    return args[args.index(name) + 1] if name in args else None

def done(out=""):
    json.dump(data, open(store, "w"), indent=1)
    if out:
        print(out)
    sys.exit(0)

if args[0] == "api":
    answers = json.loads(os.environ.get("FAKE_GH_API", "{}"))
    path = args[-1]
    if path not in answers:
        json.dump(data, open(store, "w"), indent=1)
        sys.stderr.write(f"gh: Not Found (HTTP 404) {path}\n")
        sys.exit(1)
    done(json.dumps(answers[path]))
if args[:2] == ["label", "create"]:
    done()
if args[:2] == ["issue", "list"]:
    state = arg("--state")
    label = arg("--label")
    out = json.dumps([{k: i[k] for k in ("number", "title", "body", "state")} for i in reversed(data["issues"])
                      if label in i["labels"] and (state == "all" or i["state"] == state)])
    # Edits a person makes once the list is read, while the run scans the series.
    for edit in data.pop("after_list", []):
        data["issues"][edit["number"] - 1]["body"] = edit["body"]
    done(out)
if args[:2] == ["issue", "view"]:
    it = data["issues"][int(args[2]) - 1]
    done(json.dumps({"body": it["body"], "state": it["state"].upper()}))
if args[:2] == ["issue", "create"]:
    n = len(data["issues"]) + 1
    data["issues"].append({"number": n, "title": arg("--title"), "body": sys.stdin.read(), "state": "open",
                           "labels": [arg("--label")], "comments": []})
    done(f"https://github.com/test/lectures/issues/{n}")
if args[:2] == ["issue", "edit"]:
    it = data["issues"][int(args[2]) - 1]
    it["body"] = sys.stdin.read()
    it["title"] = arg("--title") or it["title"]
    done()
if args[:2] == ["issue", "close"]:
    it = data["issues"][int(args[2]) - 1]
    it["state"] = "closed"
    it["comments"].append(arg("--comment"))
    done()
if args[:2] == ["issue", "reopen"]:
    data["issues"][int(args[2]) - 1]["state"] = "open"
    done()
sys.exit(3)
'''


class Scratch:
    """A scratch repository with the tool, the real promote, a stand-in
    relay and a manifest; ``run`` runs the tool as CI does."""

    def __init__(self, root: Path, stanzas: dict):
        self.root = root
        (root / "tools").mkdir(parents=True)
        (root / "sync").mkdir()
        for name in ("relay-check", "promote"):
            shutil.copy(TOOLS_DIR / name, root / "tools" / name)
        (root / "tools" / "relay").write_text(FAKE_RELAY, encoding="utf-8")
        lines = ["defaults:", "  branch: main", "  paths:", "    - lectures/", "series:"]
        for key, extra in stanzas.items():
            lines += [f"  {key}:", f"    repo: test/{key}"] + [f"    {line}" for line in extra]
        (root / "sync" / "manifest.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        bin_dir = root.parent / f"{root.name}-bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(f"#!{sys.executable}\n" + FAKE_GH, encoding="utf-8")
        (bin_dir / "gh").chmod(0o755)
        self.store = root.parent / f"{root.name}-gh.json"
        self.env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_GH_STORE": str(self.store), "FAKE_RELAY": "{}", "FAKE_GH_API": "{}",
                    "GITHUB_REPOSITORY": "test/lectures"}
        for k in ("GITHUB_RUN_ID", "GITHUB_SERVER_URL"):
            self.env.pop(k, None)

    def run(self, *args, relay=None, api=None):
        env = dict(self.env)
        if relay is not None:
            env["FAKE_RELAY"] = json.dumps(relay)
        if api is not None:
            env["FAKE_GH_API"] = json.dumps(api)
        return subprocess.run([sys.executable, str(self.root / "tools" / "relay-check"), *args],
                              capture_output=True, text=True, env=env, cwd=self.root)

    def issues(self):
        return json.loads(self.store.read_text())["issues"] if self.store.exists() else []

    def gh_log(self):
        return json.loads(self.store.read_text())["log"] if self.store.exists() else []

    def edit_issue(self, number, **fields):
        data = json.loads(self.store.read_text())
        data["issues"][number - 1].update(fields)
        self.store.write_text(json.dumps(data), encoding="utf-8")


def mark(pin, day=PIN_DATE):
    return f"cutover: {{date: '{day}', pin: {pin}}}"


@pytest.fixture
def scratch(tmp_path):
    def make(stanzas):
        return Scratch(tmp_path / "repo", stanzas)
    return make


ESTATE = {
    "intro": [],
    "programming": [],
    "dp": ["class: consumer", mark("7b" * 20, "2026-12-07")],
    "jax": [mark("e" * 40, "2026-12-20")],
}


# --------------------------------------------------------------------------- #
# Which series                                                                 #
# --------------------------------------------------------------------------- #
def test_the_diff_checks_each_series_that_owns_lectures_and_has_not_cut_over(scratch):
    repo = scratch(ESTATE)
    res = repo.run("series")
    assert res.returncode == 0, res.stderr
    assert res.stdout.split() == ["intro", "programming"]


@pytest.mark.parametrize("key, why", [("dp", "a consumer"), ("jax", "cut over"), ("nope", "not a series")])
def test_the_diff_refuses_a_series_it_does_not_check(scratch, key, why):
    res = scratch(ESTATE).run("diff", key)
    assert res.returncode == 2
    assert f"{key} is {why}" in res.stderr


def test_a_malformed_mark_is_an_error(scratch):
    res = scratch({"intro": [], "jax": ["cutover: {date: 'soon', pin: abc}"]}).run("series")
    assert res.returncode == 2
    assert "malformed `cutover:` mark" in res.stderr


# --------------------------------------------------------------------------- #
# The daily diff                                                               #
# --------------------------------------------------------------------------- #
def test_an_empty_diff_passes_and_says_what_was_not_checked(scratch, tmp_path):
    repo = scratch(ESTATE)
    summary, report = tmp_path / "summary.md", tmp_path / "report.json"
    res = repo.run("diff", "--summary", str(summary), "--json", str(report),
                   relay={"programming": {"differences": [{"class": "unused", "path": "lectures/x.png", "detail": "d"}]}})
    assert res.returncode == 0, res.stdout + res.stderr
    text = summary.read_text()
    assert "| intro | `ccccccc` | 10 | 10 | empty |" in text
    assert "| programming | `ccccccc` | 10 | 10 | empty |" in text
    assert "Not checked: dp (a consumer, cut over on 2026-12-07); jax (cut over on 2026-12-20)." in text
    assert "x.png" not in text  # a file the relay leaves as it is is no difference
    data = json.loads(report.read_text())
    assert [r["series"] for r in data["results"]] == ["intro", "programming"]
    assert all(r["differences"] == [] and r["error"] is None for r in data["results"])


def test_any_difference_fails_explained_or_not(scratch, tmp_path):
    repo = scratch(ESTATE)
    summary = tmp_path / "summary.md"
    lag = {"class": "pool-lag", "path": "lectures/about_py.md", "detail": "the series moved | since"}
    res = repo.run("diff", "--summary", str(summary), relay={"programming": {"rc": 1, "differences": [lag]}})
    assert res.returncode == 1
    text = summary.read_text()
    assert "| programming | `ccccccc` | 10 | 9 | 1 difference (0 unexplained, 1 explained) |" in text
    assert "#### programming: pool-lag 1" in text
    assert "| pool-lag | `lectures/about_py.md` | the series moved \\| since |" in text


def test_a_relay_that_stops_is_an_error_and_the_others_are_still_checked(scratch, tmp_path):
    repo = scratch(ESTATE)
    summary = tmp_path / "summary.md"
    res = repo.run("diff", "--summary", str(summary), relay={"intro": {"rc": 2, "report": None},
                                                             "programming": {"rc": 1, "differences": [
                                                                 {"class": "content", "path": "lectures/a.md",
                                                                  "detail": "differs"}]}})
    assert res.returncode == 2
    text = summary.read_text()
    assert "| intro | — | — | — | error: tools/relay diff intro stopped (exit 2)" in text
    assert "| programming | `ccccccc` | 10 | 9 | 1 difference (1 unexplained, 0 explained) |" in text


def test_a_report_that_disagrees_with_the_exit_status_is_an_error(scratch):
    res = scratch(ESTATE).run("diff", "intro", relay={"intro": {"rc": 1, "differences": []}})
    assert res.returncode == 2


def test_the_diffs_issues_are_opened_updated_and_closed(scratch):
    repo = scratch(ESTATE)
    lag = {"programming": {"rc": 1, "differences": [{"class": "pool-lag", "path": "lectures/a.md", "detail": "d"}]}}
    assert repo.run("diff", "--issues", relay=lag).returncode == 1
    [issue] = repo.issues()
    assert issue["title"] == "relay(programming): the relay of the pool differs from the series"
    assert issue["labels"] == ["relay"] and issue["state"] == "open"
    assert issue["body"].rstrip().splitlines()[-1] == "<!-- relay-check: diff:programming -->"
    assert "| pool-lag | `lectures/a.md` | d |" in issue["body"]

    # Still differing: the same issue is updated, not another opened.
    assert repo.run("diff", "--issues", relay=lag).returncode == 1
    assert len(repo.issues()) == 1
    assert ["issue", "edit", "1"] == repo.gh_log()[-1][:3]

    # A series that cannot be checked leaves its issue as it is.
    assert repo.run("diff", "--issues", relay={"programming": {"rc": 2, "report": None}}).returncode == 2
    assert repo.issues()[0]["state"] == "open"

    # Empty again: closed, with the reason.
    assert repo.run("diff", "--issues").returncode == 0
    issue = repo.issues()[0]
    assert issue["state"] == "closed"
    assert issue["comments"] == ["Resolved: the relay of the pool equals programming's `lectures/` at its pin."]


def test_the_issue_of_a_series_that_cut_over_is_closed_as_no_longer_compared(scratch):
    repo = scratch({"intro": [], "programming": []})
    lag = {"programming": {"rc": 1, "differences": [{"class": "pool-lag", "path": "lectures/a.md", "detail": "d"}]}}
    assert repo.run("diff", "--issues", relay=lag).returncode == 1
    manifest = repo.root / "sync" / "manifest.yml"
    manifest.write_text(manifest.read_text() + f"    {mark('9c' * 20)}\n", encoding="utf-8")
    assert repo.run("diff", "--issues").returncode == 0
    issue = repo.issues()[0]
    assert issue["state"] == "closed"
    assert issue["comments"][0].startswith(f"No longer compared: programming cut over on {PIN_DATE}")


def test_print_issues_writes_nothing(scratch):
    repo = scratch(ESTATE)
    lag = {"intro": {"rc": 1, "differences": [{"class": "content", "path": "lectures/a.md", "detail": "d"}]}}
    res = repo.run("diff", "--print-issues", relay=lag)
    assert res.returncode == 1
    assert "### relay(intro): the relay of the pool differs from the series" in res.stdout
    assert repo.gh_log() == []


# --------------------------------------------------------------------------- #
# The watch after a cutover                                                    #
# --------------------------------------------------------------------------- #
class Series:
    """A series' repository: a pin commit, then whatever a test adds."""

    def __init__(self, path: Path):
        self.path = path
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        self.pin = self.commit({"lectures/a.md": "# A\n", "README.md": "readme\n"}, "native")

    def commit(self, files, message, committer=None, body=None):
        for rel, text in files.items():
            target = self.path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        git(self.path, "add", "-A")
        env = dict(os.environ)
        if committer:
            env.update({"GIT_COMMITTER_NAME": committer[0], "GIT_COMMITTER_EMAIL": committer[1]})
        args = ["git", "-C", str(self.path), *GIT_ID, "commit", "-q", "-m", message] + (["-m", body] if body else [])
        subprocess.run(args, check=True, env=env, capture_output=True)
        return git(self.path, "rev-parse", "HEAD").strip()


def delivered_api(repo, sha, merger=APP, committer=APP, number=7):
    return {
        f"repos/test/{repo}/commits/{sha}": {"committer": {"login": committer}},
        f"repos/test/{repo}/commits/{sha}/pulls": [
            {"number": number, "merged_at": "2027-01-05T00:00:00Z", "base": {"ref": "main", "repo": {"full_name": f"test/{repo}"}}}],
        f"repos/test/{repo}/pulls/{number}": {"merged_by": {"login": merger}, "merge_commit_sha": sha},
    }


@pytest.fixture
def watched(tmp_path, scratch):
    series = Series(tmp_path / "programming")
    repo = scratch({"intro": [], "programming": [mark(series.pin)], "dp": ["class: consumer", mark(series.pin, "2026-12-07")]})
    return repo, series


def watch(repo, series, *args, api=None, today="2027-01-10"):
    return repo.run("watch", "--today", today, "--checkout", f"programming={series.path}",
                    "--checkout", f"dp={series.path}", *args, api=api)


def test_a_clean_watch_passes(watched, tmp_path):
    repo, series = watched
    series.commit({"README.md": "a banner\n"}, "banner: the lectures live in QuantEcon/lectures")
    summary = tmp_path / "summary.md"
    res = watch(repo, series, "--summary", str(summary))
    assert res.returncode == 0, res.stdout + res.stderr
    head = git(series.path, "rev-parse", "HEAD").strip()
    assert (f"| programming | {PIN_DATE} | 2027-01-18 | `{series.pin[:7]}` | `{head[:7]}` | 0 | 0 | 0 | clean |"
            in summary.read_text())
    assert "Not watched: dp (its watch ended on 2026-12-14)." in summary.read_text()


def test_every_commit_in_lectures_that_is_not_a_delivery_is_flagged(watched, tmp_path):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    series.commit({"README.md": "only the readme\n"}, "README")
    typed = series.commit({"lectures/b.md": "# B\n"}, "A trailer typed by hand", body=TRAILER)
    faked = series.commit({"lectures/a.md": "# A again\n"}, "Committed as the App, merged by a person",
                          committer=(APP, APP_EMAIL), body=TRAILER)
    real = series.commit({"lectures/a.md": "# A delivered\n"}, "A delivery", committer=(APP, APP_EMAIL), body=TRAILER)
    api = {**delivered_api("programming", real), **delivered_api("programming", faked, merger="someone", number=8)}
    report = tmp_path / "watch.json"
    res = watch(repo, series, "--json", str(report), api=api)
    assert res.returncode == 1, res.stdout + res.stderr
    [r] = json.loads(report.read_text())["results"]
    assert r["commits"] == 4
    assert [c["sha"] for c in r["delivered"]] == [real]
    why = {c["sha"]: c["why"] for c in r["flagged"]}
    assert list(why) == [faked, typed, stray]
    assert why[stray] == "no `Relayed-from: QuantEcon/lectures@…` trailer"
    assert why[typed].startswith("it carries the trailer, but git records t (t@example.org) as its committer")
    assert why[faked] == "it carries the trailer, but pull request 8 was merged by someone, not the App"
    assert {c["sha"]: c["files"] for c in r["flagged"]}[typed] == ["lectures/b.md"]


@pytest.mark.parametrize("api_change, why", [
    ({"committer": {"login": "someone"}}, "it carries the trailer, but GitHub names someone as its committer"),
    ("missing", "it carries the trailer, but GitHub has no such commit in test/programming"),
    ("no pull", "it carries the trailer, but came by no merged pull request into main"),
    ("unmerged", "it carries the trailer, but came by no merged pull request into main"),
    ("other base", "it carries the trailer, but came by no merged pull request into main"),
])
def test_githubs_record_decides_a_commit_that_looks_like_a_delivery(watched, tmp_path, api_change, why):
    repo, series = watched
    sha = series.commit({"lectures/a.md": "# A?\n"}, "A delivery?", committer=(APP, APP_EMAIL), body=TRAILER)
    api = delivered_api("programming", sha)
    if api_change == "missing":
        del api[f"repos/test/programming/commits/{sha}"]
    elif api_change == "no pull":
        api[f"repos/test/programming/commits/{sha}/pulls"] = []
    elif api_change == "unmerged":
        api[f"repos/test/programming/commits/{sha}/pulls"][0]["merged_at"] = None
    elif api_change == "other base":
        api[f"repos/test/programming/commits/{sha}/pulls"][0]["base"]["ref"] = "jb2"
    else:
        api[f"repos/test/programming/commits/{sha}"] = api_change
    report = tmp_path / "watch.json"
    assert watch(repo, series, "--json", str(report), api=api).returncode == 1
    assert json.loads(report.read_text())["results"][0]["flagged"][0]["why"] == why


def test_a_github_read_that_fails_is_an_error(watched):
    repo, series = watched
    sha = series.commit({"lectures/a.md": "# A?\n"}, "A delivery?", committer=(APP, APP_EMAIL), body=TRAILER)
    api = delivered_api("programming", sha)
    del api[f"repos/test/programming/pulls/7"]
    res = watch(repo, series, api=api)
    assert res.returncode == 2
    assert "error" in res.stderr


def test_it_reads_from_the_marks_own_pin_not_an_accepted_one(tmp_path, scratch):
    series = Series(tmp_path / "programming")
    before = series.commit({"lectures/a.md": "# A, before the accepted pin\n"}, "an edit the re-run accepted")
    manifest = [f"cutover: {{date: '{PIN_DATE}', pin: {series.pin}, accepted: {{pin: {before}, date: '{PIN_DATE}'}}}}"]
    repo = scratch({"programming": manifest})
    report = tmp_path / "watch.json"
    res = repo.run("watch", "--today", PIN_DATE, "--checkout", f"programming={series.path}", "--json", str(report))
    assert res.returncode == 1
    assert [c["sha"] for c in json.loads(report.read_text())["results"][0]["flagged"]] == [before]


@pytest.mark.parametrize("today, watched_keys", [
    ("2027-01-03", []), ("2027-01-04", ["programming"]), ("2027-01-18", ["programming"]), ("2027-01-19", []),
    ("2026-12-07", ["dp"]), ("2026-12-14", ["dp"]), ("2026-12-15", []),
])
def test_the_window_is_two_weeks_or_one_for_a_consumer(watched, tmp_path, today, watched_keys):
    repo, series = watched
    report = tmp_path / "watch.json"
    assert watch(repo, series, "--json", str(report), today=today).returncode == 0
    assert [r["series"] for r in json.loads(report.read_text())["results"]] == watched_keys


def test_through_keeps_a_watch_on_and_a_named_series_is_watched_whatever_the_day(watched, tmp_path):
    repo, series = watched
    report = tmp_path / "watch.json"
    assert watch(repo, series, "--json", str(report), "--through=programming=2027-02-01", today="2027-01-30").returncode == 0
    assert [r["series"] for r in json.loads(report.read_text())["results"]] == ["programming"]
    assert watch(repo, series, "dp", "--json", str(report), today="2027-03-01").returncode == 0
    assert [r["series"] for r in json.loads(report.read_text())["results"]] == ["dp"]
    res = watch(repo, series, "intro")
    assert res.returncode == 2 and "intro has no `cutover:` mark" in res.stderr


def test_a_pin_not_on_the_default_branch_is_an_error(watched):
    repo, series = watched
    git(series.path, "switch", "-q", "--orphan", "rewritten")
    series.commit({"lectures/a.md": "# A, rewritten\n"}, "history rewritten")
    res = watch(repo, series)
    assert res.returncode == 2
    assert "is not an ancestor of the default branch" in res.stderr


def test_the_watch_issue_keeps_ticks_and_a_ticked_commit_no_longer_fails(watched):
    repo, series = watched
    first = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    second = series.commit({"lectures/b.md": "# B\n"}, "Add a lecture")
    assert watch(repo, series, "--issues").returncode == 1
    [issue] = repo.issues()
    assert issue["title"] == "watch(programming): commits in lectures/ after the cutover"
    assert issue["labels"] == ["cutover-watch"]
    assert issue["body"].count("- [ ] ") == 2
    assert issue["body"].rstrip().splitlines()[-1] == "<!-- relay-check: watch:programming -->"

    # A person ports the first commit and ticks it.
    repo.edit_issue(1, body=issue["body"].replace(f"- [ ] [`{first[:7]}`]", f"- [x] [`{first[:7]}`]"))
    assert watch(repo, series, "--issues").returncode == 1
    body = repo.issues()[0]["body"]
    assert f"- [x] [`{first[:7]}`]" in body and f"- [ ] [`{second[:7]}`]" in body

    # Both ticked, and the issue closed by a person: the run passes, and the issue stays closed.
    repo.edit_issue(1, body=body.replace(f"- [ ] [`{second[:7]}`]", f"- [x] [`{second[:7]}`]"), state="closed")
    assert watch(repo, series, "--issues").returncode == 0
    assert repo.issues()[0]["state"] == "closed"

    # A new commit reopens it, with the ticks kept.
    third = series.commit({"lectures/a.md": "# A, again\n"}, "Another edit")
    assert watch(repo, series, "--issues").returncode == 1
    issue = repo.issues()[0]
    assert len(repo.issues()) == 1 and issue["state"] == "open"
    assert issue["body"].count("- [x] ") == 2 and f"- [ ] [`{third[:7]}`]" in issue["body"]


def test_no_flagged_commit_no_issue(watched):
    repo, series = watched
    assert watch(repo, series, "--issues").returncode == 0
    assert repo.issues() == []
    assert [args[:2] for args in repo.gh_log()] == [["issue", "list"]]  # read, nothing written


def test_a_merge_commit_is_never_a_delivery(watched, tmp_path):
    repo, series = watched
    git(series.path, "switch", "-q", "-c", "side")
    series.commit({"lectures/b.md": "# B\n"}, "a lecture on a branch")
    git(series.path, "switch", "-q", "main")
    series.commit({"README.md": "moved on\n"}, "main moves on")
    env = {**os.environ, "GIT_COMMITTER_NAME": APP, "GIT_COMMITTER_EMAIL": APP_EMAIL}
    subprocess.run(["git", "-C", str(series.path), *GIT_ID, "merge", "-q", "--no-ff", "side", "-m", "Merge",
                    "-m", TRAILER], check=True, env=env, capture_output=True)
    merge = git(series.path, "rev-parse", "HEAD").strip()
    report = tmp_path / "watch.json"
    assert watch(repo, series, "--json", str(report), api=delivered_api("programming", merge)).returncode == 1
    why = {c["sha"]: c["why"] for c in json.loads(report.read_text())["results"][0]["flagged"]}
    assert why[merge] == "it carries the trailer, but has 2 parents: the relay's commit has one"


def test_a_change_undone_on_a_merged_branch_is_still_flagged(watched, tmp_path):
    # git log's default simplification follows only the parent a merge is the
    # same as, and would hide both commits on the branch.
    repo, series = watched
    git(series.path, "switch", "-q", "-c", "side")
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "an edit")
    undone = series.commit({"lectures/a.md": "# A\n"}, "and undone")
    git(series.path, "switch", "-q", "main")
    git(series.path, *GIT_ID, "merge", "-q", "--no-ff", "side", "-m", "Merge side")
    report = tmp_path / "watch.json"
    assert watch(repo, series, "--json", str(report)).returncode == 1
    flagged = [c["sha"] for c in json.loads(report.read_text())["results"][0]["flagged"]]
    assert stray in flagged and undone in flagged


def test_an_issue_that_cannot_be_kept_is_an_error_and_the_summary_is_still_written(watched, tmp_path):
    repo, series = watched
    series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    summary = tmp_path / "summary.md"
    # A gh that fails every call, in place of the stand-in (never the real one).
    fake = Path(repo.env["PATH"].split(os.pathsep, 1)[0]) / "gh"
    fake.write_text(f"#!{sys.executable}\nimport sys\nsys.stderr.write('gh: Server Error (HTTP 502)\\n')\n"
                    "sys.exit(1)\n", encoding="utf-8")
    res = watch(repo, series, "--issues", "--summary", str(summary))
    assert res.returncode == 2
    assert "the watch issues could not be read" in res.stderr
    assert "| 1 | 0 | 1 | 1 to port |" in summary.read_text()



# --------------------------------------------------------------------------- #
# After the review of 7f70de0                                                  #
# --------------------------------------------------------------------------- #
def seed(repo, *issues):
    """Issues already in the repository, as ``(title, body, labels, state)``."""
    data = {"issues": [{"number": n, "title": t, "body": b, "labels": list(labels), "state": state, "comments": []}
                       for n, (t, b, labels, state) in enumerate(issues, start=1)], "log": []}
    repo.store.write_text(json.dumps(data), encoding="utf-8")


def outside_code(text: str) -> str:
    """``text`` without its code spans and link targets: what GitHub reads for
    mentions, references and addresses."""
    text = re.sub(r"(`+).*?\1", "", text)
    return re.sub(r"\]\([^)]*\)", "]", text)


def test_a_commit_that_rode_on_a_deliverys_pull_request_is_flagged(watched, tmp_path):
    # GitHub's committer is read from an unsigned email, so it proves nothing;
    # only the App's merge does, and only of the pull request's merge commit.
    repo, series = watched
    rider = series.commit({"lectures/b.md": "# B, by hand\n"}, "A rider", committer=(APP, APP_EMAIL), body=TRAILER)
    real = series.commit({"lectures/a.md": "# A delivered\n"}, "A delivery", committer=(APP, APP_EMAIL), body=TRAILER)
    api = delivered_api("programming", real)
    api[f"repos/test/programming/commits/{rider}"] = {"committer": {"login": APP}}
    api[f"repos/test/programming/commits/{rider}/pulls"] = api[f"repos/test/programming/commits/{real}/pulls"]
    report = tmp_path / "watch.json"
    assert watch(repo, series, "--json", str(report), api=api).returncode == 1
    [r] = json.loads(report.read_text())["results"]
    assert [c["sha"] for c in r["delivered"]] == [real]
    assert [c["why"] for c in r["flagged"]] == [
        f"it carries the trailer, but it is not the merge commit of pull request 7, which the App merged (that is "
        f"{real[:7]}): it rode on the delivery's pull request"]


def test_a_series_stays_watched_while_its_issue_lists_a_commit_not_ticked(watched, tmp_path):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    summary = tmp_path / "summary.md"
    assert watch(repo, series, "--issues", today="2026-12-10").returncode == 1
    # The day after dp's window: still watched, and still red, while the commit is not ticked.
    res = watch(repo, series, "--issues", "--summary", str(summary), today="2026-12-15")
    assert res.returncode == 1
    text = summary.read_text()
    assert ("Kept on past its window: dp (its watch ended on 2026-12-14, and #1 lists 1 commit not ticked as "
            "ported).") in text
    assert "ran through 2026-12-14 (UTC), and is kept on while this issue lists a commit" in repo.issues()[0]["body"]
    # Ticked: no longer watched, and green.
    body = repo.issues()[0]["body"].replace(f"- [ ] [`{stray[:7]}`]", f"- [x] [`{stray[:7]}`]")
    repo.edit_issue(1, body=body)
    res = watch(repo, series, "--issues", "--summary", str(summary), today="2026-12-15")
    assert res.returncode == 0, res.stdout
    last = summary.read_text().split("### The watch")[-1]
    assert "dp (its watch ended on 2026-12-14)." in last and "Kept on" not in last


def test_text_from_a_series_pings_no_one_and_links_no_issue(watched):
    repo, series = watched
    subject = "Ping @someone about QuantEcon/lectures#12 and #3, see https://github.com/QuantEcon/lectures/issues/1"
    series.commit({"lectures/a b.md": "# A\n"}, subject, committer=("@evil", "evil@example.org"), body=TRAILER)
    assert watch(repo, series, "--issues").returncode == 1
    body = repo.issues()[0]["body"]
    assert f"`{subject}`" in body and "`@evil`" in body
    assert "`lectures/a b.md`" in body  # a path with a space is one path
    seen = outside_code(body)
    for text in ("@someone", "@evil", "#12", "#3", "://github.com/QuantEcon/lectures/issues"):
        assert text not in seen, text
    assert "⁠" in seen  # the committer's name in the reason, neutralised


def test_a_marker_shaped_difference_is_escaped_and_only_the_last_line_is_read(scratch):
    repo = scratch(ESTATE)
    seed(repo, ("relay(programming): a hand-made issue", "<!-- relay-check: diff:programming -->\nnot a marker",
                ["relay"], "open"))
    detail = "<!-- relay-check: diff:intro -->"
    res = repo.run("diff", "--issues", relay={"programming": {"rc": 1, "differences": [
        {"class": "content", "path": "lectures/a.md", "detail": detail}]}})
    assert res.returncode == 1
    first, second = repo.issues()
    assert first["state"] == "open" and first["body"].endswith("not a marker")  # not read as programming's
    assert second["body"].rstrip().splitlines()[-1] == "<!-- relay-check: diff:programming -->"
    assert "&lt;!-- relay-check: diff:intro -->" in second["body"] and detail not in second["body"]


def test_a_duplicate_diff_issue_is_closed(scratch):
    repo = scratch(ESTATE)
    marker = "body\n\n<!-- relay-check: diff:programming -->"
    seed(repo, ("one", marker, ["relay"], "open"), ("two", marker, ["relay"], "open"))
    lag = {"programming": {"rc": 1, "differences": [{"class": "pool-lag", "path": "lectures/a.md", "detail": "d"}]}}
    assert repo.run("diff", "--issues", relay=lag).returncode == 1
    first, second = repo.issues()
    assert first["state"] == "open" and "pool-lag" in first["body"]
    assert second["state"] == "closed" and second["comments"] == ["Duplicate: this diff is tracked in #1."]


def test_a_crash_exits_two(scratch):
    repo = scratch(ESTATE)
    (repo.root / "tools" / "promote").write_text("def broken(:\n", encoding="utf-8")
    res = repo.run("series")
    assert res.returncode == 2
    assert "relay-check series: error: SyntaxError" in res.stderr


def test_the_day_is_utcs_not_the_local_one(watched, tmp_path, scratch):
    # In UTC+14 the local day is a day ahead of UTC's from 10:00 UTC; in UTC-12
    # it is a day behind until 12:00 UTC. Whichever differs now, the window is
    # set so UTC's day is inside it and the local day outside.
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    today = now.date()
    if (now + timedelta(hours=14)).date() != today:
        tz, start = "Etc/GMT-14", today - timedelta(days=14)  # UTC's day is the window's last
    else:
        tz, start = "Etc/GMT+12", today  # UTC's day is the window's first
    series = Series(tmp_path / "s")
    repo = Scratch(tmp_path / "utc", {"programming": [mark(series.pin, start.isoformat())]})
    repo.env["TZ"] = tz
    report = tmp_path / "watch.json"
    res = repo.run("watch", "--checkout", f"programming={series.path}", "--json", str(report))
    assert res.returncode == 0, res.stderr
    assert [r["series"] for r in json.loads(report.read_text())["results"]] == ["programming"]


def test_an_address_in_a_difference_links_no_issue(scratch):
    repo = scratch(ESTATE)
    address = "https://github.com/QuantEcon/lectures/issues/1"
    res = repo.run("diff", "--issues", relay={"programming": {"rc": 1, "differences": [
        {"class": "content", "path": "lectures/a.md", "detail": f"links {address}"}]}})
    assert res.returncode == 1
    body = repo.issues()[0]["body"]
    assert address not in outside_code(body)
    assert "links https:⁠//github.com/QuantEcon/lectures/issues/1" in body



# --------------------------------------------------------------------------- #
# After Copilot's review of 2831f00                                            #
# --------------------------------------------------------------------------- #
def test_a_tick_made_while_the_run_scans_is_kept_and_counts(watched):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    assert watch(repo, series, "--issues").returncode == 1
    body = repo.issues()[0]["body"]
    ticked = body.replace(f"- [ ] [`{stray[:7]}`]", f"- [x] [`{stray[:7]}`]")
    data = json.loads(repo.store.read_text())
    data["after_list"] = [{"number": 1, "body": ticked}]  # ticked after the run read the issues
    repo.store.write_text(json.dumps(data), encoding="utf-8")
    res = watch(repo, series, "--issues")
    assert f"- [x] [`{stray[:7]}`]" in repo.issues()[0]["body"]
    assert res.returncode == 0, res.stdout + res.stderr


def test_a_checkout_path_with_a_space_is_one_path(tmp_path, scratch):
    series = Series(tmp_path / "my checkout")
    repo = scratch({"programming": [mark(series.pin)]})
    res = repo.run("watch", "--today", PIN_DATE, "--checkout", f"programming={series.path}")
    assert res.returncode == 0, res.stderr
    assert "| programming |" in res.stdout


def test_a_listed_commit_a_force_push_dropped_stays_and_fails_as_an_error(watched, tmp_path):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    assert watch(repo, series, "--issues").returncode == 1
    # The branch is rewritten: the pin kept, the stray commit dropped, another one added.
    git(series.path, "reset", "-q", "--hard", series.pin)
    other = series.commit({"lectures/b.md": "# B\n"}, "Another edit")
    summary = tmp_path / "summary.md"
    res = watch(repo, series, "--issues", "--summary", str(summary))
    assert res.returncode == 2
    assert f"no longer on main: its history was rewritten ({stray[:7]})" in res.stderr
    body = repo.issues()[0]["body"]
    assert f"- [ ] [`{stray[:7]}`]" in body and f"- [ ] [`{other[:7]}`]" in body
    assert body.count("**No longer on `main`: the series' history was rewritten.**") == 1
    assert "history was rewritten" in summary.read_text()
    # Still there the next night, marked once.
    assert watch(repo, series, "--issues").returncode == 2
    assert repo.issues()[0]["body"].count("**No longer on `main`") == 1
    # Ticked: no longer an error, and the task stays.
    repo.edit_issue(1, body=repo.issues()[0]["body"].replace(f"- [ ] [`{stray[:7]}`]", f"- [x] [`{stray[:7]}`]"))
    assert watch(repo, series, "--issues").returncode == 1  # the other commit is still to port
    assert f"- [x] [`{stray[:7]}`]" in repo.issues()[0]["body"]


def test_a_dropped_commit_alone_is_still_marked_in_the_issue(watched):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    assert watch(repo, series, "--issues").returncode == 1
    git(series.path, "reset", "-q", "--hard", series.pin)
    assert watch(repo, series, "--issues").returncode == 2
    body = repo.issues()[0]["body"]
    assert f"- [ ] [`{stray[:7]}`]" in body and "**No longer on `main`" in body


# --------------------------------------------------------------------------- #
# After the review of 7036fe0                                                  #
# --------------------------------------------------------------------------- #
def test_an_untick_made_while_the_run_scans_is_kept_and_keeps_the_run_red(watched):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    assert watch(repo, series, "--issues").returncode == 1
    unticked = repo.issues()[0]["body"]
    repo.edit_issue(1, body=unticked.replace(f"- [ ] [`{stray[:7]}`]", f"- [x] [`{stray[:7]}`]"))  # before the run
    data = json.loads(repo.store.read_text())
    data["after_list"] = [{"number": 1, "body": unticked}]  # unticked once the run has read the issues
    repo.store.write_text(json.dumps(data), encoding="utf-8")
    res = watch(repo, series, "--issues")
    assert f"- [ ] [`{stray[:7]}`]" in repo.issues()[0]["body"]
    assert res.returncode == 1, res.stdout + res.stderr
    # The untick holds the next night too.
    assert watch(repo, series, "--issues").returncode == 1
    assert f"- [ ] [`{stray[:7]}`]" in repo.issues()[0]["body"]


def test_a_note_linking_a_commit_elsewhere_is_no_task(watched):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    assert watch(repo, series, "--issues").returncode == 1
    body = repo.issues()[0]["body"].replace(f"- [ ] [`{stray[:7]}`]", f"- [x] [`{stray[:7]}`]")
    # Notes a maintainer adds: one shaped like a task but linking the pool's commit, one plain.
    pool_sha = "d" * 40
    notes = (f"- [ ] [`{pool_sha[:7]}`](https://github.com/test/lectures/commit/{pool_sha}) the port\n"
             f"- [ ] ported in https://github.com/test/lectures/commit/{pool_sha}")
    repo.edit_issue(1, body=body.replace("\n\nLast seen", f"\n{notes}\n\nLast seen"))
    res = watch(repo, series, "--issues")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "No longer on" not in repo.issues()[0]["body"]


def test_the_open_issue_decides_and_a_closed_ones_tick_counts_for_what_it_alone_lists(watched):
    repo, series = watched
    stray = series.commit({"lectures/a.md": "# A, edited\n"}, "Fix a typo")
    assert watch(repo, series, "--issues").returncode == 1
    unticked = repo.issues()[0]["body"]
    ticked = unticked.replace(f"- [ ] [`{stray[:7]}`]", f"- [x] [`{stray[:7]}`]")
    marker = "\n\n<!-- relay-check: watch:programming -->"
    data = json.loads(repo.store.read_text())
    data["issues"][0].update(body=ticked, state="closed")
    # A second issue a person opened, listing the commit unticked: the open one decides.
    data["issues"].append({"number": 2, "title": "a copy", "body": unticked, "state": "open",
                           "labels": ["cutover-watch"], "comments": []})
    repo.store.write_text(json.dumps(data), encoding="utf-8")
    assert watch(repo, series, "--print-issues").returncode == 1
    # The open one lists nothing: the closed one's tick counts.
    repo.edit_issue(2, body="nothing listed" + marker)
    res = watch(repo, series, "--issues")
    assert res.returncode == 0, res.stdout + res.stderr
    assert f"- [x] [`{stray[:7]}`]" in repo.issues()[1]["body"]
