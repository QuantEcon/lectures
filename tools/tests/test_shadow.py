"""tools/shadow: a shadow build's release, lag, archive, environment delta and
summary (QuantEcon/project-monorepo#80).

The tool is imported, with its repository root pointed at a scratch one
(sync/manifest.yml, sync/state.yml, sync/ledger.yml, sites/<key>/site.yml)
and GitHub's API replaced by a fake that serves releases, assets and files
and records every call. The lag is computed with real git, against local
bare repositories standing in for the series (conftest's Upstreams). The
archive tests build real tar files, crafted ones among them."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import tarfile
from pathlib import Path

import pytest
import yaml

from conftest import TOOLS_DIR, fake_sha

GIT_ENV = ("GITHUB_OUTPUT", "GITHUB_SHA", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_SERVER_URL")


def load_tool():
    loader = importlib.machinery.SourceFileLoader("qe_shadow", str(TOOLS_DIR / "shadow"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def tool(monkeypatch, tmp_path):
    """The tool, with no GitHub Actions variables but the ones a test sets
    (the suite itself may run under GitHub Actions)."""
    for name in GIT_ENV:
        monkeypatch.delenv(name, raising=False)
    return load_tool()


def outputs(path: Path):
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())


# --------------------------------------------------------------------------- #
# A scratch repository root, and a fake GitHub                                 #
# --------------------------------------------------------------------------- #
SERIES = {"intro": "test/intro", "programming": "test/programming", "dp": "test/dp", "jax": "test/jax"}
SHADOWED = ["intro", "programming", "jax"]


def write_root(root: Path, marks=(), ledger=None, runners=None):
    lines = ["defaults:", "  branch: main", "series:"]
    for key, repo in SERIES.items():
        lines += [f"  {key}:", f"    repo: {repo}"]
        if key == "dp":
            lines.append("    class: consumer")
        if key in marks:
            lines.append(f"    cutover: {{date: '2026-12-08', pin: {fake_sha(key, 9)}}}")
    (root / "sync").mkdir(parents=True, exist_ok=True)
    (root / "sync" / "manifest.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    state = {key: {"sha": fake_sha(key), "synced_at": "2026-12-01T00:00:00Z"} for key in SERIES}
    (root / "sync" / "state.yml").write_text(yaml.safe_dump(state), encoding="utf-8")
    (root / "sync" / "ledger.yml").write_text(yaml.safe_dump(ledger or {}), encoding="utf-8")
    runners = runners or {"intro": "ubuntu-latest", "programming": "g4dn.2xlarge", "dp": "ubuntu-latest",
                          "jax": "g4dn.2xlarge"}
    for key, runner in runners.items():
        (root / "sites" / key).mkdir(parents=True, exist_ok=True)
        (root / "sites" / key / "site.yml").write_text(f"type: series\nrunner: {runner}\n", encoding="utf-8")
    return root


def release(repo, tag, published, rid, assets=("manifest", "tarball", "checksum"), name=None):
    name = name or f"{repo.split('/')[1]}-html"
    names = {"manifest": f"{name}-manifest.json", "tarball": f"{name}-{tag}.tar.gz",
             "checksum": f"{name}-checksum.txt", "extra-manifest": f"{name}-2-manifest.json"}
    return {"id": rid, "tag_name": tag, "published_at": published, "draft": False, "target_commitish": "main",
            "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
            "assets": [{"id": rid * 10 + i, "name": names[a]} for i, a in enumerate(assets)]}


def manifest(repo, tag, commit=None, name=None):
    return {"name": name or f"{repo.split('/')[1]}-html", "tag": tag, "commit": commit or fake_sha(repo, 5),
            "timestamp": "2026-10-12T03:37:27+00:00", "repository": repo}


class FakeGitHub:
    """``gh api``: releases by repository, each release's manifest by its
    asset's id, and files by (repository, path, ref). Every call is kept."""

    def __init__(self, tool, releases=(), manifests=None, files=None):
        self.tool = tool
        self.releases = {}
        for repo, rel in releases:
            self.releases.setdefault(repo, []).append(rel)
        self.manifests = manifests or {}
        self.files = files or {}
        self.calls = []

    def __call__(self, path, accept=None):
        self.calls.append(path)
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/releases/tags/(.+)", path)
        if m:
            for rel in self.releases.get(m.group(1), []):
                if rel["tag_name"] == m.group(2):
                    return json.dumps(rel).encode()
            raise self.tool.GitHubError(f"`gh api {path}` failed (exit 1): gh: Not Found (HTTP 404)", 404)
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/releases\?per_page=100", path)
        if m:
            return json.dumps(self.releases.get(m.group(1), [])).encode()
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/releases/assets/(\d+)", path)
        if m:
            body = self.manifests[int(m.group(2))]
            return body if isinstance(body, bytes) else json.dumps(body).encode()
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/contents/(.+)\?ref=(\w+)", path)
        if m and (m.group(1), m.group(2), m.group(3)) in self.files:
            return self.files[(m.group(1), m.group(2), m.group(3))].encode()
        raise self.tool.GitHubError(f"`gh api {path}` failed (exit 1): gh: Not Found (HTTP 404)", 404)


@pytest.fixture
def scratch(tool, tmp_path, monkeypatch):
    """``(root, out)``: a scratch root the tool reads, and the
    $GITHUB_OUTPUT file it writes."""
    root = write_root(tmp_path / "root")
    monkeypatch.setattr(tool, "ROOT", root)
    out = tmp_path / "github-output"
    out.write_text("", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_SHA", fake_sha("monorepo"))
    return root, out


def run_release(tool, tmp_path, *args):
    meta = tmp_path / "meta.json"
    rc = tool.main(["release", "--shadowed", " ".join(SHADOWED), "--meta", str(meta), *args])
    return rc, meta


def a_release(tool, repo="test/programming", tag="publish-2026oct12", manifest_repo=None, manifest_tag=None):
    rel = release(repo, tag, "2026-10-12T03:31:06Z", 7)
    gh = FakeGitHub(tool, releases=[(repo, rel)],
                    manifests={70: manifest(manifest_repo or repo, manifest_tag or tag)})
    return gh


# --------------------------------------------------------------------------- #
# The tag and the site                                                         #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("tag", ["publish-2026oct12", "publish-2026nov30b", "publish-2026-12-03c", "v1.0", "a"])
def test_a_releases_tag_is_accepted(tool, tag):
    assert tool.check_tag(tag) == tag


@pytest.mark.parametrize("tag", ["", "-rf", "--tag", "../etc", "a/b", "publish*", "pub?sh", "a b", "$(id)", "`id`",
                                 "tag\nx=1", ".hidden", "_x", "a;b", "a" * 101, "publish-2026oct12\n"])
def test_a_tag_that_is_no_plain_name_is_refused(tool, tag):
    with pytest.raises(tool.Refused):
        tool.check_tag(tag)


def test_a_refused_tag_reaches_neither_the_api_nor_the_record(tool, scratch, tmp_path, monkeypatch):
    gh = a_release(tool)
    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "x/../../y")

    assert rc == 1
    assert gh.calls == []
    assert not meta.exists()
    assert scratch[1].read_text() == ""


def test_the_series_repository_for_a_shadowed_site(tool, scratch):
    manifest_yml = yaml.safe_load((scratch[0] / "sync" / "manifest.yml").read_text())
    assert tool.check_site("programming", SHADOWED, manifest_yml) == "test/programming"


@pytest.mark.parametrize("site, why", [
    ("dp", "not shadowed"),                    # a consumer, and not in the list either
    ("advanced", "not shadowed"),              # not in the list
    ("Programming", "not a site's key"),
    ("programming; id", "not a site's key"),
    ("", "not a site's key"),
])
def test_a_site_not_shadowed_is_refused(tool, scratch, site, why):
    manifest_yml = yaml.safe_load((scratch[0] / "sync" / "manifest.yml").read_text())
    with pytest.raises(tool.Refused, match=why):
        tool.check_site(site, SHADOWED, manifest_yml)


def test_a_consumer_is_refused_even_when_listed(tool, scratch):
    manifest_yml = yaml.safe_load((scratch[0] / "sync" / "manifest.yml").read_text())
    with pytest.raises(tool.Refused, match="consumer"):
        tool.check_site("dp", SHADOWED + ["dp"], manifest_yml)


def test_a_series_marked_cutover_is_refused(tool, scratch, tmp_path, monkeypatch):
    write_root(scratch[0], marks=("programming",))
    gh = a_release(tool)
    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")

    assert rc == 1
    assert gh.calls == [] and not meta.exists()
    manifest_yml = yaml.safe_load((scratch[0] / "sync" / "manifest.yml").read_text())
    with pytest.raises(tool.Refused, match="cutover"):
        tool.check_site("programming", SHADOWED, manifest_yml)


def test_a_site_the_manifest_does_not_name_is_refused(tool):
    with pytest.raises(tool.Refused, match="not a series"):
        tool.check_site("intro", ["intro"], {"series": {"jax": {"repo": "a/b"}}})


# --------------------------------------------------------------------------- #
# The release and its manifest                                                 #
# --------------------------------------------------------------------------- #
def test_the_series_own_release_is_recorded(tool, scratch, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "gh_api", a_release(tool))
    monkeypatch.setenv("GITHUB_REPOSITORY", "QuantEcon/lectures")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    rc, meta_path = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")
    meta = json.loads(meta_path.read_text())
    out = outputs(scratch[1])

    assert rc == 0
    assert meta["release"]["commit"] == fake_sha("test/programming", 5)  # the manifest's, not target_commitish
    assert meta["release"]["target_commitish"] == "main"
    assert meta["pin"] == fake_sha("programming")
    assert meta["monorepo"] == {"repository": "QuantEcon/lectures", "commit": fake_sha("monorepo")}
    assert meta["gpu"] is True
    assert meta["run"] == "https://github.com/QuantEcon/lectures/actions/runs/123"
    assert out == {"site": "programming", "repository": "test/programming", "tag": "publish-2026oct12",
                   "commit": fake_sha("test/programming", 5), "pin": fake_sha("programming"), "gpu": "true",
                   "tarball": "programming-html-publish-2026oct12.tar.gz", "checksum": "programming-html-checksum.txt",
                   "build_artifact": "", "build_digest": ""}
    assert meta["build"] is None


def test_a_monorepo_release_is_refused(tool, scratch, tmp_path, monkeypatch):
    """After a cutover the monorepo publishes into the series' repository,
    and its manifest names QuantEcon/lectures, as the test double's
    publish-2026-12-03c does: never shadowed, which would compare the
    monorepo with itself."""
    monkeypatch.setattr(tool, "gh_api", a_release(tool, manifest_repo="QuantEcon/lectures"))
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")

    assert rc == 1
    assert not meta.exists() and scratch[1].read_text() == ""
    with pytest.raises(tool.Refused, match="monorepo"):
        tool.check_manifest(manifest("quantecon/LECTURES", "t"), "test/programming", "t")


def test_a_manifest_of_another_repository_or_tag_is_refused(tool):
    with pytest.raises(tool.Refused, match="not the series' repository"):
        tool.check_manifest(manifest("test/intro", "t"), "test/programming", "t")
    with pytest.raises(tool.Refused, match="of the tag"):
        tool.check_manifest(manifest("test/programming", "other"), "test/programming", "t")


def test_the_repository_is_compared_without_case(tool):
    commit, name = tool.check_manifest(manifest("Test/Programming", "t"), "test/programming", "t")
    assert commit == fake_sha("Test/Programming", 5) and name == "Programming-html"


@pytest.mark.parametrize("change", [
    {"commit": "85586e6"}, {"commit": None}, {"commit": "Z" * 40}, {"repository": None},
    {"name": "x*"}, {"name": "../x"}, {"name": ""},
])
def test_a_manifest_without_a_commit_or_a_plain_name_is_refused(tool, change):
    m = {**manifest("test/programming", "t"), **change}
    with pytest.raises(tool.Refused):
        tool.check_manifest(m, "test/programming", "t")


def test_a_manifest_that_is_no_object_is_refused(tool):
    for m in ([], "x", None, 1):
        with pytest.raises(tool.Refused):
            tool.check_manifest(m, "test/programming", "t")


def test_a_release_with_no_manifest_is_refused(tool, scratch, tmp_path, monkeypatch):
    rel = release("test/programming", "publish-2026oct12", "2026-10-12T03:31:06Z", 7, assets=("tarball", "checksum"))
    monkeypatch.setattr(tool, "gh_api", FakeGitHub(tool, releases=[("test/programming", rel)]))
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")

    assert rc == 1 and not meta.exists()


def test_a_release_with_two_manifests_is_refused(tool):
    rel = release("test/programming", "t", "2026-10-12T03:31:06Z", 7, assets=("manifest", "extra-manifest"))
    with pytest.raises(tool.Refused, match="2 manifests"):
        tool.manifest_asset(rel)


def test_a_release_that_does_not_exist_is_an_error(tool, scratch, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "gh_api", a_release(tool))
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2099jan01")

    assert rc == 2 and not meta.exists()  # the API's 404: an error, as gh reports it


def test_the_archive_and_checksum_must_be_assets_of_the_release(tool):
    rel = release("test/programming", "t", "2026-10-12T03:31:06Z", 7, assets=("manifest", "checksum"))
    with pytest.raises(tool.Refused, match="no programming-html-t.tar.gz"):
        tool.release_files(rel, "programming-html", "t")


def test_with_no_tag_the_newest_release_with_a_manifest_by_publication(tool, scratch, tmp_path, monkeypatch):
    repo = "test/programming"
    rels = [
        release(repo, "publish-2026dec01", "2026-12-01T00:00:00Z", 1, assets=("tarball",)),  # newest: no manifest yet
        release(repo, "publish-2026nov30", "2026-11-29T15:41:20Z", 2),
        release(repo, "publish-2026nov30b", "2026-11-29T23:29:02Z", 3),  # the newest with one, by publication
        release(repo, "zzz-old", "2026-01-01T00:00:00Z", 4),             # sorts last by name, first by nothing
        {**release(repo, "draft", "2026-12-02T00:00:00Z", 5), "draft": True},
    ]
    gh = FakeGitHub(tool, releases=[(repo, r) for r in rels], manifests={30: manifest(repo, "publish-2026nov30b")})
    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "")

    assert rc == 0, scratch[1].read_text()
    assert json.loads(meta.read_text())["release"]["tag"] == "publish-2026nov30b"
    assert outputs(scratch[1])["tag"] == "publish-2026nov30b"


