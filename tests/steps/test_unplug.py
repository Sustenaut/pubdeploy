"""Steps for `pubdeploy unplug`: unplug.py's two programs against a stand-in for the
Kubernetes API over HTTP on 127.0.0.1, and a clock that only the programs move."""

from __future__ import annotations

import copy
import json
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from pubdeploy import unplug, unplug_jobs

scenarios("unplug.feature")

LIVE, STAGING = "https://live.test/healthz", "https://staging.test/healthz"
START = 1_800_000_000
COPY = "unplug-copy-77-1"


def running(name, image="shop:1"):
    return {"metadata": {"name": name, "generation": 1, "resourceVersion": "1"},
            "spec": {"replicas": 1, "selector": {"matchLabels": {"app": f"shop-{name}"}},
                     "template": {"metadata": {"labels": {"app": f"shop-{name}"}},
                                  "spec": {"containers": [{"name": name, "image": image, "ports": [{"containerPort": 8080}]}]}}}}


def condition(kind, true):
    return {"type": kind, "status": "True" if true else "False"}


class World:
    """The namespace, the clock, and the two public addresses."""

    def __init__(self, tmp_path):
        self.t, self.start, self.slow = float(START), START, 5
        self.namespace, self.tmp = "shop-staging", tmp_path
        self.deployments = {name: running(name) for name in ("app", "ingest")}
        self.pods, self.jobs = {}, {}
        self.faults, self.writes, self.lines, self.copies = [], [], [], []
        self.requests, self.answer, self.cuts = [], None, []
        self.timer, self.unwell, self.changes, self.rolling = True, {}, 0, False
        self.behaviour, self.seen, self.quota = "", 0, False
        self.lock = threading.RLock()
        for name in self.deployments:
            self.new_pod(name, born=self.t - 1000)

    # the clock, as unplug.py's Clock
    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds

    def new_pod(self, name, born=None, labels=None):
        self.seen += 1
        uid = f"pod-{self.seen}"
        self.pods[uid] = {"owner": name, "born": self.t if born is None else born,
                          "labels": labels or {"app": f"shop-{name}"}, "gone": None,
                          "cut": self.cut_of(name) is not None}

    def cut_of(self, name):
        if name == COPY:
            return self.jobs.get(COPY)
        return self.deployments[name]["spec"]["template"]["spec"].get("hostAliases")

    def pod_ready(self, pod):
        if pod["cut"] and self.behaviour == "never is ready":
            return False
        if pod["cut"] and self.behaviour == "stops being ready" and self.t > pod["born"] + 30:
            return False
        if pod["cut"] and self.behaviour == "stops being ready for a while" and 30 < self.t - pod["born"] < 42:
            return False
        return self.t >= pod["born"] + self.slow

    def pod_shown(self, uid, pod):
        restarts = 2 if pod["cut"] and self.behaviour == "restarts 2 times" and self.t > pod["born"] + 30 else 0
        shown = {"metadata": {"name": uid, "uid": uid, "labels": pod["labels"]},
                 "spec": {"containers": [{"name": "c", "ports": [{"containerPort": 8080}]}]},
                 "status": {"phase": "Running", "podIP": "10.0.0.9", "conditions": [condition("Initialized", True), condition("Ready", self.pod_ready(pod))],
                            "containerStatuses": [{"restartCount": restarts}]}}
        if pod["gone"] is not None:
            shown["metadata"]["deletionTimestamp"] = "now"
        return shown

    def deployment_shown(self, name):
        shown = copy.deepcopy(self.deployments[name])
        ready = sum(self.pod_ready(p) for p in self.pods.values() if p["owner"] == name and p["gone"] is None)
        generation = shown["metadata"]["generation"]
        shown["status"] = {"observedGeneration": generation - self.rolling, "replicas": 1, "updatedReplicas": 1,
                           "readyReplicas": ready}
        return shown

    def replace(self, name):
        for pod in self.pods.values():
            if pod["owner"] == name and pod["gone"] is None:
                pod["gone"] = self.t + 10
        self.new_pod(name)

    def patch(self, name, ops):
        held = self.deployments[name]
        for op in ops:
            *way, last = op["path"].strip("/").split("/")
            at = held
            for step in way:
                at = at[step]
            if op["op"] == "test" and at.get(last) != op["value"]:
                return 422, {"message": "the test failed"}
            if op["op"] == "add":
                at[last] = op["value"]
                self.cuts.append([name, op["value"], self.t, None])
            if op["op"] == "replace":
                at[last] = op["value"]
            if op["op"] == "remove":
                del at[last]
                self.cuts[-1][3] = self.t
        self.touch(name)
        self.replace(name)
        return 200, held

    def touch(self, name):
        meta = self.deployments[name]["metadata"]
        meta["resourceVersion"] = str(int(meta["resourceVersion"]) + 1)
        meta["generation"] += 1

    def handle(self, method, path, query, body):
        self.pods = {uid: p for uid, p in self.pods.items() if p["gone"] is None or p["gone"] > self.t}
        kind, _, name = path.split("/namespaces/shop-staging/", 1)[1].partition("/")
        if method != "GET":
            self.writes.append((method, kind, name))
        return getattr(self, f"{method.lower()}_{kind}")(name, query, body)

    def get_deployments(self, name, _query, _body):
        if name not in self.deployments:
            return 404, {"message": "not found"}
        shown = self.deployment_shown(name)
        if self.changes and name == "ingest" and self.t >= self.start + 30:
            self.changes -= 1
            self.touch(name)
        return 200, shown

    def patch_deployments(self, name, _query, body):
        return self.patch(name, body)

    def get_pods(self, _name, query, _body):
        want = dict(pair.split("=") for pair in query["labelSelector"][0].split(","))
        if want.get(unplug.PART) == "undo":
            shown = [{"metadata": {"name": "undo", "uid": "undo"}, "status": {"phase": "Running" if self.timer else "Pending"}}]
            return 200, {"items": shown}
        return 200, {"items": [self.pod_shown(uid, p) for uid, p in self.pods.items()
                               if want.items() <= p["labels"].items()]}

    def delete_pods(self, name, _query, _body):
        self.replace(self.pods[name]["owner"])
        return 200, {}

    def get_jobs(self, name, _query, _body):
        if name:
            return (200, self.jobs[name]) if name in self.jobs else (404, {"message": "not found"})
        return 200, {"items": list(self.jobs.values())}

    def post_jobs(self, _name, _query, body):
        if self.quota:
            return 403, {"message": "quota"}
        name = body["metadata"]["name"]
        self.jobs[name] = body
        self.copies.append(body)
        self.cuts.append([name, body["spec"]["template"]["spec"]["hostAliases"], self.t, None])
        self.new_pod(name, labels=body["spec"]["template"]["metadata"]["labels"])
        return 201, body

    def delete_jobs(self, name, _query, body):
        assert body["propagationPolicy"] == "Background"
        if self.jobs.pop(name, None) is None:
            return 404, {}
        self.cuts[-1][3] = self.t
        self.pods = {uid: p for uid, p in self.pods.items() if p["owner"] != name}
        return 200, {}

    def fetch(self, url, timeout=10, headers=None):
        """What the programs ask outside the API: the two addresses, and the copy."""
        if url in (LIVE, STAGING):
            since = self.unwell.get(url)
            cut = self.cuts[0][2] if self.cuts else None
            sick = since is not None and (since == 0 or (cut is not None and self.t >= cut + since))
            return (503, "") if sick else (200, "{}")
        self.requests.append((url, headers))
        status, text, took = self.answer
        self.t += took
        if status is None:
            raise unplug.Unreachable("timed out")
        return status, text


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def answer(self):
        world = self.server.world
        parts = urlsplit(self.path)
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size)) if size else None
        assert self.headers["Authorization"] == "Bearer the-token"
        with world.lock:
            fault = world.faults.pop() if world.faults else ""
            if fault == "closes without an answer":
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            if fault == "fails with a 500":
                status, data = 500, {"message": "etcd is away"}
            elif fault == "answers a conflict" and self.command != "GET":
                status, data = 409, {"message": "conflict"}
            else:
                if fault == "answers a conflict":
                    world.faults.append(fault)
                status, data = world.handle(self.command, parts.path, parse_qs(parts.query), body)
        sent = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(sent)))
        self.end_headers()
        self.wfile.write(sent[:len(sent) // 2] if fault == "answers with half an answer" else sent)

    do_GET = do_PATCH = do_POST = do_DELETE = answer

    def log_message(self, *_args):
        """Quiet."""


@pytest.fixture
def world(tmp_path):
    held = World(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.world = held
    held.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield held
    server.shutdown()
    server.server_close()


def account(world):
    at = world.tmp / "account"
    at.mkdir(exist_ok=True)
    (at / "token").write_text("the-token\n")
    (at / "namespace").write_text(world.namespace)
    return at


def said(world, event):
    return [line for line in world.lines if line["event"] == event]


def log(world):
    return unplug.Log(world, lambda line: world.lines.append(json.loads(line)))


def plan(world):
    return unplug.planned(world.experiment, "77-1", world.start)


# --- given ------------------------------------------------------------------------


@given('a staging namespace where "app" and "ingest" are running')
def namespace(world):
    assert set(world.deployments) == {"app", "ingest"}


def experiment(cut, seconds, back=60, **more):
    return {"version": 1, "title": "Something is unplugged", "unplug": cut, "seconds": seconds,
            "live": LIVE, "staging": STAGING, "expect": {"back_within": back}, **more}


@given(parsers.re(r'the experiment cuts "(?P<host>[^"]+)" from "(?P<name>\w+)", (?P<answer>\w+), for (?P<seconds>\d+) seconds'))
def cuts(world, host, name, answer, seconds):
    world.experiment = experiment({"deployment": name, "what": "host", "host": host, "answer": answer,
                                   "where": "deployment"}, int(seconds))


@given(parsers.parse('the experiment cuts "{host}" from a copy of "{name}", and sends it {times:d} requests'))
def cuts_copy(world, host, name, times):
    world.experiment = experiment(
        {"deployment": name, "what": "host", "host": host, "answer": "refused", "where": "copy"}, 60,
        requests={"path": "/v1/read?repo=a/b", "times": times, "every": 5, "status": [502], "within": 5, "says": "GitHub"})


@given(parsers.parse('the experiment deletes the pod of "{name}", expecting it back within {seconds:d} seconds'))
def deletes(world, name, seconds):
    world.experiment = experiment({"deployment": name, "what": "pod"}, None, seconds)
    del world.experiment["seconds"]


@given(parsers.parse("a new pod takes {seconds:d} seconds to be ready"))
def slow_pod(world, seconds):
    world.slow = seconds


@given(parsers.re(r"with the cut, the pod (?P<does>.+)"))
def behaves(world, does):
    world.behaviour = does


@given("the copy answers nothing at all")
def copy_silent(world):
    world.answer = (None, "", 0)


@given(parsers.re(r'the copy answers (?P<status>\d+) saying "(?P<text>[^"]*)"(, after (?P<took>\d+) seconds)?'))
def copy_answers(world, status, text, took):
    world.answer = (int(status), text, int(took or 0))


@given("the timer's pod isn't running")
def no_timer(world):
    world.timer = False


@given(parsers.parse("the experiment starts {minutes:d} minutes late"))
def late(world, minutes):
    world.t += minutes * 60


@given(parsers.parse("it may take {seconds:d} seconds to be back, and starts {minutes:d} minutes late"))
def late_and_slow(world, seconds, minutes):
    world.experiment["expect"]["back_within"] = seconds
    late(world, minutes)


@given(parsers.parse('a deploy adds "{host}" at {address} to the hostAliases of "{name}"'))
def deploy_adds(world, host, address, name):
    """By address, as Kubernetes merges the list; at the cut's own address, beside its name."""
    there = world.deployments[name]["spec"]["template"]["spec"]["hostAliases"]
    same = [entry for entry in there if entry["ip"] == address]
    if same:
        same[0]["hostnames"].append(host)
    else:
        there.append({"ip": address, "hostnames": [host]})
    world.touch(name)


@given(parsers.parse('the Deployment "{name}" is deleted'))
def deployment_gone(world, name):
    del world.deployments[name]


@given("another experiment isn't over")
def another(world):
    world.jobs["unplug-run-earlier"] = {"metadata": {"labels": {unplug.RUN: "earlier"}}, "status": {}}


@given("an earlier experiment is over")
def earlier(world):
    world.jobs["unplug-run-earlier"] = {"metadata": {"labels": {unplug.RUN: "earlier"}},
                                        "status": {"conditions": [condition("Failed", True)]}}


@given(parsers.re(r"(?P<which>live|staging) isn't healthy"))
def unwell(world, which):
    world.unwell[{"live": LIVE, "staging": STAGING}[which]] = 0


@given(parsers.parse("live stops being healthy {seconds:d} seconds after the cut"))
def live_falls(world, seconds):
    world.unwell[LIVE] = seconds


@given('"ingest" is still rolling out')
def rolling(world):
    world.rolling = True


@given('the pod of "ingest" isn\'t ready')
def not_ready(world):
    for pod in world.pods.values():
        pod["born"] = world.t + 1000


@given("the cluster refuses new Jobs")
def no_new_jobs(world):
    world.quota = True


OTHERS = [{"ip": "10.1.1.1", "hostnames": ["other.test"]}]


@given('"ingest" has hostAliases of its own')
@given('somebody writes other hostAliases to "ingest"')
def own_aliases(world):
    world.deployments["ingest"]["spec"]["template"]["spec"]["hostAliases"] = copy.deepcopy(OTHERS)


@given('"ingest" changes right after it is read, once')
def changes_once(world):
    # The first read after the wait is the health check's, the next the cut's.
    world.changes = 4


@given(parsers.parse('the namespace is "{name}"'))
def other_namespace(world, name):
    world.namespace = name


@given("the experiment has died right after the cut")
def died(world):
    world.t += 60
    done = unplug.Experiment(unplug.Cluster(world.url, account(world)), plan(world), log(world), world, world.fetch)
    done.unplug()
    assert len(world.cuts) == 1


@given(parsers.re(r"from then on the API (?P<does>.+) (?P<times>\d+) times"))
def api_fails(world, does, times):
    world.faults = [does] * int(times)


@given('a deploy gives "ingest" a new image')
def deployed(world):
    world.deployments["ingest"]["spec"]["template"]["spec"]["containers"][0]["image"] = "shop:2"
    world.touch("ingest")


@given(parsers.re(r"its (?P<where>[\w.]+) is (?P<value>.+)"))
def its(world, where, value):
    at = world.experiment
    *way, last = where.split(".")
    for step in way:
        at = at[step]
    at[last] = json.loads(value)


# --- when -------------------------------------------------------------------------


@when("the experiment runs")
def runs(world):
    world.code = unplug.Experiment(unplug.Cluster(world.url, account(world)), plan(world), log(world), world, world.fetch).run()


@when("the timer runs")
def timer_runs(world):
    assert unplug.undo(unplug.Cluster(world.url, account(world)), plan(world), log(world), world) == 0


@when(parsers.parse('the program is started as "{part}"'))
def started(world, part, capsys):
    path = world.tmp / "plan.json"
    path.write_text(json.dumps({"experiment": world.experiment, "run": "77-1", "start": START}))
    world.code = unplug.main([part], world, world.url, account(world), path)
    world.lines += [json.loads(line) for line in capsys.readouterr().out.splitlines()]


@when(parsers.parse("{count:d} changes are logged, and then a result"))
def many_changes(world, count):
    held = log(world)
    for n in range(count):
        held.change("staging", status=n)
    held.say("result", outcome="as expected")


@when(parsers.parse('I render it for "{unit}" as the run "{run}"'))
def render(world, unit, run, capsys, monkeypatch):
    monkeypatch.chdir(world.tmp)
    path = world.tmp / "experiment.json"
    path.write_text(json.dumps(world.experiment))
    world.code = unplug_jobs.main(["render", str(path), "--unit", unit, "--run", run])
    world.out = capsys.readouterr()


# --- then -------------------------------------------------------------------------


@then(parsers.parse('its outcome is "{outcome}"'))
def outcome(world, outcome):
    result = world.lines[-1]
    assert (result["event"], result["outcome"]) == ("result", outcome), world.lines
    assert world.code == {"as expected": 0, "not as expected": 1, "not done": 2}[outcome]


@then(parsers.parse('it found "{what}"'))
def found(world, what):
    assert any(what in finding for finding in world.lines[-1]["findings"]), world.lines[-1]


@then(parsers.parse('it says why: "{why}"'))
def why(world, why):
    assert why in world.lines[-1]["why"], world.lines[-1]


@then(parsers.parse('"{name}" has the hostAliases "{host}" at {address} alone'))
def only_theirs(world, name, host, address):
    assert world.deployments[name]["spec"]["template"]["spec"]["hostAliases"] == [{"ip": address, "hostnames": [host]}]


@then(parsers.parse('it says "{event}"'))
def says(world, event):
    assert said(world, event), world.lines


@then(parsers.parse('the timer\'s last line gives the result "{result}"'))
def timer_result(world, result):
    assert world.lines[-1]["event"] == "undone" and world.lines[-1]["result"] == result


@then(parsers.parse("the log has at most {most:d} lines, and the result is the last"))
def short_log(world, most):
    assert len(world.lines) <= most and world.lines[-1]["event"] == "result"


@then(parsers.parse('"{name}" had "{host}" at {address} for about {seconds:d} seconds'))
def was_cut(world, name, host, address, seconds):
    (at, value, began, ended), = world.cuts
    assert (at, value) == (name, [{"ip": address, "hostnames": [host]}])
    assert seconds <= ended - began <= seconds + 5


@then("nothing of the cut is left")
def nothing_left(world):
    assert "hostAliases" not in world.deployments["ingest"]["spec"]["template"]["spec"]
    assert COPY not in world.jobs
    assert not world.cuts or world.cuts[-1][3] is not None


@then("nothing was ever cut")
def never_cut(world):
    assert not world.writes, world.writes


@then(parsers.parse('the pod of "{name}" was deleted once'))
def deleted_once(world, name):
    assert [w[:2] for w in world.writes] == [("DELETE", "pods")], world.writes


@then("the copy had the app's image, no label a Service looks for, and was never started again")
def the_copy(world):
    made, = world.copies
    spec = made["spec"]
    assert spec["template"]["spec"]["containers"][0]["image"] == "shop:1"
    assert set(spec["template"]["metadata"]["labels"]) == {unplug.RUN, unplug.PART}
    assert (spec["backoffLimit"], spec["template"]["spec"]["restartPolicy"]) == (0, "Never")
    assert spec["activeDeadlineSeconds"] == 600


@then(parsers.parse("the copy got {times:d} requests with a made-up token"))
def got_requests(world, times):
    assert len(world.requests) == times
    for url, headers in world.requests:
        assert url == "http://10.0.0.9:8080/v1/read?repo=a/b" and "made-up" in headers["Authorization"]


@then(parsers.parse('"{name}" was never changed'))
def unchanged(world, name):
    assert all(kind == "jobs" for _method, kind, _name in world.writes), world.writes


@then("the cut was undone at the plan's end time")
def undone_in_time(world):
    assert 0 <= world.cuts[-1][3] - (START + 600) <= 5


@then('"ingest" has the new image')
def new_image(world):
    assert world.deployments["ingest"]["spec"]["template"]["spec"]["containers"][0]["image"] == "shop:2"


@then("the other hostAliases are still there")
def others_there(world):
    assert world.deployments["ingest"]["spec"]["template"]["spec"]["hostAliases"] == OTHERS


@then(parsers.parse('it makes the ConfigMap "{config}" and the Jobs "{undo}" and "{run}"'), target_fixture="made")
def makes(world, config, undo, run):
    assert world.code == 0, world.out.err
    made = {doc["metadata"]["name"]: doc for doc in yaml.safe_load_all(world.out.out)}
    assert [(d["kind"], n) for n, d in made.items()] == [("ConfigMap", config), ("Job", undo), ("Job", run)]
    return {"config": made[config], "undo": made[undo], "run": made[run]}


@then("each has the run's label, and is removed a day after it ends")
def labelled(made):
    assert all(doc["metadata"]["labels"][unplug.RUN] == "77-1" for doc in made.values())
    for part in ("undo", "run"):
        assert made[part]["spec"]["ttlSecondsAfterFinished"] == 86400
        assert made[part]["spec"]["template"]["metadata"]["labels"] == {unplug.RUN: "77-1", unplug.PART: part}


@then("the timer has no deadline, and is started again whenever it fails")
def timer_spec(made):
    spec = made["undo"]["spec"]
    assert "activeDeadlineSeconds" not in spec and spec["backoffLimit"] == 1000
    assert spec["template"]["spec"]["restartPolicy"] == "OnFailure"


@then("the experiment is tried once, and is over before the timer's time")
def run_spec(made):
    spec = made["run"]["spec"]
    assert (spec["backoffLimit"], spec["template"]["spec"]["restartPolicy"]) == (0, "Never")
    assert spec["activeDeadlineSeconds"] < 600


@then(parsers.parse('both run the program from the ConfigMap as "{name}", as a user who isn\'t root'))
def as_unplug(made, name):
    for part in ("undo", "run"):
        spec = made[part]["spec"]["template"]["spec"]
        assert spec["serviceAccountName"] == name and spec["securityContext"]["runAsNonRoot"] is True
        assert spec["volumes"][0]["configMap"]["name"] == made["config"]["metadata"]["name"]
        assert spec["containers"][0]["command"][-2:] == ["/unplug/unplug.py", part]


@then("the plan in the ConfigMap is one the program accepts")
def plan_accepted(world, made):
    data = made["config"]["data"]
    compile(data["unplug.py"], "unplug.py", "exec")
    given = json.loads(data["plan.json"])
    assert unplug.planned(**given)["experiment"] == world.experiment


@then(parsers.parse('it is refused, saying "{words}"'))
def refused(world, words):
    assert world.code == 2 and words in world.out.err and not world.out.out, world.out


@given(parsers.parse('the experiment\'s log ends with the outcome "{outcome}", after a read that failed'))
def log_ends(world, outcome):
    first = json.dumps({"event": "cutting"})
    last = json.dumps({"event": "result", "outcome": outcome})
    world.reads = [(1, ""), (0, first), (0, first), (0, f"{first}\n{last}")]
    world.expected = [first, last]


@given("the experiment's log never comes")
def log_never(world):
    world.reads = []


@when("I follow it")
def follow(world, capsys):
    def read(args):
        assert args == ["logs", "job/unplug-run-77-1", "--tail=200"]
        code, text = world.reads.pop(0) if world.reads else (1, "")
        return {"code": code, "stdout": text, "stderr": "not found" if code else ""}
    world.code = unplug_jobs.follow("77-1", read, world.sleep, world.now)
    world.out = capsys.readouterr()


@then(parsers.parse("the exit code is {code:d}"))
def exit_code(world, code):
    assert world.code == code


@then("each line was printed once")
def printed_once(world):
    assert world.out.out.splitlines() == world.expected


# --- the workflow -----------------------------------------------------------------

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "k8s-unplug.yml"
# gh api ENDPOINT --jq FILTER: the filter is run by jq, on what FAKE_GH holds for the endpoint.
FAKE_GH = f"""#!{sys.executable}
import json, os, subprocess, sys
held = json.loads(os.environ["FAKE_GH"])
answer = held.get(sys.argv[2])
if answer is None:
    sys.exit("gh: Not Found (HTTP 404)")
done = subprocess.run(["jq", "-r", sys.argv[4]], input=json.dumps(answer), text=True, check=True, capture_output=True)
print(done.stdout, end="")
"""


def step(job, name):
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"][job]["steps"]
    return next(s["run"] for s in steps if s.get("name") == name)


def run_step(world, text, held, **env):
    (world.tmp / "gh").write_text(FAKE_GH)
    (world.tmp / "gh").chmod(0o755)
    world.done = subprocess.run(["bash", "-eo", "pipefail", "-c", text], capture_output=True, text=True, check=False,
                                env={"PATH": f"{world.tmp}:/usr/bin:/bin", "REPO": "o/shop", "FAKE_GH": json.dumps(held), **env})


@given(parsers.re(r'the environment "unplug" (has (?P<count>\d) reviewers?|is not there)'))
def environment(world, count):
    rules = [{"type": "branch_policy"}]
    if count and int(count):
        rules.append({"type": "required_reviewers", "reviewers": [{"type": "User"}] * int(count)})
    world.held = {} if count is None else {"repos/o/shop/environments/unplug": {"protection_rules": rules}}


@when(parsers.parse('k8s-unplug\'s first job runs for "{unit}", started by {event} on "{ref}"'))
def first_job(world, unit, event, ref):
    run_step(world, step("may", "Refuse what may not run"), world.held, UNIT=unit, EVENT=event, REF=ref, BRANCH="main",
             APPROVAL="unplug")


@when(parsers.parse("k8s-unplug's experiment job starts as attempt {attempt}"))
def attempts(world, attempt):
    run_step(world, step("unplug", "Refuse a re-run"), {}, ATTEMPT=attempt)


@then("refusing a re-run is the first thing its unplug job does")
def refuses_first(jobs):
    assert jobs["unplug"]["steps"][0]["name"] == "Refuse a re-run"


@given(parsers.parse("the last deploy to live is {status}"))
def last_live(world, status):
    world.held = {"repos/o/shop/actions/workflows/deploy-live.yml/runs?per_page=20":
                  {"workflow_runs": [{"status": status, "html_url": "https://run.test/2"},
                                     {"status": "completed", "html_url": "https://run.test/1"}]}}


@when("k8s-unplug looks at the deploys to live")
def looks(world):
    run_step(world, step("unplug", "Refuse while live is being deployed"), world.held, LIVE="deploy-live.yml")


@then("the step passes")
def step_passes(world):
    assert world.done.returncode == 0, world.done


@then(parsers.parse('the step fails, saying "{words}"'))
def step_fails(world, words):
    assert world.done.returncode == 1 and "::error::" in world.done.stdout and words in world.done.stdout, world.done


@when("I read k8s-unplug.yml", target_fixture="jobs")
def read_workflow():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]


@then("its jobs are may, then approved in the approval environment, then unplug")
def in_order(jobs):
    assert list(jobs) == ["may", "approved", "unplug"]
    assert (jobs["approved"]["needs"], jobs["unplug"]["needs"]) == ("may", "approved")
    assert jobs["approved"]["environment"] == "${{ inputs.approval }}"


@then(parsers.parse('its unplug job takes the lock "{group}", and no run it waits for is cancelled'))
def lock(jobs, group):
    assert jobs["unplug"]["concurrency"] == {"group": group, "cancel-in-progress": False, "queue": "max"}
    deploy = yaml.safe_load(WORKFLOW.with_name("k8s-deploy.yml").read_text())["jobs"]["deploy"]
    assert deploy["concurrency"]["group"] == "deploy-${{ matrix.unit }}"


@then("no secret reaches a job before the approval")
def no_secret(jobs):
    assert "secrets." not in json.dumps([jobs["may"], jobs["approved"]])
