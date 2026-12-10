""".github/workflows/shadow.yml (QuantEcon/project-monorepo#80): a shadow build,
dispatched by a person or by shadow-detect.yml, with the least it needs.

The workflow is read as YAML and checked: its trigger, its permissions job by
job, where the Cloudflare secrets are, that nothing reaches the App, a
release path or a series, that the sites it offers are the ones shadowed,
that no input is written into a script, that its build is called as
publish.yml calls it but for its purpose, which gives it a concurrency group
publish.yml's call never takes (site-build's group is evaluated for every
caller and event), and that its PDF step is site-build's. Then its scripts
are run as they stand in the file: the refusal off main, the comparison's
treatment of site-compare's exit status (with a stand-in for uv), the report
job's line for each outcome, and its finding of the standing issue, which
skips the comment when the series has none yet."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
# preview-cloudflare's rule for dispatch-alias, and Cloudflare's for a Pages
# project's name.
WORDS = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def read(name):
    # PyYAML reads the key `on` as True.
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def workflow():
    return read("shadow.yml")


def jobs():
    return workflow()["jobs"]


def step(job, name):
    return next(s for s in jobs()[job]["steps"] if s.get("name") == name)


def shadowed():
    return workflow()["env"]["SHADOWED"].split()


# --------------------------------------------------------------------------- #
# Trigger, permissions, secrets                                                #
# --------------------------------------------------------------------------- #
def test_it_runs_only_when_a_person_dispatches_it():
    on = workflow()[True]
    assert list(on) == ["workflow_dispatch"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["site"]["type"] == "choice" and inputs["site"]["required"] is True
    assert inputs["tag"]["type"] == "string" and inputs["tag"]["required"] is False
    assert inputs["run"]["type"] == "string" and inputs["run"]["required"] is False
    assert sorted(inputs) == ["run", "site", "tag"]
    assert workflow()["run-name"] == ("shadow ${{ inputs.site }} ${{ inputs.tag || 'newest' }}"
                                      "${{ inputs.run && format(' build {0}', inputs.run) || '' }}")


def test_no_workflow_runs_on_pull_request_target():
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        on = yaml.safe_load(path.read_text(encoding="utf-8")).get(True) or {}
        assert "pull_request_target" not in (on if isinstance(on, (dict, list)) else [on]), path.name


def test_no_permissions_at_the_top_and_each_jobs_exact_set():
    assert workflow()["permissions"] == {}
    assert {name: job.get("permissions") for name, job in jobs().items()} == {
        "release": {"contents": "read"},
        "build": {"contents": "read", "packages": "read", "actions": "read", "pull-requests": "write"},
        "stage": {"actions": "read"},
        "compare": {"contents": "read", "actions": "read"},
        "report": {"contents": "read", "issues": "write"},
    }


def test_the_build_is_called_as_publish_yml_calls_it_and_gets_no_secret():
    """As publish.yml calls it, but for its purpose, which names its
    concurrency group (below)."""
    ours, theirs = jobs()["build"], read("publish.yml")["jobs"]["build"]

    assert ours["uses"] == theirs["uses"] == "./.github/workflows/site-build.yml"
    assert ours["permissions"] == theirs["permissions"]
    assert theirs["with"] == {"sites": "${{ inputs.site }}"}
    assert ours["with"] == {**theirs["with"], "purpose": "shadow"}
    assert workflow()[True]["workflow_dispatch"]["inputs"]["site"]["required"] is True
    assert ours["needs"] == "release"
    assert "secrets" not in ours


def test_the_cloudflare_secrets_are_in_the_stage_jobs_deploy_step_alone():
    text = (WORKFLOWS / "shadow.yml").read_text(encoding="utf-8")
    assert "secrets: inherit" not in text and "toJSON(secrets)" not in text.replace(" ", "")
    holders = []
    for name, job in jobs().items():
        assert "secrets." not in yaml.safe_dump({k: v for k, v in job.items() if k != "steps"}), name
        for s in job.get("steps") or []:
            if "secrets." in yaml.safe_dump(s):
                holders.append((name, s.get("id")))
    assert holders == [("stage", "deploy")]
    deploy = step("stage", "Stage the site")
    assert deploy["with"]["cloudflare-api-token"] == "${{ secrets.CLOUDFLARE_PAGES_TOKEN }}"
    assert deploy["with"]["cloudflare-account-id"] == "${{ secrets.CLOUDFLARE_QE_ACCOUNT_ID }}"
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"CLOUDFLARE_PAGES_TOKEN", "CLOUDFLARE_QE_ACCOUNT_ID"}


def test_nothing_reaches_the_app_a_release_path_or_a_series():
    text = (WORKFLOWS / "shadow.yml").read_text(encoding="utf-8")
    body = yaml.safe_dump(jobs())
    for word in ("lectures-app", "LECTURES_APP", "create-github-app-token", "publish.yml", "publish-gh-pages",
                 "gh release create", "gh release upload", "git push", "workflow run", "GH_PAT", "PERSONAL"):
        assert word not in body, word
    assert all("environment" not in job for job in jobs().values())
    # Every checkout leaves no credential behind.
    for job in jobs().values():
        for s in job.get("steps") or []:
            if str(s.get("uses", "")).startswith("actions/checkout@"):
                assert s["with"]["persist-credentials"] is False
    assert "contents: write" not in text


def test_every_action_is_one_this_repository_already_uses_at_the_same_ref():
    used = set()
    for path in WORKFLOWS.glob("*.yml"):
        if path.name == "shadow.yml":
            continue
        used |= set(re.findall(r"uses:\s*(\S+@\S+)", path.read_text(encoding="utf-8")))
    ours = {s["uses"] for job in jobs().values() for s in job.get("steps") or [] if "uses" in s}
    assert ours <= used, ours - used


# --------------------------------------------------------------------------- #
# The sites                                                                    #
# --------------------------------------------------------------------------- #
def test_the_sites_offered_are_the_ones_shadowed_and_the_series_that_can_be():
    """The choices, SHADOWED, and the series of sync/manifest.yml that are
    neither consumers nor marked `cutover:` are the same five: a series that
    cuts over must leave both lists."""
    manifest = yaml.safe_load((ROOT / "sync" / "manifest.yml").read_text(encoding="utf-8"))
    can_be = {key for key, stanza in manifest["series"].items()
              if stanza.get("class") != "consumer" and "cutover" not in stanza}
    choices = workflow()[True]["workflow_dispatch"]["inputs"]["site"]["options"]

    assert sorted(choices) == sorted(shadowed()) == sorted(can_be)
    assert len(choices) == len(set(choices))
    assert "dp" not in choices


def test_each_shadowed_site_has_a_preview_project_name_and_a_folder():
    project = step("stage", "Stage the site")["with"]["project-name"]
    preview = next(s for s in read("site-build.yml")["jobs"]["preview"]["steps"] if s.get("id") == "preview")
    assert project.replace("inputs.site", "matrix.site.key") == preview["with"]["project-name"]
    for key in shadowed():
        assert (ROOT / "sites" / key / "site.yml").is_file(), key
        name = project.replace("${{ inputs.site }}", key)
        assert WORDS.match(name) and len(name) <= 58, name


def test_one_shadow_per_site_at_a_time_never_cancelled():
    assert workflow()["concurrency"] == {"group": "shadow-${{ inputs.site }}", "cancel-in-progress": False}


# --------------------------------------------------------------------------- #
# Inputs never written into a script                                           #
# --------------------------------------------------------------------------- #
def test_no_expression_is_written_into_a_script():
    """Inputs, outputs and every other value reach a script through `env:`,
    never by `${{ }}` in its text, where a value could become code."""
    for name, job in jobs().items():
        for s in job.get("steps") or []:
            assert "${{" not in s.get("run", ""), (name, s.get("name"))


def test_the_tag_goes_only_to_tools_shadow_through_the_environment():
    text = (WORKFLOWS / "shadow.yml").read_text(encoding="utf-8")
    uses = [line.strip() for line in text.splitlines() if "inputs.tag" in line]
    assert uses == ["run-name: shadow ${{ inputs.site }} ${{ inputs.tag || 'newest' }}"
                    "${{ inputs.run && format(' build {0}', inputs.run) || '' }}",
                    "TAG: ${{ inputs.tag }}"]
    read_step = step("release", "Read the release, or refuse it")
    assert read_step["env"]["TAG"] == "${{ inputs.tag }}"
    assert '--tag="$TAG"' in read_step["run"] and "tools/shadow release" in read_step["run"]
    # Later jobs take the tag the release job checked, never the input.
    for job in ("compare", "report"):
        assert "inputs.tag" not in yaml.safe_dump(jobs()[job])


def test_the_run_goes_only_to_tools_shadow_through_the_environment():
    text = (WORKFLOWS / "shadow.yml").read_text(encoding="utf-8")
    assert [line.strip() for line in text.splitlines() if "inputs.run" in line][1:] == ["RUN: ${{ inputs.run }}"]
    read_step = step("release", "Read the release, or refuse it")
    assert read_step["env"]["RUN"] == "${{ inputs.run }}" and '--run="$RUN"' in read_step["run"]


def test_the_series_build_is_downloaded_only_when_named_and_checked_before_use():
    download = step("compare", "Download the series' build")
    unpack = step("compare", "Verify and unpack the series' build")
    steps = jobs()["compare"]["steps"]

    for s in (download, unpack):
        assert s["if"] == "${{ needs.release.outputs.build-artifact != '' }}"
    assert download["env"]["ARTIFACT"] == "${{ needs.release.outputs.build-artifact }}"
    assert download["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert 'gh api "repos/$REPOSITORY/actions/artifacts/$ARTIFACT/zip"' in download["run"]
    assert unpack["env"]["DIGEST"] == "${{ needs.release.outputs.build-digest }}"
    assert 'tools/shadow extract-build --digest="$DIGEST"' in unpack["run"]
    assert steps.index(download) < steps.index(unpack) < steps.index(step("compare", "Compare the site with the series"))
    outputs = jobs()["release"]["outputs"]
    assert outputs["build-artifact"] == "${{ steps.release.outputs.build_artifact }}"
    assert outputs["build-digest"] == "${{ steps.release.outputs.build_digest }}"
    assert outputs["build-lag"] == "${{ steps.lag.outputs.build_lag }}"


def test_the_release_job_refuses_before_it_builds():
    names = [s.get("name") for s in jobs()["release"]["steps"]]
    assert names[0] == "Refuse a run off main"
    assert jobs()["build"]["needs"] == "release"


@pytest.mark.parametrize("ref, rc", [("refs/heads/main", 0), ("refs/heads/shadow-by-hand", 1),
                                     ("refs/tags/v1", 1), ("refs/heads/main-x", 1)])
def test_a_run_off_main_is_refused(tmp_path, ref, rc):
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", step("release", "Refuse a run off main")["run"]],
                         cwd=tmp_path, capture_output=True, text=True, env={**os.environ, "GITHUB_REF": ref})
    assert res.returncode == rc, res.stdout + res.stderr


# --------------------------------------------------------------------------- #
# Staging                                                                      #
# --------------------------------------------------------------------------- #
def test_the_pdf_step_is_site_builds():
    preview = next(s for s in read("site-build.yml")["jobs"]["preview"]["steps"] if s.get("name") == "Leave the PDF out")
    assert step("stage", "Leave the PDF out")["run"] == preview["run"]


def test_the_stage_deploys_to_the_dispatch_alias_and_checks_it_did():
    deploy = step("stage", "Stage the site")
    check = step("stage", "Check the site was staged")
    alias = deploy["with"]["dispatch-alias"]

    assert deploy["uses"] == "quantecon/actions/preview-cloudflare@v0"
    assert alias == "dispatch-shadow"   # the address the READMEs and the summary name
    assert alias.startswith("dispatch-") and WORDS.match(alias) and len(alias) <= 28
    assert deploy["with"]["lectures-dir"] == "" and deploy["with"]["build-dir"] == "_build/html"
    assert check["env"]["DEPLOYED"] == "${{ steps.deploy.outputs.deployed }}"
    assert '[ "$DEPLOYED" != true ]' in check["run"] and "exit 1" in check["run"]
    steps = jobs()["stage"]["steps"]
    assert not any(str(s.get("uses", "")).startswith("actions/checkout@") for s in steps)
    assert steps.index(step("stage", "Leave the PDF out")) < steps.index(deploy) < steps.index(check)


def test_staging_and_the_comparison_follow_a_good_build_and_not_each_other():
    stage, compare = jobs()["stage"], jobs()["compare"]
    assert stage["if"] == "${{ !cancelled() && needs.build.result == 'success' }}"
    assert compare["needs"] == ["release", "build", "stage"]
    assert "!cancelled()" in compare["if"] and "needs.build.result == 'success'" in compare["if"]
    assert "needs.stage" not in compare["if"]


# --------------------------------------------------------------------------- #
# The comparison                                                               #
# --------------------------------------------------------------------------- #
def run_compare(tmp_path, rc, gpu="false", site_list=False, build="", rcs=None, no_report=False):
    """The compare step's script, with a uv that records each call's
    arguments and exits ``rc`` (or, call by call, each of ``rcs``) in
    site-compare's and tools/shadow merge's place."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log, count = tmp_path / "uv-calls", tmp_path / "uv-count"
    codes = list(rcs or [rc, rc, 0])
    # As site-compare does, it writes report.json in --out (unless NO_REPORT).
    (bin_dir / "uv").write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"n = int(open({str(count)!r}).read()) if os.path.exists({str(count)!r}) else 0\n"
        f"open({str(count)!r}, 'w').write(str(n + 1))\n"
        f"open({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[3] == 'tools/site-compare' and not os.environ.get('NO_REPORT'):\n"
        "    out = sys.argv[sys.argv.index('--out') + 1]\n"
        "    os.makedirs(out, exist_ok=True)\n"
        "    open(os.path.join(out, 'report.json'), 'w').write('{}')\n"
        f"sys.exit({codes!r}[n] if n < {len(codes)} else 0)\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    if site_list:
        (work / "sites" / "programming").mkdir(parents=True)
        (work / "sites" / "programming" / "compare-expected.yml").write_text("[]\n")
    out = tmp_path / "github-output"
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path),
           "GITHUB_OUTPUT": str(out), "SITE": "programming", "LAG": "numpy,pandas", "BUILD_LAG": "",
           "GPU": gpu, "BUILD_ARTIFACT": build, **({"NO_REPORT": "1"} if no_report else {})}
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", step("compare", "Compare the site with the series")["run"]],
                         cwd=work, capture_output=True, text=True, env=env)
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return res, calls, out.read_text() if out.exists() else ""