def test_the_newest_release_with_a_manifest_is_still_checked(tool, scratch, tmp_path, monkeypatch):
    """With no tag, a newest release the monorepo published (after a
    cutover) is refused, not passed over for an older one of the series'."""
    repo = "test/programming"
    rels = [release(repo, "publish-2026dec09", "2026-12-09T00:00:00Z", 1),
            release(repo, "publish-2026nov30", "2026-11-29T15:41:20Z", 2)]
    gh = FakeGitHub(tool, releases=[(repo, r) for r in rels],
                    manifests={10: manifest("QuantEcon/lectures", "publish-2026dec09"),
                               20: manifest(repo, "publish-2026nov30")})
    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming")

    assert rc == 1 and not meta.exists()


def test_a_newest_release_whose_tag_is_no_plain_name_is_refused(tool, scratch, tmp_path, monkeypatch):
    """The newest release's tag comes from GitHub, not the input, and is
    checked as the input is before it reaches the API or an output."""
    repo = "test/programming"
    gh = FakeGitHub(tool, releases=[(repo, release(repo, "x/../y", "2026-12-09T00:00:00Z", 1))],
                    manifests={10: manifest(repo, "x/../y")})
    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming")

    assert rc == 1 and not meta.exists()
    assert gh.calls == [f"repos/{repo}/releases?per_page=100"]


# --------------------------------------------------------------------------- #
# GPU                                                                          #
# --------------------------------------------------------------------------- #
def test_gpu_is_read_from_site_yml(tool):
    assert tool.is_gpu({"runner": "g4dn.2xlarge"}) is True
    assert tool.is_gpu({"runner": "ubuntu-latest"}) is False
    assert tool.is_gpu({}) is False and tool.is_gpu(None) is False


def test_the_gpu_classes_are_site_matrix_s_gpu_legs(tool):
    loader = importlib.machinery.SourceFileLoader("qe_site_matrix", str(TOOLS_DIR / "site-matrix"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    matrix = importlib.util.module_from_spec(spec)
    loader.exec_module(matrix)
    assert set(tool.GPU_RUNNERS) == {runner for runner, (leg, _) in matrix.RUNNERS.items() if leg == "gpu"}


def test_the_real_sites_gpu_sites(tool):
    sites = TOOLS_DIR.parent / "sites"
    gpu = {p.parent.name for p in sites.glob("*/site.yml") if tool.is_gpu(yaml.safe_load(p.read_text()))}
    assert {"programming", "intermediate", "jax"} <= gpu
    assert not gpu & {"intro", "advanced"}


# --------------------------------------------------------------------------- #
# The lag, the other changes and the pool-behind set                           #
# --------------------------------------------------------------------------- #
def test_changed_paths_to_slugs(tool):
    slugs, others = tool.slugs_of([
        "lectures/numpy.md",
        "lectures/_static/lecture_specific/mccall/fig.png",
        "lectures/_static/lecture_specific/mccall/sub/data.csv",
        "lectures/_config.yml",
        "lectures/_toc.yml",
        "lectures/_static/quant-econ.bib",
        "lectures/_static/lecture_specific/loose.png",
        "lectures/sub/nested.md",
        "lectures/intro.md",
        "environment.yml",
        ".github/workflows/publish.yml",
        "README.md",
        "lectures/bad name.md",
    ])
    assert slugs == {"numpy", "mccall", "intro"}
    assert others == sorted([".github/workflows/publish.yml", "README.md", "environment.yml", "lectures/_config.yml",
                             "lectures/_static/lecture_specific/loose.png", "lectures/_static/quant-econ.bib",
                             "lectures/_toc.yml", "lectures/bad name.md", "lectures/sub/nested.md"])


def lecture_files(**texts):
    return {f"lectures/{slug}.md": text for slug, text in texts.items()}


@pytest.fixture
def series(upstreams, monkeypatch):
    """test/programming as a local repository with three commits: the
    release (c1), the pin (c2: numpy and a figure of mccall changed, and
    _config.yml), and one after the pin (c3: lake changed)."""
    for key, value in upstreams.env.items():
        monkeypatch.setenv(key, value)
    c1 = upstreams.commit("programming", {**lecture_files(numpy="a", mccall="m", lake="l", intro="i"),
                                          "lectures/_static/lecture_specific/mccall/fig.png": "1",
                                          "lectures/_config.yml": "title: a", "environment.yml": "x"})
    c2 = upstreams.commit("programming", {"lectures/numpy.md": "b", "lectures/_config.yml": "title: b",
                                          "lectures/_static/lecture_specific/mccall/fig.png": "2"})
    c3 = upstreams.commit("programming", {"lectures/lake.md": "l2"})
    return c1, c2, c3


def ledger_entry(canonical, at, series_name="programming", path=None, slug="x"):
    return {"canonical": canonical, "sources": [{"series": series_name, "path": path or f"{slug}.md", "digest": "0"}],
            "promoted_at": {series_name: at}, "assets": [], "rewrites": []}


def test_the_lag_from_the_release_to_the_pin_with_git(tool, series, tmp_path):
    c1, c2, _ = series
    work = tmp_path / "work"
    work.mkdir()
    tool.fetch("test/programming", [c1, c2], work)
    lag, others, behind = tool.lag_sets(c1, c2, {}, lambda a, b: tool.changed_paths(work, a, b))

    assert lag == ["mccall", "numpy"]
    assert others == ["lectures/_config.yml"]
    assert behind == []


def test_a_release_ahead_of_the_pin_is_lag_the_same_way(tool, series, tmp_path):
    _, c2, c3 = series
    work = tmp_path / "work"
    work.mkdir()
    tool.fetch("test/programming", [c3, c2], work)

    lag, others, _ = tool.lag_sets(c3, c2, {}, lambda a, b: tool.changed_paths(work, a, b))
    assert lag == ["lake"] and others == []


def test_a_release_at_the_pin_has_no_lag(tool):
    lag, others, behind = tool.lag_sets("a" * 40, "a" * 40, {}, lambda a, b: pytest.fail("no diff is needed"))
    assert (lag, others, behind) == ([], [], [])


def test_the_pool_behind_set_from_the_ledger(tool):
    old, pin = "1" * 40, "2" * 40
    ledger = {
        "lectures/numpy.md": ledger_entry("programming", old, slug="numpy"),          # changed since: behind
        "lectures/lake.md": ledger_entry("programming", old, slug="lake"),            # unchanged since
        "lectures/mccall.md": ledger_entry("programming", pin, slug="mccall"),        # at the pin
        "lectures/solow.md": ledger_entry("intermediate", old, "intermediate", slug="solow"),  # another series'
        "lectures/renamed.md": ledger_entry("programming", old, path="old_name.md"),  # its source's own name
        "assets": {"_static/x.png": {}},
    }
    promoted = tool.promoted_lectures(ledger, "programming")
    changed = {(old, pin): ["lectures/numpy.md", "lectures/old_name.md", "lectures/_config.yml"]}

    assert promoted == {old: [("numpy", "numpy"), ("lake", "lake"), ("renamed", "old_name")],
                        pin: [("mccall", "mccall")]}
    _, _, behind = tool.lag_sets(pin, pin, promoted, lambda a, b: changed[(a, b)])
    assert behind == ["numpy", "renamed"]


def test_a_ledger_commit_that_is_no_sha_is_an_error(tool):
    with pytest.raises(tool.ShadowError):
        tool.promoted_lectures({"lectures/a.md": ledger_entry("programming", "main", slug="a")}, "programming")


def test_the_lag_command_records_and_outputs_the_sets(tool, scratch, series, tmp_path):
    c1, c2, _ = series
    root, out = scratch
    state = yaml.safe_load((root / "sync" / "state.yml").read_text())
    state["programming"]["sha"] = c2
    (root / "sync" / "state.yml").write_text(yaml.safe_dump(state))
    (root / "sync" / "ledger.yml").write_text(yaml.safe_dump({
        "lectures/numpy.md": ledger_entry("programming", c1, slug="numpy"),
        "lectures/lake.md": ledger_entry("programming", c2, slug="lake"),
    }))
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(json.dumps({"format": 1, "site": "programming", "repository": "test/programming",
                                     "release": {"commit": c1}, "pin": c2}))

    assert tool.main(["lag", "--meta", str(meta_path)]) == 0
    meta = json.loads(meta_path.read_text())
    assert meta["lag"] == ["mccall", "numpy"]
    assert meta["other_changes"] == ["lectures/_config.yml"]
    assert meta["pool_behind"] == ["numpy"]
    assert sorted(meta["promoted_at"]) == sorted([c1, c2])
    got = outputs(out)
    assert got["lag"] == "mccall,numpy"
    assert json.loads(got["meta"]) == meta


def test_an_output_with_a_line_break_is_not_written(tool, tmp_path, monkeypatch):
    out = tmp_path / "o"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    with pytest.raises(tool.ShadowError):
        tool.write_outputs({"lag": "a\ngpu=false"})
    assert not out.exists()


# --------------------------------------------------------------------------- #
# The archive                                                                  #
# --------------------------------------------------------------------------- #
def make_tar(path: Path, members):
    """``members``: (name, kind, data or link target)."""
    with tarfile.open(path, "w:gz") as tar:
        for name, kind, data in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif kind == "symlink":
                info.type, info.linkname = tarfile.SYMTYPE, data
                tar.addfile(info)
            elif kind == "hardlink":
                info.type, info.linkname = tarfile.LNKTYPE, data
                tar.addfile(info)
            elif kind == "fifo":
                info.type = tarfile.FIFOTYPE
                tar.addfile(info)
    return path


def checksum_for(path: Path, name=None):
    sums = path.parent / "sums.txt"
    sums.write_text(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name or path.name}\n")
    return sums


GOOD = [("./", "dir", b""), ("./index.html", "file", b"<html>"), ("./_pdf/", "dir", b""),
        ("./_pdf/book.pdf", "file", b"%PDF")]


def test_a_verified_archive_is_unpacked(tool, tmp_path):
    tarball = make_tar(tmp_path / "site-publish-x.tar.gz", GOOD)
    dest = tmp_path / "reference"

    assert tool.main(["extract", "--checksum", str(checksum_for(tarball)), str(tarball), str(dest)]) == 0
    assert (dest / "index.html").read_bytes() == b"<html>"
    assert (dest / "_pdf" / "book.pdf").is_file()


def test_an_archive_whose_checksum_differs_is_refused(tool, tmp_path):
    tarball = make_tar(tmp_path / "a.tar.gz", GOOD)
    sums = tmp_path / "sums.txt"
    sums.write_text(f"{'0' * 64}  a.tar.gz\n")
    dest = tmp_path / "reference"

    assert tool.main(["extract", "--checksum", str(sums), str(tarball), str(dest)]) == 1
    assert not dest.exists()


@pytest.mark.parametrize("sums", ["", "{sha}  other.tar.gz\n", "{sha}  a.tar.gz\n{sha}  a.tar.gz\n", "{sha}\n"])
def test_a_checksum_file_without_one_line_for_the_archive_is_refused(tool, tmp_path, sums):
    tarball = make_tar(tmp_path / "a.tar.gz", GOOD)
    (tmp_path / "sums.txt").write_text(sums.format(sha=hashlib.sha256(tarball.read_bytes()).hexdigest()))

    assert tool.main(["extract", "--checksum", str(tmp_path / "sums.txt"), str(tarball), str(tmp_path / "r")]) == 1


def test_the_checksum_file_as_sha256sum_writes_it_in_binary_mode(tool):
    assert tool.expected_sha256(f"{'A' * 64} *a.tar.gz\n", "a.tar.gz") == "a" * 64


@pytest.mark.parametrize("bad", [
    ("../escape.html", "file", b"x"),
    ("./a/../../escape.html", "file", b"x"),
    ("/etc/escape", "file", b"x"),
    ("./link", "symlink", "/etc/passwd"),
    ("./inside-link", "symlink", "index.html"),
    ("./hard", "hardlink", "./index.html"),
    ("./fifo", "fifo", b""),
    ("C:/x", "file", b"x"),
    ("a\\..\\..\\x", "file", b"x"),
])
def test_a_crafted_archive_is_refused_and_nothing_is_written(tool, tmp_path, bad):
    tarball = make_tar(tmp_path / "a.tar.gz", GOOD + [bad])
    dest = tmp_path / "out" / "reference"

    assert tool.main(["extract", "--checksum", str(checksum_for(tarball)), str(tarball), str(dest)]) == 1
    assert not dest.exists()
    assert not (tmp_path / "escape.html").exists() and not (tmp_path / "out" / "escape.html").exists()


def test_an_archive_that_is_no_archive_is_refused(tool, tmp_path):
    tarball = tmp_path / "a.tar.gz"
    tarball.write_bytes(b"not a gzip file")
    assert tool.main(["extract", "--checksum", str(checksum_for(tarball)), str(tarball), str(tmp_path / "r")]) == 1
    build = tmp_path / "build.zip"
    build.write_bytes(b"not a zip file")
    assert tool.main(["extract-build", "--digest", digest_of(build), str(build), str(tmp_path / "b")]) == 1
    assert not (tmp_path / "r").exists() and not (tmp_path / "b").exists()


def test_the_archive_is_never_unpacked_over_files(tool, tmp_path):
    tarball = make_tar(tmp_path / "a.tar.gz", GOOD)
    dest = tmp_path / "reference"
    dest.mkdir()
    (dest / "stale.html").write_text("x")

    assert tool.main(["extract", "--checksum", str(checksum_for(tarball)), str(tarball), str(dest)]) == 2


# --------------------------------------------------------------------------- #
# The environment delta                                                        #
# --------------------------------------------------------------------------- #
ENVIRONMENT = """\
name: quantecon
channels:
  - default
dependencies:
  - python=3.13
  - anaconda=2026.07
  - pip
  - pip:
    - jupyter-book>=1.0.4post1,<2.0
    - quantecon-book-theme==0.22.0
    - sphinx-tojupyter==0.6.0
    - sphinx_exercise==1.2.1
    - sphinx-proof
    - sphinxcontrib-youtube==1.5.0
"""

WORKFLOW = """\
jobs:
  publish:
    steps:
      - name: Install JAX and Numpyro
        shell: bash -l {0}
        run: |
          # pip install "jax[cuda13]==0.4.0" is not this
          pip install "jax[cuda13]==0.11.0"
          pip install -U numpyro
          python -m pip install --no-input -r requirements.txt kaleido==1.5.2 && echo done
      - run: pip install --upgrade "jax[cuda13]"  # newest
"""

FREEZE = """\
jupyter-book==1.0.4.post1
quantecon-book-theme==0.22.2
sphinx-tojupyter==0.6.0
sphinx-exercise==1.2.1
sphinx-proof==0.4.1
jax==0.12.1
numpyro==0.22.0
"""


def rows_by_name(tool, rows):
    return {(r[0], r[2], r[1]): (r[3], r[4]) for r in rows}


def test_the_environment_delta(tool):
    declared = tool.conda_declared(ENVIRONMENT, "environment.yml") + tool.workflow_declared(WORKFLOW, "publish.yml")
    rows = tool.env_rows(declared, tool.read_freeze(FREEZE), python="3.13.14", base={"anaconda": "2026.07"})
    got = rows_by_name(tool, rows)

    assert got == {
        ("python", "environment.yml", "python=3.13"): ("3.13.14", "match"),
        ("anaconda", "environment.yml", "anaconda=2026.07"): ("2026.07 (_base/environment.yml)", "match"),
        ("jupyter-book", "environment.yml", "jupyter-book>=1.0.4post1,<2.0"): ("1.0.4.post1", "range"),
        ("quantecon-book-theme", "environment.yml", "quantecon-book-theme==0.22.0"): ("0.22.2", "differs"),
        ("sphinx-tojupyter", "environment.yml", "sphinx-tojupyter==0.6.0"): ("0.6.0", "match"),
        ("sphinx_exercise", "environment.yml", "sphinx_exercise==1.2.1"): ("1.2.1", "match"),  # by pip's name rule
        ("sphinx-proof", "environment.yml", "sphinx-proof"): ("0.4.1", "unpinned"),
        ("sphinxcontrib-youtube", "environment.yml", "sphinxcontrib-youtube==1.5.0"): (None, "missing"),
        ("jax", "publish.yml", "jax[cuda13]==0.11.0"): ("0.12.1", "differs"),
        ("numpyro", "publish.yml", "numpyro"): ("0.22.0", "unpinned"),
        ("kaleido", "publish.yml", "kaleido==1.5.2"): (None, "missing"),
        ("jax", "publish.yml", "jax[cuda13]"): ("0.12.1", "unpinned"),
    }


def test_a_conda_version_is_a_prefix(tool):
    assert tool.compare_version("=3.13", "conda", "3.13.14")[0] == "match"
    assert tool.compare_version("=3.13", "conda", "3.130.1")[0] == "differs"
    assert tool.compare_version("=3.13", "conda", "3.12.9")[0] == "differs"
    assert tool.compare_version("==3.13", "conda", "3.13.14")[0] == "differs"


def test_a_range_says_whether_the_build_is_inside_it(tool):
    assert "within" in tool.compare_version(">=1.0,<2.0", "pip", "1.5")[1]
    assert "outside" in tool.compare_version(">=1.0,<2.0", "pip", "2.1")[1]
    assert tool.compare_version("==1.0", "pip", "1.0.0")[0] == "match"


def test_the_delta_lists_what_differs_and_counts_the_rest(tool):
    meta = {"release": {"tag": "publish-2026oct12", "commit": "8" * 40, "published_at": "2026-10-12T03:31:06Z"}}
    declared = tool.conda_declared(ENVIRONMENT, "environment.yml")
    md = tool.env_markdown(tool.env_rows(declared, tool.read_freeze(FREEZE), python="3.13.14",
                                         base={"anaconda": "2026.07"}),
                           meta, ["environment.yml"], 7)

    assert "| quantecon-book-theme | `quantecon-book-theme==0.22.0` (environment.yml) | 0.22.2 | differs |" in md
    assert "| sphinx-proof | `sphinx-proof` (environment.yml) | 0.4.1 | unpinned: the newest on 2026-10-12 |" in md
    assert "| sphinxcontrib-youtube |" in md and "the build lacks it" in md
    assert "| sphinx-tojupyter |" not in md
    assert "4 other declared package(s) match." in md
    assert "Reported, never blocking" in md


def test_the_env_command_reads_the_release_s_files_at_its_commit(tool, scratch, tmp_path, monkeypatch):
    commit = "8" * 40
    gh = FakeGitHub(tool, files={("test/programming", "environment.yml", commit): ENVIRONMENT})
    monkeypatch.setattr(tool, "gh_api", gh)
    (scratch[0] / "_base").mkdir()
    (scratch[0] / "_base" / "environment.yml").write_text("dependencies:\n  - python=3.13\n  - anaconda=2026.07\n")
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"format": 1, "repository": "test/programming",
                                "release": {"tag": "t", "commit": commit, "published_at": None}}))
    (tmp_path / "freeze.txt").write_text(FREEZE)
    out = tmp_path / "env-delta.md"

    assert tool.main(["env", "--meta", str(meta), "--freeze", str(tmp_path / "freeze.txt"), "--out", str(out)]) == 0
    assert gh.calls == [f"repos/test/programming/contents/environment.yml?ref={commit}",
                        f"repos/test/programming/contents/.github/workflows/publish.yml?ref={commit}"]
    text = out.read_text()
    assert "(`environment.yml`)" in text  # publish.yml was not there: only what was read is named
    assert "quantecon-book-theme" in text


