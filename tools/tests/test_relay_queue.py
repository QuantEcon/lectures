"""tools/relay-check queue, ready, notice and pending: the relay's queue, the
check before each delivery, its notices and the morning check
(QuantEcon/project-monorepo#81; relay.yml and relay-check.yml).

A scratch pool (test_relay_deliver's dp_repo, with dp cut over) is a git
repository whose commits are the pool's merges; the target is a git
repository made from dp's mirror, and each delivery is made into it with the
real ``tools/relay deliver`` and committed as relay.yml commits it, the App as
committer. GitHub is a stand-in ``gh`` on PATH: it answers the reads that
prove a commit is the App's merge (the watch's test), and keeps this
repository's issues and their comments in a file."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from conftest import GIT_ID, TOOLS_DIR, git, lecture_text
from test_relay import FIG2
from test_relay_deliver import commit_delivery, deliver, dp_repo, pool_commit_as, series_checkout

APP = "quantecon-lectures[bot]"
TARGET = "QuantEcon/test-lecture-dp"
SWITCH = {"date": "2026-12-07", "pin": "7b" * 20}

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
    path = next((a for a in args if a.startswith("repos/")), args[-1])
    if path.endswith("/comments"):
        number = int(path.split("/")[-2])
        it = next((i for i in data["issues"] if i["number"] == number), None)
        if it is None:
            it = {"number": number, "title": "a pool pull request", "body": "", "state": "open", "labels": [],
                  "comments": [], "pr": True}
            data["issues"].append(it)
        if "--method" in args:
            it["comments"].append({"body": json.loads(sys.stdin.read())["body"], "user": "github-actions[bot]"})
            done("{}")
        jq = arg("--jq")
        marker = jq.split('contains("', 1)[1].split('")', 1)[0]
        login = jq.split('.user.login == "', 1)[1].split('"', 1)[0] if '.user.login == "' in jq else None
        done("\n".join(str(n) for n, c in enumerate(it["comments"], 1)
                       if marker in c["body"] and login in (None, c["user"])))
    answers = json.loads(os.environ.get("FAKE_GH_API", "{}"))
    if path not in answers:
        json.dump(data, open(store, "w"), indent=1)
        sys.stderr.write(f"gh: Not Found (HTTP 404) {path}\n")
        sys.exit(1)
    answer = answers[path]
    if isinstance(answer, dict) and "__seq__" in answer:
        # A record GitHub makes a little later: each read takes the next answer, the last one repeating.
        n = data.setdefault("seq", {}).get(path, 0)
        data["seq"][path] = n + 1
        answer = answer["__seq__"][min(n, len(answer["__seq__"]) - 1)]
    done(json.dumps(answer))
if args[:2] == ["label", "create"]:
    done()
if args[:2] == ["issue", "list"]:
    state, label = arg("--state"), arg("--label")
    done(json.dumps([{k: i[k] for k in ("number", "title", "body", "state")} for i in reversed(data["issues"])
                     if label in i["labels"] and (state == "all" or i["state"] == state)]))
if args[:2] == ["issue", "create"]:
    n = max([i["number"] for i in data["issues"]] + [100]) + 1
    data["issues"].append({"number": n, "title": arg("--title"), "body": sys.stdin.read(), "state": "open",
                           "labels": [arg("--label")], "comments": []})
    done(f"https://github.com/test/lectures/issues/{n}")
if args[:2] == ["issue", "edit"]:
    it = next(i for i in data["issues"] if i["number"] == int(args[2]))
    it["body"], it["title"] = sys.stdin.read(), arg("--title") or it["title"]
    done()
if args[:2] == ["issue", "close"]:
    it = next(i for i in data["issues"] if i["number"] == int(args[2]))
    it["state"] = "closed"
    it["comments"].append({"body": arg("--comment"), "user": "github-actions[bot]"})
    done()
sys.exit(3)
'''


class Relay:
    """The pool (``repo``, a scratch repository with dp cut over), the target
    (``target``, dp's repository) and a stand-in GitHub."""

    def __init__(self, make_repo, tmp_path, extra=("gone",)):
        repo = dp_repo(make_repo, extra=extra)
        pool_commit_as(repo, "the pool before dp's cutover")
        repo.write_manifest(consumers=("dp",), marks={"dp": SWITCH})
        for name in ("relay-check",):
            shutil.copy(TOOLS_DIR / name, repo.root / "tools" / name)
        workflows = repo.root / ".github" / "workflows"
        workflows.mkdir(parents=True)
        (workflows / "relay.yml").write_text(f"env:\n  TARGETS: dp={TARGET}\n  HOLD_OVER: '10'\n", encoding="utf-8")
        self.repo, self.root = repo, repo.root
        self.switch = pool_commit_as(repo, "dp's cutover (#90)")
        self.target, self.made_on = series_checkout(repo, "dp")
        self.api = {}
        self.prs = 0
        bin_dir = tmp_path / "gh-bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(f"#!{sys.executable}\n" + FAKE_GH, encoding="utf-8")
        (bin_dir / "gh").chmod(0o755)
        self.store = tmp_path / "gh.json"
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"

    # -- the pool -------------------------------------------------------- #
    def merge(self, subject, edit=None):
        """A pool merge: ``edit(repo)`` changes the pool, then it is committed."""
        if edit:
            edit(self.repo)
        return pool_commit_as(self.repo, subject)

    def edit_lecture(self, slug, line):
        def edit(repo):
            path = repo.pool(f"{slug}.md")
            path.write_text(path.read_text(encoding="utf-8") + f"\n{line}\n", encoding="utf-8")
        return edit

    # -- the target ------------------------------------------------------ #
    def deliver(self, at, *args):
        """Deliver ``at`` as relay.yml does, the App merging it: returns the
        commit on the target's main."""
        head = git(self.target, "rev-parse", "HEAD").strip()
        res, plan = deliver(self.repo, "dp", self.target, at, "--base-at", head, *args)
        assert res.returncode == 0, res.stdout + res.stderr
        assert plan["changed"], res.stdout
        sha = commit_delivery(self.target, plan)
        self.prove(sha)
        return sha

    def prove(self, sha):
        """GitHub's record that ``sha`` is the merge commit of a pull request the App merged."""
        self.prs += 1
        n = self.prs
        self.api[f"repos/{TARGET}/commits/{sha}"] = {"committer": {"login": APP}}
        self.api[f"repos/{TARGET}/commits/{sha}/pulls"] = [
            {"number": n, "merged_at": "2026-12-15T00:00:00Z", "base": {"ref": "main", "repo": {"full_name": TARGET}}}]
        self.api[f"repos/{TARGET}/pulls/{n}"] = {"merged_by": {"login": APP}, "merge_commit_sha": sha}

    def person_edits(self, rel="lectures/kalman.md", text="A person's edit.\n"):
        path = self.target / rel
        path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")
        git(self.target, *GIT_ID, "commit", "-q", "-am", "a person edits a lecture")
        return git(self.target, "rev-parse", "HEAD").strip()

    # -- running --------------------------------------------------------- #
    def run(self, *args, env=None):
        full = {**os.environ, "PATH": self.path, "FAKE_GH_STORE": str(self.store), "FAKE_GH_API": json.dumps(self.api),
                "GITHUB_REPOSITORY": "QuantEcon/lectures", "RELAY_CHECK_LAG_SECONDS": "0", **(env or {})}
        for k in ("GITHUB_RUN_ID", "GITHUB_SERVER_URL", "GITHUB_STEP_SUMMARY"):
            full.pop(k, None)
        return subprocess.run([sys.executable, str(self.root / "tools" / "relay-check"), *args], capture_output=True,
                              text=True, env=full, cwd=self.root)

    def queue(self, *args):
        out = self.root / "queue.json"
        out.unlink(missing_ok=True)
        res = self.run("queue", "dp", TARGET, "--target-dir", str(self.target), "--hold-over", "10", "--json", str(out),
                       *args)
        assert res.returncode == 0, res.stdout + res.stderr
        return json.loads(out.read_text(encoding="utf-8"))

    def ready(self, commit, *args):
        out = self.root / "ready.json"
        out.unlink(missing_ok=True)
        res = self.run("ready", "dp", TARGET, "--target-dir", str(self.target), "--hold-over", "10", "--commit", commit,
                       "--json", str(out), *args)
        assert res.returncode == 0, res.stdout + res.stderr
        return json.loads(out.read_text(encoding="utf-8"))

    def issues(self):
        return json.loads(self.store.read_text())["issues"] if self.store.exists() else []


@pytest.fixture
def relay(make_repo, tmp_path):
    return Relay(make_repo, tmp_path)


def shas(entries):
    return [e["sha"] for e in entries]


# --------------------------------------------------------------------------- #
# The last delivery (the trailer, proved)                                     #
# --------------------------------------------------------------------------- #
def test_a_commit_with_the_trailer_and_no_record_is_no_delivery(relay):
    """The test double's probe (test-lecture-dp's bb260a8) carries the trailer,
    the App as committer, and was merged by the App, but wrote no record: it
    is not the last delivery, so the relay does not count from it."""
    (relay.target / "lectures" / "intro.md").write_text("# probe\n", encoding="utf-8")
    git(relay.target, "add", "-A")
    env = {**os.environ, "GIT_AUTHOR_NAME": "Ada Author", "GIT_AUTHOR_EMAIL": "ada@example.org",
           "GIT_COMMITTER_NAME": APP, "GIT_COMMITTER_EMAIL": f"1+{APP}@users.noreply.github.com"}
    subprocess.run(["git", "-C", str(relay.target), "-c", "commit.gpgsign=false", "commit", "-q", "-m",
                    f"relay probe\n\nRelayed-from: QuantEcon/lectures@{relay.switch}\n"], env=env, check=True)
    probe = git(relay.target, "rev-parse", "HEAD").strip()
    relay.prove(probe)

    q = relay.queue()
    assert q["state"] == "none" and q["last_delivery"] is None
    assert q["passed_over"][0]["sha"] == probe and ".relay/delivered.json of dp" in q["passed_over"][0]["why"]
    first = relay.ready(relay.switch, "--by-hand")
    assert (first["decision"], first["kind"]) == ("deliver", "first")
    assert relay.ready(relay.switch)["decision"] == "skip"


def test_a_delivery_github_does_not_record_as_the_apps_merge_is_passed_over(relay):
    first = relay.deliver(relay.switch)
    second = relay.deliver(relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More.")))
    relay.api[f"repos/{TARGET}/commits/{second}/pulls"] = []

    q = relay.queue()

    assert q["last_delivery"]["sha"] == first and q["last_delivery"]["pool"] == relay.switch
    assert q["passed_over"][0]["sha"] == second and "came by no merged pull request" in q["passed_over"][0]["why"]
    # Read again while git says it is a delivery and GitHub does not, then passed over.
    reads = [c for c in json.loads(relay.store.read_text())["log"]
             if c[-1] == f"repos/{TARGET}/commits/{second}/pulls"]
    assert len(reads) == 5


def test_a_delivery_github_records_a_moment_late_is_still_the_last(relay):
    """The delivery merged moments ago, before GitHub records it against its
    pull request: the next slot reads it again rather than count from the
    delivery before it and refuse the relay's own commit as an edit."""
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))
    delivered = relay.deliver(a)
    path = f"repos/{TARGET}/commits/{delivered}/pulls"
    relay.api[path] = {"__seq__": [[], [], relay.api[path]]}

    out = relay.ready(b)

    assert (out["decision"], out["kind"]) == ("deliver", "head"), out
    assert out["last_delivery"]["sha"] == delivered and out["edited"] is None
    assert sum(c[-1] == path for c in json.loads(relay.store.read_text())["log"]) == 3


