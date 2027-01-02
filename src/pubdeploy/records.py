"""What a unit's deployment records say, as k8s-deploy.yml writes them: what was deployed when,
and whether the unit is held at a version it went back to.

One rule, for deploy.rollout and for a service that offers a way back. It takes GitHub's
deployments of the task `deploy:<unit>` as they come, and asks nothing itself. How a deploy
ended is in its statuses, which are another question for each: `ended` reads those.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, NamedTuple

NOT_REACHED = "inactive"  # the state k8s-deploy.yml ends the record of a deploy in whose deploy step never ran


class Deploy(NamedTuple):
    """One deploy that was asked for."""
    id: int
    commit: str
    digest: str
    at: str  # when it was recorded, as GitHub writes a time
    asked: int  # the hold it is, or holds again; 0 for one that holds nothing
    ends: int  # it ended every hold up to this one; 0 for one that ended none
    run: int = 0  # the workflow run that recorded it, and which attempt of it; 0 where the record is older than that
    attempt: int = 0
    undoes: int = 0  # the deploy of a patched image that failed, where this one put the earlier image back
    chosen: bool = False  # a hold at an image a person named by its digest
    patch: bool = False  # it gave the unit a patched image; going back to that image later does not say so again


class Records(NamedTuple):
    """A unit's deploys, newest first, and the hold that stands. The newest is what the unit runs
    only while it ended in success: what a failed one left on the server is not known."""
    deploys: list[Deploy]
    held: Deploy | None


def read(deployments: Iterable[dict[str, Any]] | None) -> Records:
    """A hold stands until a record says it ended holds up to it. A deploy that had passed the
    gate before the hold is recorded after it, and ends nothing; so all records are read, not
    the newest alone."""
    deploys = sorted((_deploy(d) for d in deployments or [] if (d.get("payload") or {}).get("commit")), reverse=True)
    last = max((d for d in deploys if d.asked), key=lambda d: d.asked, default=None)
    ended = max((d.ends for d in deploys), default=0)
    return Records(deploys, last if last and last.asked > ended else None)


def _deploy(found: dict[str, Any]) -> Deploy:
    payload = found["payload"]
    holds = payload.get("hold") is True
    return Deploy(int(found["id"]), str(payload["commit"]), str(payload.get("digest") or ""),
                  str(found.get("created_at") or ""), int(payload.get("asked") or found["id"]) if holds else 0,
                  int(payload.get("ends") or 0), int(payload.get("run") or 0), int(payload.get("attempt") or 0),
                  int(payload.get("undoes") or 0), holds and payload.get("chosen") is True, payload.get("patch") is True)


def ended(statuses: Iterable[dict[str, Any]] | None) -> str:
    """What a deploy ended in, by its statuses, or `in_progress`."""
    last: dict[str, Any] = max(statuses or [{}], key=lambda s: int(s.get("id", 0)))
    return str(last.get("state") or "in_progress")
