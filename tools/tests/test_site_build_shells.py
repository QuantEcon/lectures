"""site-build.yml runs the repository's Python tools with the build
environment's `python`. On the GPU leg's RunsOn machine only a login shell
has that `python` (the comment above "Reconstruct the series' files at its
pin"), so every step that runs one of the tools from the staging on declares
`shell: bash -l {0}`. tools/sync runs before the staging, only in the
`series` environment's container, where the default shell has it."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
BEFORE_THE_STAGING = ("sync",)
# A call of one of the tools: with python or python3, with uv run, or by its
# path (each has a `uv run --script` shebang).
CALL = re.compile(r"(?:\bpython3?\s+|\buv\s+run\s+(?:--script\s+)?|(?<![\w/])\./)tools/([a-z][a-z0-9-]*)")


def build_steps():
    workflow = yaml.safe_load((ROOT / ".github/workflows/site-build.yml").read_text(encoding="utf-8"))
    return workflow["jobs"]["build"]["steps"]


def tools_called(run):
    return set(CALL.findall(run))


def test_every_tool_from_the_staging_on_runs_in_a_login_shell():
    tool_steps = [s for s in build_steps() if tools_called(s.get("run", "")) - set(BEFORE_THE_STAGING)]
    assert any("stable-notebooks" in tools_called(s["run"]) for s in tool_steps)
    wrong = [s.get("name") for s in tool_steps if not str(s.get("shell", "")).startswith("bash -l")]
    assert not wrong, f"steps that run a tool without a login shell: {wrong}"


def test_a_call_is_found_however_the_tool_is_run():
    assert tools_called("python tools/a-tool x") == {"a-tool"}
    assert tools_called("python3 tools/a-tool") == {"a-tool"}
    assert tools_called("uv run --script tools/a-tool") == {"a-tool"}
    assert tools_called("cd x && ./tools/a-tool") == {"a-tool"}
    assert tools_called('echo "tools/sync did not reconstruct it"') == set()
