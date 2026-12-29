"""What an unplug experiment runs inside the cluster: it takes one thing away from a
staging service for a few minutes, watches, and gives it back.

    python3 unplug.py undo     the way back: at the plan's end time, undo the cut
    python3 unplug.py run      the experiment

The plan is plan.json, beside this file.

`pubdeploy unplug render` makes the two Jobs, which carry this file and the plan. The
file needs nothing but Python, and reaches Kubernetes with its pod's own token.

What keeps a cut from staying:

- `run` cuts nothing until `undo`'s pod is running and the plan's end time is far
  enough away for the whole experiment. An alarm ends `run` before that time, so it
  never cuts after `undo` has looked.
- `undo` goes on until it has read back that the cut is gone, whatever fails meanwhile.
- Both undo only what this run added. A deploy may have changed the rest since.

What can be cut, in a namespace whose name ends in -staging and nowhere else:

- `pod`: the Deployment's pods are deleted, once. Nothing to undo.
- `host`: one name leads nowhere (`hostAliases`): `refused` answers at once, `silent`
  never. In the Deployment itself (`where: "deployment"`, which starts its pod again),
  or in a `copy`: a Job with the pod of the running Deployment, which no Service sends
  to, so the service itself stays whole. `run` sends the copy its requests, with a
  made-up token.

Every line it prints is one JSON object. The last has `event: "result"` and an
`outcome`: `as expected` (exit 0), `not as expected` (1), or `not done` (2), when it
refused to start or stopped early, which says nothing about the service.
"""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import re
import signal
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
RUN = "pubdeploy/unplug"
PART = "pubdeploy/unplug-part"
ANSWERS = {"refused": "127.0.0.1", "silent": "192.0.2.1"}
# Seconds. From the start of a plan to its end; before the end, when `run` must be over;
# after a cut, what is kept free for giving it back; and after the start, before a cut,
# since the deploy that applied the Jobs waits for every rollout first.
WHOLE = 600
OVER = 30
MARGIN = 120
SETTLE = 30
LONGEST = 300
STEP = 5
LINES = 150
KEEP = 86400
NAME = re.compile(r"[a-z0-9]([-a-z0-9]{0,40}[a-z0-9])?")
HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")
ADDRESS = re.compile(r"https://[a-z0-9.-]+/[!-~]*")


class Wrong(ValueError):
    """An experiment that can't be run as it is written."""


class NotDone(Exception):
    """The experiment didn't start, or was stopped: no verdict on the service."""


class Unreachable(Exception):
    """No answer, or half of one."""


# --- the experiment file -----------------------------------------------------------


def need(right: bool, what: str) -> None:
    if not right:
        raise Wrong(what)