# --------------------------------------------------------------------------- #
# The summary                                                                  #
# --------------------------------------------------------------------------- #
def a_meta(**more):
    return {"format": 1, "site": "programming", "repository": "QuantEcon/lecture-python-programming",
            "release": {"tag": "publish-2026oct12", "url": "https://github.com/x/y/releases/tag/publish-2026oct12",
                        "published_at": "2026-10-12T03:31:06Z", "commit": "85586e6" + "0" * 33},
            "pin": "e59ee9a" + "0" * 33, "monorepo": {"repository": "QuantEcon/lectures", "commit": "07bba21" + "0" * 33},
            "gpu": True, "run": "https://github.com/QuantEcon/lectures/actions/runs/1", **more}


def a_report(defects=(), counts=None):
    diffs = [{"page": p, "check": c, "class": "defect", "lines": ["-x"], "count": 1} for p, c in defects]
    diffs.append({"page": "numpy.html", "check": "text", "class": "lag", "lines": ["-y"], "count": 1})
    return {"summary": counts or {"defect": len(defects), "expected": 6, "lag": 1, "reported": 2},
            "differences": diffs}


def test_the_summary_of_a_comparison_with_defects(tool):
    meta = a_meta(lag=["numpy", "pandas"], other_changes=["lectures/_config.yml", ".github/workflows/ci.yml",
                                                          "README.md"], pool_behind=["pandas"])
    report = a_report([("CNAME", "inventory"), ("pandas.html", "text"), ("_notebooks/pandas.ipynb", "notebooks"),
                       ("_pdf/book.pdf#pandas", "pdf")])
    md = tool.summary_markdown(meta, report, "### The environment\n\nthe delta\n",
                               {"deployed": "true", "deploy_url": "https://dispatch-shadow.qe-preview-programming.pages.dev",
                                "deployment_url": "https://abc123.qe-preview-programming.pages.dev"})

    assert md.startswith("## Shadow of `programming`: `publish-2026oct12`\n")
    assert "**Compared: 4 defect(s).** 6 expected, 1 lag, 2 reported" in md
    assert "built from `85586e6` of QuantEcon/lecture-python-programming" in md
    assert "QuantEcon/lectures at `07bba21`; the series' pin `e59ee9a`" in md
    assert ("| Staged | https://dispatch-shadow.qe-preview-programming.pages.dev (the newest shadow); this run's: "
            "https://abc123.qe-preview-programming.pages.dev |") in md
    assert "**Lag:** 2 lecture(s)" in md and "`numpy`, `pandas`" in md
    assert "`lectures/_config.yml`, `.github/workflows/ci.yml` and 1 other path(s)" in md
    assert "**The pool is behind the pin** for 1 lecture(s): `pandas`" in md
    assert "the delta" in md
    assert "- `CNAME` · inventory · 1 line(s)\n" in md
    for page in ("pandas.html", "_notebooks/pandas.ipynb", "_pdf/book.pdf#pandas"):
        assert f"`{page}` · " in md and "(the pool is behind the pin here)" in md.split(f"`{page}` · ")[1].split("\n")[0]


def test_the_summary_of_a_clean_comparison_not_staged(tool):
    md = tool.summary_markdown(a_meta(lag=[], other_changes=[], pool_behind=[]), a_report(), None, {"deployed": "false"})

    assert "**Compared: no defect.**" in md
    assert "| Staged | not staged (see the stage job) |" in md
    assert "**Lag:** 0 lecture(s)" in md
    assert "Defects" not in md and "behind" not in md


def test_the_summary_lists_the_first_50_defects(tool):
    report = a_report([(f"p{i}.html", "text") for i in range(60)])
    md = tool.summary_markdown(a_meta(), report, None, {})

    assert "### Defects (the first 50 of 60" in md
    assert "`p49.html`" in md and "`p50.html`" not in md


def test_the_summary_command_writes_the_record_with_the_staging(tool, tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps(a_meta(lag=[])))
    (tmp_path / "report.json").write_text(json.dumps(a_report([("a.html", "text")])))
    args = ["summary", "--meta", str(tmp_path / "meta.json"), "--report", str(tmp_path / "report.json"),
            "--staged", "true", "--deploy-url", "https://d", "--deployment-url", "https://e",
            "--out", str(tmp_path / "summary.md"), "--write-meta", str(tmp_path / "record.json")]

    assert tool.main(args) == 0
    record = json.loads((tmp_path / "record.json").read_text())
    assert record["staging"] == {"deployed": "true", "deploy_url": "https://d", "deployment_url": "https://e"}
    assert record["classification"]["defect"] == 1
    assert "**Compared: 1 defect(s).**" in (tmp_path / "summary.md").read_text()