@pytest.mark.parametrize("rc", [0, 1])
def test_no_defect_or_defects_are_a_result_and_the_job_goes_on(tmp_path, rc):
    res, calls, out = run_compare(tmp_path, rc)
    assert res.returncode == 0, res.stdout + res.stderr
    assert out == f"rc={rc}\n" and len(calls) == 1


@pytest.mark.parametrize("rc", [2, 3, 127])
def test_a_comparison_that_failed_fails_the_job(tmp_path, rc):
    res, _, out = run_compare(tmp_path, rc)
    assert res.returncode != 0
    assert f"rc={rc}" in out
    assert "::error::" in res.stdout


def test_the_comparison_takes_the_lists_the_lag_and_gpu(tmp_path):
    _, calls, _ = run_compare(tmp_path, 0, gpu="true", site_list=True)
    (args,) = calls
    assert args[:6] == ["run", "--script", "tools/site-compare", str(tmp_path / "release-html"),
                        str(tmp_path / "candidate"), "--site"]
    assert "--gpu" in args
    assert args.count("--expected") == 2
    assert "sites/compare-expected.yml" in args and "sites/programming/compare-expected.yml" in args
    assert "--lag=numpy,pandas" in args
    assert args[-2:] == ["--out", str(tmp_path / "shadow-programming")]


