"""tools/relay deliver: the lint's prefixes checked against each edition's
live configuration (QuantEcon/project-monorepo#81: "every {doc} or {ref}
prefix is a key in each target edition's live _config.yml").

The editions are read from the series checkout's own translation sync
workflows, and each edition's ``_config.yml`` from its default branch by
git. Here each edition is a local bare repository reached through git's
``url.<base>.insteadOf``, as ``conftest.Upstreams`` makes them, so the read
runs unchanged and offline."""

from __future__ import annotations

import os
import subprocess

import pytest
import yaml

from conftest import GIT_ID, git, lecture_text
from test_relay import load_relay, pool_head, promoted, relay_repo, site
from test_relay_deliver import hand_tree, rules, series_checkout, status

RELAY = load_relay()

# The shape of QuantEcon/lecture-python-programming's sync-translations-fa.yml.
SYNC = """\
# Sync Translations -- {language}
# On merged PR, translate changed lectures into the target repo
# (QuantEcon/action-translation).
name: Sync Translations ({language})

on:
  pull_request:
    types: [closed]
    branches: [main]
    paths:
      - 'lectures/**/*.md'
      - 'lectures/_toc.yml'

jobs:
  sync:
    if: github.event.pull_request.merged == true
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2

      - uses: QuantEcon/action-translation@v0
        with:
          mode: {mode}
          target-repo: {repo}
          target-language: {language}
          source-language: en
{docs}          anthropic-api-key: ${{{{ secrets.ANTHROPIC_API_KEY }}}}
          github-token: ${{{{ secrets.QUANTECON_SERVICES_PAT }}}}
"""


def sync_workflow(repo, language, mode="sync", docs="lectures"):
    return SYNC.format(language=language, mode=mode, repo=repo,
                       docs="" if docs is None else f"          docs-folder: {docs}\n")


def edition_config(prefixes):
    """An edition's _config.yml mapping ``prefixes`` (none: no mapping)."""
    lines = ["title: An edition", "sphinx:", "  config:"]
    if prefixes:
        lines.append("    intersphinx_mapping:")
        for p in prefixes:
            lines += [f"      {p}:", f"        - https://{p}.quantecon.org/", "        - null"]
    else:
        lines.append("    mathjax_path: https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-mml-chtml.js")
    return "\n".join(lines) + "\n"


def write_workflows(folder, files):
    wf = folder / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (wf / name).write_text(text, encoding="utf-8")


@pytest.fixture
def edition(upstreams):
    """``edition(name, prefixes, docs="lectures")``: an edition repository
    ``test/<name>`` whose ``<docs>/_config.yml`` maps ``prefixes``; returns
    its commit."""
    def make(name, prefixes, docs="lectures", config=None):
        sha = upstreams.commit(name, {f"{docs}/_config.yml": config if config is not None else edition_config(prefixes),
                                      f"{docs}/intro.md": "# An edition\n"})
        git(upstreams.root / "test" / f"{name}.git", "config", "uploadpack.allowFilter", "true")
        return sha
    return make


# --------------------------------------------------------------------------- #
# The lint, given the editions' prefixes                                        #
# --------------------------------------------------------------------------- #
FA = {"repo": "QuantEcon/x.fa", "prefixes": []}
FR = {"repo": "QuantEcon/x.fr", "prefixes": ["intermediate"]}