def test_slug_of_reads_pages_as_site_compare_does(tool):
    loader = importlib.machinery.SourceFileLoader("qe_site_compare", str(TOOLS_DIR / "site-compare"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    compare = importlib.util.module_from_spec(spec)
    loader.exec_module(compare)
    for page in ("numpy.html", "_notebooks/numpy.ipynb", "_pdf/book.pdf#numpy", "_static/x.js", "a/b.html", "CNAME"):
        assert tool.slug_of(page) == compare.slug_of(page), page


# --------------------------------------------------------------------------- #
# The series' own build as the pages' reference (the owner, 2026-12-04)       #
# --------------------------------------------------------------------------- #
DIGEST = "sha256:" + "ab" * 32


def a_run(repo="test/programming", **change):
    run = {"id": 46345650663, "path": ".github/workflows/cache.yml", "event": "schedule", "head_branch": "main",
           "status": "completed", "conclusion": "success", "head_sha": fake_sha(repo, 6),
           "created_at": "2026-11-30T03:13:01Z", "html_url": f"https://github.com/{repo}/actions/runs/46345650663",
           "repository": {"full_name": repo}, "head_repository": {"full_name": repo}}
    return {**run, **change}


def artifacts(*items):
    return {"total_count": len(items), "artifacts": [{"id": 15343964745, "name": "build-cache", "size_in_bytes": 1,
                                                      "expired": False, "digest": DIGEST, **i} for i in items]}


class FakeGitHubWithRuns(FakeGitHub):
    def __init__(self, tool, runs=None, listings=None, **kw):
        super().__init__(tool, **kw)
        self.runs, self.listings = runs or {}, listings or {}

    def __call__(self, path, accept=None):
        m = re.fullmatch(r"repos/[^/]+/[^/]+/actions/runs/(\d+)(/artifacts\?per_page=100)?", path)
        if m:
            self.calls.append(path)
            table = self.listings if m.group(2) else self.runs
            if int(m.group(1)) not in table:
                raise self.tool.GitHubError(f"`gh api {path}` failed (exit 1): gh: Not Found (HTTP 404)", 404)
            return json.dumps(table[int(m.group(1))]).encode()
        return super().__call__(path, accept)


def with_run(tool, run=None, listing=None):
    repo, tag = "test/programming", "publish-2026oct12"
    return FakeGitHubWithRuns(tool, releases=[(repo, release(repo, tag, "2026-10-12T03:31:06Z", 7))],
                              manifests={70: manifest(repo, tag)},
                              runs={46345650663: run or a_run()}, listings={46345650663: listing or artifacts({})})


def test_the_series_build_is_recorded_as_the_pages_reference(tool, scratch, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "gh_api", with_run(tool))
    rc, meta_path = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12",
                                "--run", "46345650663")
    meta, out = json.loads(meta_path.read_text()), outputs(scratch[1])

    assert rc == 0
    assert meta["build"] == {"run": 46345650663, "url": "https://github.com/test/programming/actions/runs/46345650663",
                             "workflow": ".github/workflows/cache.yml", "event": "schedule",
                             "head_sha": fake_sha("test/programming", 6), "created_at": "2026-11-30T03:13:01Z",
                             "artifact": {"id": 15343964745, "name": "build-cache", "size": 1, "digest": DIGEST,
                                          "expires_at": None}}
    assert out["build_artifact"] == "15343964745" and out["build_digest"] == DIGEST


@pytest.mark.parametrize("run", ["0", "-1", "12a", "1e5", "../1", "1 2", "9" * 21, "46345650663\n"])
def test_a_run_that_is_no_id_is_refused_before_the_api(tool, scratch, tmp_path, monkeypatch, run):
    gh = with_run(tool)
    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12", f"--run={run}")

    assert rc == 1 and gh.calls == [] and not meta.exists()


@pytest.mark.parametrize("change, why", [
    ({"repository": {"full_name": "test/intro"}}, "own"),
    ({"head_repository": {"full_name": "someone/programming"}}, "own"),   # a fork's pull request
    ({"head_repository": None}, "own"),
    ({"path": ".github/workflows/ci.yml"}, "cache.yml"),
    ({"path": ".github/workflows/cache.yml@refs/heads/x"}, "cache.yml"),
    ({"event": "pull_request"}, "started by"),
    ({"event": "push"}, "started by"),
    ({"head_branch": "feature"}, "branch"),
    ({"conclusion": "failure"}, "did not succeed"),
    ({"status": "in_progress", "conclusion": None}, "did not succeed"),
    ({"head_sha": "e59ee9a"}, "no commit"),
    ({"id": 1}, "not the run"),
    ({"id": "46345650663"}, "not the run"),
])
def test_a_run_that_is_not_the_series_own_build_of_its_branch_is_refused(tool, change, why):
    with pytest.raises(tool.Refused, match=why):
        tool.check_build_run(a_run(**change), "test/programming", "main", wanted="46345650663")


def test_a_dispatched_build_is_accepted_and_the_repository_compared_without_case(tool):
    build = tool.check_build_run(a_run(event="workflow_dispatch", repository={"full_name": "Test/Programming"}),
                                 "test/programming", "main")
    assert build["event"] == "workflow_dispatch"


@pytest.mark.parametrize("listing, why", [
    ({"artifacts": []}, "0 artefact"),
    (artifacts({}, {"id": 2}), "2 artefact"),
    (artifacts({"expired": True}), "expired"),
    (artifacts({"digest": None}), "digest"),
    (artifacts({"digest": "md5:abc"}), "digest"),
    (artifacts({"id": "15343964745"}), "ID"),
    (artifacts({"name": "build-cache-x"}), "0 artefact"),
])
def test_a_run_without_one_checkable_build_cache_artefact_is_refused(tool, listing, why):
    with pytest.raises(tool.Refused, match=why):
        tool.build_artifact(listing)


def test_a_refused_run_writes_no_record(tool, scratch, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "gh_api", with_run(tool, run=a_run(event="pull_request")))
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12", "--run", "46345650663")
    assert rc == 1 and not meta.exists() and scratch[1].read_text() == ""


def test_the_pages_lag_is_from_the_builds_commit_to_the_pin(tool, scratch, series, tmp_path):
    c1, c2, c3 = series
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(json.dumps({"format": 1, "site": "programming", "repository": "test/programming",
                                     "release": {"commit": c1}, "pin": c2, "build": {"head_sha": c3}}))

    assert tool.main(["lag", "--meta", str(meta_path)]) == 0
    meta, out = json.loads(meta_path.read_text()), outputs(scratch[1])
    assert meta["lag"] == ["mccall", "numpy"]                  # the release's: notebooks and the PDF
    assert meta["build"]["lag"] == ["lake"] and meta["build"]["other_changes"] == []
    assert out["build_lag"] == "lake" and out["lag"] == "mccall,numpy"


def make_zip(path: Path, members):
    """``members``: (name, data, mode); a mode with S_IFLNK makes a link."""
    import zipfile
    with zipfile.ZipFile(path, "w") as zf:
        for name, data, mode in members:
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            zf.writestr(info, data)
    return path


def digest_of(path: Path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


BUILD = [("html/index.html", b"<html>", 0o100644), ("html/_static/x.css", b"x", 0o100644),
         (".doctrees/environment.pickle", b"p", 0o100644), ("jupyter_execute/a.ipynb", b"{}", 0o100644)]


def test_the_builds_html_alone_is_unpacked_after_its_digest_is_checked(tool, tmp_path):
    archive = make_zip(tmp_path / "build.zip", BUILD)
    dest = tmp_path / "build-html"

    assert tool.main(["extract-build", "--digest", digest_of(archive), str(archive), str(dest)]) == 0
    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()) == ["_static/x.css", "index.html"]


def test_a_build_whose_digest_differs_is_refused(tool, tmp_path):
    archive = make_zip(tmp_path / "build.zip", BUILD)
    assert tool.main(["extract-build", "--digest", DIGEST, str(archive), str(tmp_path / "d")]) == 1
    assert not (tmp_path / "d").exists()
    assert tool.main(["extract-build", "--digest", "abc", str(archive), str(tmp_path / "d")]) == 2


@pytest.mark.parametrize("bad", [
    ("html/../escape.html", b"x", 0o100644),
    ("../escape.html", b"x", 0o100644),
    ("/html/abs.html", b"x", 0o100644),
    ("html/link.html", b"/etc/passwd", 0o120777),
    (".doctrees/link", b"/etc/passwd", 0o120777),   # a link anywhere refuses the archive
    ("html\\..\\x.html", b"x", 0o100644),
])
def test_a_crafted_build_artefact_is_refused_and_nothing_is_written(tool, tmp_path, bad):
    archive = make_zip(tmp_path / "build.zip", BUILD + [bad])
    dest = tmp_path / "out" / "build-html"

    assert tool.main(["extract-build", "--digest", digest_of(archive), str(archive), str(dest)]) == 1
    assert not dest.exists() and not (tmp_path / "out" / "escape.html").exists()


def test_an_artefact_with_no_html_is_refused(tool, tmp_path):
    archive = make_zip(tmp_path / "build.zip", BUILD[2:])
    assert tool.main(["extract-build", "--digest", digest_of(archive), str(archive), str(tmp_path / "d")]) == 1


def diff(page, check, cls, lines, **more):
    return {"page": page, "check": check, "class": cls, "lines": lines, "count": len(lines), **more}


def test_each_difference_is_judged_by_one_reference(tool):
    build = {"site": "programming", "reference": "b", "candidate": "c", "normalised": [], "differences": [
        diff("_admonition/gpu.html", "inventory", "defect", ["-_admonition/gpu.html"]),
        diff("_notebooks/numpy.ipynb", "inventory", "defect", ["+_notebooks/numpy.ipynb"]),   # the build has none
        diff("_pdf/book.pdf", "inventory", "defect", ["+_pdf/book.pdf"]),
        diff("numpy.html", "launch-links", "defect",
             ["+/_notebooks/numpy.ipynb", "+/_pdf/book.pdf", "-https://colab.research.google.com/x.ipynb"]),
        diff("about.html", "launch-links", "defect", ["+/_notebooks/about.ipynb"]),
        diff("genindex.html", "targets", "defect", ["+broken: _notebooks/genindex.ipynb"]),
        diff("numpy.html", "outputs", "reported", ["-1", "+2"]),
    ]}
    release = {"site": "programming", "reference": "r", "candidate": "c",
               "normalised": [{"entry": "e", "reason": "r", "pages": 1}], "differences": [
        diff("CNAME", "inventory", "defect", ["-CNAME"]),                        # the release's own, stale
        diff("_notebooks/numba.ipynb", "notebooks", "defect", ["-a", "+b"]),
        diff("_notebooks/numpy.ipynb", "notebooks", "lag", ["-a", "+b"]),
        diff("_pdf/book.pdf#numpy", "pdf", "lag", ["-x"]),
        diff("numpy.html", "launch-links", "lag", ["-/_pdf/old.pdf", "+/_pdf/book.pdf", "-https://colab/x"]),
        diff("numpy.html", "text", "lag", ["-old"]),
    ]}
    merged = tool.merge_reports(build, release)
    got = [(d["reference"], d["page"], d["check"], d["class"], d["lines"]) for d in merged["differences"]]

    assert got == [
        ("build", "_admonition/gpu.html", "inventory", "defect", ["-_admonition/gpu.html"]),
        ("build", "numpy.html", "launch-links", "defect", ["-https://colab.research.google.com/x.ipynb"]),
        ("build", "numpy.html", "outputs", "reported", ["-1", "+2"]),
        ("release", "_notebooks/numba.ipynb", "notebooks", "defect", ["-a", "+b"]),
        ("release", "_notebooks/numpy.ipynb", "notebooks", "lag", ["-a", "+b"]),
        ("release", "_pdf/book.pdf#numpy", "pdf", "lag", ["-x"]),
        ("release", "numpy.html", "launch-links", "lag", ["-/_pdf/old.pdf", "+/_pdf/book.pdf"]),
    ]
    assert merged["summary"] == {"defect": 3, "expected": 0, "lag": 3, "reported": 1}
    assert [d["count"] for d in merged["differences"]] == [1, 1, 2, 2, 2, 1, 2]
    assert merged["reference"] == {"build": "b", "release": "r"}
    assert merged["normalised"] == [{"entry": "e", "reason": "r", "pages": 1, "reference": "release"}]
    md = tool.merged_markdown(merged)
    assert "| defect | 3 |" in md
    assert "- `_admonition/gpu.html` · inventory · 1 line(s) · against the build" in md
    assert "- `_notebooks/numba.ipynb` · notebooks · 2 line(s) · against the release" in md


def test_the_merge_command_writes_both_files(tool, tmp_path):
    for name in ("build", "release"):
        (tmp_path / f"{name}.json").write_text(json.dumps({"site": "x", "differences": []}))
    out = tmp_path / "out"
    assert tool.main(["merge", "--build", str(tmp_path / "build.json"), "--release", str(tmp_path / "release.json"),
                      "--out", str(out)]) == 0
    assert json.loads((out / "report.json").read_text())["summary"]["defect"] == 0
    assert (out / "report.md").read_text().startswith("# site-compare: x, against two references")


def a_build(**more):
    return {"run": 46345650663, "url": "https://github.com/x/y/actions/runs/46345650663",
            "workflow": ".github/workflows/cache.yml", "event": "schedule", "head_sha": "e59ee9a" + "0" * 33,
            "created_at": "2026-11-30T03:13:01Z", "lag": [], "other_changes": [], **more}


def test_the_summary_with_the_series_build_as_the_pages_reference(tool):
    meta = a_meta(build=a_build(other_changes=[".github/workflows/style-guide.yml"]), lag=["numpy"],
                  other_changes=["lectures/_config.yml", "lectures/_static/quant-econ.bib", "README.md"], pool_behind=[])
    report = a_report([("_admonition/gpu.html", "inventory")])
    report["differences"][0]["reference"] = "build"
    report["differences"].append(diff("_notebooks/numba.ipynb", "notebooks", "defect", ["-a"], reference="release"))
    report["summary"]["defect"] = 2
    md = tool.summary_markdown(meta, report, None, {})

    assert md.startswith("## Shadow of `programming`: `publish-2026oct12` and the series' build, run 46345650663\n")
    assert ("| The pages' reference | the series' own build, [run 46345650663](https://github.com/x/y/actions/runs/"
            "46345650663) of `.github/workflows/cache.yml` (schedule, 2026-11-30), of `e59ee9a` |") in md
    assert "| The notebooks' and the PDF's reference | the release [publish-2026oct12]" in md
    assert ("**Lag, the pages:** 0 lecture(s) changed in the series between its build's commit and the pin. "
            "Other changes there, never lag: `.github/workflows/style-guide.yml`.") in md
    assert "**Lag, the notebooks and the PDF:** 1 lecture(s)" in md
    assert ("**The release is stale** for the notebooks and the PDF: the series has changed `lectures/_config.yml`, "
            "`lectures/_static/quant-econ.bib` since it") in md
    assert "- `_admonition/gpu.html` · inventory · 1 line(s) · against the build\n" in md
    assert "- `_notebooks/numba.ipynb` · notebooks · 1 line(s) · against the release\n" in md


def test_a_stale_release_alone_says_how_to_avoid_it(tool):
    md = tool.summary_markdown(a_meta(lag=[], other_changes=[".github/workflows/publish.yml"], pool_behind=[]),
                               a_report(), None, {})
    assert "**The release is stale** for this comparison: the series has changed `.github/workflows/publish.yml`" in md
    assert "The workflow's `run` input compares the pages with the series' own build" in md
    md = tool.summary_markdown(a_meta(lag=[], other_changes=["lectures/numpy_notes.txt"], pool_behind=[]),
                               a_report(), None, {})
    assert "stale" not in md


def test_the_env_command_adds_the_series_build(tool, scratch, tmp_path, monkeypatch):
    commit, head = "8" * 40, "9" * 40
    gh = FakeGitHub(tool, files={("test/programming", "environment.yml", commit): ENVIRONMENT,
                                 ("test/programming", "environment.yml", head): ENVIRONMENT.replace("0.22.0", "0.22.2"),
                                 ("test/programming", ".github/workflows/cache.yml", head): WORKFLOW})
    monkeypatch.setattr(tool, "gh_api", gh)
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"format": 1, "repository": "test/programming",
                                "release": {"tag": "t", "commit": commit, "published_at": None},
                                "build": {"run": 5, "head_sha": head, "created_at": "2026-11-30T03:13:01Z"}}))
    (tmp_path / "freeze.txt").write_text(FREEZE)
    out = tmp_path / "env-delta.md"

    assert tool.main(["env", "--meta", str(meta), "--freeze", str(tmp_path / "freeze.txt"), "--out", str(out)]) == 0
    text = out.read_text()
    release_part, build_part = text.split("What the series' build (run 5) declared at `9999999`")
    assert "`quantecon-book-theme==0.22.0` (environment.yml) | 0.22.2 | differs" in release_part
    assert "quantecon-book-theme" not in build_part                       # the build's matches
    assert "`jax[cuda13]==0.11.0` (cache.yml) | 0.12.1 | differs" in build_part
    assert "`numpyro` (cache.yml) | 0.22.0 | unpinned: the newest on 2026-11-30" in build_part


def test_a_record_not_of_the_form_expected_is_an_error_not_a_refusal(tool, tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"format": 1, "site": "programming"}))
    assert tool.main(["lag", "--meta", str(tmp_path / "meta.json")]) == 2
    assert tool.main(["summary", "--meta", str(tmp_path / "meta.json")]) == 2


# --------------------------------------------------------------------------- #
# What a series controls never becomes a workflow command (review, #149)      #
# --------------------------------------------------------------------------- #
def no_command_lines(text):
    """The lines the runner would read as workflow commands."""
    return [line for line in text.splitlines() if line.startswith("::")]


def test_a_series_path_with_a_line_break_prints_as_one_escaped_line(tool, scratch, upstreams, tmp_path, capsys,
                                                                     monkeypatch):
    for key, value in upstreams.env.items():
        monkeypatch.setenv(key, value)
    forged = "lectures/x\n::error::forged%0A\r::add-mask::y.md"
    c1 = upstreams.commit("programming", {"lectures/numpy.md": "a"})
    c2 = upstreams.commit("programming", {"lectures/numpy.md": "b", forged: "x"})
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"format": 1, "site": "programming", "repository": "test/programming",
                                "release": {"commit": c1}, "pin": c2}))

    assert tool.main(["lag", "--meta", str(meta)]) == 0
    out = capsys.readouterr().out
    assert no_command_lines(out) == []
    assert "lectures/x%0A::error::forged%250A%0D::add-mask::y.md" in out
    record = json.loads(meta.read_text())
    assert record["lag"] == ["numpy"] and record["other_changes"] == [forged]
    assert outputs(scratch[1])["lag"] == "numpy"


def test_a_refusal_naming_what_a_series_wrote_is_one_error_line(tool, scratch, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tool, "gh_api", a_release(tool, manifest_repo="test/x\n::add-mask::secret\n::stop-commands::t"))
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")
    out = capsys.readouterr().out

    assert rc == 1
    assert no_command_lines(out) == [line for line in out.splitlines() if line.startswith("::error::")]
    assert len(no_command_lines(out)) == 1 and "%0A::add-mask::secret%0A::stop-commands::t" in out