def test_a_site_with_no_list_of_its_own_and_no_gpu(tmp_path):
    _, (args,), _ = run_compare(tmp_path, 0, gpu="false", site_list=False)
    assert "--gpu" not in args
    assert args.count("--expected") == 1


@pytest.mark.parametrize("rc", [0, 1])
def test_given_a_build_the_pages_and_the_release_are_compared_then_merged(tmp_path, rc):
    res, calls, out = run_compare(tmp_path, rc, build="15343964745")
    shadow = str(tmp_path / "shadow-programming")

    assert res.returncode == 0, res.stdout + res.stderr
    assert [c[2] for c in calls] == ["tools/site-compare", "tools/site-compare", "tools/shadow"]
    assert calls[0][3] == str(tmp_path / "build-html") and "--lag=" in calls[0]
    assert calls[0][-2:] == ["--out", f"{shadow}/build"]
    assert calls[1][3] == str(tmp_path / "release-html") and "--lag=numpy,pandas" in calls[1]
    assert calls[1][-2:] == ["--out", f"{shadow}/release"]
    assert calls[2] == ["run", "--script", "tools/shadow", "merge", f"--build={shadow}/build/report.json",
                        f"--release={shadow}/release/report.json", f"--out={shadow}"]


@pytest.mark.parametrize("rcs", [[3], [0, 2]])
def test_given_a_build_either_comparison_failing_fails_the_job_unmerged(tmp_path, rcs):
    res, calls, out = run_compare(tmp_path, 0, build="15343964745", rcs=rcs)
    assert res.returncode != 0
    assert all(c[2] == "tools/site-compare" for c in calls) and len(calls) == len(rcs)
    assert f"rc={rcs[-1]}" in out


