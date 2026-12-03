"""site-build.yml runs the repository's Python tools with the build
environment's `python`. On the GPU leg's RunsOn machine only a login shell
has that `python` (the comment above "Reconstruct the series' files at its
pin"), so every step that runs one of the tools from the staging on declares
`shell: bash -l {0}`. tools/sync runs before the staging, only in the
`series` environment's container, where the default shell has it."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
BEFORE_THE_STAGING = ("tools/sync",)


def build_steps():
    workflow = yaml.safe_load((ROOT / ".github/workflows/site-build.yml").read_text(encoding="utf-8"))
    return workflow["jobs"]["build"]["steps"]


def test_every_tool_from_the_staging_on_runs_in_a_login_shell():
    tool_steps = [s for s in build_steps() if "python tools/" in s.get("run", "")]
    assert any("tools/stable-notebooks" in s["run"] for s in tool_steps)
    wrong = [s.get("name") for s in tool_steps
             if not any(t in s["run"] for t in BEFORE_THE_STAGING)
             and not str(s.get("shell", "")).startswith("bash -l")]
    assert not wrong, f"steps that run a tool without a login shell: {wrong}"