def test_a_path_with_a_line_break_stays_on_its_markdown_line(tool):
    meta = a_meta(lag=[], other_changes=["lectures/_config.yml", ".github/workflows/a\n## forged heading.yml"],
                  pool_behind=[])
    report = a_report([("b\n- forged item", "inventory")])
    md = tool.summary_markdown(meta, report, None, {})
    assert "## forged heading.yml`" not in md.splitlines() and "- forged item" not in md.splitlines()
    assert "`.github/workflows/a\\x0a## forged heading.yml`" in md and "`b\\x0a- forged item`" in md
    assert "| x\\x0ay |" in "| " + tool.cell("x\ny") + " |"


def test_the_record_s_addresses_are_built_from_checked_parts(tool):
    build = tool.check_build_run(a_run(html_url="https://github.com/test/programming/actions/runs/1\n::x"),
                                 "test/programming", "main", wanted="46345650663")
    assert build["url"] == "https://github.com/test/programming/actions/runs/46345650663"


# --------------------------------------------------------------------------- #
# A file not there is a 404, and only a 404 (review, #149)                    #
# --------------------------------------------------------------------------- #
@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    """A ``gh`` first on PATH that fails as gh does, with the message given."""
    def make(stderr, rc=1):
        bin_dir = tmp_path / "gh-bin"
        bin_dir.mkdir(exist_ok=True)
        gh = bin_dir / "gh"
        gh.write_text(f"#!/bin/sh\nprintf '%s\\n' {json.dumps(stderr)} >&2\nexit {rc}\n", encoding="utf-8")
        gh.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return make


def test_gh_s_http_status_is_read_from_its_message(tool, fake_gh):
    fake_gh("gh: Not Found (HTTP 404)")
    with pytest.raises(tool.GitHubError) as err:
        tool.gh_api("repos/a/b/contents/x?ref=" + "4" * 40)
    assert err.value.status == 404
    fake_gh("error connecting to api.github.com")
    with pytest.raises(tool.GitHubError) as err:
        tool.gh_api("repos/a/b/contents/x?ref=" + "4" * 40)
    assert err.value.status is None


def test_a_file_not_there_is_none_and_any_other_failure_an_error(tool, fake_gh):
    commit = "0404" + "a" * 36   # a SHA with 404 in it, as any may have
    fake_gh("gh: Not Found (HTTP 404)")
    assert tool.fetch_text("a/b", "environment.yml", commit) is None
    for message in ("gh: Server Error (HTTP 502)", "gh: API rate limit exceeded (HTTP 403)",
                    "error connecting to api.github.com"):
        fake_gh(message)
        with pytest.raises(tool.ShadowError, match=re.escape(message)):
            tool.fetch_text("a/b", "environment.yml", commit)


# --------------------------------------------------------------------------- #
# The archives' size (review, #149)                                           #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("cap, value", [("MAX_MEMBERS", 3), ("MAX_BYTES", 9)])
def test_a_release_archive_past_the_caps_is_refused_before_anything_is_written(tool, tmp_path, monkeypatch, cap, value):
    tarball = make_tar(tmp_path / "a.tar.gz", GOOD)   # 4 members, 10 bytes
    monkeypatch.setattr(tool, cap, value)
    dest = tmp_path / "r"
    assert tool.main(["extract", "--checksum", str(checksum_for(tarball)), str(tarball), str(dest)]) == 1
    assert not dest.exists()
    monkeypatch.setattr(tool, cap, value + 1)
    assert tool.main(["extract", "--checksum", str(checksum_for(tarball)), str(tarball), str(dest)]) == 0


@pytest.mark.parametrize("cap, value", [("MAX_MEMBERS", 3), ("MAX_BYTES", 6)])
def test_a_build_artefact_past_the_caps_is_refused_before_anything_is_written(tool, tmp_path, monkeypatch, cap, value):
    archive = make_zip(tmp_path / "build.zip", BUILD)   # 4 members; html/ holds 7 bytes
    monkeypatch.setattr(tool, cap, value)
    dest = tmp_path / "b"
    assert tool.main(["extract-build", "--digest", digest_of(archive), str(archive), str(dest)]) == 1
    assert not dest.exists()
    monkeypatch.setattr(tool, cap, value + 1)
    assert tool.main(["extract-build", "--digest", digest_of(archive), str(archive), str(dest)]) == 0


def test_a_build_member_whose_data_does_not_match_its_record_is_refused(tool, tmp_path):
    archive = make_zip(tmp_path / "build.zip", BUILD)
    data = bytearray(archive.read_bytes())
    at = data.index(b"<html>")
    data[at:at + 6] = b"<HTML>"   # the CRC no longer matches
    archive.write_bytes(bytes(data))
    assert tool.main(["extract-build", "--digest", digest_of(archive), str(archive), str(tmp_path / "b")]) == 1


def test_only_the_newest_release_is_judged_with_no_tag(tool, scratch, tmp_path, monkeypatch):
    """An older release with two manifests among the newest 100 does not
    refuse a run that does not pick it; the one picked is still judged."""
    repo = "test/programming"
    rels = [release(repo, "publish-2026nov30", "2026-11-30T00:00:00Z", 1),
            release(repo, "publish-2026aug01", "2026-08-01T00:00:00Z", 2, assets=("manifest", "extra-manifest"))]
    monkeypatch.setattr(tool, "gh_api", FakeGitHub(tool, releases=[(repo, r) for r in rels],
                                                   manifests={10: manifest(repo, "publish-2026nov30")}))
    rc, meta = run_release(tool, tmp_path, "--site", "programming")
    assert rc == 0 and json.loads(meta.read_text())["release"]["tag"] == "publish-2026nov30"

    rels[0] = release(repo, "publish-2026nov30", "2026-11-30T00:00:00Z", 1, assets=("manifest", "extra-manifest"))
    monkeypatch.setattr(tool, "gh_api", FakeGitHub(tool, releases=[(repo, r) for r in rels]))
    rc, _ = run_release(tool, tmp_path, "--site", "programming")
    assert rc == 1


def test_a_conda_build_string_is_read_and_an_unread_entry_is_listed(tool):
    env = """dependencies:
  - python=3.13.*
  - numpy=1.26=py312_0
  - scipy>=1.11
  - scikit-learn 1.5 py312_0
  - pip
  - pip:
    - quantecon==0.13.1
    - -e .
    - git+https://github.com/QuantEcon/QuantEcon.py
"""
    freeze = tool.read_freeze("numpy==2.0.1\nscipy==1.16.0\nquantecon==0.13.1\n")
    rows = tool.env_rows(tool.conda_declared(env, "environment.yml"), freeze, python="3.13.14")
    got = {r[1]: (r[3], r[4]) for r in rows}

    assert got == {
        "python=3.13.*": ("3.13.14", "match"),
        "numpy=1.26=py312_0": ("2.0.1", "differs"),
        "scipy>=1.11": ("1.16.0", "range"),
        "scikit-learn 1.5 py312_0": (None, "unparsed"),
        "quantecon==0.13.1": ("0.13.1", "match"),
        "-e .": (None, "unparsed"),
        "git+https://github.com/QuantEcon/QuantEcon.py": (None, "unparsed"),
    }
    md = tool.env_markdown(rows, {"release": {"tag": "t", "commit": "8" * 40}}, ["environment.yml"], 3)
    assert "| `scikit-learn 1.5 py312_0` (environment.yml) | none | a form this does not read: compare it by hand |" in md


# --------------------------------------------------------------------------- #
# The review's surviving mutants (#149)                                       #
# --------------------------------------------------------------------------- #
def test_a_manifest_too_large_to_be_one_is_refused(tool, scratch, tmp_path, monkeypatch):
    gh = a_release(tool)
    body = json.dumps(manifest("test/programming", "publish-2026oct12")).encode()
    gh.manifests[70] = body[:-1] + b" " * (tool.MANIFEST_LIMIT - len(body) + 1) + b"}"   # valid JSON, one byte over
    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")
    assert rc == 1 and not meta.exists()

    gh.manifests[70] = body[:-1] + b" " * (tool.MANIFEST_LIMIT - len(body)) + b"}"       # exactly at the limit
    rc, _ = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")
    assert rc == 0


def test_an_answer_for_another_tag_is_refused(tool, scratch, tmp_path, monkeypatch):
    """GitHub's answer for releases/tags/<tag> must be that tag's release."""
    other = release("test/programming", "publish-2026sep29", "2026-09-29T02:06:58Z", 7)

    def gh(path, accept=None):
        if path.endswith("/releases/tags/publish-2026oct12"):
            return json.dumps(other).encode()
        return json.dumps(manifest("test/programming", "publish-2026sep29")).encode()

    monkeypatch.setattr(tool, "gh_api", gh)
    rc, meta = run_release(tool, tmp_path, "--site", "programming", "--tag", "publish-2026oct12")
    assert rc == 1 and not meta.exists()


# --------------------------------------------------------------------------- #
# release: whether it is the series' newest (#80, PR 2)                        #
# --------------------------------------------------------------------------- #
def two_releases(tool):
    repo = "test/programming"
    old, new = release(repo, "publish-2026oct12", "2026-10-12T03:31:06Z", 7), release(repo, "publish-2026dec08",
                                                                                       "2026-12-08T03:00:00Z", 8)
    return FakeGitHub(tool, releases=[(repo, old), (repo, new)],
                      manifests={70: manifest(repo, "publish-2026oct12"), 80: manifest(repo, "publish-2026dec08")})


@pytest.mark.parametrize("args, newest", [(["--tag", "publish-2026dec08"], True), (["--tag", "publish-2026oct12"], False),
                                          ([], True)])
def test_the_record_says_whether_the_release_is_the_series_newest(tool, scratch, tmp_path, monkeypatch, args, newest):
    monkeypatch.setattr(tool, "gh_api", two_releases(tool))
    rc, meta = run_release(tool, tmp_path, "--site", "programming", *args)
    assert rc == 0
    assert json.loads(meta.read_text())["release"]["newest"] is newest


def test_the_summary_hands_the_report_job_the_state(tool, scratch, tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps(a_meta(lag=[])))
    (tmp_path / "report.json").write_text(json.dumps(a_report([("a.html", "text"), ("CNAME", "inventory")])))
    assert tool.main(["summary", "--meta", str(tmp_path / "meta.json"), "--report", str(tmp_path / "report.json"),
                      "--out", str(tmp_path / "summary.md")]) == 0
    state = json.loads(outputs(scratch[1])["state"])
    assert state["defects"] == ["CNAME · inventory", "a.html · text"]
    assert state["counts"] == {"defect": 2, "expected": 6, "lag": 1, "reported": 2} and state["n"] == 2
    assert outputs(scratch[1])["state"].isascii()


# --------------------------------------------------------------------------- #
# detect (#80, PR 2)                                                           #
# --------------------------------------------------------------------------- #
from datetime import datetime, timedelta, timezone  # noqa: E402

PUBLISHED = "2026-12-08T03:00:00Z"
AT = datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc)
TAG = "publish-2026dec08"
# Runs started since the release's publication, PUBLISHED, a page of 100 at a time.
RUNS = ("repos/QuantEcon/lectures/actions/workflows/shadow.yml/runs?branch=main&event=workflow_dispatch"
        "&created=%3E%3D2026-12-08T03:00:00Z&per_page=100&page={page}")


class FakeDetect(FakeGitHub):
    """Adds this repository's runs of shadow.yml, each run's jobs, and the
    compare API (a status per pair of commits; ``ahead`` when not given)."""

    def __init__(self, tool, runs=(), jobs=None, compare=None, **kw):
        super().__init__(tool, **kw)
        self.runs, self.jobs, self.compare = list(runs), jobs or {}, compare or {}

    def __call__(self, path, accept=None):
        m = re.fullmatch(re.escape(RUNS).replace(re.escape("{page}"), r"(\d+)"), path)
        if m:
            self.calls.append(path)
            page = int(m.group(1))
            return json.dumps({"total_count": len(self.runs),
                               "workflow_runs": self.runs[(page - 1) * 100:page * 100]}).encode()
        m = re.fullmatch(r"repos/QuantEcon/lectures/actions/runs/(\d+)/jobs\?per_page=100", path)
        if m:
            self.calls.append(path)
            return json.dumps({"jobs": self.jobs.get(int(m.group(1)), [])}).encode()
        m = re.fullmatch(r"repos/[^/]+/[^/]+/compare/([0-9a-f]{40})\.\.\.([0-9a-f]{40})\?per_page=1", path)
        if m:
            self.calls.append(path)
            status = self.compare.get((m.group(1), m.group(2)), "ahead")
            if isinstance(status, Exception):
                raise status
            return json.dumps({"status": status}).encode()
        return super().__call__(path, accept)


def shadow_run(rid, title=f"shadow programming {TAG}", status="completed", conclusion="failure", branch="main"):
    return {"id": rid, "display_title": title, "status": status, "conclusion": conclusion, "head_branch": branch}


def compare_job(conclusion):
    return [{"name": "matrix", "conclusion": "success"}, {"name": "compare", "conclusion": conclusion},
            {"name": "report", "conclusion": "success"}]


def detect_gh(tool, repo="test/programming", commit=None, releases=None, manifests=None, **kw):
    return FakeDetect(tool, releases=releases or [(repo, release(repo, TAG, PUBLISHED, 8))],
                      manifests=manifests or {80: manifest(repo, TAG, commit=commit)}, **kw)


def decide(tool, root, now=AT + timedelta(hours=1), site="programming", shadowed=SHADOWED):
    read_ = [yaml.safe_load((root / "sync" / f).read_text(encoding="utf-8")) for f in ("manifest.yml", "state.yml",
                                                                                         "ledger.yml")]
    return tool.detect_site(site, shadowed, *read_, now)


@pytest.fixture
def pool_holds(tool, monkeypatch):
    """The pool holds every pin (no git): the pool-behind set is empty."""
    seen = []
    monkeypatch.setattr(tool, "pool_behind", lambda repo, site, pin, ledger: seen.append((repo, site, pin)) or [])
    return seen


def test_a_pinned_release_the_pool_holds_is_dispatched(tool, scratch, monkeypatch, pool_holds):
    gh = detect_gh(tool)
    monkeypatch.setattr(tool, "gh_api", gh)
    got = decide(tool, scratch[0])

    assert got == {"site": "programming", "tag": TAG, "state": "dispatch",
                   "why": f"{TAG} is pinned, and the pool holds the pin"}
    commit, pin = fake_sha("test/programming", 5), fake_sha("programming")
    assert f"repos/test/programming/compare/{commit}...{pin}?per_page=1" in gh.calls
    assert pool_holds == [("test/programming", "programming", pin)]