@pytest.mark.parametrize("text, editions, found, named", [
    # The delivered config maps it, one edition does not: refused, naming that edition alone.
    ("See {doc}`intermediate:kalman`.\n", [FA, FR], [("prefix", "lec.md")], ["QuantEcon/x.fa"]),
    ("See {doc}`the filter <intermediate:kalman>`.\n", [FR, FA], [("prefix", "lec.md")], ["QuantEcon/x.fa"]),
    ("See {ref}`intermediate:a-label`.\n", [FA, {**FR, "prefixes": []}], [("prefix", "lec.md")],
     ["QuantEcon/x.fa", "QuantEcon/x.fr"]),
    # Every edition maps it, or there is none: clean.
    ("See {doc}`intermediate:kalman`.\n", [FR], [], []),
    ("See {doc}`intermediate:kalman`.\n", [], [], []),
    # A link with no prefix needs no mapping.
    ("See {doc}`kalman`.\n", [FA], [], []),
    # Unknown to the delivered config: one refusal, the series' own.
    ("See {doc}`nowhere:kalman`.\n", [FA, FR], [("prefix", "lec.md")], []),
    # A label with a colon that a delivered page defines is a label, not a prefix.
    ("(intermediate:defn)=\n## A section\n\nSee {ref}`below <intermediate:defn>`.\n", [FA], [], []),
    # A prefix in code or an inline literal is not a link.
    ("```{code-cell} ipython3\nx = '{doc}`intermediate:kalman`'\n```\n", [FA], [], []),
])
def test_the_lint_checks_each_prefix_against_every_edition(text, editions, found, named):
    _, t = hand_tree({"lec.md": lecture_text("A lecture", text)})
    problems = RELAY.lint(t, None, editions)
    assert rules(problems) == found
    if found and named:
        detail = problems[0][2]
        assert "live _config.yml of the edition" in detail
        assert [e["repo"] for e in (FA, FR) if e["repo"] in detail] == named
    elif found:
        assert "the delivered _config.yml does not map" in problems[0][2]


# --------------------------------------------------------------------------- #
# Which editions: the series' sync workflows                                    #
# --------------------------------------------------------------------------- #
def test_the_editions_are_the_series_sync_targets(tmp_path):
    series = tmp_path / "series"
    write_workflows(series, {
        "sync-translations-zh-cn.yml": sync_workflow("QuantEcon/s.zh-cn", "zh-cn"),
        "sync-translations-fa.yml": sync_workflow("QuantEcon/s.fa", "fa", docs="lectures/"),
        "sync-translations-fr.yml": sync_workflow("QuantEcon/s.fr", "fr", docs=None),
        # The action in another mode starts no edition's sync.
        "review.yml": sync_workflow("QuantEcon/s.fa", "fa", mode="review"),
        # A stand-in that names the action only in a comment.
        "standin.yml": "# records what QuantEcon/action-translation would read\non: push\njobs:\n  a:\n"
                       "    runs-on: ubuntu-latest\n    steps:\n      - run: echo\n",
        "ci.yml": "on: push\njobs: {}\n",
        "notes.txt": "QuantEcon/action-translation",
        # Another repository's action, whose path merely contains the name.
        "other.yml": sync_workflow("QuantEcon/s.de", "de").replace(
            "QuantEcon/action-translation@v0", "someone/QuantEcon/action-translation@v0"),
    })
    assert RELAY.sync_editions(series) == [
        {"repo": "QuantEcon/s.fa", "docs_folder": "lectures", "workflow": "sync-translations-fa.yml"},
        # No docs-folder: the action's default, lectures/.
        {"repo": "QuantEcon/s.fr", "docs_folder": "lectures", "workflow": "sync-translations-fr.yml"},
        {"repo": "QuantEcon/s.zh-cn", "docs_folder": "lectures", "workflow": "sync-translations-zh-cn.yml"},
    ]


def test_a_series_with_no_sync_has_no_edition(tmp_path):
    assert RELAY.sync_editions(tmp_path) == []
    write_workflows(tmp_path, {"ci.yml": "on: push\njobs: {}\n"})
    assert RELAY.sync_editions(tmp_path) == []