def test_only_the_newest_trailer_commit_is_read_again(relay):
    """An older commit GitHub does not record as the App's merge is long
    settled: one read each."""
    first = relay.deliver(relay.switch)
    second = relay.deliver(relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More.")))
    third = relay.deliver(relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More.")))
    for sha in (second, third):
        relay.api[f"repos/{TARGET}/commits/{sha}/pulls"] = []

    q = relay.queue()

    assert q["last_delivery"]["sha"] == first
    log = json.loads(relay.store.read_text())["log"]
    assert sum(c[-1] == f"repos/{TARGET}/commits/{third}/pulls" for c in log) == 5
    assert sum(c[-1] == f"repos/{TARGET}/commits/{second}/pulls" for c in log) == 1


def test_a_pool_merge_commit_is_one_delivery_not_one_per_commit_it_brings(relay):
    """The pool's first-parent line: a pull request merged with a merge
    commit is delivered once, as that commit, not once for each of its own."""
    relay.deliver(relay.switch)
    git(relay.root, "switch", "-q", "-c", "feature")
    side = relay.merge("on a branch", relay.edit_lecture("kalman", "More."))
    git(relay.root, "switch", "-q", "main")
    git(relay.root, *GIT_ID, "merge", "-q", "--no-ff", "feature", "-m", "Merge pull request #95 from someone/feature")
    merge = git(relay.root, "rev-parse", "HEAD").strip()

    q = relay.queue()

    assert side not in q["candidates"] and shas(q["queue"]) == [merge] and q["queue"][0]["pr"] == 95
    assert relay.ready(merge)["decision"] == "deliver"


def test_a_series_merge_commit_is_not_read_through_for_the_last_delivery(relay):
    """The target's first-parent line: a delivery on a branch merged into the
    series' main by a person is not its last delivery."""
    git(relay.target, "switch", "-q", "-c", "side")
    side = relay.deliver(relay.switch)
    git(relay.target, "switch", "-q", "main")
    git(relay.target, *GIT_ID, "merge", "-q", "--no-ff", "side", "-m", "a person merges a branch")

    q = relay.queue()

    assert q["last_delivery"] is None and q["state"] == "none"
    assert side not in [p["sha"] for p in q["passed_over"]]
    assert relay.ready(relay.switch)["kind"] == "none"


def test_after_main_is_rewritten_a_dispatch_with_fold_earlier_delivers_from_a_commit_on_main(relay):
    """The last delivery's pool commit is no longer on main: no run can count
    from it, each says how to go on, and a by-hand dispatch with
    fold-earlier delivers from a commit on main, after which the queue is
    counted from it."""
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    relay.deliver(a)
    git(relay.root, "reset", "-q", "--hard", relay.switch)
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "Other."))
    git(relay.root, "reflog", "expire", "--expire=now", "--all")
    git(relay.root, "gc", "-q", "--prune=now")

    for args in ((), ("--by-hand",)):
        res = relay.run("ready", "dp", TARGET, "--target-dir", str(relay.target), "--commit", b, *args)
        assert res.returncode == 2 and "main was rewritten" in res.stderr and "fold-earlier" in res.stderr
    res = relay.run("queue", "dp", TARGET, "--target-dir", str(relay.target))
    assert res.returncode == 2 and "main was rewritten" in res.stderr

    out = relay.ready(b, "--by-hand", "--fold")
    assert (out["decision"], out["kind"]) == ("deliver", "rewritten"), out
    relay.deliver(b)
    assert relay.queue()["state"] == "delivered"