def test_the_report_is_kept_for_90_days_after_a_comparison():
    keep = step("compare", "Keep the report")
    assert keep["uses"] == "actions/upload-artifact@v4"
    assert keep["with"]["name"] == "shadow-${{ needs.release.outputs.site }}"
    assert keep["with"]["retention-days"] == 90
    assert keep["with"]["path"] == "${{ runner.temp }}/shadow-${{ needs.release.outputs.site }}/"
    assert keep["with"]["if-no-files-found"] == "error"
    # The steps that write into that folder, each before it.
    steps = jobs()["compare"]["steps"]
    for name in ("Compare the site with the series", "Write the environment delta", "Write the run's summary"):
        assert steps.index(step("compare", name)) < steps.index(keep)
    assert '--write-meta="$out/shadow-meta.json"' in step("compare", "Write the run's summary")["run"]
    assert "if" not in keep  # after a comparison only: a failed one stops the job before it


def test_the_environment_delta_never_blocks():
    run = step("compare", "Write the environment delta")["run"]
    assert run.lstrip().startswith('out=') and "if ! uv run --script tools/shadow env" in run
    assert "::warning::" in run and "exit" not in run


# --------------------------------------------------------------------------- #
# The result                                                                   #
# --------------------------------------------------------------------------- #
def run_result(tmp_path, **env):
    summary = tmp_path / "summary.md"
    base = {"SITE": "programming", "TAG": "publish-2026oct12", "RELEASE": "success", "BUILD": "success",
            "STAGE": "success", "DEPLOYED": "true", "COMPARE": "success", "HTML": "true", "RC": "1"}
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", step("report", "Say how the run ended")["run"]],
                         cwd=tmp_path, capture_output=True, text=True,
                         env={**os.environ, **base, **env, "GITHUB_STEP_SUMMARY": str(summary)})
    assert res.returncode == 0, res.stdout + res.stderr
    return summary.read_text() if summary.exists() else ""


