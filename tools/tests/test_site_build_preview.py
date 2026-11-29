"""site-build.yml's previews (QuantEcon/project-monorepo#79): on a pull request,
each site built is deployed to its own Cloudflare Pages project, with a comment
of its own that turns to "Building…" at once, from jobs that run no lecture
code; only the deploy step holds the token."""

import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
# preview-cloudflare's comment-key rule, and Cloudflare's for a Pages project's
# name: lowercase letters and digits in words joined by single dashes, at most
# 28 and 58 characters.
WORDS = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def workflow():
    return yaml.safe_load((ROOT / ".github/workflows/site-build.yml").read_text(encoding="utf-8"))


def jobs():
    return workflow()["jobs"]


def steps():
    return jobs()["preview"]["steps"]


def named(name):
    return next(s for s in steps() if s.get("name") == name)


def deploy():
    return next(s for s in steps() if s.get("id") == "preview")


def pending():
    (step,) = jobs()["preview-pending"]["steps"]
    return step


def test_both_preview_jobs_run_on_this_repositorys_pull_requests_over_the_sites_built():
    build = jobs()["build"]
    for name in ("preview-pending", "preview"):
        job = jobs()[name]
        for condition in ("github.event_name == 'pull_request'",
                          "github.event.pull_request.head.repo.full_name == github.repository",
                          "needs.sites.outputs.any == 'true'"):
            assert condition in job["if"], (name, condition)
        assert job["strategy"]["matrix"] == build["strategy"]["matrix"], name
        assert job["strategy"]["fail-fast"] is False, name


def test_the_pending_comment_waits_for_no_build_and_the_deploy_for_every_leg():
    assert jobs()["preview-pending"]["needs"] == "sites"
    assert jobs()["preview"]["needs"] == ["sites", "build"]
    assert "!cancelled()" in jobs()["preview"]["if"]


def test_only_the_deploy_step_holds_the_cloudflare_secrets():
    for name, job in jobs().items():
        assert "secrets." not in yaml.safe_dump({k: v for k, v in job.items() if k != "steps"}), name
        for step in job["steps"]:
            if "secrets." in yaml.safe_dump(step):
                assert (name, step.get("id")) == ("preview", "preview"), (name, step.get("name"))
    assert deploy()["with"]["cloudflare-api-token"] == "${{ secrets.CLOUDFLARE_PAGES_TOKEN }}"
    assert deploy()["with"]["cloudflare-account-id"] == "${{ secrets.CLOUDFLARE_QE_ACCOUNT_ID }}"


def test_only_the_preview_jobs_can_comment_and_none_of_them_can_write_code():
    for name, job in jobs().items():
        permissions = job.get("permissions") or {}
        assert permissions.get("contents") == "read", name
        if name in ("preview-pending", "preview"):
            assert permissions.get("pull-requests") == "write", name
        else:
            assert "pull-requests" not in permissions, name


def test_the_pending_comment_and_the_deploy_name_the_same_project_key_and_pages():
    w, p = deploy()["with"], pending()["with"]

    assert pending()["uses"] == deploy()["uses"] == "quantecon/actions/preview-cloudflare@v0"
    assert p["placeholder"] == "true" and "placeholder" not in w
    for key in ("project-name", "comment-key", "toc-file", "lectures-dir"):
        assert p[key] == w[key], key
    assert "matrix.site.key" in w["project-name"] and "matrix.site.key" in w["comment-key"]
    assert w["toc-file"] == "sites/${{ matrix.site.key }}/_toc.yml"


def test_every_site_has_a_toc_and_a_key_the_comment_and_the_project_accept():
    keys = workflow()["env"]["SITES"].split()
    project = deploy()["with"]["project-name"]

    assert keys
    for key in keys:
        assert (ROOT / "sites" / key / "_toc.yml").is_file(), key
        assert WORDS.match(key) and len(key) <= 28, key
        name = project.replace("${{ matrix.site.key }}", key)
        assert WORDS.match(name) and len(name) <= 58, name


def test_the_preview_deploys_the_html_the_build_kept_without_the_pdf():
    upload = next(s for s in jobs()["build"]["steps"] if s.get("name") == "Keep the site's HTML")
    download = named("Download the site's HTML")
    drop = named("Leave the PDF out")

    assert download["with"]["name"] == upload["with"]["name"]
    assert download["with"]["path"] == deploy()["with"]["build-dir"]
    assert steps().index(download) < steps().index(drop) < steps().index(deploy())


def test_a_site_whose_build_kept_no_html_gets_no_preview():
    first, *rest = steps()
    upload = next(s for s in jobs()["build"]["steps"] if s.get("name") == "Keep the site's HTML")

    assert first["id"] == "html"
    assert "artifacts?name=html-$KEY" in first["run"]
    assert upload["with"]["name"] == "html-${{ matrix.site.key }}"
    for step in rest:
        assert step["if"] == "${{ steps.html.outputs.found == 'true' }}", step.get("name")


def run_drop(tmp_path, files):
    for rel, size in files.items():
        path = tmp_path / "_build/html" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            f.truncate(size)
    return subprocess.run(["bash", "-eo", "pipefail", "-c", named("Leave the PDF out")["run"]],
                          cwd=tmp_path, capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})


def test_the_pdf_is_left_out_and_the_rest_is_kept(tmp_path):
    res = run_drop(tmp_path, {"index.html": 100, "_pdf/book.pdf": 68 << 20, "_notebooks/a.ipynb": 200_000})

    assert res.returncode == 0, res.stdout + res.stderr
    assert not (tmp_path / "_build/html/_pdf").exists()
    assert (tmp_path / "_build/html/_notebooks/a.ipynb").exists()
    assert "The preview holds" in res.stdout


def test_the_preview_gets_a_404_page_so_a_missing_address_is_no_home_page(tmp_path):
    res = run_drop(tmp_path, {"index.html": 100, "_pdf/book.pdf": 1000})
    page = (tmp_path / "_build/html/404.html").read_text(encoding="utf-8")

    assert res.returncode == 0, res.stdout + res.stderr
    assert page.startswith("<!DOCTYPE html>\n")
    assert "<title>Not in this preview</title>" in page
    assert page.rstrip().endswith("</html>")


def test_a_404_page_the_site_has_is_kept(tmp_path):
    (tmp_path / "_build/html").mkdir(parents=True)
    (tmp_path / "_build/html/404.html").write_text("the site's own", encoding="utf-8")
    res = run_drop(tmp_path, {"index.html": 100})

    assert res.returncode == 0, res.stdout + res.stderr
    assert (tmp_path / "_build/html/404.html").read_text(encoding="utf-8") == "the site's own"


def test_any_other_file_over_25_mib_fails_before_the_deploy(tmp_path):
    res = run_drop(tmp_path, {"index.html": 100, "_images/huge.gif": (25 << 20) + 1, "_static/ok.js": 25 << 20})

    assert res.returncode == 1
    assert "::error::" in res.stdout
    assert "_images/huge.gif" in res.stdout
    assert "ok.js" not in res.stdout
