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
    done(json.dumps([{k: i[k] for k in ("number", "title", "body", "state")} for i in reversed(data["issues"])
                     if label in i["labels"] and (state == "all" or i["state"] == state)]))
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
        f"repos/test/{repo}/pulls/{number}": {"merged_by": {"login": merger}},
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
    assert why[faked] == ("it carries the trailer, but its pull request was merged by a person, not the App: "
                          "#8 by someone")
    assert {c["sha"]: c["files"] for c in r["flagged"]}[typed] == ["lectures/b.md"]


@pytest.mark.parametrize("api_change, why", [
    ({"committer": {"login": "someone"}}, "it carries the trailer, but GitHub names someone as its committer"),
    ("missing", "it carries the trailer, but GitHub has no such commit in test/programming"),
    ("no pull", "it carries the trailer, but came by no merged pull request into main"),
])
def test_githubs_record_decides_a_commit_that_looks_like_a_delivery(watched, tmp_path, api_change, why):
    repo, series = watched
    sha = series.commit({"lectures/a.md": "# A?\n"}, "A delivery?", committer=(APP, APP_EMAIL), body=TRAILER)
    api = delivered_api("programming", sha)
    if api_change == "missing":
        del api[f"repos/test/programming/commits/{sha}"]
    elif api_change == "no pull":
        api[f"repos/test/programming/commits/{sha}/pulls"] = []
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
    assert repo.issues() == [] and repo.gh_log() == []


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
    assert "the issues could not be kept" in res.stderr
    assert "| 1 | 0 | 1 | 1 to port |" in summary.read_text()