def test_the_result_runs_after_every_job_whatever_happened():
    result = jobs()["report"]
    assert result["if"] == "${{ always() }}"
    assert result["needs"] == ["release", "build", "stage", "compare"]


def test_a_comparison_writes_no_result_line(tmp_path):
    assert run_result(tmp_path) == ""


@pytest.mark.parametrize("env, line", [
    ({"RELEASE": "failure", "TAG": "", "BUILD": "skipped", "STAGE": "skipped", "COMPARE": "skipped", "HTML": "",
      "RC": ""}, "Not shadowed: the release job refused the run"),
    ({"BUILD": "failure", "STAGE": "skipped", "COMPARE": "skipped", "HTML": "", "RC": ""}, "The build failed (failure)"),
    ({"BUILD": "cancelled", "STAGE": "skipped", "COMPARE": "skipped", "HTML": "", "RC": ""}, "The build failed (cancelled)"),
    ({"STAGE": "failure", "DEPLOYED": ""}, "Staging failed (failure)"),
    ({"DEPLOYED": ""}, "Not staged: the build kept no HTML."),
    ({"COMPARE": "failure", "RC": "3"}, "The comparison failed (failure, tools/site-compare exit 3)"),
    ({"COMPARE": "failure", "RC": ""}, "The comparison failed (failure)"),
    ({"COMPARE": "failure", "HTML": "false", "RC": ""}, "No HTML was kept by the build"),
])
def test_each_other_outcome_gets_its_line(tmp_path, env, line):
    summary = run_result(tmp_path, **env)
    assert line in summary
    assert summary.startswith("### The shadow of `programming`")
    assert ("at `publish-2026oct12`" in summary) == bool(env.get("TAG", "publish-2026oct12"))


def test_a_failed_staging_and_a_failed_comparison_both_show(tmp_path):
    summary = run_result(tmp_path, STAGE="failure", COMPARE="failure", RC="2")
    assert "Staging failed" in summary and "tools/site-compare exit 2" in summary


# --------------------------------------------------------------------------- #
# The archives are checked before they are read (review, #149)                #
# --------------------------------------------------------------------------- #
UNPACK = {
    "Verify and unpack the release": (
        'uv run --script tools/shadow extract --checksum="$RUNNER_TEMP/release/$CHECKSUM" '
        '"$RUNNER_TEMP/release/$TARBALL" "$RUNNER_TEMP/release-html"',
        {"TARBALL": "a-html-t.tar.gz", "CHECKSUM": "a-html-checksum.txt"},
        ["run", "--script", "tools/shadow", "extract", "--checksum={t}/release/a-html-checksum.txt",
         "{t}/release/a-html-t.tar.gz", "{t}/release-html"]),
    "Verify and unpack the series' build": (
        'uv run --script tools/shadow extract-build --digest="$DIGEST" "$RUNNER_TEMP/build.zip" '
        '"$RUNNER_TEMP/build-html"',
        {"DIGEST": "sha256:" + "ab" * 32},
        ["run", "--script", "tools/shadow", "extract-build", "--digest=sha256:" + "ab" * 32, "{t}/build.zip",
         "{t}/build-html"]),
}


@pytest.mark.parametrize("name", sorted(UNPACK))
def test_each_archive_is_verified_and_unpacked_by_tools_shadow(name):
    s = step("compare", name)
    assert s["run"] == UNPACK[name][0]
    assert "continue-on-error" not in s
    steps = jobs()["compare"]["steps"]
    assert steps.index(s) < steps.index(step("compare", "Compare the site with the series"))