@pytest.mark.parametrize("text, why", [
    (sync_workflow("${{ vars.EDITION }}", "fa"), "`target-repo`"),
    (sync_workflow("QuantEcon/s.fa", "fa", mode="${{ inputs.mode }}"), "`mode`"),
    (sync_workflow("not-a-repository", "fa"), "not owner/name"),
    (sync_workflow("QuantEcon/..", "fa"), "not owner/name"),
    (sync_workflow("../s.fa", "fa"), "not owner/name"),
    (sync_workflow("./s.fa", "fa"), "not owner/name"),
    (sync_workflow("QuantEcon/.", "fa"), "not owner/name"),
    # No mode: the action requires one, and sync is not assumed.
    (sync_workflow("QuantEcon/s.fa", "fa").replace("          mode: sync\n", ""), "`mode`"),
    # The action's repository used some other way: a reusable workflow, an action in a sub-folder.
    ("# QuantEcon/action-translation\non: push\njobs:\n  sync:\n"
     "    uses: QuantEcon/action-translation/.github/workflows/sync.yml@v1\n"
     "    with:\n      target-repo: QuantEcon/s.fa\n", "a job uses"),
    (sync_workflow("QuantEcon/s.fa", "fa").replace("QuantEcon/action-translation@v0",
                                                   "QuantEcon/action-translation/sync@v1"), "a step uses"),
    (sync_workflow("QuantEcon/s.fa", "fa").replace("QuantEcon/action-translation@v0",
                                                   "quantecon/ACTION-TRANSLATION/sync@v1"), "a step uses"),
    (sync_workflow("QuantEcon/s.fa", "fa", docs="../elsewhere"), "`docs-folder`"),
    ("# QuantEcon/action-translation\njobs: [unclosed\n", "is not YAML"),
    (sync_workflow("QuantEcon/s.fa", "fa").replace("          target-repo: QuantEcon/s.fa\n", ""), "`target-repo`"),
])
def test_a_sync_step_it_cannot_read_for_certain_stops_the_run(tmp_path, text, why):
    write_workflows(tmp_path, {"sync-translations-fa.yml": text})
    with pytest.raises(RELAY.RelayError, match=why):
        RELAY.sync_editions(tmp_path)


def escaped(text, uses):
    """``text`` with no comment naming the action, and its step's ``uses:``
    written as ``uses`` (a YAML double-quoted string, escapes and all)."""
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#")) + "\n"
    text = text.replace("uses: QuantEcon/action-translation@v0", f"uses: {uses}")
    assert "quantecon/action-translation" not in text.lower()
    return text


def test_an_escaped_name_is_read_as_the_action(tmp_path):
    """Every workflow is parsed: a quoted escape (``\x2d`` for ``-``) does
    not hide the action's step."""
    write_workflows(tmp_path, {"sync-translations-fa.yml": escaped(
        sync_workflow("QuantEcon/s.fa", "fa"), '"QuantEcon/action\\x2dtranslation@v0"')})
    assert RELAY.sync_editions(tmp_path) == [
        {"repo": "QuantEcon/s.fa", "docs_folder": "lectures", "workflow": "sync-translations-fa.yml"}]


@pytest.mark.parametrize("uses, why", [
    ('"QuantEcon\\/action-translation/sync@v1"', "a step uses"),
    ('"QuantEcon/action\\x2dtranslation/sync@v1"', "a step uses"),
])
def test_an_escaped_name_does_not_hide_another_use_of_the_action(tmp_path, uses, why):
    write_workflows(tmp_path, {"sync-translations-fa.yml": escaped(sync_workflow("QuantEcon/s.fa", "fa"), uses)})
    with pytest.raises(RELAY.RelayError, match=why):
        RELAY.sync_editions(tmp_path)


def test_an_escaped_reusable_workflow_stops_the_run(tmp_path):
    text = ('on: push\njobs:\n  sync:\n'
            '    uses: "QuantEcon\\/action-translation/.github/workflows/sync.yml@v1"\n')
    assert "quantecon/action-translation" not in text.lower()
    write_workflows(tmp_path, {"sync.yml": text})
    with pytest.raises(RELAY.RelayError, match="a job uses"):
        RELAY.sync_editions(tmp_path)


