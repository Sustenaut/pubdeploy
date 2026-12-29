"""`pubdeploy unplug render` and `pubdeploy unplug follow`: starting an unplug experiment
through a server's deploy command, and reading how it went.

    pubdeploy unplug check FILE...
    pubdeploy unplug render FILE --unit UNIT --run ID > manifests.yaml
    pubdeploy unplug follow --unit UNIT --run ID --kubectl CMD

`render` prints what the deploy command applies: a ConfigMap with unplug.py and the
plan, and two Jobs, the timer that undoes the cut and the experiment. Their names carry
the run's id, since a Job can't be changed and the deploy key can't delete one;
Kubernetes removes them after a day. They run as the ServiceAccount `unplug`, which a
person makes once (README, "Unplugging things in staging").

`follow` prints the experiment's lines as they come, through CMD, the server's read-only
verb (`ssh ... deploy@HOST UNIT kubectl-read`), and exits as the experiment did: 0 as
expected, 1 not as expected, 2 not done.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import yaml

from . import unplug
from .config import confined

# Not the service's own image, which may be what is broken: python:3.14-slim.
IMAGE = "python@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0"
EXITS = {"as expected": 0, "not as expected": 1}


def job(plan: dict, part: str, spec: dict, restart: str) -> dict:
    labels = {unplug.RUN: plan["run"], unplug.PART: part}
    container = {
        "name": "unplug", "image": IMAGE, "command": ["python3", "-I", "-u", "/unplug/unplug.py", part],
        "resources": {"requests": {"cpu": "10m", "memory": "32Mi"}, "limits": {"memory": "128Mi"}},
        "securityContext": {"allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                            "capabilities": {"drop": ["ALL"]}},
        "volumeMounts": [{"name": "unplug", "mountPath": "/unplug", "readOnly": True}]}
    return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": f"unplug-{part}-{plan['run']}", "labels": labels},
            "spec": {"ttlSecondsAfterFinished": unplug.KEEP, **spec, "template": {"metadata": {"labels": labels}, "spec": {
                "serviceAccountName": "unplug", "automountServiceAccountToken": True, "restartPolicy": restart,
                "securityContext": {"runAsNonRoot": True, "runAsUser": 1000, "seccompProfile": {"type": "RuntimeDefault"}},
                "containers": [container],
                "volumes": [{"name": "unplug", "configMap": {"name": f"unplug-{plan['run']}"}}]}}}}


def manifests(plan: dict) -> list[dict]:
    files = {"unplug.py": Path(unplug.__file__).read_text(encoding="utf-8"),
             "plan.json": json.dumps({k: plan[k] for k in ("experiment", "run", "start")})}
    return [{"apiVersion": "v1", "kind": "ConfigMap",
             "metadata": {"name": f"unplug-{plan['run']}", "labels": {unplug.RUN: plan["run"]}}, "data": files},
            # No deadline, and as many tries as it takes: this is the way back.
            job(plan, "undo", {"backoffLimit": 1000}, "OnFailure"),
            job(plan, "run", {"backoffLimit": 0, "activeDeadlineSeconds": unplug.WHOLE - unplug.OVER}, "Never")]


def result_in(lines: list[str]) -> dict | None:
    for line in reversed(lines):
        try:
            said = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(said, dict) and said.get("event") == "result":
            return said
    return None


def reads(kubectl: str) -> Callable[[list[str]], dict]:
    def read(args: list[str]) -> dict:
        """One read through kubectl-read, or its failure in the same shape."""
        try:
            done = subprocess.run(shlex.split(kubectl), input=json.dumps(args) + "\n", capture_output=True, text=True,
                                  timeout=60, check=False)
            return json.loads(done.stdout.splitlines()[0]) if done.stdout else {"code": 1, "stdout": "", "stderr": done.stderr}
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
            return {"code": 1, "stdout": "", "stderr": str(e)}
    return read


def follow(run: str, read: Callable[[list[str]], dict], sleep: Callable[[float], Any] = time.sleep,
           now: Callable[[], float] = time.time) -> int:
    """The experiment's lines as they come. A read that fails is tried again: the
    experiment goes on without this."""
    printed, end, problem = 0, now() + unplug.WHOLE + 120, ""
    while now() < end:
        answer = read(["logs", f"job/unplug-run-{run}", "--tail=200"])
        lines = answer["stdout"].splitlines() if answer["code"] == 0 else []
        for line in lines[printed:]:
            print(line, flush=True)
        printed = max(printed, len(lines))
        problem = answer["stderr"].strip()
        if said := result_in(lines):
            return EXITS.get(said.get("outcome", ""), 2)
        sleep(10)
    print(f"pubdeploy: no result of the experiment {run} was read in time. Its timer undoes the cut. {problem}",
          file=sys.stderr)
    return 2


def load(path: Path) -> dict:
    try:
        return unplug.checked(json.loads(confined(path, "the experiment's file").read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, unplug.Wrong) as e:
        raise unplug.Wrong(f"{path}: {e}") from e


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pubdeploy unplug", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("check", help="whether experiment files can be run as they are written")
    p.add_argument("files", nargs="+", type=Path, metavar="FILE")
    p = commands.add_parser("render", help="the manifests that start an experiment")
    p.add_argument("file", type=Path, metavar="FILE")
    q = commands.add_parser("follow", help="print the experiment's lines, and exit as it did")
    q.add_argument("--kubectl", required=True, metavar="CMD", help="the server's read-only verb, which reads JSON lines")
    for each in (p, q):
        each.add_argument("--unit", required=True, help="the unit, whose name ends in -staging")
        each.add_argument("--run", required=True, metavar="ID", help="the run's id, once used and never again")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            for path in args.files:
                print(f"{path}: {load(path)['title']}")
            return 0
        unplug.need(args.unit.endswith("-staging"), f"{args.unit} is not a staging unit")
        if args.command == "follow":
            unplug.need(bool(unplug.NAME.fullmatch(args.run)), f"{args.run!r} can't be a run's id")
            return follow(args.run, reads(args.kubectl))
        print(yaml.safe_dump_all(manifests(unplug.planned(load(args.file), args.run, int(time.time()))), sort_keys=False), end="")
        return 0
    except unplug.Wrong as e:
        print(f"pubdeploy: {e}", file=sys.stderr)
        return 2
