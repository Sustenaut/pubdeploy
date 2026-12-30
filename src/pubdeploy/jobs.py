"""The deploys a person can start, for `pubrules jobs` and for a console that offers them:
pubdeploy's jobs hook (pyproject.toml's entry points), whose shape pubrules'
jobs.py gives. It reads the deploy block and the workflows' texts alone.

- `deploy-again`: the workflow that calls k8s-deploy.yml, by hand. It deploys the commit
  main is at, which the person is shown first (`commit`, never sent).
- `go-back` and `deploy-main`: the same workflow, where it passes on `commit` and `end_hold`.
  The first deploys a commit that ran before and holds the units there; the second deploys
  main again and ends that. Neither is declared without the other's input, or a service could be
  held with nothing here to end it. Which commits ran is in the deployments (records.py).
- `deploy-live`: the release workflow, which calls k8s-deploy-release.yml with a version
  that is released already: a first deploy, a newer one, or a way back to an older one.

Each is one job per workflow, `about` the units its deploys lines name, since one run
deploys them all. A service that deploys another way has neither.
"""

from __future__ import annotations

from typing import Any

import yaml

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
BACK = {**COMMON, "id": "go-back", "title": "Go back to an earlier version",
        "words": [*COMMON["words"], "rollback", "revert", "undo", "restore"],
        "help": "Deploys a version that ran before, from the image that is kept, and holds it there.",
        "beside": True,  # the workflow writes its hold before it waits for its turn
        "inputs": {"commit": {"values": "ran", "label": "Version", "help": "The versions that ran here, newest first."}},
        "question": {"title": "Take {about} back to {commit}?", "confirm": "Go back",
                     "lines": ["Rolls out {commit} of {repository} again. Nothing is built.",
                               "Merges are not deployed from then on, until someone deploys main again."],
                     "note": "The data and the settings kept outside the repository stay. What the repository itself "
                             "says of the deploy goes back with the version."}}
ON = {**COMMON, "id": "deploy-main", "title": "Deploy main again",
      "words": [*COMMON["words"], "hold", "held", "resume"],
      "help": "Deploys the commit the main branch is at, and ends the hold after going back.",
      "inputs": {"commit": {"values": "main", "label": "Commit"},
                 "end_hold": {"values": "yes", "label": "End the hold"}},
      "question": {"title": "Deploy {about} at {commit}, and end the hold?", "confirm": "Deploy main",
                   "lines": ["Builds this commit of {repository} and rolls it out.",
                             "Merges are deployed again from then on."],
                   "note": "Nothing is deployed when main has moved on by then: you see the new commit first."}}
LIVE = {**COMMON, "id": "deploy-live", "title": "Deploy a released version",
        "help": "Deploys a version that is released already to the live service: a newer one, or an older one to "
                "go back.",
        "inputs": {"version": {"values": "releases", "label": "Version",
                               "help": "An older version takes the service back to it."}},
        "question": {"title": "Deploy {version} to {about}?", "confirm": "Deploy it",
                     "lines": ["Rolls out {version} of {repository}, and checks that it answers."],
                     "note": "When that check fails, the version before is deployed again."}}


def goes_back(text: str) -> bool:
    """Whether the workflow takes a version to go back to and the end of the hold, started by
    hand, and hands both to k8s-deploy.yml."""
    try:
        read = yaml.safe_load(text)
        started = (read.get(True) or read.get("on"))["workflow_dispatch"]["inputs"]  # YAML 1.1 reads `on` as true
        types = [started[name].get("type", "string") for name in ("commit", "end_hold")]
        given = [job.get("with") or {} for job in read["jobs"].values() if CALLS.search(str(job.get("uses")))]
    except (yaml.YAMLError, AttributeError, KeyError, TypeError):
        return False
    return types == ["string", "boolean"] and bool(given) and all({"commit", "end-hold"} <= set(w) for w in given)


def jobs(config: dict[str, Any], workflows: dict[str, str]) -> list[dict[str, Any]]:
    """The deploys of this repository that a person can start."""
    if BLOCK not in config:
        return []
    block = upgrade(config[BLOCK])
    if version_of(block) != VERSION:
        raise ValueError(f"the deploy block is of no version this pubdeploy reads ({VERSION})")
    out = []
    for path, calls in ((block.get("workflow", DEFAULT_WORKFLOW), CALLS),
                        (block.get("release_workflow", DEFAULT_RELEASE_WORKFLOW), CALLS_RELEASE)):
        where = f"{WORKFLOWS}/{path}"
        text = workflows.get(where, "")
        if lines := deploys(text, calls):
            own = [LIVE] if calls is CALLS_RELEASE else [AGAIN, BACK, ON] if goes_back(text) else [AGAIN]
            out += [{**job, "workflow": where, "about": listed_units([unit for _overlay, unit in lines])} for job in own]
    return out
