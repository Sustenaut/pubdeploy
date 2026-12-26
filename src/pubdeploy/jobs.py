"""The deploys a person can start, for `pubrules jobs` and for a console that offers them:
pubdeploy's jobs hook (pyproject.toml's entry points), whose shape pubrules'
jobs.py gives. It reads the deploy block and the workflows' texts alone.

- `deploy-again`: the workflow that calls k8s-deploy.yml, by hand. It deploys the commit
  main is at, which the person is shown first (`commit`, never sent).
- `deploy-live`: the release workflow, which calls k8s-deploy-release.yml with a version
  that is released already: a first deploy, a newer one, or a way back to an older one.

Each is one job per workflow, `about` the units its deploys lines name, since one run
deploys them all. A service that deploys another way has neither.
"""

from __future__ import annotations

from typing import Any

from .schema import BLOCK, DEFAULT_WORKFLOW, WORKFLOWS
from .units import CALLS, CALLS_RELEASE, DEFAULT_RELEASE_WORKFLOW, deploys, listed_units
from .versions import VERSION, upgrade, version_of

COMMON = {"words": ["deploy", "rollout", "restart", "ship"], "area": "services", "permission": "services-deploy",
          "care": "changes"}
AGAIN = {**COMMON, "id": "deploy-again", "title": "Deploy a service again",
         "help": "Builds and deploys the commit its main branch is at, as a merge does.",
         "inputs": {"commit": {"values": "main", "label": "Commit"}},
         "question": {"title": "Deploy {about} at {commit}?", "confirm": "Deploy it",
                      "lines": ["Builds this commit of {repository} and rolls it out."],
                      "note": "Nothing is deployed when main has moved on by then: you see the new commit first."}}
LIVE = {**COMMON, "id": "deploy-live", "title": "Deploy a released version",
        "help": "Deploys a version that is released already to the live service: a newer one, or an older one to "
                "go back.",
        "inputs": {"version": {"values": "releases", "label": "Version",
                               "help": "An older version takes the service back to it."}},
        "question": {"title": "Deploy {version} to {about}?", "confirm": "Deploy it",
                     "lines": ["Rolls out {version} of {repository}, and checks that it answers."],
                     "note": "When that check fails, the version before is deployed again."}}


def jobs(config: dict[str, Any], workflows: dict[str, str]) -> list[dict[str, Any]]:
    """The deploys of this repository that a person can start."""
    if BLOCK not in config:
        return []
    block = upgrade(config[BLOCK])
    if version_of(block) != VERSION:
        raise ValueError(f"the deploy block is of no version this pubdeploy reads ({VERSION})")
    out = []
    for job, path, calls in ((AGAIN, block.get("workflow", DEFAULT_WORKFLOW), CALLS),
                             (LIVE, block.get("release_workflow", DEFAULT_RELEASE_WORKFLOW), CALLS_RELEASE)):
        where = f"{WORKFLOWS}/{path}"
        if lines := deploys(workflows.get(where, ""), calls):
            out.append({**job, "workflow": where, "about": listed_units([unit for _overlay, unit in lines])})
    return out