def whole(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def keys(data: Any, where: str, must: set[str], may: set[str] = frozenset()) -> dict:
    need(isinstance(data, dict), f"{where} is not an object")
    need(not must - set(data), f"{where} lacks {', '.join(sorted(must - set(data)))}")
    need(not set(data) - must - may, f"{where} has {', '.join(sorted(set(data) - must - may))}, which nothing reads")
    return data


def checked(data: Any) -> dict:
    """The experiment, or Wrong with what is wrong in it."""
    keys(data, "the experiment", {"version", "title", "unplug", "live", "staging", "expect"}, {"seconds", "requests"})
    need(data["version"] == 1, "version is not 1")
    need(isinstance(data["title"], str) and bool(data["title"].strip()), "title is empty")
    for name in ("live", "staging"):
        need(isinstance(data[name], str) and bool(ADDRESS.fullmatch(data[name])), f"{name} is not an https address")
    need(data["live"] != data["staging"], "live and staging are the same address")
    checked_cut(data["unplug"])
    # A deleted pod is gone at once: nothing lasts, and nothing is watched until it is back.
    lasts = data["unplug"]["what"] == "host"
    need(lasts == ("seconds" in data), "seconds go with a host that is cut, and only with one")
    need(not lasts or whole(data["seconds"], 10, LONGEST), f"seconds is not a whole number from 10 to {LONGEST}")
    expect = keys(data["expect"], "expect", {"back_within"}, {"restarts", "stays_ready"} if lasts else frozenset())
    need(whole(expect["back_within"], 1, MARGIN), f"expect.back_within is not a whole number from 1 to {MARGIN}")
    need(whole(expect.get("restarts", 0), 0, 100), "expect.restarts is not a whole number")
    need(isinstance(expect.get("stays_ready", True), bool), "expect.stays_ready is not true or false")
    copy = data["unplug"].get("where") == "copy"
    need(copy == ("requests" in data), "requests go with a copy, and only with one")
    if copy:
        checked_requests(data["requests"], data["seconds"])
    return data


def checked_cut(cut: Any) -> None:
    keys(cut, "unplug", {"deployment", "what"}, {"host", "answer", "where"})
    need(isinstance(cut["deployment"], str) and bool(NAME.fullmatch(cut["deployment"])), "unplug.deployment is no name")
    need(cut["what"] in ("pod", "host"), "unplug.what is neither pod nor host")
    if cut["what"] == "pod":
        need(set(cut) == {"deployment", "what"}, "a deleted pod has no host, answer or where")
        return
    keys(cut, "unplug", {"deployment", "what", "host", "answer", "where"})
    need(isinstance(cut["host"], str) and bool(HOST.fullmatch(cut["host"])), "unplug.host is no host name")
    need(cut["answer"] in ANSWERS, f"unplug.answer is none of {', '.join(ANSWERS)}")
    need(cut["where"] in ("deployment", "copy"), "unplug.where is neither deployment nor copy")


def checked_requests(asks: Any, seconds: int) -> None:
    keys(asks, "requests", {"path", "times", "every", "status", "within"}, {"says"})
    need(isinstance(asks["path"], str) and bool(re.fullmatch(r"/[!-~]*", asks["path"])), "requests.path is no path")
    # GitHub refuses sign-ins for a while after several wrong tokens, and live asks it
    # from the same server.
    need(whole(asks["times"], 1, 5), "requests.times is not a whole number from 1 to 5")
    need(whole(asks["every"], 5, 60), "requests.every is not a whole number of seconds from 5 to 60")
    need(whole(asks["within"], 1, 30), "requests.within is not a whole number of seconds from 1 to 30")
    need(asks["times"] * (asks["every"] + asks["within"]) <= seconds, "the requests don't fit in seconds")
    need(isinstance(asks["status"], list) and bool(asks["status"])
         and all(whole(s, 200, 599) for s in asks["status"]), "requests.status is not a list of statuses")
    need(isinstance(asks.get("says", ""), str), "requests.says is not text")


def planned(experiment: Any, run: str, start: int) -> dict:
    need(bool(NAME.fullmatch(run)), f"{run!r} can't be a run's id")
    return {"run": run, "start": start, "until": start + WHOLE, "experiment": checked(experiment)}


# --- reaching things ---------------------------------------------------------------


class Stay(urllib.request.HTTPRedirectHandler):
    """An answer is taken as it is: a redirect isn't followed."""

    def redirect_request(self, *_args, **_kw):
        return None


def ask(request: urllib.request.Request, timeout: float, context: ssl.SSLContext | None = None) -> tuple[int, str]:
    """The status and the text of any answer. No proxy: everything asked is this cluster's."""
    handlers = [urllib.request.ProxyHandler({}), Stay()]
    if context:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as answer:
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as inner:
            raise Unreachable(str(inner) or type(inner).__name__) from inner
    except (OSError, http.client.HTTPException) as e:
        raise Unreachable(str(getattr(e, "reason", "") or e) or type(e).__name__) from e


def fetch(url: str, timeout: float = 10, headers: dict[str, str] | None = None) -> tuple[int, str]:
    return ask(urllib.request.Request(url, headers=headers or {}), timeout)


def segment(name: str) -> str:
    """A name as one step of an address, whatever is in it."""
    return urllib.parse.quote(name, safe="")


class Cluster:
    """The Kubernetes API, for one namespace."""

    def __init__(self, server: str = "", account: Path = ACCOUNT):
        # Where Kubernetes tells every pod its API is.
        self.server = server or f"https://{os.environ['KUBERNETES_SERVICE_HOST']}:{os.environ['KUBERNETES_SERVICE_PORT']}"
        self.account = account
        self.namespace = (account / "namespace").read_text().strip()
        if not self.namespace.endswith("-staging"):
            raise NotDone(f"{self.namespace} is not a staging namespace")
        self.context = ssl.create_default_context(cafile=str(account / "ca.crt")) if self.server.startswith("https") else None

    def call(self, method: str, path: str, body: Any = None, kind: str = "application/json") -> tuple[int, dict]:
        # The token is read each time: Kubernetes changes it.
        request = urllib.request.Request(
            self.server + path.replace("NS", segment(self.namespace), 1), method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {(self.account / 'token').read_text().strip()}",
                     "Accept": "application/json", "Content-Type": kind})
        status, text = ask(request, 10, self.context)
        try:
            data = json.loads(text or "{}")
        except json.JSONDecodeError as e:
            raise Unreachable(f"{method} {path}: {status}, and no JSON") from e
        return status, data if isinstance(data, dict) else {}

    def read(self, path: str) -> dict:
        status, data = self.call("GET", path)
        if status != 200:
            raise Unreachable(f"GET {path}: {status} {data.get('message', '')}")
        return data

    def deployment(self, name: str) -> dict:
        return self.read(f"/apis/apps/v1/namespaces/NS/deployments/{segment(name)}")

    def pods(self, labels: dict[str, str]) -> list[dict]:
        chosen = "%2C".join(f"{k}%3D{v}" for k, v in labels.items()).replace("/", "%2F")
        return self.read(f"/api/v1/namespaces/NS/pods?labelSelector={chosen}").get("items") or []