def test_after_main_is_rewritten_an_edit_in_the_series_still_stops_the_fold(relay):
    relay.deliver(relay.switch)
    relay.deliver(relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More.")))
    git(relay.root, "reset", "-q", "--hard", relay.switch)
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "Other."))
    relay.person_edits()

    out = relay.ready(b, "--by-hand", "--fold")
    assert (out["decision"], out["kind"]) == ("refuse", "edited"), out
    out = relay.ready(b, "--by-hand", "--fold", "--overwrite-edits")
    assert (out["decision"], out["kind"]) == ("deliver", "rewritten"), out


@pytest.mark.parametrize("args, decision", [((), "skip"), (("--by-hand",), "refuse"), (("--by-hand", "--fold"), "refuse")])
def test_a_commit_of_a_branch_merged_into_main_is_never_delivered(relay, args, decision):
    """main never held its state: delivered, it would undo what main holds
    (lqcontrol's later change) and the next delivery would put it back. Only
    main's first-parent line is delivered, fold-earlier or not; and main was
    not rewritten, so no run is steered to the rewrite's override."""
    relay.deliver(relay.switch)
    git(relay.root, "switch", "-q", "-c", "feature")
    side = relay.merge("kalman, on a branch", relay.edit_lecture("kalman", "More."))
    git(relay.root, "switch", "-q", "main")
    a = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))
    relay.deliver(a)
    git(relay.root, *GIT_ID, "merge", "-q", "--no-ff", "feature", "-m", "Merge pull request #95 from someone/feature")

    out = relay.ready(side, *args)

    assert (out["decision"], out["kind"]) == (decision, "off-main"), out
    assert "rewritten" not in out["why"] and "first-parent line" in out["why"]