def test_a_workflow_that_is_not_yaml_and_names_no_action_is_left_alone(tmp_path):
    write_workflows(tmp_path, {"broken.yml": "on: push\njobs: [unclosed\n",
                               "sync-translations-fa.yml": sync_workflow("QuantEcon/s.fa", "fa")})
    assert [e["repo"] for e in RELAY.sync_editions(tmp_path)] == ["QuantEcon/s.fa"]


def test_a_workflow_that_is_a_link_stops_the_run(tmp_path):
    elsewhere = tmp_path / "elsewhere.yml"
    elsewhere.write_text(sync_workflow("QuantEcon/s.fa", "fa"), encoding="utf-8")
    write_workflows(tmp_path / "series", {"ci.yml": "on: push\njobs: {}\n"})
    (tmp_path / "series" / ".github" / "workflows" / "sync-translations-fa.yml").symlink_to(elsewhere)
    with pytest.raises(RELAY.RelayError, match="sync-translations-fa.yml is a link"):
        RELAY.sync_editions(tmp_path / "series")


def test_workflows_reached_through_a_link_stop_the_run(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    write_workflows(elsewhere, {"sync-translations-fa.yml": sync_workflow("QuantEcon/s.fa", "fa")})
    series = tmp_path / "series"
    series.mkdir()
    (series / ".github").symlink_to(elsewhere / ".github")
    with pytest.raises(RELAY.RelayError, match="is a link"):
        RELAY.sync_editions(series)


# --------------------------------------------------------------------------- #
# Each edition's live configuration, read by git                                #
# --------------------------------------------------------------------------- #
def found(*names, docs="lectures"):
    return [{"repo": f"test/{n}", "docs_folder": docs, "workflow": f"sync-{n}.yml"} for n in names]


def test_each_edition_s_configuration_is_read_from_its_default_branch(edition, upstreams, tmp_path, monkeypatch):
    for key, value in upstreams.env.items():
        monkeypatch.setenv(key, value)
    fa = edition("s.fa", [])
    fr = edition("s.fr", ["intro", "intermediate"])
    zh = edition("s.zh-cn", ["intermediate"], docs="docs")
    got = RELAY.edition_configs(found("s.fa", "s.fr") + found("s.zh-cn", docs="docs") + found("s.fa"), tmp_path)
    assert [(e["repo"], e["commit"], e["prefixes"]) for e in got] == [
        ("test/s.fa", fa, []), ("test/s.fr", fr, ["intermediate", "intro"]), ("test/s.zh-cn", zh, ["intermediate"]),
        ("test/s.fa", fa, []),
    ]
    # One edition named twice is read once.
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("edition-")) == [
        "edition-0", "edition-1", "edition-2"]
    # The newest commit on the default branch is the one read.
    fa2 = upstreams.commit("s.fa", {"lectures/_config.yml": edition_config(["intermediate"])})
    got = RELAY.edition_configs(found("s.fa"), tmp_path / "again")
    assert (got[0]["commit"], got[0]["prefixes"]) == (fa2, ["intermediate"])


def test_only_a_key_a_prefix_can_be_is_read(edition, upstreams, tmp_path, monkeypatch):
    """A key with a line break could start a workflow command in the run's
    log (``::error …``): it is no prefix a link can name, and is dropped."""
    config = ("sphinx:\n  config:\n    intersphinx_mapping:\n"
              "      \"jax\\n::error::planted\": [https://jax.quantecon.org/, null]\n"
              "      \"a b\": [https://x.org/, null]\n"
              "      intermediate: [https://python.quantecon.org/, null]\n")
    assert RELAY.mapped_prefixes(__import__("yaml").safe_load(config)) == {"intermediate"}
    for key, value in upstreams.env.items():
        monkeypatch.setenv(key, value)
    edition("s.fa", [], config=config)
    (got,) = RELAY.edition_configs(found("s.fa"), tmp_path)
    assert got["prefixes"] == ["intermediate"]