class Clock:
    now = staticmethod(time.time)
    sleep = staticmethod(time.sleep)


class Log:
    """One JSON line per event. `kubectl logs --tail` through the deploy key gives 200 at
    most, so what repeats is left out once there are many."""

    def __init__(self, clock: Any, out: Callable[[str], Any] | None = None):
        self.clock, self.count, self.last = clock, 0, {}
        self.out = out or (lambda line: print(line, flush=True))

    def say(self, event: str, **facts: Any) -> None:
        at = dt.datetime.fromtimestamp(self.clock.now(), dt.timezone.utc).strftime("%H:%M:%SZ")
        self.count += 1
        self.out(json.dumps({"at": at, "event": event, **facts}))

    def change(self, event: str, **facts: Any) -> None:
        if self.last.get(event) != facts and self.count < LINES:
            self.last[event] = facts
            self.say(event, **facts)


# --- the cut, and the way back -------------------------------------------------------


def alias(cut: dict) -> list[dict]:
    return [{"ip": ANSWERS[cut["answer"]], "hostnames": [cut["host"]]}]


def copy_name(plan: dict) -> str:
    return f"unplug-copy-{plan['run']}"


def without(cut: dict, there: list[dict]) -> list[dict]:
    """The Deployment's hostAliases without this run's name. A deploy may have put its own
    beside it, since Kubernetes merges the list by address."""
    ours, out = alias(cut)[0], []
    for entry in there:
        if entry.get("ip") == ours["ip"] and cut["host"] in (entry.get("hostnames") or []):
            names = [name for name in entry["hostnames"] if name != cut["host"]]
            if names:
                out.append({**entry, "hostnames": names})
        else:
            out.append(entry)
    return out


def aliases(cluster: Cluster, name: str) -> list[dict]:
    """A Deployment's hostAliases; none for a Deployment that isn't there any more."""
    path = f"/apis/apps/v1/namespaces/NS/deployments/{segment(name)}"
    status, data = cluster.call("GET", path)
    if status == 404:
        return []
    if status != 200:
        raise Unreachable(f"GET {path}: {status} {data.get('message', '')}")
    return data["spec"]["template"]["spec"].get("hostAliases") or []


def still_cut(cluster: Cluster, plan: dict) -> str:
    """"" once nothing of this run's cut is left, "ours" while it is, "another's" when all
    that is left was written by somebody else."""
    cut = plan["experiment"]["unplug"]
    if cut["what"] == "pod":
        return ""
    if cut["where"] == "copy":
        path = f"/apis/batch/v1/namespaces/NS/jobs/{segment(copy_name(plan))}"
        status, data = cluster.call("GET", path)
        if status not in (200, 404):
            raise Unreachable(f"GET {path}: {status} {data.get('message', '')}")
        return "ours" if status == 200 else ""
    there = aliases(cluster, cut["deployment"])
    if without(cut, there) != there:
        return "ours"
    return "another's" if there else ""


