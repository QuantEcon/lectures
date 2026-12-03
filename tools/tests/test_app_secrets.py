"""The quantecon-lectures App's two secrets, LECTURES_APP_ID and
LECTURES_APP_PRIVATE_KEY, are in the lectures-app environment, which admits
main alone (QuantEcon/project-monorepo#82; the owner, 2026-12-03). A job can
read an environment's secrets only if it declares the environment, so every
job that uses them must, and a job that declares it holds the App's token:
this checks both ways, across every workflow."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
ENVIRONMENT = "lectures-app"
SECRET = re.compile(r"secrets\.LECTURES_APP_")


def jobs():
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for name, job in (workflow.get("jobs") or {}).items():
            yield f"{path.name}:{name}", job


def environment(job):
    env = job.get("environment")
    return env.get("name") if isinstance(env, dict) else env


def test_every_job_that_uses_the_apps_secrets_declares_its_environment():
    users = {name: job for name, job in jobs() if SECRET.search(yaml.safe_dump(job))}
    assert users, "no job uses the App's secrets: the test reads nothing"
    wrong = sorted(name for name, job in users.items() if environment(job) != ENVIRONMENT)
    assert not wrong, f"jobs that use the App's secrets without the {ENVIRONMENT} environment: {wrong}"


def test_only_the_jobs_that_mint_the_apps_token_declare_its_environment():
    declared = sorted(name for name, job in jobs() if environment(job) == ENVIRONMENT)
    assert declared == ["drift-check.yml:refresh", "publish.yml:release"]