def test_a_last_delivery_from_a_merged_branch_is_no_rewrite_of_main(relay):
    """The last delivery's pool commit is on main, brought by a merge, and
    not before the commit dispatched (a delivery an older dispatch made of a
    branch's commit): main was not rewritten, so fold-earlier is no way past
    it, and the run stops rather than deliver a state that undoes it."""
    relay.deliver(relay.switch)
    git(relay.root, "switch", "-q", "-c", "feature")
    side = relay.merge("kalman, on a branch", relay.edit_lecture("kalman", "More."))
    relay.deliver(side)
    git(relay.root, "switch", "-q", "main")
    a = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))
    git(relay.root, *GIT_ID, "merge", "-q", "--no-ff", "feature", "-m", "Merge pull request #95 from someone/feature")

    res = relay.run("ready", "dp", TARGET, "--target-dir", str(relay.target), "--commit", a, "--by-hand", "--fold")

    assert res.returncode == 2 and "is on main and not before" in res.stderr and "rewritten" not in res.stderr
    # The way out it names: the merge that brought the delivered commit onto main, with fold-earlier.
    assert f"the merge that brought {side[:7]} onto main" in res.stderr
    merge = git(relay.root, "rev-parse", "HEAD").strip()
    out = relay.ready(merge, "--by-hand", "--fold")
    assert (out["decision"], out["kind"]) == ("deliver", "fold"), out


def test_a_checkout_behind_the_last_delivery_reads_it_as_delivered(relay):
    """A re-run of an older run's plan job checks out that run's commit,
    behind the last delivery's pool commit: through is delivered, and main
    was not rewritten (no red run steering a person to fold-earlier)."""
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))
    relay.deliver(b)
    git(relay.root, "checkout", "-q", "--detach", a)

    assert relay.queue()["state"] == "delivered"


def test_a_dispatchs_overrides_do_nothing_without_by_hand(relay):
    """At the command line too, --fold and --overwrite-edits are a person's:
    a push's slot passes neither, and each alone changes nothing."""
    relay.deliver(relay.switch)
    relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))
    out = relay.ready(b, "--fold")
    assert (out["decision"], out["kind"]) == ("skip", "waits"), out
    relay.person_edits()
    out = relay.ready(b, "--overwrite-edits")
    assert (out["decision"], out["kind"]) == ("refuse", "edited"), out


def test_a_trailer_commit_git_rules_out_is_never_read_again(relay):
    """The second read is for GitHub's late record alone: a commit git already
    rules out (a person's, with the trailer typed and the record in its tree)
    costs no read of GitHub at all."""
    first = relay.deliver(relay.switch)
    path = relay.target / "lectures" / "kalman.md"
    path.write_text(path.read_text(encoding="utf-8") + "A person's edit.\n", encoding="utf-8")
    git(relay.target, *GIT_ID, "commit", "-q", "-am",
        f"a person's commit\n\nRelayed-from: QuantEcon/lectures@{relay.switch}")
    typed = git(relay.target, "rev-parse", "HEAD").strip()

    q = relay.queue()

    assert q["last_delivery"]["sha"] == first and q["passed_over"][0]["sha"] == typed
    assert "as its committer" in q["passed_over"][0]["why"]
    log = json.loads(relay.store.read_text())["log"] if relay.store.exists() else []
    assert not [c for c in log if typed in c[-1]]


# --------------------------------------------------------------------------- #
# The queue (E9): what is owed, in order, no-ops dropped                      #
# --------------------------------------------------------------------------- #
def test_the_queue_is_each_undelivered_merge_that_changes_the_target_oldest_first(relay):
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    pins = relay.merge("the nightly pins", lambda repo: repo.move_pin("intro"))
    docs = relay.merge("a README", lambda repo: (repo.root / "sites" / "README.md").write_text("x\n"))
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))

    q = relay.queue()

    assert q["state"] == "ok" and q["edited"] is None
    assert pins in q["candidates"] and docs not in q["candidates"]
    assert q["no_op"] == [pins]
    assert shas(q["queue"]) == q["slots"] == [a, b]
    assert [e["outcome"] for e in q["queue"]] == ["deliver", "deliver"]
    assert [e["pr"] for e in q["queue"]] == [91, 92]
    assert q["queue"][0]["pages"] == ["lectures/kalman.md"] and q["queue"][0]["text"]
    # The target's own checkout is not touched by the simulation.
    assert git(relay.target, "status", "--porcelain") == "" and "worktree" not in git(relay.target, "worktree", "list")


def edit_ledger(change):
    """A pool edit to sync/ledger.yml alone: ``change(ledger)`` changes it in place."""
    def edit(repo):
        ledger = repo.ledger()
        change(ledger)
        repo.ledger_path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    return edit


def test_a_ledger_only_correction_that_changes_the_delivered_text_is_queued_and_delivered(relay):
    """tools/affected-sites places sync/ledger.yml on no site, but the relay
    reads its rewrites: a correction to the series path kalman's figure was
    rewritten from changes the delivered text and the figure's path, so it
    is owed, and delivered."""
    relay.deliver(relay.switch)

    def correct(ledger):
        ledger["lectures/kalman.md"]["rewrites"][0]["from"] = "/_static/lecture_specific/kalman/k_fig.png"
    fix = relay.merge("ledger: kalman's figure path (#96)", edit_ledger(correct))
    changed = git(relay.root, "diff", "--name-only", f"{fix}^", fix).split()
    assert changed == ["sync/ledger.yml"]

    q = relay.queue()

    assert q["candidates"] == [fix] and q["no_op"] == []
    assert shas(q["queue"]) == q["slots"] == [fix] and q["queue"][0]["outcome"] == "deliver"
    assert q["queue"][0]["pages"] == ["lectures/kalman.md"]
    out = relay.ready(fix)
    assert (out["decision"], out["kind"]) == ("deliver", "head"), out
    relay.deliver(fix)
    kalman = (relay.target / "lectures" / "kalman.md").read_text(encoding="utf-8")
    assert "![k](/_static/lecture_specific/kalman/k_fig.png)" in kalman
    assert (relay.target / "lectures" / "_static" / "lecture_specific" / "kalman" / "k_fig.png").read_bytes() == FIG2
    assert relay.queue()["state"] == "delivered"