def undo_once(cluster: Cluster, plan: dict) -> None:
    cut = plan["experiment"]["unplug"]
    if cut["where"] == "copy":
        status, data = cluster.call("DELETE", f"/apis/batch/v1/namespaces/NS/jobs/{segment(copy_name(plan))}",
                                    {"kind": "DeleteOptions", "apiVersion": "v1", "propagationPolicy": "Background"})
    else:
        field, there = "/spec/template/spec/hostAliases", aliases(cluster, cut["deployment"])
        kept = without(cut, there)
        change = {"op": "replace", "path": field, "value": kept} if kept else {"op": "remove", "path": field}
        status, data = cluster.call("PATCH", f"/apis/apps/v1/namespaces/NS/deployments/{segment(cut['deployment'])}",
                                    [{"op": "test", "path": field, "value": there}, change],
                                    "application/json-patch+json")
    if status >= 300 and status != 404:
        raise Unreachable(f"undo: {status} {data.get('message', '')}")


def give_back(cluster: Cluster, plan: dict, log: Log, clock: Any, until: float | None = None) -> str:
    """Undo, again and again until it has read back that the cut is gone: "gone", or
    "another's", which it leaves. Only with `until` does it give up: "still cut"."""
    while True:
        try:
            left = still_cut(cluster, plan)
            if left != "ours":
                if left:
                    log.say("LEFT AS IT IS", why="hostAliases holds what this experiment didn't write: a person must look")
                return left or "gone"
            undo_once(cluster, plan)
            continue_at = 1
        except Unreachable as e:
            log.change("undo failed, trying again", why=str(e)[:200])
            continue_at = STEP
        if until is not None and clock.now() >= until:
            return "still cut"
        clock.sleep(continue_at)


def undo(cluster: Cluster, plan: dict, log: Log, clock: Any = Clock) -> int:
    log.say("waiting", until=plan["until"])
    while (left := plan["until"] - clock.now()) > 0:
        clock.sleep(min(left, 60))
    log.say("undone", result=give_back(cluster, plan, log, clock))
    return 0


def patched(cluster: Cluster, plan: dict) -> None:
    """The cut, in the Deployment itself, on exactly the version that was read."""
    cut = plan["experiment"]["unplug"]
    for _ in range(5):
        now = cluster.deployment(cut["deployment"])
        if now["spec"]["template"]["spec"].get("hostAliases"):
            raise NotDone(f"{cut['deployment']} has hostAliases already")
        status, data = cluster.call(
            "PATCH", f"/apis/apps/v1/namespaces/NS/deployments/{segment(cut['deployment'])}",
            [{"op": "test", "path": "/metadata/resourceVersion", "value": now["metadata"]["resourceVersion"]},
             {"op": "add", "path": "/spec/template/spec/hostAliases", "value": alias(cut)}],
            "application/json-patch+json")
        if status == 200:
            return
        if status not in (409, 422):
            break
    raise NotDone(f"the cut was refused: {status} {data.get('message', '')}")


def copied(cluster: Cluster, plan: dict) -> None:
    """The running Deployment's pod as a Job, with the cut and without its labels."""
    cut = plan["experiment"]["unplug"]
    spec = cluster.deployment(cut["deployment"])["spec"]["template"]["spec"]
    if spec.get("hostAliases"):
        raise NotDone(f"{cut['deployment']} has hostAliases already")
    labels = {RUN: plan["run"], PART: "copy"}
    job = {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": copy_name(plan), "labels": labels},
           "spec": {"backoffLimit": 0, "activeDeadlineSeconds": WHOLE, "ttlSecondsAfterFinished": KEEP,
                    "template": {"metadata": {"labels": labels},
                                 "spec": {**spec, "restartPolicy": "Never", "hostAliases": alias(cut)}}}}
    status, data = cluster.call("POST", "/apis/batch/v1/namespaces/NS/jobs", job)
    if status >= 300:
        raise NotDone(f"the copy was refused: {status} {data.get('message', '')}")


# --- the experiment ----------------------------------------------------------------


def rolled_out(deployment: dict) -> bool:
    want, status = deployment["spec"].get("replicas", 1), deployment.get("status", {})
    return (status.get("observedGeneration", 0) >= deployment["metadata"].get("generation", 0)
            and want == status.get("replicas", 0) == status.get("updatedReplicas", 0) == status.get("readyReplicas", 0))


def finished(job: dict) -> bool:
    return any(c.get("type") in ("Complete", "Failed") and c.get("status") == "True"
               for c in job.get("status", {}).get("conditions") or [])


def ready(pod: dict) -> bool:
    return any(c.get("type") == "Ready" and c.get("status") == "True" for c in pod.get("status", {}).get("conditions") or [])