def test_a_release_at_the_pin_needs_no_comparison_of_commits(tool, scratch, monkeypatch, pool_holds):
    gh = detect_gh(tool, commit=fake_sha("programming"))
    monkeypatch.setattr(tool, "gh_api", gh)
    assert decide(tool, scratch[0])["state"] == "dispatch"
    assert not any("/compare/" in c for c in gh.calls)


@pytest.mark.parametrize("status", ["behind", "diverged"])
def test_a_release_not_yet_pinned_waits_for_the_sync(tool, scratch, monkeypatch, status):
    commit, pin = fake_sha("test/programming", 5), fake_sha("programming")
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool, compare={(commit, pin): status}))
    monkeypatch.setattr(tool, "pool_behind", lambda *a: pytest.fail("the pool is not read before the pin"))
    got = decide(tool, scratch[0])
    assert got["state"] == "waiting for the sync"
    assert "is neither the pin" in got["why"]


def test_a_comparison_of_commits_github_cannot_read_is_an_error(tool, scratch, monkeypatch):
    commit, pin = fake_sha("test/programming", 5), fake_sha("programming")
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool, compare={(commit, pin): "unknown"}))
    with pytest.raises(tool.ShadowError, match="unknown"):
        decide(tool, scratch[0])


@pytest.mark.parametrize("hours, state", [(1, "waiting for the pool"), (47.9, "waiting for the pool"),
                                          (48, "dispatch"), (60, "dispatch")])
def test_the_pool_behind_the_pin_waits_up_to_48_hours(tool, scratch, monkeypatch, hours, state):
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool))
    monkeypatch.setattr(tool, "pool_behind", lambda *a: ["numpy", "pandas"])
    got = decide(tool, scratch[0], now=AT + timedelta(hours=hours))
    assert got["state"] == state
    assert "numpy, pandas" in got["why"]
    if state == "dispatch":
        assert got["why"].startswith(f"48 hours after {TAG}")


@pytest.mark.parametrize("title", [f"shadow programming {TAG}", f"shadow programming {TAG} build 46345650663"])
@pytest.mark.parametrize("conclusion", ["success", "failure"])
def test_a_release_compared_once_is_done(tool, scratch, monkeypatch, title, conclusion):
    """A run whose compare job succeeded, whatever its own conclusion (a
    failed staging or report): defects are a result, so it is never
    shadowed again (the check's finding 1)."""
    gh = detect_gh(tool, runs=[shadow_run(5, title, conclusion=conclusion)], jobs={5: compare_job("success")})
    monkeypatch.setattr(tool, "gh_api", gh)
    monkeypatch.setattr(tool, "pool_behind", lambda *a: pytest.fail("a release done is not looked at again"))
    got = decide(tool, scratch[0])
    assert got["state"] == "done"
    assert not any("/compare/" in c for c in gh.calls)


@pytest.mark.parametrize("status", ["queued", "in_progress", "waiting", "requested", "pending"])
def test_a_shadow_queued_or_running_is_in_progress(tool, scratch, monkeypatch, status):
    gh = detect_gh(tool, runs=[shadow_run(5, status=status, conclusion=None), shadow_run(4)],
                   jobs={4: compare_job("failure")})
    monkeypatch.setattr(tool, "gh_api", gh)
    assert decide(tool, scratch[0])["state"] == "in progress"
    assert not any("/jobs" in c for c in gh.calls)


def test_three_attempts_with_no_comparison_stop_the_retries(tool, scratch, monkeypatch):
    runs = [shadow_run(i) for i in (1, 2, 3)]
    gh = detect_gh(tool, runs=runs, jobs={1: compare_job("failure"), 2: compare_job("skipped"), 3: []})
    monkeypatch.setattr(tool, "gh_api", gh)
    got = decide(tool, scratch[0])
    assert got["state"] == "stopped"
    assert got["why"].startswith(f"3 shadows of {TAG} ended with no comparison")


def test_a_cancelled_run_is_no_attempt(tool, scratch, monkeypatch, pool_holds):
    runs = [shadow_run(1), shadow_run(2), shadow_run(3, conclusion="cancelled")]
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool, runs=runs, jobs={1: compare_job("failure"),
                                                                        2: compare_job("failure")}))
    assert decide(tool, scratch[0])["state"] == "dispatch"


def test_a_run_cancelled_after_its_comparison_is_done(tool, scratch, monkeypatch):
    """A run cancelled in its report job, after its compare job succeeded,
    compared the release: it is not dispatched again (Copilot's
    4813457694). A cancelled run is no attempt only when it compared
    nothing."""
    jobs = [{"name": "matrix", "conclusion": "success"}, {"name": "compare", "conclusion": "success"},
            {"name": "report", "conclusion": "cancelled"}]
    gh = detect_gh(tool, runs=[shadow_run(1, conclusion="cancelled")], jobs={1: jobs})
    monkeypatch.setattr(tool, "gh_api", gh)
    monkeypatch.setattr(tool, "pool_behind", lambda *a: pytest.fail("a release done is not looked at again"))
    got = decide(tool, scratch[0])
    assert got["state"] == "done"
    assert not any("/compare/" in c for c in gh.calls)


def test_only_runs_of_this_site_and_release_on_main_count(tool, scratch, monkeypatch, pool_holds):
    """A run with no tag names no release, another tag or site is another
    shadow, a title that only starts like this one is not this one, and a
    run off main was refused before it compared anything."""
    runs = [shadow_run(1, "shadow programming newest"), shadow_run(2, "shadow programming publish-2026oct12"),
            shadow_run(3, f"shadow intro {TAG}"), shadow_run(4, f"shadow programming {TAG}x"),
            shadow_run(5, f"shadow programming {TAG} build x"), shadow_run(6, branch="a-branch"),
            shadow_run(7, f"shadow programming {TAG} build 1 build 2")]
    gh = detect_gh(tool, runs=runs, jobs={i: compare_job("success") for i in range(1, 8)})
    monkeypatch.setattr(tool, "gh_api", gh)
    assert decide(tool, scratch[0])["state"] == "dispatch"
    assert not any("/jobs" in c for c in gh.calls)


def test_a_monorepo_release_is_skipped_and_no_older_one_is_taken(tool, scratch, monkeypatch):
    repo = "test/programming"
    rels = [(repo, release(repo, "publish-2026oct12", "2026-10-12T03:31:06Z", 7)), (repo, release(repo, TAG, PUBLISHED, 8))]
    gh = detect_gh(tool, releases=rels, manifests={70: manifest(repo, "publish-2026oct12"),
                                                   80: manifest("QuantEcon/lectures", TAG)})
    monkeypatch.setattr(tool, "gh_api", gh)
    got = decide(tool, scratch[0])
    assert got["state"] == "skipped" and "monorepo" in got["why"]
    assert not any("/actions/" in c for c in gh.calls)


@pytest.mark.parametrize("site, marks, shadowed, why", [
    ("programming", ("programming",), SHADOWED, "cutover"),
    ("dp", (), SHADOWED + ["dp"], "consumer"),
    ("intermediate", (), SHADOWED, "not shadowed"),
])
def test_a_marked_or_consumer_series_is_skipped_unread(tool, tmp_path, monkeypatch, site, marks, shadowed, why):
    root = write_root(tmp_path / "root", marks=marks)
    gh = detect_gh(tool)
    monkeypatch.setattr(tool, "gh_api", gh)
    got = decide(tool, root, site=site, shadowed=shadowed)
    assert got["state"] == "skipped" and why in got["why"]
    assert gh.calls == []


def test_the_newest_release_is_by_publication_not_by_tag(tool, scratch, monkeypatch, pool_holds):
    """publish-2026nov30b sorts after publish-2026dec08 by name, but was
    published first; and a newer release whose assets have not arrived is
    not one yet."""
    repo = "test/programming"
    rels = [(repo, release(repo, TAG, PUBLISHED, 8)),
            (repo, release(repo, "publish-2026nov30b", "2026-11-30T03:00:00Z", 6)),
            (repo, release(repo, "publish-2026dec09", "2026-12-09T03:00:00Z", 9, assets=()))]
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool, releases=rels, manifests={80: manifest(repo, TAG),
                                                                                  60: manifest(repo, "publish-2026nov30b")}))
    assert decide(tool, scratch[0])["tag"] == TAG


def test_a_series_with_no_release_carrying_a_manifest_is_skipped(tool, scratch, monkeypatch):
    repo = "test/programming"
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool, releases=[(repo, release(repo, TAG, PUBLISHED, 8, assets=()))]))
    got = decide(tool, scratch[0])
    assert got["state"] == "skipped" and "has a manifest" in got["why"]


def test_the_pool_behind_set_is_read_with_git_and_not_fetched_when_all_is_at_the_pin(tool, series, monkeypatch):
    c1, c2, _ = series
    ledger = {"lectures/numpy.md": ledger_entry("programming", c1, slug="numpy"),
              "lectures/lake.md": ledger_entry("programming", c1, slug="lake"),
              "lectures/intro.md": ledger_entry("programming", c2, slug="intro")}
    assert tool.pool_behind("test/programming", "programming", c2, ledger) == ["numpy"]
    monkeypatch.setattr(tool, "fetch", lambda *a: pytest.fail("nothing is fetched when the pool holds the pin"))
    at_pin = {k: ledger_entry("programming", c2, slug=k[9:-3]) for k in ledger}
    assert tool.pool_behind("test/programming", "programming", c2, at_pin) == []


def test_dispatch_starts_shadow_yml_on_main_with_the_site_and_tag(tool, monkeypatch):
    seen = []

    class Done:
        returncode, stderr = 0, b""

    monkeypatch.setattr(tool.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or Done())
    tool.dispatch("programming", TAG)
    assert seen == [["gh", "workflow", "run", "shadow.yml", "--repo", "QuantEcon/lectures", "--ref", "main",
                     "-f", "site=programming", "-f", f"tag={TAG}"]]


@pytest.mark.parametrize("site, tag", [("programming", "a b"), ("programming", "-f"), ("Prog", TAG), ("x;y", TAG)])
def test_dispatch_refuses_what_is_no_key_and_tag(tool, monkeypatch, site, tag):
    monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: pytest.fail("gh is never run"))
    with pytest.raises(tool.ShadowError):
        tool.dispatch(site, tag)


def test_a_failed_dispatch_is_an_error(tool, monkeypatch):
    class Failed:
        returncode, stderr = 1, b"HTTP 403: Resource not accessible by integration"

    monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: Failed())
    with pytest.raises(tool.ShadowError, match="403"):
        tool.dispatch("programming", TAG)


def test_detect_dispatches_what_is_due_says_why_for_each_and_decides_past_an_error(tool, scratch, monkeypatch,
                                                                                  pool_holds, tmp_path):
    """intro is due, programming done, jax's comparison of commits fails:
    intro is dispatched, the table has a row for each, and the run fails
    after deciding them all."""
    rels = [(f"test/{k}", release(f"test/{k}", TAG, PUBLISHED, i)) for i, k in ((7, "intro"), (8, "programming"),
                                                                                  (9, "jax"))]
    mans = {i * 10: manifest(f"test/{k}", TAG) for i, k in ((7, "intro"), (8, "programming"), (9, "jax"))}
    jax_commit = fake_sha("test/jax", 5)
    gh = FakeDetect(tool, releases=rels, manifests=mans, runs=[shadow_run(5)], jobs={5: compare_job("success")},
                    compare={(jax_commit, fake_sha("jax")): tool.GitHubError("gh: Server Error (HTTP 502)", 502)})
    monkeypatch.setattr(tool, "gh_api", gh)
    sent = []
    monkeypatch.setattr(tool, "dispatch", lambda site, tag: sent.append((site, tag)))
    monkeypatch.setattr(tool, "utcnow", lambda: AT + timedelta(hours=2))
    summary = tmp_path / "summary.md"
    summary.write_text("before\n")

    rc = tool.main(["detect", "--shadowed", " ".join(SHADOWED), "--dispatch", "--summary", str(summary)])
    md = summary.read_text()
    assert rc == 2
    assert sent == [("intro", TAG)]
    assert md.startswith("before\n### Shadow detect\n")
    assert f"| intro | `{TAG}` | dispatched |" in md
    assert f"| programming | `{TAG}` | done |" in md
    assert f"| jax | `{TAG}` | error | GitHubError: gh: Server Error (HTTP 502) |" in md


def test_detect_without_dispatch_only_says_what_is_due(tool, scratch, monkeypatch, pool_holds, capsys):
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool))
    monkeypatch.setattr(tool, "dispatch", lambda *a: pytest.fail("nothing is dispatched without --dispatch"))
    assert tool.main(["detect", "--shadowed", "programming"]) == 0
    assert f"| programming | `{TAG}` | due (not dispatched without --dispatch) |" in capsys.readouterr().out


def test_the_repository_dispatched_in_is_checked(tool, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "a b/c")
    with pytest.raises(tool.ShadowError):
        tool.this_repository()


# --------------------------------------------------------------------------- #
# state: the standing issue's comment (#80, PR 2)                              #
# --------------------------------------------------------------------------- #
ISSUE = "repos/QuantEcon/lectures/issues/170"


def comment(cid, body, login="github-actions[bot]", kind="Bot", created=None):
    return {"id": cid, "user": {"login": login, "type": kind}, "body": body,
            "created_at": created or f"2026-12-{cid % 28 + 1:02d}T00:00:00Z"}


def a_state(defects=(), outcome="compared", tag=TAG, **more):
    keys = sorted(defects)
    return {"tag": tag, "monorepo": "m", "run": "r", "outcome": outcome,
            "counts": {"defect": len(keys), "expected": 0, "lag": 0, "reported": 0}, "defects": keys,
            "n": len(keys), "digest": hashlib.sha256("\n".join(keys).encode()).hexdigest(), **more}


def test_the_state_keeps_each_defect_once_as_page_and_check(tool):
    report = {"summary": {"defect": 3, "expected": 1}, "differences": [
        {"page": "b.html", "check": "text", "class": "defect"}, {"page": "a.html", "check": "text", "class": "defect"},
        {"page": "a.html", "check": "text", "class": "defect"}, {"page": "c.html", "check": "text", "class": "lag"}]}
    state = tool.state_of(report)
    assert state["defects"] == ["a.html · text", "b.html · text"] and state["n"] == 2
    assert state["counts"] == {"defect": 3, "expected": 1, "lag": 0, "reported": 0}
    assert state["digest"] == hashlib.sha256("a.html · text\nb.html · text".encode()).hexdigest()