def test_a_ledger_only_commit_that_changes_nothing_for_the_target_is_a_no_op(relay):
    """A ledger change the delivery does not read (a series copy's digest on
    an asset's row) is taken as a candidate and dropped by the simulation."""
    relay.deliver(relay.switch)

    def record(ledger):
        ledger["assets"]["_static/kalman/k.png"]["sources"][0]["digest"] = "ab" * 32
    rec = relay.merge("ledger: a digest (#97)", edit_ledger(record))

    q = relay.queue()

    assert q["state"] == "ok" and q["candidates"] == [rec] and q["no_op"] == [rec]
    assert q["queue"] == [] and q["slots"] == []
    out = relay.ready(rec)
    assert (out["decision"], out["kind"]) == ("skip", "nothing"), out


def test_a_cancelled_delivery_is_delivered_first_by_the_next_run(relay):
    """E9: a's run was cancelled, so b's run finds a undelivered: b's slot
    waits, a is the head, and once a lands b is."""
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))

    assert relay.queue("--through", b)["slots"] == [a, b]
    waits = relay.ready(b)
    assert (waits["decision"], waits["kind"]) == ("skip", "waits") and waits["head"]["sha"] == a
    assert relay.ready(a)["decision"] == "deliver"
    relay.deliver(a)
    assert relay.ready(b)["decision"] == "deliver"
    relay.deliver(b)
    assert relay.queue()["state"] == "delivered"
    done = relay.ready(b)
    assert (done["decision"], done["kind"]) == ("skip", "delivered")


def test_a_commit_that_changes_nothing_is_skipped(relay):
    relay.deliver(relay.switch)
    pins = relay.merge("the nightly pins", lambda repo: repo.move_pin("intro"))
    out = relay.ready(pins)
    assert (out["decision"], out["kind"]) == ("skip", "nothing")
    assert relay.queue()["slots"] == []


@pytest.mark.parametrize("args, decision, kind", [
    ((), "skip", "waits"),
    (("--by-hand",), "refuse", "earlier"),
    (("--by-hand", "--fold"), "deliver", "fold"),
])
def test_a_later_commit_is_delivered_before_an_earlier_one_only_by_hand_and_folded(relay, args, decision, kind):
    relay.deliver(relay.switch)
    relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))
    out = relay.ready(b, *args)
    assert (out["decision"], out["kind"]) == (decision, kind), out


def test_a_commit_before_the_last_delivery_is_not_delivered_again(relay):
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    b = relay.merge("lqcontrol (#92)", relay.edit_lecture("lqcontrol", "More."))
    relay.deliver(a)
    relay.deliver(b)
    assert (relay.ready(a)["decision"], relay.ready(a)["kind"]) == ("skip", "delivered")
    by_hand = relay.ready(a, "--by-hand")
    assert (by_hand["decision"], by_hand["kind"]) == ("refuse", "delivered") and "revert it in the pool" in by_hand["why"]


def test_nothing_is_delivered_for_a_site_with_no_cutover_mark(relay):
    relay.repo.write_manifest(consumers=("dp",))
    out = relay.ready(relay.switch, "--by-hand")
    assert (out["decision"], out["kind"]) == ("refuse", "unmarked")
    assert relay.ready(relay.switch)["decision"] == "skip"
    assert relay.queue()["state"] == "unmarked"


# --------------------------------------------------------------------------- #
# The check before each delivery: the series' lectures/ edited since          #
# --------------------------------------------------------------------------- #
def test_an_edit_in_the_series_since_the_last_delivery_stops_the_next(relay):
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("lqcontrol", "More."))
    edit = relay.person_edits()

    out = relay.ready(a)
    assert (out["decision"], out["kind"]) == ("refuse", "edited")
    assert out["edited"]["files"] == ["lectures/kalman.md"] and out["edited"]["commits"][0]["sha"] == edit
    assert edit[:7] in out["why"]
    q = relay.queue()
    assert q["state"] == "edited" and q["slots"] == [a]
    assert relay.ready(a, "--by-hand")["decision"] == "refuse"
    over = relay.ready(a, "--by-hand", "--overwrite-edits")
    assert (over["decision"], over["kind"]) == ("deliver", "head")
    # The ordinary edited notice: the override on this commit, which delivers it.
    assert "delivers nothing" not in out["why"]
    body = notice(relay, a, "edited", "--why", out["why"], "--print").stdout
    assert "To deliver it: Port the change" in body and "To go on:" not in body
    assert "dispatch relay.yml with this site, target and commit and `overwrite-edits`" in body


@pytest.mark.parametrize("case", ["the edit matches the next delivery", "an edit outside the tree, then a pin"])
def test_the_notice_of_an_edited_slot_that_delivers_nothing_does_not_offer_overwriting_with_it(relay, case):
    """The queue's fallback slot (every candidate a no-op against the edited
    HEAD) is refused as edited, but `overwrite-edits` on it delivers nothing:
    the refusal says so, and its notice says how to go on instead of offering
    that dispatch."""
    relay.deliver(relay.switch)
    if case == "the edit matches the next delivery":
        a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
        relay.person_edits("lectures/kalman.md", "\nMore.\n")
    else:
        relay.person_edits("lectures/old_page.md", "\n")
        a = relay.merge("the nightly pins (#91)", lambda repo: repo.move_pin("intro"))
    q = relay.queue()
    assert q["state"] == "edited" and q["queue"] == [] and q["slots"] == [a]

    out = relay.ready(a)

    assert (out["decision"], out["kind"]) == ("refuse", "edited")
    assert out["why"].endswith("so `overwrite-edits` on it delivers nothing"), out["why"]
    # What the bare remedy would do: nothing.
    over = relay.ready(a, "--by-hand", "--overwrite-edits")
    assert (over["decision"], over["kind"]) == ("skip", "nothing")
    body = notice(relay, a, "edited", "--why", out["why"], "--print").stdout
    assert "delivering this commit changes nothing the series holds now" in body
    assert "To go on: Port the change" in body and "put the series' `lectures/` back" in body
    assert "once a later pool commit changes what the series holds" in body
    assert "To deliver it:" not in body and "with this site, target and commit and `overwrite-edits`" not in body