def test_a_key_yaml_reads_as_no_string_is_no_prefix():
    """An unquoted ``123:``, ``1.5:`` or ``true:`` is read as a number or a
    boolean: no link's prefix is one, whatever its text."""
    config = yaml.safe_load("sphinx:\n  config:\n    intersphinx_mapping:\n"
                            "      123: [https://a.org/, null]\n"
                            "      1.5: [https://b.org/, null]\n"
                            "      true: [https://c.org/, null]\n"
                            "      '456': [https://d.org/, null]\n"
                            "      jax: [https://jax.quantecon.org/, null]\n")
    assert RELAY.mapped_prefixes(config) == {"456", "jax"}


def test_the_read_is_anonymous_and_from_github(tmp_path, monkeypatch):
    """Every git call of the read resets the credential helpers and extra
    headers git's configuration may set, and the clone names
    https://github.com/<repo>.git."""
    calls, envs = [], []

    def fake(args, **kwargs):
        calls.append(list(args))
        envs.append(kwargs["env"])
        out = {"rev-parse": "0" * 40 + "\n", "show": "title: x\n"}.get(args[7] if args[5] == "-C" else "", "")
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(RELAY.subprocess, "run", fake)
    # An askpass program an editor or a session sets could supply a password.
    monkeypatch.setenv("GIT_ASKPASS", "/usr/local/bin/editor-askpass")
    monkeypatch.setenv("SSH_ASKPASS", "/usr/local/bin/ssh-askpass")
    (got,) = RELAY.edition_configs(found("s.fa"), tmp_path)
    assert got["commit"] == "0" * 40 and got["prefixes"] == []
    assert [c[5] for c in calls] == ["clone", "-C", "-C"]
    for call in calls:
        assert call[:5] == ["git", "-c", "credential.helper=", "-c", "http.extraHeader="]
    assert "https://github.com/test/s.fa.git" in calls[0]
    for env in envs:
        # Removed, not set empty.
        assert "GIT_ASKPASS" not in env and "SSH_ASKPASS" not in env
        assert env["GIT_CONFIG_GLOBAL"] == os.devnull and env["GIT_CONFIG_NOSYSTEM"] == "1"
        assert env["GIT_TERMINAL_PROMPT"] == "0"


@pytest.mark.parametrize("where", ["global", "xdg", "system"])
def test_no_rewrite_in_git_s_own_configuration_applies(edition, upstreams, tmp_path, monkeypatch, where):
    """A user's or the system's git configuration that rewrites
    https://github.com/ (to SSH, say; here to a path that does not exist,
    by a longer prefix than the test's own, so it would win) is not read."""
    for key, value in upstreams.env.items():
        monkeypatch.setenv(key, value)
    for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(key, raising=False)
    fake = tmp_path / "fake-config"
    rewrite = ('[url "file:///nonexistent/"]\n\tinsteadOf = https://github.com/test/\n'
               '[http "https://github.com/"]\n\textraheader = AUTHORIZATION: basic planted\n')
    if where == "system":
        fake.write_text(rewrite, encoding="utf-8")
        monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(fake))
    else:
        home = tmp_path / "home"
        target = home / ".gitconfig" if where == "global" else home / ".config" / "git" / "config"
        target.parent.mkdir(parents=True)
        target.write_text(rewrite, encoding="utf-8")
        monkeypatch.setenv("HOME", str(home))
        if where == "xdg":
            monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    fa = edition("s.fa", ["jax"])
    # The rewrite is real: git, reading that configuration, follows it.
    probe = subprocess.run(["git", "ls-remote", "https://github.com/test/s.fa.git"], capture_output=True, text=True)
    assert probe.returncode != 0 and "nonexistent" in probe.stderr
    (got,) = RELAY.edition_configs(found("s.fa"), tmp_path / "read")
    assert (got["commit"], got["prefixes"]) == (fa, ["jax"])


