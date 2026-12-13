"""The quantecon-lectures App's two secrets, LECTURES_APP_ID and
LECTURES_APP_PRIVATE_KEY, are in the lectures-app environment, which admits
main alone (QuantEcon/project-monorepo#82; the owner, 2026-12-03). A job can
read an environment's secrets only if it declares the environment, so a job
that uses them without it gets empty strings: this is a consistency check,
not the control (the environment's branch rule is). It checks both ways,
across every workflow: the jobs that use the secrets declare the
environment, and only the jobs that mint the App's token declare it."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
ENVIRONMENT = "lectures-app"
# secrets.LECTURES_APP_..., secrets['LECTURES_APP_...'], in any case, and
# toJSON(secrets), which passes every secret.
SECRET = re.compile(r"secrets\s*(\.\s*lectures_app_|\[\s*['\"]lectures_app_)|tojson\(\s*secrets\s*\)", re.I)


def workflows():
    root = ROOT / ".github" / "workflows"
    for path in sorted(list(root.glob("*.yml")) + list(root.glob("*.yaml"))):
        yield path.name, yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def jobs():
    for name, workflow in workflows():
        for job_name, job in (workflow.get("jobs") or {}).items():
            yield f"{name}:{job_name}", job


def environment(job):
    env = job.get("environment")
    return env.get("name") if isinstance(env, dict) else env


def test_no_workflow_hands_the_apps_secrets_to_every_job():
    wrong = [name for name, workflow in workflows()
             if SECRET.search(yaml.safe_dump({k: v for k, v in workflow.items() if k != "jobs"}))]
    assert not wrong, f"workflow-level uses of the App's secrets: {wrong}"


def test_every_job_that_uses_the_apps_secrets_declares_its_environment():
    users = {name: job for name, job in jobs() if SECRET.search(yaml.safe_dump(job))}
    assert users, "no job uses the App's secrets: the test reads nothing"
    wrong = sorted(name for name, job in users.items() if environment(job) != ENVIRONMENT)
    assert not wrong, f"jobs that use the App's secrets without the {ENVIRONMENT} environment: {wrong}"


def test_only_the_jobs_that_mint_the_apps_token_declare_its_environment():
    expressions = sorted(name for name, job in jobs() if "${{" in str(environment(job) or ""))
    assert not expressions, f"jobs whose environment is an expression, which this test cannot read: {expressions}"
    declared = sorted(name for name, job in jobs() if environment(job) == ENVIRONMENT)
    assert declared == ["drift-check.yml:refresh", "publish.yml:release", "relay.yml:deliver", "sync.yml:push-pins"]
