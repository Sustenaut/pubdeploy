"""`pubdeploy patch deploy`: each unit gets the patched image of the version it runs, and a
report says what did not go well or has to wait. k8s-patch.yml's last job runs it.

It starts the caller's own deploy workflow (k8s-deploy.yml's `commit`, `digest` and `patch`),
one version after the other, since a run that waits for another is cancelled by a third, and
waits for each to end. What came of it is read from the deploy records, never from the run
alone: a green run may have kept what was there.

The report is patch-report/1, {"format", "lines": [{"unit", "commit", "state", "text", "url"}]},
empty when all is well. `state` is `failed`, or `waits` for what a person should know and
nothing is broken. It names a version by its commit, and a unit by its name.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from integrations.calls import IntegrationError

from . import records
from .config import confined

FORMAT = "patch-report/1"
PAUSE = dt.timedelta(days=7)  # after a patched image of a version failed, as k8s-deploy.yml's gate has it
LATE = dt.timedelta(days=7)  # a fix that waits for the base longer than this is named
GOING_ON = ("in_progress", "queued", "pending")
EVERY = 30  # seconds between two looks at a run
LOOKS = 180  # 90 minutes: the engine's deploy waits up to 45 for what is open


class Night(NamedTuple):
    """Where it runs, and how it asks."""
    gh: Callable[..., Any]
    repo: str
    record: str
    branch: str
    workflow: str
    after: str | None  # nobody goes back to before this commit
    now: dt.datetime
    sleep: Callable[[float], None]
    say: Callable[[str], None]


def on(lines: str, variables: dict[str, str]) -> list[str]:
    """The units of the `deploys` lines whose variable is on, or that have none."""
    parts = [line.split() for line in lines.splitlines() if len(line.split()) > 1]
    return [p[1] for p in parts if len(p) < 3 or variables.get(p[2]) == "on"]


def looked(folder: Path) -> dict[str, dict[str, Any]]:
    """What the `patch` jobs found, by commit: {"commit", "digest", "left"}."""
    found = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(confined(folder, "what was found").rglob("*.json"))]
    return {one["commit"]: one for one in found}


def since(gh: Callable[..., Any], repo: str, old: str, new: str) -> bool:
    """Whether `new` is `old`, or comes after it."""
    return gh("GET", f"repos/{repo}/compare/{old}...{new}?per_page=1", None)["status"] in ("ahead", "identical")


def units(night: Night, names: list[str], versions: list[dict[str, Any]], found: dict[str, dict[str, Any]],
          keep: Callable[[list[dict[str, str]]], Any]) -> list[dict[str, str]]:
    """Deploys what is due, and the report's lines. `keep` gets those so far before the first
    deploy and after each, for a job that is ended meanwhile."""
    lines: list[dict[str, str]] = []
    runs = {unit: v for v in versions for unit in v["units"].split()}
    due: dict[str, list[str]] = {}

    def line(unit: str, commit: str, state: str, text: str, url: str = "") -> None:
        lines.append({"unit": unit, "commit": commit, "state": state, "text": text, "url": url})

    for unit in names:
        if unit not in runs:
            state, text = _left_out(night, unit)
            if state:
                line(unit, "", state, text)
            continue
        commit = runs[unit]["commit"]
        if commit not in found:
            line(unit, commit, "failed", "its image could not be looked at or built again")
            continue
        for day, late in _late(found[commit]["left"], night.now):
            line(unit, commit, "waits", f"a fix for {', '.join(late)} waits since {day} for the image it is built on")
        said = _read(night, unit)
        newest = _newest(night, said)
        if newest is None or newest.commit != commit or newest.digest == found[commit]["digest"]:
            continue
        until = _paused(said, commit, night.now)
        if until:
            line(unit, commit, "waits", f"a patched image failed, and none is tried before {until}")
        elif said.held and said.held.chosen:
            line(unit, commit, "waits", "it is held at an image a person chose, and a patched one is ready")
        else:
            due.setdefault(commit, []).append(unit)
    keep(lines)
    for commit, some in due.items():
        digest = found[commit]["digest"]
        ended, url = _deploy(night, commit, digest)
        for unit in some:
            said = _read(night, unit)
            newest = _newest(night, said)
            until = _paused(said, commit, night.now)
            if newest and newest.commit == commit and newest.digest == digest and _ended(night, newest) == "success":
                night.say(f"{unit} runs the patched image {digest} of {commit}")
            elif newest and newest.commit != commit:
                night.say(f"{unit} was deployed meanwhile: it runs {newest.commit}")
            elif until and newest and _ended(night, newest) == "success":
                line(unit, commit, "failed", f"the patched image failed, and the earlier one runs again; none is tried before {until}", url)
            elif newest and _ended(night, newest) not in ("success", *GOING_ON):
                line(unit, commit, "failed", "the patched image failed and the earlier one could not be put back: look at what it runs", url)
            else:
                line(unit, commit, "failed", f"the patched image was not deployed: {ended}", url)
        keep(lines)
    return lines


def _left_out(night: Night, unit: str) -> tuple[str, str]:
    """Why `plan` took no version as the one the unit runs, where that is for a person to know."""
    newest = _newest(night, _read(night, unit))
    if newest is None:
        return "", ""  # it runs nothing
    ended = _ended(night, newest)
    if ended in GOING_ON:
        night.say(f"{unit} is being deployed: it is looked at the next night")
        return "", ""
    if ended != "success":
        return "failed", f"what it runs is not known since its last deploy ended in {ended}, so it is not patched"
    if not newest.digest:
        return "waits", "its last deploy has no image on record, so it is not patched before the next one"
    if not since(night.gh, night.repo, newest.commit, night.branch):
        return "waits", f"it runs {newest.commit}, which is not on {night.branch}, so it is not patched"
    if night.after and not since(night.gh, night.repo, night.after, newest.commit):
        return "waits", f"it runs {newest.commit}, which is from before go_back's {night.after}, so it is not patched"
    night.say(f"{unit} was deployed since the versions were listed: it is looked at the next night")
    return "", ""


def _read(night: Night, unit: str) -> records.Records:
    return records.read(night.gh("GET", f"repos/{night.repo}/deployments?environment={night.record}&task=deploy:{unit}&per_page=100", None))


def _ended(night: Night, deploy: records.Deploy) -> str:
    return records.ended(night.gh("GET", f"repos/{night.repo}/deployments/{deploy.id}/statuses?per_page=100", None))


def _newest(night: Night, said: records.Records) -> records.Deploy | None:
    """The newest deploy that reached the server."""
    return next((d for d in said.deploys if _ended(night, d) != records.NOT_REACHED), None)


def _paused(said: records.Records, commit: str, now: dt.datetime) -> str:
    """The first day after the pause a failed patch of the version brought, or nothing. The day
    it ends on may still be too early for a run at the same hour."""
    ends = max((dt.datetime.fromisoformat(d.at) + PAUSE for d in said.deploys if d.undoes and d.commit == commit), default=now)
    return (ends.date() + dt.timedelta(days=1)).isoformat() if ends > now else ""


def _late(left: dict[str, str], now: dt.datetime) -> list[tuple[str, list[str]]]:
    """The packages whose fix waits too long, by the day it was announced."""
    days: dict[str, list[str]] = {}
    for name, day in sorted(left.items()):
        if re.fullmatch(r"\d{4}-\d\d-\d\d", day) and dt.date.fromisoformat(day) < (now - LATE).date():
            days.setdefault(day, []).append(name)
    return sorted(days.items())


def _deploy(night: Night, commit: str, digest: str) -> tuple[str, str]:
    """Starts the deploy and waits for its end: what it ended in, and its address."""
    try:
        run = night.gh("POST", f"repos/{night.repo}/actions/workflows/{night.workflow}/dispatches", {
            "ref": night.branch, "return_run_details": True,
            "inputs": {"commit": commit, "digest": digest, "patch": "true"}})
    except IntegrationError as e:
        return f"GitHub did not start {night.workflow} ({e})", ""
    url = str(run["html_url"])
    night.say(f"{commit} gets its patched image: {url}")
    for _ in range(LOOKS):
        night.sleep(EVERY)
        try:
            now = night.gh("GET", f"repos/{night.repo}/actions/runs/{run['workflow_run_id']}", None)
        except IntegrationError as e:
            night.say(f"the run could not be read, and is asked for again: {e}")
            continue
        if now["status"] == "completed":
            return f"its run ended in {now['conclusion']}", url
    return f"its run had not ended after {LOOKS * EVERY // 60} minutes", url


def report(lines: list[dict[str, str]]) -> str:
    return json.dumps({"format": FORMAT, "lines": lines}, indent=1) + "\n"