@pytest.mark.parametrize("which", [0, 2], ids=["clone", "show"])
def test_a_read_that_times_out_stops_the_run(tmp_path, monkeypatch, which):
    calls = []

    def slow(args, **kwargs):
        calls.append(args)
        if len(calls) - 1 == which:
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        return subprocess.CompletedProcess(args, 0, stdout="0" * 40 + "\n", stderr="")

    monkeypatch.setattr(RELAY.subprocess, "run", slow)
    with pytest.raises(RELAY.RelayError, match="cannot read lectures/_config.yml .*timed out"):
        RELAY.edition_configs(found("s.fa"), tmp_path)


@pytest.mark.parametrize("setup, why", [
    (lambda edition: None, "cannot read lectures/_config.yml"),
    (lambda edition: edition("s.fa", [], docs="docs"), "cannot read lectures/_config.yml"),
    (lambda edition: edition("s.fa", [], config="intersphinx_mapping: [unclosed\n"), "is not YAML"),
    (lambda edition: edition("s.fa", [], config="- a list\n"), "is not a YAML mapping"),
])
def test_an_edition_it_cannot_read_stops_the_run(edition, upstreams, tmp_path, monkeypatch, setup, why):
    for key, value in upstreams.env.items():
        monkeypatch.setenv(key, value)
    setup(edition)
    with pytest.raises(RELAY.RelayError, match=why) as caught:
        RELAY.edition_configs(found("s.fa"), tmp_path / "read")
    assert "test/s.fa" in str(caught.value)


# --------------------------------------------------------------------------- #
# The delivery                                                                  #
# --------------------------------------------------------------------------- #
def delivery_repo(make_repo, text=""):
    """intermediate promoted into the pool, its kalman lecture with ``text``
    added in the pool, and the series' checkout with two editions' sync
    workflows, committed on main. Returns (repo, series, M)."""
    repo = relay_repo(make_repo)
    repo.lecture("intermediate", "kalman", lecture_text("Kalman"))
    site(repo, "intermediate", ["kalman"])
    promoted(repo, "intermediate")
    if text:
        lecture = repo.pool("kalman.md")
        lecture.write_text(lecture.read_text(encoding="utf-8") + text, encoding="utf-8")
    series, _ = series_checkout(repo, "intermediate")
    write_workflows(series, {
        "sync-translations-fa.yml": sync_workflow("test/intermediate.fa", "fa"),
        "sync-translations-fr.yml": sync_workflow("test/intermediate.fr", "fr"),
    })
    git(series, "add", "-A")
    git(series, *GIT_ID, "commit", "-q", "-m", "the editions' sync")
    return repo, series, git(series, "rev-parse", "HEAD").strip()


def run_deliver(repo, upstreams, series, made_on):
    plan = repo.root / "plan.json"
    plan.unlink(missing_ok=True)
    res = repo.run("relay", "deliver", "intermediate", "--into", str(series), "--at", pool_head(repo),
                   "--base-at", made_on, "--plan", str(plan), env=upstreams.env)
    import json
    return res, (json.loads(plan.read_text(encoding="utf-8")) if plan.is_file() else None)