@pytest.mark.parametrize("name", sorted(UNPACK))
@pytest.mark.parametrize("rc", [0, 1, 2])
def test_the_unpack_step_runs_the_tool_and_fails_with_it(tmp_path, name, rc):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv-args"
    (bin_dir / "uv").write_text(f"#!{sys.executable}\nimport json, sys\nopen({str(log)!r}, 'w').write("
                                f"json.dumps(sys.argv[1:]))\nsys.exit({rc})\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    _, env, expected = UNPACK[name]
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", step("compare", name)["run"]], cwd=tmp_path,
                         capture_output=True, text=True,
                         env={**os.environ, **env, "RUNNER_TEMP": str(tmp_path),
                              "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
    assert json.loads(log.read_text()) == [a.format(t=tmp_path) for a in expected]
    assert res.returncode == rc


def test_the_comparison_reads_the_folders_the_unpacking_wrote():
    run = step("compare", "Compare the site with the series")["run"]
    assert 'compare "$RUNNER_TEMP/build-html" "$BUILD_LAG"' in run
    assert run.count('compare "$RUNNER_TEMP/release-html" "$LAG"') == 2
    assert '"$RUNNER_TEMP/candidate"' in run
    download = step("compare", "Download the site's HTML")
    assert download["with"]["path"] == "${{ runner.temp }}/candidate"


@pytest.mark.parametrize("rcs, worst", [([1, 0, 0], 1), ([0, 1, 0], 1), ([0, 0, 0], 0), ([1, 1, 0], 1)])
def test_given_a_build_the_worse_status_is_kept(tmp_path, rcs, worst):
    res, calls, out = run_compare(tmp_path, 0, build="15343964745", rcs=rcs)
    assert res.returncode == 0, res.stdout + res.stderr
    assert out == f"rc={worst}\n" and len(calls) == 3


@pytest.mark.parametrize("rc, build", [(0, ""), (1, ""), (1, "15343964745")])
def test_a_comparison_that_wrote_no_report_is_no_result(tmp_path, rc, build):
    res, calls, out = run_compare(tmp_path, rc, build=build, no_report=True, rcs=[rc, rc, 0])
    assert res.returncode == 3
    assert out == "rc=3\n" and len(calls) == 1
    assert "wrote no report.json" in res.stdout and "defects against" not in res.stdout


# --------------------------------------------------------------------------- #
# site-build's concurrency group, for every caller and event (#80, PR 2)       #
# --------------------------------------------------------------------------- #
# The group before site-build's `purpose` input: every existing caller keeps
# the group it had, and only a shadow's call takes a new one.
GROUP_BEFORE = "site-build-${{ github.ref }}${{ inputs.sites && format('-publish-{0}', inputs.sites) || '' }}"
TOKEN = re.compile(r"\s*(?:('(?:[^']|'')*')|(&&|\|\||==|!=|[!(),.])|([A-Za-z_][A-Za-z0-9_-]*)|(\d+))")


def evaluate(expression, context):
    """A GitHub Actions expression, the part of the language a concurrency
    group uses: strings, property paths, format(), !, ==, !=, && and ||,
    with GitHub's truthiness ('' , 0, null and false are false; && and ||
    return an operand)."""
    tokens, pos = [], 0
    expression = expression.strip()
    while pos < len(expression):
        m = TOKEN.match(expression, pos)
        assert m and m.end() > pos, f"cannot read {expression[pos:]!r}"
        tokens.append(m.group(1) or m.group(2) or m.group(3) or m.group(4))
        pos = m.end()
    tokens.append(None)
    at = [0]

    def peek():
        return tokens[at[0]]

    def take(expected=None):
        tok = tokens[at[0]]
        assert expected is None or tok == expected, (tok, expected)
        at[0] += 1
        return tok

    def either():
        value = both()
        while peek() == "||":
            take()
            right = both()
            value = value if value not in ("", 0, None, False) else right
        return value

    def both():
        value = negation()
        while peek() == "&&":
            take()
            right = negation()
            value = right if value not in ("", 0, None, False) else value
        return value

    def negation():
        if peek() == "!":
            take()
            return negation() in ("", 0, None, False)
        left = primary()
        if peek() in ("==", "!="):
            op, right = take(), primary()
            return (left == right) == (op == "==")
        return left

    def primary():
        tok = take()
        if tok == "(":
            value = either()
            take(")")
            return value
        if tok.startswith("'"):
            return tok[1:-1].replace("''", "'")
        if tok.isdigit():
            return int(tok)
        if tok in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[tok]
        if peek() == "(":
            take("(")
            args = [either()]
            while peek() == ",":
                take()
                args.append(either())
            take(")")
            assert tok == "format", tok
            return re.sub(r"\{(\d+)\}", lambda m: "" if args[int(m.group(1)) + 1] is None
                          else str(args[int(m.group(1)) + 1]), args[0])
        value = context.get(tok)
        while peek() == ".":
            take()
            name = take()
            value = value.get(name) if isinstance(value, dict) else None
        return value

    value = either()
    assert peek() is None, tokens[at[0]:]
    return value


def render(template, context):
    """A string with ${{ }} expressions in it, as the runner renders it."""
    def one(m):
        value = evaluate(m.group(1), context)
        return "" if value is None else str(value).lower() if isinstance(value, bool) else str(value)
    return re.sub(r"\$\{\{(.*?)\}\}", one, template)


def site_build_group(inputs, ref="refs/heads/main", event="push", template=None):
    template = template or read("site-build.yml")["concurrency"]["group"]
    return render(template, {"github": {"ref": ref, "event_name": event}, "inputs": inputs})


def called_inputs(caller_with, site):
    """The inputs site-build's jobs see for a call: the caller's `with`, its
    site rendered, over site-build's declared defaults."""
    declared = read("site-build.yml")[True]["workflow_call"]["inputs"]
    inputs = {name: spec["default"] for name, spec in declared.items() if "default" in spec}
    inputs.update({k: render(str(v), {"inputs": {"site": site}}) for k, v in caller_with.items()})
    return inputs


def site_build_callers():
    found = {}
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            if job.get("uses") == "./.github/workflows/site-build.yml":
                found[f"{path.name}:{name}"] = job
    return found


def test_the_evaluator_reads_expressions_as_github_does():
    ctx = {"inputs": {"a": "x", "e": ""}, "github": {"event_name": "push"}}
    assert evaluate("inputs.a && 'y' || 'z'", ctx) == "y"
    assert evaluate("inputs.e && 'y' || 'z'", ctx) == "z"
    assert evaluate("inputs.missing.deeper || 'z'", ctx) == "z"
    assert evaluate("format('-{0}-{1}', inputs.a, 'b')", ctx) == "-x-b"
    assert evaluate("github.event_name == 'pull_request'", ctx) is False
    assert evaluate("!cancelled", {"cancelled": False}) is True
    assert render("g-${{ inputs.a }}${{ inputs.e || 'n' }}", ctx) == "g-xn"


def test_site_builds_callers_are_publish_and_shadow():
    assert sorted(site_build_callers()) == ["publish.yml:build", "shadow.yml:build"]


@pytest.mark.parametrize("event, ref", [("push", "refs/heads/main"), ("pull_request", "refs/pull/151/merge"),
                                        ("schedule", "refs/heads/main"), ("workflow_dispatch", "refs/heads/main"),
                                        ("workflow_dispatch", "refs/heads/a-branch")])
def test_a_build_site_build_starts_itself_keeps_its_group(event, ref):
    """A push, a pull request, the schedule and a manual run have no inputs
    (site-build's workflow_dispatch declares none), so their groups are the
    ones they had: one per branch or pull request."""
    assert site_build_group({}, ref, event) == site_build_group({}, ref, event, GROUP_BEFORE) == f"site-build-{ref}"
    assert read("site-build.yml")["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    assert "inputs" not in (read("site-build.yml")[True]["workflow_dispatch"] or {})


def test_every_caller_but_the_shadow_keeps_its_group_and_the_shadow_has_its_own():
    """publish.yml's call passes no purpose and takes the default, so its
    group is the one it had (site-build-refs/heads/main-publish-dp); the
    shadow's call takes site-build-refs/heads/main-shadow-<site>, so neither
    cancels the other while it waits, even for a site both offer."""
    callers = site_build_callers()
    publish_sites = read("publish.yml")[True]["workflow_dispatch"]["inputs"]["site"]["options"]
    for name, job in callers.items():
        workflow_name = name.split(":")[0]
        for site in read(workflow_name)[True]["workflow_dispatch"]["inputs"]["site"]["options"]:
            inputs = called_inputs(job["with"], site)
            group = site_build_group(inputs, event="workflow_dispatch")
            if name == "shadow.yml:build":
                assert group == f"site-build-refs/heads/main-shadow-{site}"
                assert group != site_build_group(inputs, event="workflow_dispatch", template=GROUP_BEFORE)
            else:
                assert "purpose" not in job["with"], name
                assert group == site_build_group(inputs, event="workflow_dispatch", template=GROUP_BEFORE)
                assert group == f"site-build-refs/heads/main-publish-{site}"
    assert site_build_group(called_inputs(callers["publish.yml:build"]["with"], "dp")) == \
        "site-build-refs/heads/main-publish-dp"
    # Were a shadowed site offered by publish.yml too, the two calls' groups differ.
    for site in shadowed():
        groups = {site_build_group(called_inputs(callers[c]["with"], site)) for c in callers}
        assert len(groups) == 2 and site_build_group({}) not in groups, site
    assert set(publish_sites) <= set(read("site-build.yml")["env"]["SITES"].split())


def test_the_purpose_input_is_optional_and_defaults_to_publish():
    inputs = read("site-build.yml")[True]["workflow_call"]["inputs"]
    assert inputs["purpose"] == {"description": inputs["purpose"]["description"], "type": "string",
                                 "required": False, "default": "publish"}
    assert inputs["sites"]["required"] is True


# --------------------------------------------------------------------------- #
# The report: the standing issue (#80, PR 2)                                  #
# --------------------------------------------------------------------------- #
GATE = "${{ steps.issue.outputs.number != '' && needs.release.result == 'success' }}"


def issues_map():
    return dict(pair.split("=", 1) for pair in workflow()["env"]["ISSUES"].split())


def test_each_shadowed_site_has_an_entry_in_issues_empty_or_a_number():
    entries = issues_map()
    assert sorted(entries) == sorted(shadowed())
    assert len(workflow()["env"]["ISSUES"].split()) == len(entries)
    for site, number in entries.items():
        assert number == "" or re.fullmatch(r"[1-9][0-9]{0,9}", number), (site, number)


def run_find_issue(tmp_path, issues, site="programming"):
    summary, out = tmp_path / "summary.md", tmp_path / "out"
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", step("report", "Find the series' standing issue")["run"]],
                         cwd=tmp_path, capture_output=True, text=True,
                         env={**os.environ, "ISSUES": issues, "SITE": site, "GITHUB_STEP_SUMMARY": str(summary),
                              "GITHUB_OUTPUT": str(out)})
    return res, out.read_text() if out.exists() else "", summary.read_text() if summary.exists() else ""


@pytest.mark.parametrize("issues", ["programming= intro= intermediate= advanced= jax=", "intro=171", ""])
def test_a_site_with_no_issue_number_is_skipped_and_nothing_fails(tmp_path, issues):
    res, out, summary = run_find_issue(tmp_path, issues)
    assert res.returncode == 0, res.stdout + res.stderr
    assert out == "number=\n"
    assert "No standing issue for `programming` yet (shadow.yml's ISSUES), so no comment." in summary


# The five standing issues, created on 2026-12-10 on the owner's go
# (QuantEcon/lectures#170 to #174, labelled `shadow`).
STANDING = {"programming": "170", "intro": "171", "intermediate": "172", "advanced": "173", "jax": "174"}


def test_the_map_as_it_stands_gives_each_site_its_standing_issue(tmp_path):
    assert issues_map() == STANDING
    for site in shadowed():
        (tmp_path / site).mkdir()
        res, out, summary = run_find_issue(tmp_path / site, workflow()["env"]["ISSUES"], site)
        assert res.returncode == 0 and out == f"number={STANDING[site]}\n" and summary == "", site


def test_a_site_with_a_number_gets_it(tmp_path):
    res, out, summary = run_find_issue(tmp_path, "programming=170 intro=171", "intro")
    assert res.returncode == 0 and out == "number=171\n" and summary == ""


@pytest.mark.parametrize("number", ["0", "01", "12a", "#170", "1;id", "12345678901"])
def test_a_number_that_is_none_fails_the_job(tmp_path, number):
    res, out, _ = run_find_issue(tmp_path, f"programming={number}")
    assert res.returncode == 1 and "::error::" in res.stdout and out == ""


def test_the_comment_needs_a_number_and_a_release_the_release_job_read():
    steps = jobs()["report"]["steps"]
    names = [s.get("name") for s in steps]
    assert names == ["Say how the run ended", "Find the series' standing issue", "Checkout", "Install uv",
                     "Comment on the standing issue when the classification changed"]
    for s in steps[2:]:
        assert s["if"] == GATE, s.get("name")
    assert "if" not in steps[0] and "if" not in steps[1]
    assert steps[2]["with"]["persist-credentials"] is False
    holders = [s.get("name") for s in steps if "GH_TOKEN" in (s.get("env") or {})]
    assert holders == ["Comment on the standing issue when the classification changed"]


def test_the_comment_step_hands_tools_shadow_state_the_run_s_outcome():
    s = step("report", "Comment on the standing issue when the classification changed")
    assert s["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "ISSUE": "${{ steps.issue.outputs.number }}",
        "META": "${{ needs.release.outputs.meta }}",
        "BUILD": "${{ needs.build.result }}",
        "COMPARE": "${{ needs.compare.result }}",
        "STATE": "${{ needs.compare.outputs.state }}",
        "STAGED": "${{ needs.stage.outputs.deployed }}",
        "DEPLOY_URL": "${{ needs.stage.outputs.deploy-url }}",
        "DEPLOYMENT_URL": "${{ needs.stage.outputs.deployment-url }}",
    }
    assert jobs()["compare"]["outputs"]["state"] == "${{ steps.summary.outputs.state }}"
    assert step("compare", "Write the run's summary")["id"] == "summary"


def test_the_comment_step_runs_the_tool_with_files_and_post(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv-args"
    (bin_dir / "uv").write_text(f"#!{sys.executable}\nimport json, sys\nopen({str(log)!r}, 'w').write("
                                "json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    state = '{"counts":{"defect":1},"defects":["a.html · text"],"digest":"d","n":1}'
    env = {"ISSUE": "170", "META": '{"format":1}', "BUILD": "success", "COMPARE": "success", "STATE": state,
           "STAGED": "true", "DEPLOY_URL": "https://d", "DEPLOYMENT_URL": "https://e", "RUNNER_TEMP": str(tmp_path),
           "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md")}
    s = step("report", "Comment on the standing issue when the classification changed")
    res = subprocess.run(["bash", "-eo", "pipefail", "-c", s["run"]], cwd=tmp_path, capture_output=True, text=True,
                         env={**os.environ, **env, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
    assert res.returncode == 0, res.stderr
    assert json.loads(log.read_text()) == [
        "run", "--script", "tools/shadow", "state", f"--meta={tmp_path}/shadow-meta.json", "--issue=170",
        "--build=success", "--compare=success", f"--state={tmp_path}/shadow-state.json", "--staged=true",
        "--deploy-url=https://d", "--deployment-url=https://e", f"--summary={tmp_path}/summary.md", "--post"]
    assert (tmp_path / "shadow-state.json").read_text(encoding="utf-8") == state
    assert json.loads((tmp_path / "shadow-meta.json").read_text()) == {"format": 1}