class Experiment:
    def __init__(self, cluster: Cluster, plan: dict, log: Log, clock: Any = Clock,
                 fetch: Callable[..., tuple[int, str]] = fetch):
        self.cluster, self.plan, self.log, self.clock, self.fetch = cluster, plan, log, clock, fetch
        self.what = plan["experiment"]
        self.cut = self.what["unplug"]
        self.expect = self.what["expect"]
        self.findings: list[str] = []
        self.before: set[str] = set()

    def healthy(self, which: str) -> bool:
        try:
            status, _ = self.fetch(self.what[which])
        except Unreachable as e:
            status = str(e)
        self.log.change(which, status=status)
        return status == 200

    def own_pods(self) -> list[dict]:
        chosen = self.cluster.deployment(self.cut["deployment"])["spec"]["selector"]["matchLabels"]
        return self.cluster.pods(chosen)

    def safe(self) -> None:
        """Whether it may cut now, or NotDone with why it may not. The timer and the time
        left come last, right before the cut."""
        others = {job["metadata"]["labels"][RUN]
                  for job in self.cluster.read(f"/apis/batch/v1/namespaces/NS/jobs?labelSelector={RUN.replace('/', '%2F')}")
                  .get("items") or [] if not finished(job)} - {self.plan["run"]}
        if others:
            raise NotDone(f"another experiment isn't over: {', '.join(sorted(others))}")
        for which in ("live", "staging"):
            if not self.healthy(which):
                raise NotDone(f"{which} isn't healthy")
        if not rolled_out(self.cluster.deployment(self.cut["deployment"])):
            raise NotDone(f"{self.cut['deployment']} isn't fully running")
        self.before = {pod["metadata"]["uid"] for pod in self.own_pods()}
        if not any(pod.get("status", {}).get("phase") == "Running" and not pod["metadata"].get("deletionTimestamp")
                   for pod in self.cluster.pods({RUN: self.plan["run"], PART: "undo"})):
            raise NotDone("the timer that undoes the cut isn't running")
        after = max(MARGIN, self.expect["back_within"] + 2 * OVER)
        if self.clock.now() + self.what.get("seconds", 0) + after > self.plan["until"]:
            raise NotDone("too little time is left before the timer")

    def unplug(self) -> None:
        if self.cut["what"] == "pod":
            for pod in self.own_pods():
                name = pod["metadata"]["name"]
                status, data = self.cluster.call("DELETE", f"/api/v1/namespaces/NS/pods/{segment(name)}")
                if status >= 300 and status != 404:
                    raise NotDone(f"deleting {name} was refused: {status} {data.get('message', '')}")
        elif self.cut["where"] == "copy":
            copied(self.cluster, self.plan)
        else:
            patched(self.cluster, self.plan)

    def cut_pods(self) -> list[dict]:
        """The pods that have the cut, or came after a deleted one."""
        if self.cut.get("where") == "copy":
            return self.cluster.pods({RUN: self.plan["run"], PART: "copy"})
        return [p for p in self.own_pods()
                if p["metadata"]["uid"] not in self.before and not p["metadata"].get("deletionTimestamp")]

    def watch(self) -> None:
        """Until the cut's seconds are over: live, staging, and the pods with the cut."""
        end = self.clock.now() + self.what["seconds"]
        was_ready, lost, restarts, asked, due = False, False, 0, 0, 0.0
        asks = self.what.get("requests")
        while self.clock.now() < end:
            if not self.healthy("live"):
                raise NotDone("live isn't healthy, so the experiment was stopped")
            self.healthy("staging")
            pods = self.cut_pods()
            now_ready = bool(pods) and all(ready(p) for p in pods)
            lost, was_ready = lost or (was_ready and not now_ready), was_ready or now_ready
            restarts = max([restarts, *(c.get("restartCount", 0) for p in pods
                                        for c in p.get("status", {}).get("containerStatuses") or [])])
            self.log.change("pods", ready=now_ready, restarts=restarts)
            if asks and was_ready and pods and asked < asks["times"] and self.clock.now() >= due:
                self.request(pods[0], asks)
                asked, due = asked + 1, self.clock.now() + asks["every"]
            self.clock.sleep(STEP)
        self.judge(was_ready, lost, restarts, asked)

    def judge(self, was_ready: bool, lost: bool, restarts: int, asked: int) -> None:
        if self.expect.get("stays_ready", True) and (lost or not was_ready):
            self.findings.append("the pod stopped being ready" if was_ready else "the pod never became ready")
        if restarts > self.expect.get("restarts", 0):
            self.findings.append(f"the pod restarted {restarts} times")
        want = self.what.get("requests", {}).get("times", 0)
        if asked < want:
            self.findings.append(f"only {asked} of {want} requests could be sent")

    def request(self, pod: dict, asks: dict) -> None:
        port = next(p["containerPort"] for c in pod["spec"]["containers"] for p in c.get("ports") or [])
        began = self.clock.now()
        try:
            # A pod answers plain HTTP inside the cluster, and the token sent is made up.
            address = f"http://{pod['status']['podIP']}:{port}{asks['path']}"  # NOSONAR
            status, text = self.fetch(address, asks["within"] + 5,
                                      {"Authorization": "Bearer made-up-by-an-unplug-experiment"})
        except Unreachable as e:
            status, text = None, str(e)
        took = round(self.clock.now() - began, 1)
        self.log.say("request", status=status, seconds=took, said=text[:200])
        if status not in asks["status"]:
            self.findings.append(f"a request got {status or 'no answer'}, not {' or '.join(map(str, asks['status']))}")
        elif asks.get("says", "") not in text:
            self.findings.append(f"an answer didn't say {asks['says']!r}")
        if took > asks["within"]:
            self.findings.append(f"a request took {took} seconds, more than {asks['within']}")

    def back(self) -> None:
        """Wait until staging is as it was, and hold the time against what was expected."""
        began, limit = self.clock.now(), self.plan["until"] - 2 * OVER
        while True:
            try:
                whole_again = rolled_out(self.cluster.deployment(self.cut["deployment"]))
                if self.cut["what"] == "pod":
                    # The Deployment's own count can be a moment behind a deleted pod.
                    whole_again = whole_again and any(ready(p) for p in self.cut_pods())
            except Unreachable:
                whole_again = False
            if whole_again and self.healthy("staging"):
                break
            if self.clock.now() >= limit:
                self.findings.append("staging wasn't back when the time was over: deploy it again")
                return
            self.clock.sleep(1)
        took = round(self.clock.now() - began)
        self.log.say("back", seconds=took)
        if took > self.expect["back_within"]:
            self.findings.append(f"staging took {took} seconds to be back, more than {self.expect['back_within']}")

    def carry_out(self) -> None:
        self.log.say("cutting", **self.cut)
        try:
            self.unplug()
            if self.cut["what"] != "pod":
                self.watch()
        finally:
            left = give_back(self.cluster, self.plan, self.log, self.clock,
                             min(self.clock.now() + 60, self.plan["until"] - OVER))
            self.log.say("given back", result=left)
            if left == "still cut":
                self.findings.append("the cut couldn't be undone here, so it stays until the timer's time")
            elif left != "gone":
                self.findings.append("somebody else wrote hostAliases meanwhile")
            self.back()

    def run(self) -> int:
        self.log.say("experiment", run=self.plan["run"], title=self.what["title"])
        try:
            self.clock.sleep(max(0, self.plan["start"] + SETTLE - self.clock.now()))
            self.safe()
            self.carry_out()
        except (NotDone, Unreachable) as e:
            self.log.say("result", outcome="not done", why=str(e), findings=self.findings)
            return 2
        self.log.say("result", outcome="not as expected" if self.findings else "as expected", findings=self.findings)
        return 1 if self.findings else 0


def main(argv: list[str], clock: Any = Clock, server: str = "", account: Path = ACCOUNT,
         plan_file: Path = Path(__file__).with_name("plan.json")) -> int:
    if argv not in (["undo"], ["run"]):
        print("usage: unplug.py undo|run", file=sys.stderr)
        return 2
    log = Log(clock)
    try:
        given = json.loads(plan_file.read_text())
        plan = planned(given["experiment"], given["run"], given["start"])
        cluster = Cluster(server, account)
    except (Wrong, NotDone) as e:
        log.say("result", outcome="not done", why=str(e), findings=[])
        return 2
    if argv[0] == "undo":
        return undo(cluster, plan, log, clock)

    def over(*_args: Any) -> None:
        raise NotDone("it was ended from outside, or its time was over")

    left = int(plan["until"] - OVER - clock.now())
    if left <= 0:
        log.say("result", outcome="not done", why="it started too late", findings=[])
        return 2
    signal.signal(signal.SIGTERM, over)
    signal.signal(signal.SIGALRM, over)
    signal.alarm(left)
    return Experiment(cluster, plan, log, clock).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
