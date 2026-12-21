"""Scratch repositories for the tools/ tests.

Each test builds a small repository in a temp dir — ``mirror/<series>/
lectures/``, ``sync/manifest.yml``, ``sync/state.yml``, an empty pool — and
copies the real ``tools/promote``, ``tools/drift-check``, ``tools/bib-merge``,
``tools/pool-check``, ``tools/assets-report``, ``tools/stage-site``,
``tools/affected-sites`` and ``tools/sync`` into it. The tools resolve every
path from their own location, so a copy runs against the scratch repository
and never touches the real mirror, pool or ledger. They are run as
subprocesses, exactly as CI runs them.

Each scratch mirror records its pin in ``mirror/<series>/.pin``, as
``tools/sync`` writes it, whenever the state's pins are written or moved: a
test's mirror is the one its pin names unless the test says otherwise.

``ScratchRepo.hand_switch`` cuts a series that owns lectures over by hand,
writing the records ``tools/promote --switch`` writes for one, with no
mirror read and no precondition checked, so the pool regime they create can
be tested on its own (``test_switch_source.py`` holds the two equal).

``Upstreams`` stands in for GitHub when a test runs ``tools/sync`` itself:
each series is a local bare repository, reached through git's
``url.<base>.insteadOf`` set in the environment, so the sync's own
``git ls-remote`` and ``git fetch`` run unchanged and offline.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

TOOLS_DIR = Path(__file__).resolve().parent.parent


def fake_sha(series: str, n: int = 1) -> str:
    """A deterministic 40-hex pin per series (``n`` moves it)."""
    return hashlib.sha1(f"{series}:{n}".encode()).hexdigest()


def lecture_text(title: str, body: str = "", refs=()) -> str:
    """A minimal MyST lecture; ``refs`` become markdown image references."""
    lines = ["---", "jupytext:", "  text_representation:", "    extension: .md", "---", "", f"# {title}", ""]
    if body:
        lines += [body, ""]
    for ref in refs:
        lines += [f"![figure]({ref})", ""]
    return "\n".join(lines)


def snapshot_text(series: str, pin: str) -> str:
    """A page-history snapshot of ``test/<series>`` up to ``pin``, of the
    shape ``tools/promote --switch`` writes as sync/history/<series>.json."""
    entry = {"hash": pin, "author": "An author", "timestamp": 1765000000, "subject": "a commit"}
    return json.dumps({"version": 1, "repository_url": f"https://github.com/test/{series}", "pin": pin,
                       "max_entries": 50, "paths": {"lectures/intro.md": [entry]}}, indent=1) + "\n"


def mark_line(mark) -> str:
    """A ``cutover:`` mark as ``tools/promote --switch`` writes it."""
    inner = f"date: '{mark['date']}', pin: {mark['pin']}"
    if mark.get("accepted"):
        inner += f", accepted: {{pin: {mark['accepted']['pin']}, date: '{mark['accepted']['date']}'}}"
    return "cutover: {" + inner + "}"


class ScratchRepo:
    def __init__(self, root: Path, series, consumers=()):
        self.root = root
        self.order = list(series)
        (root / "tools").mkdir(parents=True)
        for name in ("promote", "drift-check", "bib-merge", "pool-check", "assets-report", "stage-site",
                     "affected-sites", "sync"):
            shutil.copy(TOOLS_DIR / name, root / "tools" / name)
        (root / "sync").mkdir()
        (root / "lectures").mkdir()
        for key in self.order:
            (root / "mirror" / key / "lectures").mkdir(parents=True)
        self.write_manifest(consumers)
        self.write_state({key: fake_sha(key) for key in self.order})
        self.bib_rulings([])  # as in the repository: the switch's R5 reads it

    # -- inputs ------------------------------------------------------------ #
    def write_manifest(self, consumers=(), marks=None, history=True):
        """``marks``: ``{series: {date, pin[, accepted]}}``, each written as
        the one ``cutover:`` line the switch writes, at its stanza's end;
        with ``history``, each marked series' page-history snapshot too, at
        its mark's pin, as the switch leaves it (``write_history``)."""
        self.consumers = tuple(consumers)
        self.marks = dict(marks or {})
        lines = ["defaults:", "  branch: main", "series:"]
        for key in self.order:
            lines += [f"  {key}:", f"    repo: test/{key}"]
            if key in consumers:
                lines.append("    class: consumer")
            if marks and key in marks:
                lines.append("    " + mark_line(marks[key]))
        (self.root / "sync" / "manifest.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        for key, mark in (marks or {}).items() if history else ():
            self.write_history(key, mark["pin"])

    def write_history(self, series, pin):
        """sync/history/<series>.json at ``pin``, a stand-in for the snapshot
        ``tools/promote --switch`` writes (``snapshot_text``)."""
        path = self.root / "sync" / "history" / f"{series}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(snapshot_text(series, pin), encoding="utf-8")

    def write_mirror_pin(self, series, sha):
        """``mirror/<series>/.pin``, as tools/sync writes it after a checkout."""
        folder = self.root / "mirror" / series
        if folder.is_dir():
            (folder / ".pin").write_text(sha + "\n", encoding="utf-8")

    def write_state(self, pins):
        state = {key: {"sha": sha, "synced_at": "2026-10-06T00:00:00Z"} for key, sha in pins.items()}
        (self.root / "sync" / "state.yml").write_text(yaml.safe_dump(state, sort_keys=False), encoding="utf-8")
        for key, sha in pins.items():
            self.write_mirror_pin(key, sha)

    def pin(self, series):
        state = yaml.safe_load((self.root / "sync" / "state.yml").read_text(encoding="utf-8"))
        return state[series]["sha"]

    def move_pin(self, series, n=2, mirror=True):
        """Move a series' pin, as ``tools/sync --update`` does; with
        ``mirror``, its mirror is the new pin's too (the test writes what is
        in it)."""
        state = yaml.safe_load((self.root / "sync" / "state.yml").read_text(encoding="utf-8"))
        state[series]["sha"] = fake_sha(series, n)
        # tools/sync stamps the time a pin moves.
        state[series]["synced_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        (self.root / "sync" / "state.yml").write_text(yaml.safe_dump(state, sort_keys=False), encoding="utf-8")
        if mirror:
            self.write_mirror_pin(series, state[series]["sha"])

    def hand_switch(self, series, date="2026-12-10"):
        """Cut ``series``, a series that owns lectures, over by hand, as the
        switch does. The series is marked at its pin. Each entry canonical in
        it becomes the pool's: ``canonical: pool`` with ``switched_at:
        {series, pin, date, digest, pool}`` (its copy at the pin, and the
        pool file then), its other series' rows kept as watched copies. The
        series' rows and pins leave every record (a file row leaving the path
        it served the file at in the file's ``old_paths``), and its toc watch
        goes. An asset all of whose lectures are now the pool's becomes the
        pool's (``switched_at`` naming its last canonical series), and one
        still canonical in the series moves to its next current source."""
        pin = self.pin(series)
        ledger = self.ledger()
        assets = ledger.pop("assets", {}) or {}
        for key, entry in ledger.items():
            if entry.get("canonical") == series:
                own = next(i for i in entry["sources"] if i["series"] == series)
                pool = hashlib.sha256((self.root / key).read_bytes()).hexdigest()
                rest = {k: v for k, v in entry.items() if k != "canonical"}
                entry = {"canonical": "pool", "switched_at": {
                    "series": series, "pin": pin, "date": date, "digest": own["digest"], "pool": pool,
                }, **rest}
                ledger[key] = entry
            for field in ("sources", "divergent", "superseded"):
                if field in entry:
                    entry[field] = [i for i in entry[field] if i.get("series") != series]
            for field in ("divergent", "superseded"):
                if field in entry and not entry[field]:
                    del entry[field]
                    if field == "divergent":
                        entry.pop("interim", None)
            entry["promoted_at"] = {s: p for s, p in (entry.get("promoted_at") or {}).items() if s != series}
        owned = {k for k, e in ledger.items() if e.get("canonical") == "pool"}
        for dest, meta in list(assets.items()):
            gone = [i for i in meta.get("sources") or [] if i.get("series") == series]
            meta["sources"] = [i for i in meta.get("sources") or [] if i.get("series") != series]
            for i in gone:  # the path each removed row served the file at
                item = {"series": series, "path": i["path"], **({"differs": True} if i.get("differs") else {})}
                if item not in meta.setdefault("old_paths", []):
                    meta["old_paths"].append(item)
            if meta.get("canonical") == "pool":
                continue
            users = {k for k, e in ledger.items() if dest in (e.get("assets") or [])}
            if users and users <= owned:
                last = meta["canonical"]
                watched = {i["series"] for k in users for i in ledger[k].get("sources") or []}
                assets[dest] = {
                    "canonical": "pool",
                    "switched_at": {"series": last, "pin": self.pin(last), "date": date},
                    "digest": meta["digest"],
                    "sources": [i for i in meta["sources"] if i["series"] in watched],
                    **({"old_paths": meta["old_paths"]} if meta.get("old_paths") else {}),
                }
            elif meta.get("canonical") == series:
                meta["canonical"] = next(i["series"] for i in meta["sources"] if "digest" not in i)
        doc = {k: ledger[k] for k in sorted(ledger)}
        if assets:
            doc["assets"] = {k: assets[k] for k in sorted(assets)}
        self.ledger_path.write_text(
            "# generated by tools/promote (switched by hand for a test)\n"
            + yaml.safe_dump(doc, sort_keys=False, default_flow_style=False, allow_unicode=True, width=4096),
            encoding="utf-8",
        )
        toc_state = self.root / "sync" / "toc.yml"
        if toc_state.is_file():
            watches = yaml.safe_load(toc_state.read_text(encoding="utf-8")) or {}
            watches.pop(series, None)
            toc_state.write_text(yaml.safe_dump(watches, sort_keys=True), encoding="utf-8")
        self.write_manifest(self.consumers, {**self.marks, series: {"date": date, "pin": pin}})

    def write_canonical_map(self, mapping):
        text = "# test canonical map\n" + "".join(f"{slug}: {series}\n" for slug, series in mapping.items())
        (self.root / "sync" / "canonical.yml").write_text(text, encoding="utf-8")

    def mirror_file(self, series, rel, data):
        path = self.root / "mirror" / series / "lectures" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        path.write_bytes(data)
        return path

    def lecture(self, series, slug, text):
        return self.mirror_file(series, f"{slug}.md", text)

    def toc(self, series, slugs):
        chapters = "".join(f"  - file: {slug}\n" for slug in slugs)
        self.mirror_file(series, "_toc.yml", f"format: jb-book\nroot: intro\nchapters:\n{chapters}")

    def bib(self, series, text):
        """A series' own bibliography, as tools/bib-merge reads it."""
        return self.mirror_file(series, "_static/quant-econ.bib", text)

    def bib_rulings(self, series, rulings=None):
        data = {"series": list(series), "rulings": rulings or {}}
        (self.root / "sync" / "bib.yml").write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")

    # -- running ----------------------------------------------------------- #
    def run(self, tool, *args, env=None, input=None):
        return subprocess.run(
            [sys.executable, str(self.root / "tools" / tool), *args],
            capture_output=True,
            text=True,
            input=input,
            cwd=str(self.root),
            # Never the run's own step summary: a tool that writes one under
            # GitHub Actions (tools/stage-site) would add a fixture's numbers
            # to the tests job's summary. A test that checks the summary
            # passes its own file in ``env``.
            env={**{k: v for k, v in os.environ.items() if k != "GITHUB_STEP_SUMMARY"}, **(env or {})},
        )

    def bib_merge(self, *args, env=None):
        return self.run("bib-merge", *args, env=env)

    def promote(self, *args, history=False, env=None):
        """``tools/promote ARGS``. The switch also writes the series'
        page-history snapshot, from a full clone of its repository, which a
        scratch repository has none of: so ``--switch`` runs with
        ``--no-history`` unless ``history`` (test_page_history.py), and a
        switch that succeeds gets a stand-in snapshot at its mark's pin, as
        the switch would leave it (pool-check reads it), where none is."""
        if "--switch" not in args or history:
            return self.run("promote", *args, env=env)
        res = self.run("promote", *args, "--no-history", env=env)
        series = args[args.index("--switch") + 1]
        manifest = yaml.safe_load((self.root / "sync" / "manifest.yml").read_text(encoding="utf-8"))
        mark = ((manifest.get("series") or {}).get(series) or {}).get("cutover")
        if res.returncode == 0 and "--dry-run" not in args and mark:
            if not (self.root / "sync" / "history" / f"{series}.json").exists():
                self.write_history(series, mark["pin"])
        return res

    def drift_check(self, *args):
        return self.run("drift-check", *args)

    def pool_check(self, *args):
        return self.run("pool-check", *args)

    def assets_report(self, *args):
        return self.run("assets-report", *args)

    def stage_site(self, *args):
        return self.run("stage-site", *args)

    def sync(self, *args, env=None):
        return self.run("sync", *args, env=env)

    # -- outputs ----------------------------------------------------------- #
    @property
    def ledger_path(self):
        return self.root / "sync" / "ledger.yml"

    def ledger(self):
        return yaml.safe_load(self.ledger_path.read_text(encoding="utf-8"))

    def entry(self, slug):
        return self.ledger()[f"lectures/{slug}.md"]

    def pool(self, rel):
        return self.root / "lectures" / rel


GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


class Upstreams:
    """The series' repositories, as local bare repositories under ``root``:
    ``test/<series>`` (the scratch manifest's ``repo``) is
    ``root/test/<series>.git``. ``env`` points git's
    ``url.<base>.insteadOf`` at them, so ``tools/sync``'s
    ``https://github.com/test/<series>.git`` reaches the bare repository."""

    def __init__(self, root: Path):
        self.root = root
        self.work = root / "_work"

    def commit(self, series, files, message="a commit"):
        """Commit ``{path: text}`` (``None`` removes a path) to the series'
        main branch; return the new commit's SHA."""
        bare = self.root / "test" / f"{series}.git"
        work = self.work / series
        if not bare.exists():
            bare.parent.mkdir(parents=True, exist_ok=True)
            git(self.root, "init", "-q", "--bare", "-b", "main", str(bare))
            # A fetch by SHA (tools/sync's) asks for a commit that need not be a tip.
            git(bare, "config", "uploadpack.allowAnySHA1InWant", "true")
            work.mkdir(parents=True)
            git(work, "init", "-q", "-b", "main")
            git(work, "remote", "add", "origin", str(bare))
        for rel, text in files.items():
            path = work / rel
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        git(work, "add", "-A")
        git(work, *GIT_ID, "commit", "-q", "--allow-empty", "-m", message)
        git(work, "push", "-q", "origin", "main")
        return git(work, "rev-parse", "HEAD").strip()

    @property
    def env(self):
        return {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.{self.root.as_uri()}/.insteadOf",
            "GIT_CONFIG_VALUE_0": "https://github.com/",
        }


@pytest.fixture
def upstreams(tmp_path):
    return Upstreams(tmp_path / "upstreams")


@pytest.fixture
def fake_uv(tmp_path):
    """``(env, log)``: a ``uv`` first on PATH that runs ``uv run --quiet
    --script TOOL ARGS`` as ``python TOOL ARGS`` with this interpreter,
    offline, and logs each call's arguments to ``log`` (the drift-check and
    bib-merge reconstruct the mirror through ``uv run --script tools/sync``)."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    uv = bin_dir / "uv"
    uv.write_text(
        f"#!{sys.executable}\n"
        "import subprocess, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(log)!r}, 'a').write(' '.join(args) + '\\n')\n"
        "assert args[:3] == ['run', '--quiet', '--script'], args\n"
        f"sys.exit(subprocess.call([{sys.executable!r}, *args[3:]]))\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    return {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}, log


@pytest.fixture
def run_script(tmp_path):
    """``run_script(script, cwd, env)`` -> ``(result, outputs)``: a workflow
    step's ``run:`` as GitHub runs it (``bash -eo pipefail``) in ``cwd``,
    with a ``uv`` first on PATH that runs ``uv run --script TOOL ARGS`` as
    ``python TOOL ARGS``, offline, and its own ``RUNNER_TEMP``,
    ``GITHUB_OUTPUT`` and ``GITHUB_STEP_SUMMARY``. No ``GITHUB_*`` of the
    tests job's own reaches it; ``result.stdout`` holds stderr too."""
    bin_dir = tmp_path / "step-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "args = sys.argv[1:]\n"
        "assert args[:2] == ['run', '--script'], args\n"
        "os.execv(sys.executable, [sys.executable, *args[2:]])\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    count = {"n": 0}

    def run(script, cwd, env=None):
        count["n"] += 1
        where = tmp_path / f"step-{count['n']}"
        (where / "temp").mkdir(parents=True)
        (where / "output").write_text("", encoding="utf-8")
        (where / "step.sh").write_text(script, encoding="utf-8")
        full = {**{k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "GIT_CONFIG_"))},
                **(env or {}), "RUNNER_TEMP": str(where / "temp"), "GITHUB_OUTPUT": str(where / "output"),
                "GITHUB_STEP_SUMMARY": str(where / "summary.md"),
                "PATH": os.pathsep.join([str(bin_dir), os.environ.get("PATH", "")])}
        res = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(where / "step.sh")], env=full,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=str(cwd))
        outputs = dict(line.split("=", 1) for line in (where / "output").read_text(encoding="utf-8").splitlines()
                       if "=" in line)
        return res, outputs

    return run


@pytest.fixture
def make_repo(tmp_path):
    """``make_repo(series, consumers=())`` -> a ScratchRepo; ``series`` is the
    manifest order (= dedup priority)."""
    count = {"n": 0}

    def factory(series, consumers=()):
        count["n"] += 1
        return ScratchRepo(tmp_path / f"repo{count['n']}", series, consumers)

    return factory