def test_a_state_with_too_many_keys_keeps_their_number_and_digest(tool, monkeypatch):
    monkeypatch.setattr(tool, "MARKER_KEYS", 20)
    report = {"summary": {}, "differences": [{"page": f"p{i}.html", "check": "text", "class": "defect"} for i in range(9)]}
    state = tool.state_of(report)
    assert state["defects"] is None and state["n"] == 9 and len(state["digest"]) == 64
    assert state["first"] == [f"p{i}.html · text" for i in range(9)]
    assert tool.state_of({"differences": []})["first"] is None


def test_the_marker_reads_back_and_cannot_end_early(tool):
    state = a_state(["a --> b.html · text", "<!-- c.html · links", "d.html · `code`"])
    text = tool.marker(state)
    assert text.startswith("<!-- shadow-state v1 {") and text.endswith("} -->")
    assert text.count("-->") == 1 and text.count("<!--") == 1 and "<" not in text[4:] and ">" not in text[:-3]
    assert tool.parse_marker(f"Some text\n\n{text}\n") == state


def written(**change):
    """A marker as ``state`` writes one, with fields changed (None removes one)."""
    state = {**a_state(["a · text"]), **change}
    return "<!-- shadow-state v1 " + json.dumps({k: v for k, v in state.items() if v is not None}) + " -->"


@pytest.mark.parametrize("body", [
    None, "", "no marker", "<!-- shadow-state v1 {not json} -->",
    '<!-- shadow-state v1 {"outcome":"merged"} -->',
    '<!-- shadow-state v2 {"outcome":"compared"} -->',
    written(defects=[1]), written(first={"a": 1}), written(counts=[1]), written(counts={"defect": 1}),
    written(counts={"defect": -1, "expected": 0, "lag": 0, "reported": 0}),
    written(counts={"defect": True, "expected": 0, "lag": 0, "reported": 0}),
    written(n="2"), written(n=None), written(digest="d"), written(digest=None), written(tag=None),
    written(tag=7), written(outcome=None),
    written() + "\n\nA line after the marker",
    "A comment\n" + written() + " and more on its line",
])
def test_a_marker_not_of_the_form_written_or_not_last_is_none(tool, body):
    """Malformed is no marker, never a crash; and only the last line is read."""
    assert tool.parse_marker(body) is None


def test_a_marker_as_written_is_read_from_the_last_line_whatever_the_line_ends(tool):
    assert tool.parse_marker("Text\r\n\r\n" + written() + "\r\n")["defects"] == ["a · text"]
    assert tool.parse_marker(written(outcome="build-failed", counts=None, defects=None, n=None, digest=None))


def test_only_github_actions_bot_s_newest_marker_is_read(tool):
    """Another author's comment is never read, marker or not, whatever its
    date (the check's finding 4); of the bot's, the newest with a marker."""
    ours_old = comment(1, tool.marker(a_state(["old.html · text"])), created="2026-12-01T00:00:00Z")
    ours_new = comment(2, tool.marker(a_state(["new.html · text"])), created="2026-12-02T00:00:00Z")
    spoof = comment(3, tool.marker(a_state(["spoof.html · text"])), login="mmcky", kind="User",
                    created="2026-12-03T00:00:00Z")
    spoof_name = comment(4, tool.marker(a_state(["spoof2.html · text"])), login="github-actions[bot]", kind="User",
                         created="2026-12-04T00:00:00Z")
    plain = comment(5, "A note from the bot, no marker", created="2026-12-05T00:00:00Z")
    other_bot = comment(6, tool.marker(a_state(["dependabot.html · text"])), login="dependabot[bot]",
                        created="2026-12-06T00:00:00Z")
    assert tool.previous_state([ours_new, ours_old, spoof, spoof_name, plain, other_bot])["defects"] == \
        ["new.html · text"]
    assert tool.previous_state([other_bot]) is None
    assert tool.previous_state([spoof, plain]) is None
    assert tool.previous_state([]) is None


@pytest.mark.parametrize("build, compare, state, outcome", [
    ("success", "success", {"counts": {}}, "compared"),
    ("failure", "skipped", None, "build-failed"),
    ("success", "failure", None, None),
    ("success", "success", None, None),
    ("cancelled", "skipped", None, None),
    ("success", "cancelled", None, None),
])
def test_the_run_s_outcome(tool, build, compare, state, outcome):
    got, why = tool.outcome_of(build, compare, state)
    assert got == outcome
    # The summary says why nothing was posted.
    assert (why == "the run was cancelled") is ("cancelled" in (build, compare))


@pytest.mark.parametrize("prev, cur, kind, new, cleared", [
    (None, a_state(["a · text"]), "baseline", [], []),
    (None, a_state(outcome="build-failed"), "baseline", [], []),
    (a_state(["a · text"]), a_state(["a · text"], tag="publish-2026dec09"), "unchanged", [], []),
    (a_state(["a · text"]), a_state(["a · text", "b · links"]), "changed", ["b · links"], []),
    (a_state(["a · text", "b · links"]), a_state(["a · text"]), "changed", [], ["b · links"]),
    (a_state(["a · text"]), a_state(["b · text"]), "changed", ["b · text"], ["a · text"]),
    (a_state(["a · text"]), a_state(["a · text"], outcome="build-failed"), "failed", [], []),
    (a_state(["a · text"], outcome="build-failed"), a_state(["a · text"], outcome="build-failed"), "still failing", [], []),
    (a_state(["a · text"], outcome="build-failed"), a_state(["a · text"]), "recovered", [], []),
    (a_state(["a · text"], outcome="build-failed"), a_state([]), "recovered", [], ["a · text"]),
])
def test_the_change_is_classified(tool, prev, cur, kind, new, cleared):
    assert tool.classify(prev, cur) == (kind, new, cleared, False)


def test_a_recovery_with_no_comparison_before_it_lists_every_defect_as_new(tool):
    first = tool.current_state(a_meta(), "build-failed", None, None)
    assert tool.classify(first, a_state(["a · text"])) == ("recovered", ["a · text"], [], False)
    body = tool.comment_markdown("recovered", a_meta(), a_state(["a · text"]), first, ["a · text"], [], False, {})
    assert "There was no comparison before it." in body and "<summary>The defects (1)</summary>" in body


def test_a_change_too_large_to_name_is_compared_by_digest(tool):
    many = {**a_state(["a · text"]), "defects": None, "first": ["a · text"], "n": 900, "digest": "1" * 64}
    assert tool.classify(a_state(["a · text"]), many) == ("changed", [], [], True)
    assert tool.classify(many, {**many, "tag": "publish-2026dec09"}) == ("unchanged", [], [], False)


@pytest.mark.parametrize("then, now", [(9, 0), (0, 9)])
def test_a_recovery_from_a_state_too_large_to_list_says_the_defects_differ(tool, monkeypatch, then, now):
    """A comparison too large to list, then a failed build, then a comparison
    (or the reverse): the recovery says how many defects there were and are,
    never "0 new defect(s), 0 cleared" (Copilot's 4813457707)."""
    monkeypatch.setattr(tool, "MARKER_KEYS", 20)

    def compared_with(n):
        return tool.state_of({"summary": {"defect": n}, "differences": [
            {"page": f"p{i}.html", "check": "text", "class": "defect"} for i in range(n)]})

    meta = a_meta()
    before = tool.current_state(meta, "compared", compared_with(then), None)
    failed = tool.current_state(meta, "build-failed", None, before)
    cur = tool.current_state(meta, "compared", compared_with(now), failed)
    assert tool.classify(failed, cur) == ("recovered", [], [], True)
    head = tool.comment_markdown("recovered", meta, cur, failed, [], [], True, {}).splitlines()[0]
    assert head.startswith("**The build recovered**")
    assert f"the defects differ ({then} then, {now} now), too many to list here" in head
    assert "new defect(s)" not in head and "cleared" not in head


def test_a_failed_build_carries_the_last_comparison(tool):
    meta = a_meta()
    prev = a_state(["a · text"])
    cur = tool.current_state(meta, "build-failed", None, prev)
    assert cur["outcome"] == "build-failed" and cur["defects"] == ["a · text"] and cur["digest"] == prev["digest"]
    assert cur["tag"] == "publish-2026oct12" and cur["monorepo"] == meta["monorepo"]["commit"]
    first = tool.current_state(meta, "build-failed", None, None)
    assert first["digest"] is None and first["defects"] is None


class FakeIssue:
    """Issue 170 of QuantEcon/lectures and its comments, page by page; a post
    adds the bot's comment, as GitHub would."""

    def __init__(self, tool, comments=(), issue=None):
        self.tool, self.comments = tool, list(comments)
        self.issue = issue or {"number": 170, "title": "Shadow build: programming"}
        self.calls, self.posts = [], []

    def __call__(self, path, accept=None):
        self.calls.append(path)
        if path == ISSUE:
            return json.dumps(self.issue).encode()
        m = re.fullmatch(rf"{ISSUE}/comments\?per_page=100&page=(\d+)", path)
        if m:
            page = int(m.group(1))
            return json.dumps(self.comments[(page - 1) * 100:page * 100]).encode()
        raise self.tool.GitHubError(f"`gh api {path}` failed (exit 1): gh: Not Found (HTTP 404)", 404)

    def post(self, path, payload):
        self.posts.append((path, payload["body"]))
        n = len(self.comments) + 1
        self.comments.append(comment(10_000 + n, payload["body"], created=f"2027-01-01T00:{n // 60:02d}:{n % 60:02d}Z"))


@pytest.fixture
def issue(tool, scratch, monkeypatch):
    gh = FakeIssue(tool)
    monkeypatch.setattr(tool, "gh_api", gh)
    monkeypatch.setattr(tool, "gh_post", gh.post)
    return gh


def run_state(tool, tmp_path, defects=None, build="success", compare="success", number="170", post=True,
              meta=None, staged="true"):
    meta = meta or a_meta()
    meta["release"].setdefault("newest", True)
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    report = {"summary": {"defect": len(defects or []), "expected": 6, "lag": 0, "reported": 2},
              "differences": [{"page": p, "check": c, "class": "defect"} for p, c in defects or []]}
    state = tmp_path / "state.json"
    state.write_text(json.dumps(tool.state_of(report)) if compare == "success" else "")
    summary = tmp_path / "summary.md"
    summary.write_text("")
    args = ["state", "--meta", str(tmp_path / "meta.json"), "--issue", number, "--build", build,
            "--compare", compare, "--state", str(state), "--staged", staged, "--deploy-url",
            "https://dispatch-shadow.qe-preview-programming.pages.dev", "--deployment-url",
            "https://abc.qe-preview-programming.pages.dev", "--summary", str(summary)] + (["--post"] if post else [])
    rc = tool.main(args)
    return rc, summary.read_text()


def test_with_no_issue_number_nothing_is_read_or_posted_and_nothing_fails(tool, issue, tmp_path):
    rc, summary = run_state(tool, tmp_path, [("a.html", "text")], number="")
    assert rc == 0 and issue.calls == [] and issue.posts == []
    assert summary == ("### The standing issue\n\nNo standing issue for `programming` yet (shadow.yml's ISSUES), "
                       "so no comment.\n")


def test_the_first_shadow_posts_a_baseline(tool, issue, tmp_path):
    rc, summary = run_state(tool, tmp_path, [("a.html", "text"), ("CNAME", "inventory")])
    (path, body), = issue.posts
    assert rc == 0 and path == f"{ISSUE}/comments"
    assert body.startswith("**Baseline: 2 defect(s).** The first shadow this issue records, of `publish-2026oct12`: "
                           "2 defect(s), 6 expected, 0 lag, 2 reported.\n")
    assert "| Staged | https://dispatch-shadow.qe-preview-programming.pages.dev (the newest shadow); this run's: " \
           "https://abc.qe-preview-programming.pages.dev |" in body
    assert "| The run | https://github.com/QuantEcon/lectures/actions/runs/1: its summary and the " \
           "`shadow-programming` artefact hold the report |" in body
    assert "<summary>The defects (2)</summary>" in body and "- `CNAME · inventory`" in body
    state = tool.parse_marker(body)
    assert state["tag"] == "publish-2026oct12" and state["outcome"] == "compared"
    assert state["defects"] == ["CNAME · inventory", "a.html · text"]
    assert state["monorepo"] == a_meta()["monorepo"]["commit"] and state["run"] == a_meta()["run"]
    assert "QuantEcon/lectures#170: baseline; commented." in summary


def test_a_series_shadows_over_time_comment_only_on_a_change(tool, issue, tmp_path):
    """Baseline; the same again (silent); a new defect; one cleared; the
    build failing; still failing (silent); recovering."""
    steps = [
        (dict(defects=[("a.html", "text")]), "baseline"),
        (dict(defects=[("a.html", "text")]), "unchanged"),
        (dict(defects=[("a.html", "text"), ("b.html", "links")]), "changed"),
        (dict(defects=[("b.html", "links")]), "changed"),
        (dict(build="failure", compare="skipped"), "failed"),
        (dict(build="failure", compare="skipped"), "still failing"),
        (dict(defects=[("b.html", "links"), ("c.html", "text")]), "recovered"),
    ]
    for kwargs, kind in steps:
        before = len(issue.posts)
        rc, summary = run_state(tool, tmp_path, **kwargs)
        assert rc == 0 and f"QuantEcon/lectures#170: {kind}" in summary, (kind, summary)
        assert len(issue.posts) == before + (kind not in ("unchanged", "still failing")), kind
    bodies = [body for _, body in issue.posts]
    assert bodies[1].startswith("**The classification changed** with `publish-2026oct12`: 1 new defect(s), 0 cleared.")
    assert "- `b.html · links`" in bodies[1].split("<summary>New defects (1)</summary>")[1]
    assert bodies[2].startswith("**The classification changed** with `publish-2026oct12`: 0 new defect(s), 1 cleared.")
    assert "<summary>Defects cleared (1)</summary>" in bodies[2]
    assert bodies[3].startswith("**The build failed** with `publish-2026oct12`, so nothing was compared. The last "
                                "comparison's 1 defect(s)")
    assert tool.parse_marker(bodies[3])["defects"] == ["b.html · links"]
    assert bodies[4].startswith("**The build recovered** with `publish-2026oct12`: 2 defect(s), 6 expected, 0 lag, "
                                "2 reported. Since the last comparison: 1 new defect(s), 0 cleared.")
    assert "| Staged |" not in bodies[3] and "| Staged |" in bodies[4]