def test_an_edit_that_matches_the_next_delivery_still_gets_a_slot_that_refuses_it(relay):
    """A person's edit makes the series hold exactly what the next pool
    commit delivers: against the edited HEAD the simulation drops that
    commit as a no-op, but the series was edited, so a push's run keeps one
    slot, the oldest candidate, whose check refuses it as edited (and posts
    the notice) rather than stay silent."""
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    edit = relay.person_edits("lectures/kalman.md", "\nMore.\n")

    q = relay.queue()

    assert q["state"] == "edited" and q["edited"]["commits"][0]["sha"] == edit
    # The edit is exactly the delivery: nothing left to deliver against the edited HEAD.
    assert q["candidates"] == [a] and q["no_op"] == [a] and q["queue"] == []
    assert q["slots"] == [a]
    out = relay.ready(a)
    assert (out["decision"], out["kind"]) == ("refuse", "edited"), out
    assert edit[:7] in out["why"]


@pytest.mark.parametrize("where", ["lectures/old_page.md", ".relay/delivered.json"])
def test_an_edit_outside_the_tree_or_to_the_record_stops_it_too(relay, where):
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    relay.person_edits(where, "\n")
    assert relay.ready(a)["kind"] == "edited"


def test_an_edit_reverted_in_the_series_no_longer_stops_it(relay):
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    edit = relay.person_edits()
    git(relay.target, *GIT_ID, "revert", "--no-edit", edit)
    assert relay.ready(a)["decision"] == "deliver"


# --------------------------------------------------------------------------- #
# The volume hold                                                             #
# --------------------------------------------------------------------------- #
def test_a_delivery_that_deletes_a_page_or_writes_many_is_held(relay):
    relay.deliver(relay.switch)
    toc = relay.root / "sites" / "dp" / "_toc.yml"
    drop = relay.merge("drop gone (#93)", lambda repo: toc.write_text(
        toc.read_text(encoding="utf-8").replace("  - file: gone\n", ""), encoding="utf-8"))
    later = relay.merge("kalman (#94)", relay.edit_lecture("kalman", "More."))

    q = relay.queue()

    assert [e["outcome"] for e in q["queue"]] == ["held"] and q["slots"] == [drop]
    assert q["queue"][0]["hold"] == "it deletes 1 page (lectures/gone.md)"
    assert relay.ready(later)["kind"] == "waits"
    res, plan = deliver(relay.repo, "dp", relay.target, drop, "--hold-over", "0")
    assert plan["hold"] == "it deletes 1 page (lectures/gone.md)" and res.returncode == 0
    git(relay.target, "checkout", "-q", "--", ".")
    git(relay.target, "clean", "-qfd")


def test_the_volume_counts_pages_and_says_whether_text_changed():
    relay = load_relay_module()
    v = relay.volume(["lectures/a.md", "lectures/b.md", "lectures/_static/x.png"], [], hold_over=1)
    assert v == {"pages": ["lectures/a.md", "lectures/b.md"], "deleted_pages": [], "text": True,
                 "hold": "it writes 2 pages, more than 1"}
    figure = relay.volume(["lectures/_static/lecture_specific/kalman/k.png", ".relay/delivered.json"], [], 1)
    assert figure["text"] is False and figure["hold"] is None
    assert relay.volume([], ["lectures/_admonition/gpu.md"], 0)["text"] is True
    assert relay.volume(["lectures/_toc.yml"], [], None)["text"] is True
    assert relay.volume(["lectures/a.md"] * 20, ["lectures/b.md"], None)["hold"] is None