def test_a_prefix_one_edition_does_not_map_is_refused_and_nothing_is_written(make_repo, edition, upstreams):
    """E8's unknown prefix, for an edition: the series' own configuration
    maps `intro`, and so does fr's; fa's maps nothing."""
    repo, series, made_on = delivery_repo(make_repo, "See {doc}`intro:lec`.\n")
    fa = edition("intermediate.fa", [])
    fr = edition("intermediate.fr", ["intro", "intermediate"])

    res, plan = run_deliver(repo, upstreams, series, made_on)

    assert res.returncode == 1, res.stdout + res.stderr
    assert [(p["rule"], p["path"]) for p in plan["lint"]] == [("prefix", "lectures/kalman.md")]
    detail = plan["lint"][0]["detail"]
    assert "test/intermediate.fa (it maps none)" in detail and "test/intermediate.fr" not in detail
    assert "Refused by the lint (nothing written)" in res.stdout and "[prefix] lectures/kalman.md" in res.stdout
    assert plan["changed"] is False and plan["written"] == [] and status(series) == ""
    assert [(e["repo"], e["workflow"], e["commit"], e["prefixes"]) for e in plan["editions"]] == [
        ("test/intermediate.fa", "sync-translations-fa.yml", fa, []),
        ("test/intermediate.fr", "sync-translations-fr.yml", fr, ["intermediate", "intro"]),
    ]
    assert f"test/intermediate.fa at {fa[:7]} (it maps none)" in res.stdout

    # Once fa's live configuration maps it, the same delivery goes through.
    upstreams.commit("intermediate.fa", {"lectures/_config.yml": edition_config(["intro"])})
    res, plan = run_deliver(repo, upstreams, series, made_on)
    assert res.returncode == 0, res.stdout + res.stderr
    assert plan["lint"] == [] and "lectures/kalman.md" in plan["written"]


def test_a_delivery_with_no_prefixed_link_passes_editions_that_map_nothing(make_repo, edition, upstreams):
    """Today's programming: its lectures name no other site by prefix, and
    its fa edition maps none."""
    repo, series, made_on = delivery_repo(make_repo)
    edition("intermediate.fa", [])
    edition("intermediate.fr", [])
    res, plan = run_deliver(repo, upstreams, series, made_on)
    assert res.returncode == 0, res.stdout + res.stderr
    assert plan["lint"] == [] and [e["prefixes"] for e in plan["editions"]] == [[], []]


def test_an_edition_s_key_with_a_line_break_never_reaches_the_log(make_repo, edition, upstreams):
    repo, series, made_on = delivery_repo(make_repo)
    edition("intermediate.fa", [], config=("sphinx:\n  config:\n    intersphinx_mapping:\n"
                                           "      \"x\\n::error::planted\": [https://x.org/, null]\n"))
    edition("intermediate.fr", ["intro"])
    res, plan = run_deliver(repo, upstreams, series, made_on)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "::error" not in res.stdout + res.stderr
    assert [e["prefixes"] for e in plan["editions"]] == [[], ["intro"]]


def test_an_edition_it_cannot_read_stops_the_delivery_before_anything_is_written(make_repo, edition, upstreams):
    """Fail closed: fr's repository is not there."""
    repo, series, made_on = delivery_repo(make_repo)
    edition("intermediate.fa", [])
    res, plan = run_deliver(repo, upstreams, series, made_on)
    assert res.returncode == 2, res.stdout + res.stderr
    assert "the edition test/intermediate.fr (its sync is sync-translations-fr.yml): cannot read" in res.stderr
    assert "nothing is delivered" in res.stderr
    assert plan is None and status(series) == ""


def test_the_editions_are_read_from_the_checkout_the_delivery_is_made_on(make_repo, edition, upstreams):
    """A series with no sync workflow reaches no edition: the lint is the
    series' own, and nothing is read."""
    repo, series, made_on = delivery_repo(make_repo, "See {doc}`intro:lec`.\n")
    git(series, "rm", "-q", "-r", ".github")
    git(series, *GIT_ID, "commit", "-q", "-m", "no edition")
    made_on = git(series, "rev-parse", "HEAD").strip()
    res, plan = run_deliver(repo, upstreams, series, made_on)
    assert res.returncode == 0, res.stdout + res.stderr
    assert plan["editions"] == [] and plan["lint"] == []
    assert "prefixes checked against the delivered _config.yml\n" in res.stdout
    assert os.path.isfile(series / "lectures" / "kalman.md")