def test_a_marker_another_author_wrote_is_ignored(tool, issue, tmp_path):
    """Someone posts a marker claiming no defect: the run still posts its
    baseline, and later compares with its own."""
    issue.comments.append(comment(1, tool.marker(a_state([], tag="publish-2026oct12")), login="mmcky", kind="User"))
    run_state(tool, tmp_path, [("a.html", "text")])
    assert len(issue.posts) == 1 and issue.posts[0][1].startswith("**Baseline")


def test_an_older_tag_is_silent(tool, issue, tmp_path):
    meta = a_meta()
    meta["release"]["newest"] = False
    rc, summary = run_state(tool, tmp_path, [("a.html", "text")], meta=meta)
    assert rc == 0 and issue.calls == [] and issue.posts == []
    assert "`publish-2026oct12` is not the series' newest release" in summary


def test_a_shadow_against_the_series_build_is_silent(tool, issue, tmp_path):
    rc, summary = run_state(tool, tmp_path, [("a.html", "text")], meta=a_meta(build=a_build()))
    assert rc == 0 and issue.calls == [] and issue.posts == []
    assert "compared with the series' own build" in summary


@pytest.mark.parametrize("build, compare", [("cancelled", "skipped"), ("success", "failure"), ("success", "cancelled")])
def test_a_run_that_says_nothing_new_posts_nothing(tool, issue, tmp_path, build, compare):
    rc, summary = run_state(tool, tmp_path, build=build, compare=compare)
    assert rc == 0 and issue.calls == [] and issue.posts == []
    assert "No comment:" in summary


def test_a_pull_request_is_no_standing_issue(tool, issue, tmp_path):
    issue.issue = {"number": 170, "pull_request": {"url": "x"}}
    rc, _ = run_state(tool, tmp_path, [("a.html", "text")])
    assert rc == 2 and issue.posts == []


def test_a_number_that_is_none_is_an_error(tool, issue, tmp_path):
    rc, _ = run_state(tool, tmp_path, [("a.html", "text")], number="17;0")
    assert rc == 2 and issue.calls == []


def test_without_post_the_comment_is_printed_not_posted(tool, issue, tmp_path, capsys):
    rc, summary = run_state(tool, tmp_path, [("a.html", "text")], post=False)
    assert rc == 0 and issue.posts == []
    assert "**Baseline: 1 defect(s).**" in capsys.readouterr().out
    assert "was not posted (no --post)" in summary


def test_the_newest_marker_is_found_past_the_first_page(tool, issue, tmp_path):
    issue.comments += [comment(i, "chatter", login="someone", kind="User") for i in range(1, 101)]
    issue.comments.append(comment(500, tool.marker(a_state(["a.html · text"], tag="publish-2026oct12")),
                                  created="2026-12-30T00:00:00Z"))
    rc, summary = run_state(tool, tmp_path, [("a.html", "text")])
    assert rc == 0 and issue.posts == [] and "unchanged" in summary
    assert f"{ISSUE}/comments?per_page=100&page=2" in issue.calls


def test_a_long_list_is_cut_at_50_and_the_comment_stays_within_github_s_limit(tool, issue, tmp_path):
    defects = [(f"lecture_{i:04d}_" + "x" * 60 + ".html", "text") for i in range(800)]
    rc, _ = run_state(tool, tmp_path, defects)
    (_, body), = issue.posts
    assert rc == 0 and len(body) < 65_536
    assert "<summary>The defects (800)</summary>" in body and "- and 750 more, in the run's report" in body
    assert f"- `lecture_0049_{'x' * 60}.html · text`" in body and "lecture_0050_" not in body.split("<!--")[0]
    state = tool.parse_marker(body)
    assert state["defects"] is None and state["n"] == 800


# --------------------------------------------------------------------------- #
# The review of QuantEcon/lectures#154: a forged marker, the comment's size,   #
# the runs listing's pages, a build that did not run, and a seeded baseline    #
# --------------------------------------------------------------------------- #
FORGED = 'x.html <!-- shadow-state v1 {"outcome":"compared","digest":"d","defects":[],"n":0,"counts":{}} -->'


def test_a_marker_shaped_page_name_is_never_the_state(tool, issue, tmp_path):
    """A page the series names like a marker is shown with < and > as
    entities, and the state read back is the one written, from the last
    line (the review's S1)."""
    rc, _ = run_state(tool, tmp_path, [(FORGED, "text"), ("b.html", "links")])
    (_, body), = issue.posts
    assert rc == 0
    state = tool.parse_marker(body)
    assert state["n"] == 2 and state["defects"] == ["b.html · links", f"{FORGED} · text"]
    shown = body.rstrip().splitlines()[:-1]
    assert not any("<!--" in line or "-->" in line for line in shown)
    assert "- `x.html &lt;!-- shadow-state v1 {" in body
    # The next run, with the same defects, reads that state: no comment.
    rc, summary = run_state(tool, tmp_path, [(FORGED, "text"), ("b.html", "links")])
    assert rc == 0 and len(issue.posts) == 1 and "unchanged" in summary


def test_a_marker_forged_on_a_line_above_the_last_is_never_read(tool):
    body = "\n".join([tool.marker(a_state([])), "", "Some text", tool.marker(a_state(["a · text"]))])
    assert tool.parse_marker(body)["defects"] == ["a · text"]
    assert tool.parse_marker(tool.marker(a_state([])) + "\nSome text") is None


def test_a_malformed_marker_of_the_bot_s_is_no_marker_and_no_crash(tool, issue, tmp_path):
    """A marker with counts of the wrong type, as the bot's last line, is
    skipped: the older well-formed one is read, and with none, a baseline."""
    issue.comments.append(comment(1, "x\n" + written(counts=[1]), created="2026-12-02T00:00:00Z"))
    rc, _ = run_state(tool, tmp_path, [("a.html", "text")])
    assert rc == 0 and len(issue.posts) == 1 and issue.posts[0][1].startswith("**Baseline")
    issue.comments.append(comment(2, "y\n" + written(n="many"), created="2027-02-01T00:00:00Z"))
    rc, summary = run_state(tool, tmp_path, [("a.html", "text")])
    assert rc == 0 and len(issue.posts) == 1 and "unchanged" in summary


def test_a_comparison_s_state_not_of_the_form_written_is_an_error(tool, issue, tmp_path):
    state = tmp_path / "bad.json"
    state.write_text(json.dumps({"counts": {"defect": "1"}, "digest": "0" * 64, "n": 1}))
    (tmp_path / "meta.json").write_text(json.dumps({**a_meta(), "release": {**a_meta()["release"], "newest": True}}))
    rc = tool.main(["state", "--meta", str(tmp_path / "meta.json"), "--issue", "170", "--build", "success",
                    "--compare", "success", "--state", str(state), "--post"])
    assert rc == 2 and issue.posts == []


def body_bytes(body):
    return len(body.encode("utf-8"))


def test_long_cjk_keys_keep_the_baseline_within_the_byte_budget(tool, issue, tmp_path):
    """400 keys of 60 CJK characters: past MARKER_KEYS as the marker writes
    them (six characters each), so the marker keeps their number, digest and
    first few, and the comment stays within COMMENT_BYTES (the review's nit 1)."""
    defects = [(f"{i:03d}" + "漢" * 60 + ".html", "text") for i in range(400)]
    state = tool.state_of({"summary": {}, "differences": [{"page": p, "check": c, "class": "defect"}
                                                          for p, c in defects]})
    assert state["defects"] is None and state["n"] == 400
    assert 0 < len(state["first"]) < 50 and len(tool.marker_json(state["first"])) <= tool.FIRST_KEYS
    rc, _ = run_state(tool, tmp_path, defects)
    (_, body), = issue.posts
    assert rc == 0 and body_bytes(body) <= tool.COMMENT_BYTES and len(body) <= tool.COMMENT_BYTES
    assert "<summary>The defects (400)</summary>" in body and "more, in the run's report" in body
    assert tool.parse_marker(body)["n"] == 400


@pytest.mark.parametrize("count, make, shrinks", [
    (50, lambda i, side: f"{side}{i:02d}" + "x" * 560 + ".html", False),
    (25, lambda i, side: f"{side}{i:02d}" + "語" * 195 + ".html", True),
])
def test_a_changed_comment_with_many_long_keys_stays_within_the_budget(tool, issue, tmp_path, count, make, shrinks):
    """Keys cleared and new, each long but each side kept whole in the
    marker: every key shown is cut to KEY_SHOWN characters, the lists shrink
    when the comment would still pass COMMENT_BYTES (CJK takes three bytes a
    character), and the marker keeps the new state whole (the review's nit 1)."""
    before = [(make(i, "a"), "text") for i in range(count)]
    after = [(make(i, "b"), "text") for i in range(count)]
    run_state(tool, tmp_path, before)
    rc, summary = run_state(tool, tmp_path, after)
    assert rc == 0 and "changed" in summary
    body = issue.posts[-1][1]
    assert body_bytes(body) <= tool.COMMENT_BYTES
    assert body.startswith(f"**The classification changed** with `publish-2026oct12`: {count} new defect(s), "
                           f"{count} cleared.")
    assert f"<summary>New defects ({count})</summary>" in body and f"<summary>Defects cleared ({count})</summary>" in body
    assert "…" in body
    assert ("more, in the run's report" in body) is shrinks
    assert tool.parse_marker(body)["defects"] == sorted(f"{p} · {c}" for p, c in after)


def test_a_comment_that_cannot_fit_is_an_error_not_a_post(tool, issue, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "COMMENT_BYTES", 200)
    rc, _ = run_state(tool, tmp_path, [("a.html", "text")])
    assert rc == 2 and issue.posts == []


def test_the_runs_are_read_page_by_page(tool, scratch, monkeypatch):
    """The release's own shadow on the second page is found (the review's
    nit 2)."""
    others = [shadow_run(i, "shadow intro publish-2026dec08", conclusion="success") for i in range(1000, 1100)]
    gh = detect_gh(tool, runs=others + [shadow_run(5)], jobs={5: compare_job("success")})
    monkeypatch.setattr(tool, "gh_api", gh)
    assert decide(tool, scratch[0])["state"] == "done"
    assert [c for c in gh.calls if "/workflows/" in c] == [RUNS.format(page=1), RUNS.format(page=2)]


def test_a_run_listed_on_two_pages_is_one_attempt(tool, scratch, monkeypatch, pool_holds):
    """A dispatch that arrives between the reads of two pages moves every run
    down one, so page 1's last run is page 2's first. It is still one
    attempt: two runs that failed are not three, and do not stop the retries
    (Copilot's 4813457674). Run 6, on page 1 alone, is kept too (the
    review's nit 2)."""
    others = [shadow_run(i, "shadow intro publish-2026dec08", conclusion="success") for i in range(1000, 1098)]
    runs = others[:49] + [shadow_run(6)] + others[49:] + [shadow_run(7)]
    gh = detect_gh(tool, runs=runs, jobs={6: compare_job("failure"), 7: compare_job("failure")})

    def api(path, accept=None):
        got = gh(path, accept)
        if path == RUNS.format(page=1):
            gh.runs.insert(0, shadow_run(2000, "shadow intro publish-2026dec09", status="queued", conclusion=None))
        return got

    monkeypatch.setattr(tool, "gh_api", api)
    assert decide(tool, scratch[0])["state"] == "dispatch"
    jobs = "repos/QuantEcon/lectures/actions/runs/{}/jobs?per_page=100"
    assert [c for c in gh.calls if "/jobs" in c] == [jobs.format(6), jobs.format(7)]


def test_more_runs_than_github_lists_is_an_error(tool, scratch, monkeypatch):
    monkeypatch.setattr(tool, "RUN_PAGES", 2)
    others = [shadow_run(i, "shadow intro publish-2026dec08") for i in range(1000, 1200)]
    monkeypatch.setattr(tool, "gh_api", detect_gh(tool, runs=others))
    with pytest.raises(tool.ShadowError, match="more than 200 runs"):
        decide(tool, scratch[0])


@pytest.mark.parametrize("build, compare, outcome", [("skipped", "skipped", None), ("failure", "skipped",
                                                                                    "build-failed"),
                                                     ("", "", None)])
def test_only_a_build_that_failed_is_a_failed_build(tool, build, compare, outcome):
    """A build that was skipped never ran, which says nothing of the build
    (the review's nit 3)."""
    got, why = tool.outcome_of(build, compare, None)
    assert got == outcome
    if outcome is None:
        assert "did not run" in why


def test_a_hand_dispatch_of_a_release_detect_counts_done_still_seeds_the_baseline(tool, issue, tmp_path):
    """The report never reads the runs: whether detect counts the release as
    done does not matter, so dispatching shadow.yml by hand for the series'
    newest tag, with no `run`, posts the baseline (the review's S2)."""
    rc, _ = run_state(tool, tmp_path, [("a.html", "text")])
    assert rc == 0 and len(issue.posts) == 1
    assert not any("/actions/" in c for c in issue.calls)


@pytest.mark.parametrize("key", ["漢" * 60, "<" * 60])
def test_keys_are_sized_as_the_marker_writes_them(tool, key):
    """100 keys short in characters but six times as long in the marker
    (a non-ASCII character, or a < it escapes) pass MARKER_KEYS: the state
    keeps their number and digest, not the keys."""
    report = {"summary": {}, "differences": [{"page": f"{i:03d}{key}.html", "check": "text", "class": "defect"}
                                             for i in range(100)]}
    assert sum(len(d["page"]) + 10 for d in report["differences"]) < tool.MARKER_KEYS
    state = tool.state_of(report)
    assert state["defects"] is None and state["n"] == 100
    assert len(tool.marker(state)) <= tool.MARKER_KEYS


def test_no_value_a_tool_gives_can_open_a_comment_in_the_body(tool):
    """The staging addresses come from preview-cloudflare's outputs: shown
    with < and > as entities, like every page name."""
    staging = {"deployed": "true", "deploy_url": "https://a<!--x", "deployment_url": "https://b-->c<b>"}
    cur = tool.current_state(a_meta(), "compared", tool.state_of({"summary": {}, "differences": []}), None)
    body = tool.comment_markdown("baseline", a_meta(), cur, None, [], [], False, staging)
    shown = body.rstrip().splitlines()[:-1]
    assert not any("<" in line or ">" in line for line in shown)
    assert "https://a&lt;!--x" in body and "https://b--&gt;c&lt;b&gt;" in body
    assert tool.parse_marker(body)["n"] == 0