def load_relay_module():
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("relay_for_volume", str(TOOLS_DIR / "relay"))
    spec = importlib.util.spec_from_loader("relay_for_volume", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- #
# E11: a lecture dropped from the site is deleted by the delivery, and only it #
# --------------------------------------------------------------------------- #
def test_a_lecture_dropped_from_the_contents_is_deleted_by_its_delivery_and_only_it(relay):
    relay.deliver(relay.switch)
    toc = relay.root / "sites" / "dp" / "_toc.yml"
    drop = relay.merge("drop gone (#93)", lambda repo: toc.write_text(
        toc.read_text(encoding="utf-8").replace("  - file: gone\n", ""), encoding="utf-8"))
    head = git(relay.target, "rev-parse", "HEAD").strip()
    res, plan = deliver(relay.repo, "dp", relay.target, drop, "--base-at", head, "--hold-over", "10")
    assert res.returncode == 0 and plan["hold"] and plan["deleted"] == ["lectures/gone.md"]
    sha = commit_delivery(relay.target, plan)
    changed = git(relay.target, "diff", "--name-status", "--no-renames", f"{sha}^", sha).split("\n")
    assert sorted(l for l in changed if l) == ["D\tlectures/gone.md", "M\t.relay/delivered.json",
                                                "M\tlectures/_toc.yml"]
    assert (relay.target / "lectures" / "old_page.md").is_file()


# --------------------------------------------------------------------------- #
# The notices                                                                 #
# --------------------------------------------------------------------------- #
def plan_file(relay, text=True):
    path = relay.root / "notice-plan.json"
    pages = ["lectures/kalman.md"] if text else []
    path.write_text(json.dumps({"volume": {"pages": pages, "deleted_pages": [], "text": text}}), encoding="utf-8")
    return str(path)


def notice(relay, commit, kind, *args):
    res = relay.run("notice", "dp", TARGET, "--commit", commit, "--kind", kind, *args)
    assert res.returncode == 0, res.stdout + res.stderr
    return res


def comments(relay):
    return {i["number"]: [c["body"] for c in i["comments"]] for i in relay.issues()}


def test_a_delivery_that_changes_text_is_noticed_on_the_pool_pull_request_and_the_targets_issue(relay):
    a = relay.merge("Fixes #12: kalman (#91)", relay.edit_lecture("kalman", "More."))
    notice(relay, a, "delivered", "--plan", plan_file(relay), "--merged", "c" * 40,
           "--pull-request", f"https://github.com/{TARGET}/pull/5", "--pool-pr")
    issue = next(i for i in relay.issues() if "relay-notice" in i["labels"])
    assert issue["title"] == f"relay({TARGET}): notices"
    assert issue["body"].rstrip().endswith(f"<!-- relay-check: notice:{TARGET} -->")
    posted = comments(relay)
    assert len(posted[issue["number"]]) == 1 and posted[91] == posted[issue["number"]]
    body = posted[91][0]
    assert body.startswith(f"**Delivered to {TARGET}:**") and "1 page written (`lectures/kalman.md`)" in body
    assert f"QuantEcon/lectures@{a} (QuantEcon/lectures#91)" in body and f"commit/{'c' * 40}" in body
    assert "`Fixes #12: kalman (#91)`" in body  # the subject as inert code: it closes and links nothing


def test_a_figure_only_delivery_posts_no_notice(relay):
    a = relay.merge("a figure (#91)")
    res = notice(relay, a, "delivered", "--plan", plan_file(relay, text=False))
    assert "changes no lecture text" in res.stdout and relay.issues() == []


def test_a_target_not_named_live_notifies_its_issue_alone_once_and_links_no_pool_pull_request(relay):
    """The default: no comment on the pool pull request, which the notice
    names as code, so GitHub records no mention there."""
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    for _ in range(2):
        notice(relay, a, "hold", "--why", "it writes 12 pages, more than 10")
    posted = comments(relay)
    assert 91 not in posted
    (only,) = posted.values()
    assert len(only) == 1
    assert only[0].startswith(f"**Not delivered to {TARGET}** (hold)") and "`release-hold`" in only[0]
    assert f"<!-- relay-notice: {TARGET} {a} hold -->" in only[0]
    assert f"(`QuantEcon/lectures#91`)" in only[0] and only[0].count("QuantEcon/lectures#91") == 1


def test_a_marker_in_someone_elses_comment_holds_no_notice_back(relay):
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    marker = f"<!-- relay-notice: {TARGET} {a} hold -->"
    data = json.loads(relay.store.read_text()) if relay.store.exists() else {"issues": [], "log": []}
    data["issues"].append({"number": 91, "title": "a pool pull request", "body": "", "state": "open", "labels": [],
                           "comments": [{"body": marker, "user": "someone"}]})
    relay.store.write_text(json.dumps(data), encoding="utf-8")

    notice(relay, a, "hold", "--why", "x", "--pool-pr")

    assert [c["user"] for c in next(i for i in relay.issues() if i["number"] == 91)["comments"]] == [
        "someone", "github-actions[bot]"]
    jq = next(c for c in json.loads(relay.store.read_text())["log"] if "--jq" in c)
    assert '.user.login == "github-actions[bot]"' in jq[jq.index("--jq") + 1]


def test_a_delivery_made_with_an_override_is_noticed_and_names_it_though_it_changes_no_text(relay):
    a = relay.merge("a figure (#91)")
    notice(relay, a, "delivered", "--plan", plan_file(relay, text=False), "--override", "release-hold: it deletes 1 page")
    (only,) = comments(relay).values()
    assert only[0].startswith(f"**Delivered to {TARGET}:**")
    assert "Made by hand, with overrides:\n- release-hold: it deletes 1 page" in only[0]


@pytest.mark.parametrize("kind, how", [("edited", "`overwrite-edits`"), ("lint", "`fold-earlier`"),
                                       ("moved", "on the new main"), ("failed", "The run's log says why"),
                                       ("check", "tools/relay diff --delivered")])
def test_each_refusal_says_how_to_deliver(relay, kind, how):
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    res = notice(relay, a, kind, "--why", "a reason", "--print")
    assert f"(**{kind}**)" not in res.stdout and f"** ({kind}):" in res.stdout and how in res.stdout
    assert relay.issues() == []


# --------------------------------------------------------------------------- #
# The morning check                                                           #
# --------------------------------------------------------------------------- #
def pending(relay, now, *args):
    out = relay.root / "pending.json"
    res = relay.run("pending", "--checkout", f"{TARGET}={relay.target}", "--now", now, "--json", str(out), *args)
    return res, json.loads(out.read_text(encoding="utf-8"))["results"]


LATER = "2099-01-01T00:00:00+00:00"
NOW = "2000-01-01T00:00:00+00:00"


def test_the_morning_check_fails_on_a_merge_not_delivered_after_the_grace_period(relay):
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    relay.merge("the nightly pins", lambda repo: repo.move_pin("intro"))

    merged = datetime.fromisoformat(git(relay.root, "log", "-1", "--format=%cI", a).strip())
    # Inside the six hours' grace: owed, and not late.
    res, (r,) = pending(relay, (merged + timedelta(hours=1)).isoformat(), "--issues")
    assert res.returncode == 0, res.stdout + res.stderr
    assert shas(r["queue"]) == [a] and r["late"] == [] and r["grace_hours"] == 6
    assert not any("relay-pending" in i["labels"] for i in relay.issues())
    res, (r,) = pending(relay, (merged + timedelta(hours=7)).isoformat())
    assert res.returncode == 1 and shas(r["late"]) == [a]

    res, (r,) = pending(relay, LATER, "--issues")
    assert res.returncode == 1, res.stdout + res.stderr
    assert shas(r["late"]) == [a]
    (issue,) = [i for i in relay.issues() if "relay-pending" in i["labels"]]
    assert issue["state"] == "open" and issue["body"].rstrip().endswith(f"<!-- relay-check: pending:{TARGET} -->")
    assert f"`{a[:7]}`" in issue["body"] and "(late)" in issue["body"]
    assert "the oldest commit above" in issue["body"] and "none to dispatch" not in issue["body"]

    relay.deliver(a)
    res, (r,) = pending(relay, LATER, "--issues")
    assert res.returncode == 0 and r["queue"] == [] and r["late"] == []
    assert next(i for i in relay.issues() if "relay-pending" in i["labels"])["state"] == "closed"


def test_the_morning_check_reads_the_last_delivery_once(relay):
    """Each read of a delivery GitHub has not recorded yet waits: the morning
    check reads it once, not once for itself and again for the queue."""
    first = relay.deliver(relay.switch)
    relay.deliver(relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More.")))
    late = git(relay.target, "rev-parse", "HEAD").strip()
    relay.api[f"repos/{TARGET}/commits/{late}/pulls"] = []

    _, (r,) = pending(relay, NOW)

    assert r["last_delivery"]["sha"] == first
    reads = [c for c in json.loads(relay.store.read_text())["log"] if c[-1] == f"repos/{TARGET}/commits/{late}/pulls"]
    assert len(reads) == 5


def test_before_the_first_delivery_it_counts_from_the_switch(relay):
    res, (r,) = pending(relay, LATER)
    assert res.returncode == 1
    assert r["last_delivery"] is None and shas(r["late"]) == [relay.switch]
    assert "no delivery yet" in res.stdout or "none yet" in res.stdout


def test_an_edited_series_fails_the_morning_check(relay):
    relay.deliver(relay.switch)
    relay.person_edits()
    res, (r,) = pending(relay, NOW)
    assert res.returncode == 1 and r["edited"] and r["late"] == []
    assert "deliveries stopped" in res.stdout


def test_an_edited_series_owed_nothing_to_dispatch_is_not_sent_to_the_oldest_commit_above(relay):
    """Every pool commit since the last delivery changes nothing against the
    edited series (the edit matches the next delivery), so the issue lists
    none: it says how to clear the edit, not to dispatch "the oldest commit
    above"."""
    relay.deliver(relay.switch)
    a = relay.merge("kalman (#91)", relay.edit_lecture("kalman", "More."))
    relay.person_edits("lectures/kalman.md", "\nMore.\n")

    res, (r,) = pending(relay, LATER, "--issues")

    assert res.returncode == 1 and r["edited"] and r["queue"] == [] and r["no_op"] == [a], res.stdout + res.stderr
    (issue,) = [i for i in relay.issues() if "relay-pending" in i["labels"]]
    body = issue["body"]
    assert "Deliveries are stopped:" in body and "the oldest commit above" not in body
    assert f"No pool commit since the last delivery changes what {TARGET} holds now" in body
    assert "put the series' `lectures/` back" in body and "`overwrite-edits`" in body


def test_a_target_whose_site_has_not_cut_over_is_not_checked(relay):
    relay.repo.write_manifest(consumers=("dp",))
    res, results = pending(relay, LATER)
    assert res.returncode == 0 and results == [] and "has not cut over" in res.stdout


def pending_issue(relay, target, number):
    """An open issue the morning check opened for ``target`` on an earlier day."""
    data = json.loads(relay.store.read_text()) if relay.store.exists() else {"issues": [], "log": []}
    data["issues"].append({"number": number, "title": f"relay({target}): deliveries not made",
                           "body": f"Owed.\n\n<!-- relay-check: pending:{target} -->", "state": "open",
                           "labels": ["relay-pending"], "comments": []})
    relay.store.write_text(json.dumps(data), encoding="utf-8")


def test_the_issue_of_a_target_no_longer_in_targets_is_closed_and_an_errored_ones_kept(relay):
    """A target removed from relay.yml's TARGETS is no longer checked: its
    old issue is closed, saying so. A target that could not be checked
    keeps its issue as it is."""
    gone, broken = "QuantEcon/gone-target", "QuantEcon/broken-target"
    (relay.root / ".github" / "workflows" / "relay.yml").write_text(
        f"env:\n  TARGETS: dp={TARGET} dp={broken}\n  HOLD_OVER: '10'\n", encoding="utf-8")
    relay.deliver(relay.switch)
    pending_issue(relay, gone, 201)
    pending_issue(relay, broken, 202)

    out = relay.root / "pending.json"
    res = relay.run("pending", "--checkout", f"{TARGET}={relay.target}", "--checkout",
                    f"{broken}={relay.root / 'no-such-checkout'}", "--now", LATER, "--json", str(out), "--issues")

    assert res.returncode == 2, res.stdout + res.stderr
    results = {r["target"]: r for r in json.loads(out.read_text(encoding="utf-8"))["results"]}
    assert results[broken]["error"] and not results[TARGET].get("error")
    issues = {i["number"]: i for i in relay.issues()}
    assert issues[201]["state"] == "closed"
    (said,) = [c["body"] for c in issues[201]["comments"]]
    assert said.startswith("No longer checked:") and f"{gone} is not in relay.yml's TARGETS" in said
    assert issues[202]["state"] == "open" and issues[202]["comments"] == []
    assert f"closed #201 ({gone}, no longer checked)" in res.stdout


def test_the_issue_of_a_target_whose_cutover_mark_is_removed_is_closed(relay):
    """A rollback removes the site's ``cutover:`` mark: the target is no
    longer checked, so its old issue is closed, saying why."""
    pending_issue(relay, TARGET, 201)
    relay.repo.write_manifest(consumers=("dp",))

    res, results = pending(relay, LATER, "--issues")

    assert res.returncode == 0 and results == [], res.stdout + res.stderr
    (issue,) = relay.issues()
    assert issue["state"] == "closed"
    (said,) = [c["body"] for c in issue["comments"]]
    assert said.startswith("No longer checked: its site has no `cutover:` mark in sync/manifest.yml")
