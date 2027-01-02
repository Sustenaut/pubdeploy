"""The deploy-walk steps and fixtures, loaded as a pytest plugin (see
pubdeploy.testing): a plugin's steps reach every test module of the suite.
The world they act on is world.py's."""

from __future__ import annotations

import base64
import json
import shutil
import sys
import threading
import time
import types as modules
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pubbase
import pytest
import yaml
from pytest_bdd import given, parsers, then, when

from pubdeploy import load
from pubdeploy.model import Result, Stop
from pubdeploy.schema import journal_schema, problems, validate
from pubdeploy.testing import fixture_path
from pubdeploy.testing.world import CANARY, NOW, World, run


def value_of(text: str):
    return json.loads(text)


def entry(world: World, need_id: str) -> dict:
    """The need the block lists with that id."""
    from pubdeploy.registry import types  # noqa: PLC0415
    known = types()
    for e in world.block["needs"]:
        params = {k: v for k, v in e.items() if k not in ("type", "name", "after")}
        name = e.get("name") or known[e["type"]].default_name(params) or world.block["namespace"]
        if f"{e['type']}:{name}" == need_id:
            return e
    raise AssertionError(f"the block lists no {need_id}")


# --- the world -----------------------------------------------------------------


@pytest.fixture
def deploy_world_class() -> type[World]:
    """The world `world` makes: a suite extends it by overriding this fixture."""
    return World


@pytest.fixture
def world(deploy_world_class, tmp_path, monkeypatch, capsys):
    """The world, and after the scenario the canary: no value reached an
    output, the journal or an exception's text."""
    root = tmp_path / "repo"
    shutil.copytree(deploy_world_class.sample(), root)
    w = deploy_world_class(root)
    w.patch(monkeypatch)
    yield w
    w.outputs += capsys.readouterr()
    assert not w.leaked(), f"a value was printed: {w.leaked()[0][:2000]}"


@given(parsers.parse('a file "{path}" copied from the sample "{source}"'))
def copied_from_sample(pubtest_ctx, path, source):
    """pubtest's `copied from`, for the sample service, which is not in the
    suite's repository: a file or a directory of it, to P."""
    origin = fixture_path(source)
    target = (pubtest_ctx.directory or Path.cwd()) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if origin.is_dir():
        shutil.copytree(origin, target, dirs_exist_ok=True)
    else:
        shutil.copyfile(origin, target)


# --- the block ---------------------------------------------------------------


@given("the example service")
def example(world):
    pass


@given(parsers.parse('the deploy block\'s "{key}" is {value}'))
def block_key(world, key, value):
    if value == "absent":
        world.block.pop(key, None)
    else:
        world.block[key] = value_of(value)


@given(parsers.parse("pubrules.json's {key} block is {value}"))
def config_block_is(world, key, value):
    if value == "absent":
        world.config.pop(key, None)
    else:
        world.config[key] = value_of(value)


@given(parsers.parse("the deploy block is {value}"))
def block_is(world, value):
    if value == "absent":
        del world.config["deploy"]
    else:
        world.config["deploy"] = value_of(value)


@given(parsers.parse("the deploy block also needs {need}"))
def also_needs(world, need):
    world.block["needs"].append(value_of(need))


@given(parsers.parse('the need "{need_id}" is dropped'))
def dropped(world, need_id):
    world.block["needs"].remove(entry(world, need_id))


@given(parsers.parse('the need "{need_id}" is after "{other}"'))
def is_after(world, need_id, other):
    entry(world, need_id).setdefault("after", []).append(other)


@given("the deploy block lists its needs the other way round")
def reversed_needs(world):
    world.block["needs"].reverse()


@given(parsers.re(r'pubrules.json\'s bitwarden block names the app "(?P<app>[^"]+)"(?P<client> and its client id)?$'))
def github_app(world, app, client):
    upper = app.upper().replace("-", "_")
    slots = ("id", "installation_id", "key") + (("client_id",) if client else ())
    world.config.setdefault("bitwarden", {"version": 1})["github_app"] = {slot: {"from": f"{app}-{slot.replace('_', '-')}", "to": f"{upper}_{slot.upper()}"}
                                                                         for slot in slots}


@given(parsers.parse("pubrules.json's variables block gives {name} the default {value}"))
def variable_default(world, name, value):
    block = world.config["variables"]
    block.update(version=2, defaults={**block.get("defaults", {}), name: value_of(value)})


@given(parsers.parse('the bitwarden block\'s to_github sends only "{to}"'))
def only_secret(world, to):
    block = world.config["bitwarden"]
    block["to_github"] = [e for e in block["to_github"] if e["to"] == to]


@given("the example service's managed files are in step")
def in_step(world, capsys):
    """pubrules init's files, then sync's. sync is given no --zones, so the
    host's zone is in no hosting block it reads."""
    from pubrules.cli import main  # noqa: PLC0415
    (world.root / "pubrules.json").unlink()
    assert main(["init", "--kind=service", "--project=example"]) == 0
    world.save()
    assert main(["sync"]) == 0
    world.config = json.loads((world.root / "pubrules.json").read_text())  # with the pubsec sync listed
    world.outputs += capsys.readouterr()
    world.zones = None


# --- packages offering need types ---------------------------------------------


class Thing:
    type, grade, budget, offline = "example.thing", "none", 1.0, True
    schema = {"type": "object", "additionalProperties": False, "properties": {"size": {"type": "integer"}}}

    def default_name(self, params):
        return None

    def depends_on(self, need, needs):
        return []

    def check(self, need, ctx):
        return Result("ready", "the thing is there")

    def fulfil(self, need, ctx):
        raise NotImplementedError("phase 2")


class Point:
    """An entry point of the sustenaut.needs group, from a distribution."""

    def __init__(self, name, value, dist):
        self.name, self.value, self.dist = name, value, SimpleNamespace(name=dist)

    def load(self):
        import importlib  # noqa: PLC0415
        module, _, attr = self.value.partition(":")
        return getattr(importlib.import_module(module), attr)


@pytest.fixture
def offered(request, monkeypatch):
    """The entry points the walk loads (the world's providers, in a scenario with
    a world), and more a scenario makes up, with their module."""
    if "world" in request.fixturenames:
        request.getfixturevalue("world")  # its providers first, so these come on top
    points: list[Point] = []
    module = modules.ModuleType("example_needs")
    monkeypatch.setitem(sys.modules, "example_needs", module)
    import pubdeploy.registry  # noqa: PLC0415
    before = pubdeploy.registry.installed
    monkeypatch.setattr(pubdeploy.registry, "installed",
                        lambda group: before(group) + (list(points) if group == "sustenaut.needs" else []))
    return SimpleNamespace(points=points, module=module)


def offer(offered, dist, kind, attr):
    setattr(offered.module, attr, kind)
    offered.points.append(Point(kind.type if isinstance(getattr(kind, "type", None), str) else "thing",
                                f"example_needs:{attr}", dist))


@given(parsers.parse('the package "{dist}" offers the need type "{name}"'))
def offers(offered, dist, name):
    kind = Thing()
    kind.type = name
    offer(offered, dist, kind, name.upper().replace(".", "_").replace("-", "_").removeprefix("EXAMPLE_"))


@given(parsers.parse('the package "{dist}" offers the need type "{name}", whose schema takes any key'))
def offers_open(offered, dist, name):
    kind = Thing()
    kind.type = name
    kind.schema = {"type": "object"}
    setattr(offered.module, "BAD", kind)
    offered.points.append(Point("bad", "example_needs:BAD", dist))


@given(parsers.parse('the package "{dist}" offers a need type whose {part} is {value}'))
def offers_bad(offered, dist, part, value):
    kind = Thing()
    if part == "module":
        offered.points.append(Point("thing", f"{value_of(value)}:THING", dist))
        return
    setattr(kind, part, value_of(value))
    setattr(offered.module, "THING", kind)
    offered.points.append(Point("thing", "example_needs:THING", dist))


# --- running -------------------------------------------------------------------


@when(parsers.re(r'I run pubdeploy (?P<args>(?:"[^"]*" ?)+)'), target_fixture="result")
def run_pubdeploy(world, pubtest_ctx, args):
    run(world, pubtest_ctx, *args.strip().strip('"').split('" "'))
    return pubtest_ctx.outcome


@when("I check the deploy block")
def check_block(world):
    from pubdeploy.registry import types  # noqa: PLC0415
    world.problems = problems(world.config, world.root, types())


@when("I load the plan")
def load_plan(world):
    world.plan = load(world.root, world.config, world.context())
    assert not world.plan.problems, world.plan.problems


@when(parsers.parse('I load the plan for the namespace "{ns}"'))
def load_plan_in(world, ns):
    world.plan = load(world.root, world.config, world.context(namespace=ns), namespace=ns)


@then(parsers.parse('the only problem is "{text}"'))
def only_problem(world, text):
    assert world.problems == [text], world.problems


@then(parsers.parse('the only problem starts "{text}"'))
def only_problem_starts(world, text):
    assert len(world.problems) == 1 and world.problems[0].startswith(text), world.problems


@then("the problems are")
def the_problems(world, datatable):
    assert world.problems == [row[0] for row in datatable[1:]], world.problems


@then("there is no problem")
def no_problem(world):
    assert world.problems == [], world.problems


def plan(world):
    if world.plan is None:
        load_plan(world)
    return world.plan


@then(parsers.parse('the plan has {count:d} "{need_id}"'))
def plan_has(world, count, need_id):
    assert list(plan(world).needs).count(need_id) == count, list(plan(world).needs)


@then(parsers.parse('the plan has no "{need_id}"'))
def plan_lacks(world, need_id):
    assert need_id not in plan(world).needs, list(plan(world).needs)


@then("its needs are")
def needs_are(world, datatable):
    got = [(i, n.implied_by or "") for i, n in plan(world).needs.items()]
    assert got == [tuple(row) for row in datatable[1:]], got


@then("its needs include")
def needs_include(world, datatable):
    got = {(i, n.implied_by or "") for i, n in plan(world).needs.items()}
    for row in datatable[1:]:
        assert tuple(row) in got, (row, sorted(got))


@then("the walk order is")
def walk_order(world, datatable):
    assert plan(world).order == [row[0] for row in datatable[1:]], plan(world).order


@then("the walk order is the example's")
def walk_order_example(world, tmp_path):
    fresh = type(world)(world.root)
    assert plan(world).order == load(fresh.root, fresh.config, fresh.context()).order


@then(parsers.parse('"{later}" comes after "{earlier}"'))
def comes_after(world, later, earlier):
    order = plan(world).order
    assert order.index(earlier) < order.index(later), order


@then(parsers.parse('"{need_id}" has the keys "{keys}" and the shape "{shape}" for "{key}"'))
def has_keys(world, need_id, keys, shape, key):
    params = plan(world).needs[need_id].params
    assert params["keys"] == keys.split(", ") and params["shapes"] == {key: shape}, params


@then(parsers.parse('"{need_id}" has the params {params}'))
def has_params(world, need_id, params):
    assert plan(world).needs[need_id].params == value_of(params), plan(world).needs[need_id].params


@then(parsers.parse('the need "{need_id}" was implied by "{by}"'))
def implied_by(world, need_id, by):
    assert plan(world).needs[need_id].implied_by == by


@then(parsers.parse('the listing shows "{kind}" graded "{grade}", from "{dist}", taking "{keys}"'))
def listing(world, kind, grade, dist, keys):
    import re  # noqa: PLC0415
    rows = [re.split(r"\s{2,}", line.strip()) for line in world.stdout.splitlines()]
    row = next(r for r in rows if r[0] == kind)
    assert (row[1], row[4], row[6]) == (grade, dist, keys), row


# --- the walk's results ---------------------------------------------------------


def need_lines(world, kind: str) -> list[str]:
    """The walk's line of each need of a type."""
    return [line for line in world.stdout.splitlines()
            if not line.startswith(" ") and line.split()[1:2] and line.split()[1].startswith(kind + ":")]


def line_of(world, need_id: str) -> str:
    for line in world.stdout.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[1] == need_id:
            return line
    raise AssertionError(f"{need_id} is not in:\n{world.stdout}")


@then(parsers.parse('"{need_id}" is {state}, "{text}"'))
def state_with(world, need_id, state, text):
    line = line_of(world, need_id)
    assert line.split()[0] == state and text in line, line


@then(parsers.parse('"{need_id}" is {state}'))
def state_is(world, need_id, state):
    line = line_of(world, need_id)
    assert line.split()[0] == state, line


@then(parsers.parse('every "{kind}" need is {state}, "{text}"'))
def every_with(world, kind, state, text):
    lines = need_lines(world, kind)
    assert lines and all(line.split()[0] == state and text in line for line in lines), lines


@then(parsers.parse('every "{kind}" need is {state}'))
def every_is(world, kind, state):
    lines = need_lines(world, kind)
    assert lines and all(line.split()[0] == state for line in lines), lines


@then("nothing reached kubectl, GitHub or the network")
def nothing_reached(world):
    assert {k: world.calls[k] for k in ("kubectl", "gh", "http")} == {"kubectl": [], "gh": [], "http": []}, world.calls


@then("no output holds a value")
def no_value(world):
    assert not world.leaked()


# --- the journal ----------------------------------------------------------------


@then("the journal is a deploy-journal/2 document")
def journal_valid(world):
    assert validate(world.journal, journal_schema()) == [], validate(world.journal, journal_schema())


@then(parsers.parse('the journal\'s walk is offline, from "{origin}"'))
def journal_walk(world, origin):
    assert world.journal["walk"]["offline"] is True and world.journal["walk"]["from"] == origin


@then(parsers.parse("the journal lists the {count:d} needs in walk order, none with params"))
def journal_needs(world, count):
    fresh = type(world)(world.root)
    order = load(fresh.root, fresh.config, fresh.context()).order
    assert [n["id"] for n in world.journal["needs"]] == order and len(order) == count
    assert all("params" not in n for n in world.journal["needs"])


@then(parsers.parse('the journal gives "{need_id}" the check_seconds {seconds:g}, and no other need any'))
def journal_check_seconds(world, need_id, seconds):
    given = {n["id"]: n["check_seconds"] for n in world.journal["needs"] if "check_seconds" in n}
    assert given == {need_id: seconds}, given


@then(parsers.parse("the journal counts {ready:d} ready and {unknown:d} unknown"))
def journal_counts(world, ready, unknown):
    assert world.journal["summary"] == {"ready": ready, "missing": 0, "drift": 0, "blocked": 0, "unknown": unknown}


# --- the cluster ------------------------------------------------------------------


def namespace(world, ns="example"):
    return world.cluster["namespaces"][ns]


@given(parsers.parse('the namespace "{ns}" is not in the cluster'))
def no_namespace(world, ns):
    del world.cluster["namespaces"][ns]


@given(parsers.parse('the namespace "{ns}" has no "{kind}" "{name}"'))
def no_object(world, ns, kind, name):
    namespace(world, ns)[kind].discard(name)


@given(parsers.parse('the Secret "{secret}" holds "{key}" as 20 bytes'))
def holds_20(world, secret, key):
    namespace(world)["secrets"][secret][key] = (CANARY + "k" * 9).encode()


@given(parsers.parse('the Secret "{secret}" has no key "{key}"'))
def lacks_key(world, secret, key):
    data = namespace(world)["secrets"][secret]
    data.pop(key)
    data["other"] = f"{CANARY}-other".encode()


@given(parsers.parse('the cluster still holds the Secret "{secret}", which nothing reads or declares'))
def leftover_secret(world, secret):
    namespace(world)["secrets"][secret] = {"key.json": f"{CANARY}-key".encode()}


@given(parsers.parse('the cluster holds the Secret "{secret}", which a {kind} owns'))
def owned_secret(world, secret, kind):
    namespace(world)["secrets"][secret] = {"token": f"{CANARY}-token".encode()}
    namespace(world).setdefault("owned", {})[secret] = kind


@given(parsers.parse('the Secret "{secret}" is not in the cluster'))
def no_secret(world, secret):
    del namespace(world)["secrets"][secret]


@given("kubectl may not read anything")
def kubectl_forbidden(world):
    world.cluster["forbidden"] = True


@given("kubectl is not installed")
def kubectl_missing(world):
    world.cluster["missing"] = True


@given(parsers.parse("kubectl takes {seconds:g} second to show a namespace"))
def kubectl_slow(world, seconds):
    world.slow["namespace"] = seconds


@given(parsers.parse('the Deployment "{name}" has {ready:d} of {want:d} replicas ready'))
def deployment_late(world, name, ready, want):
    d = next(d for d in namespace(world)["deployment"] if d["metadata"]["name"] == name)
    d["spec"]["replicas"], d["status"]["readyReplicas"] = want, ready


@given(parsers.parse('the CronJob "{name}" last succeeded {hours:d} hours ago'))
def cronjob_old(world, name, hours):
    namespace(world)["cronjob"][name]["status"]["lastSuccessfulTime"] = (NOW - timedelta(hours=hours)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


@given(parsers.parse('the CronJob "{name}" never succeeded'))
def cronjob_never(world, name):
    namespace(world)["cronjob"][name]["status"] = {}


# --- the manifests -----------------------------------------------------------------


@given(parsers.parse('every reference to "{secret}" in the manifests is optional'))
def optional(world, secret):
    docs = list(yaml.safe_load_all(world.rendered))

    def mark(node):
        if isinstance(node, dict):
            for key in ("secretRef", "secretKeyRef"):
                if isinstance(node.get(key), dict) and node[key].get("name") == secret:
                    node[key]["optional"] = True
            for v in node.values():
                mark(v)
        elif isinstance(node, list):
            for v in node:
                mark(v)
    mark(docs)
    world.rendered = yaml.safe_dump_all(docs)


@given(parsers.parse('the rendered manifests hold the Secret "{secret}"'))
def held(world, secret):
    world.rendered += (f"---\napiVersion: v1\nkind: Secret\nmetadata: {{name: {secret}, namespace: example}}\n"
                       f"stringData: {{LOG_LEVEL: {CANARY}-info}}\n")


@given(parsers.parse('kustomize fails with "{message}"'))
def kustomize_fails(world, message):
    world.render_error = Stop(f"kustomize build k8s failed: {message}")


@given("neither kustomize nor kubectl is installed")
def no_kustomize(world):
    world.render_error = Stop("neither kustomize nor kubectl is installed, to render k8s", missing_tool=True)


@given("the overlay does not render")
def no_render(world):
    world.render_error = Stop("kustomize build k8s failed: no")


@given(parsers.parse('the file "{path}" pins the keys {keys}'))
def pins_keys(world, path, keys):
    """Keys as kid=n, comma-separated, as k8s-jwks.json pins them."""
    pinned = [dict(zip(("kid", "n"), k.strip().split("="), strict=True)) for k in keys.split(",")]
    target = world.root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"issuer": "https://kubernetes.default.svc.cluster.local",
                                  "jwks": {"keys": [{**k, "kty": "RSA", "e": "AQAB"} for k in pinned]}}))


@given("the cluster's key set is not one")
def cluster_garbled(world):
    world.cluster["jwks"] = "garbled"


@given(parsers.parse("the cluster signs with the keys {keys}"))
def cluster_signs(world, keys):
    world.cluster["jwks"] = dict(k.strip().split("=") for k in keys.split(","))


@given(parsers.parse('the file "{path}" was committed {days:d} days ago'))
def committed_long_ago(world, path, days):
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    import time  # noqa: PLC0415
    when = f"{int(time.time()) - days * 86400} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    run = lambda *a: subprocess.run(["git", "-C", str(world.root), *a], check=True, capture_output=True,  # noqa: E731
                                    env=env)
    if not (world.root / ".git").exists():
        run("init", "-q")
    run("add", path)
    run("-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
        "commit", "-q", "-m", "pin", "--", path)


@given(parsers.parse("the clone was last fetched {hours:d} hours ago"))
def fetched_ago(world, hours):
    import os  # noqa: PLC0415
    import time  # noqa: PLC0415
    fetch_head = world.root / ".git" / "FETCH_HEAD"
    fetch_head.write_text("")
    then = time.time() - hours * 3600
    os.utime(fetch_head, (then, then))


@given(parsers.parse('the need "{need_id}" fills the key "{key}"'))
def fills_key(world, need_id, key):
    entry(world, need_id)["secret"]["key"] = key


@given(parsers.parse('the need "{need_id}" fills no key'))
def fills_any(world, need_id):
    entry(world, need_id)["secret"].pop("key")


@given("no hosting block keeps the zone")
def no_zones(world):
    world.zones = None


@given("the host has no address")
def no_address(world):
    world.addresses = []


# --- GitHub ---------------------------------------------------------------------------


@given("GitHub refuses every request")
def github_forbidden(world):
    world.github["forbidden"] = True


@given("origin is not a GitHub repository")
def no_origin(world):
    world.slug = ""


@given(parsers.parse('the variable "{name}" is "{value}"'))
def variable_is(world, name, value):
    world.github["variables"][(None, name)] = value


@given(parsers.parse('the variable "{name}" is ""'))
def variable_empty(world, name):
    world.github["variables"][(None, name)] = ""


@given(parsers.parse('the variable "{name}" is not set'))
def variable_unset(world, name):
    del world.github["variables"][(None, name)]


@given(parsers.parse('GitHub holds no secret "{name}"'))
def no_github_secret(world, name):
    world.github["secrets"] = {s for s in world.github["secrets"] if s[1] != name}


@given(parsers.parse('GitHub holds no variable "{name}"'))
def no_github_variable(world, name):
    world.github["variables"] = {k: v for k, v in world.github["variables"].items() if k[1] != name}


@given(parsers.parse('main is at "{sha}"'))
def main_at(world, sha):
    world.github["head"] = sha + "0" * 33


@given(parsers.parse('the last deploy run ended "{conclusion}"'))
def run_ended(world, conclusion):
    world.github["runs"]["workflow_run"][0]["conclusion"] = conclusion


@given(parsers.re(r'the unit "(?P<unit>[^"]+)" has a deploy of "(?P<sha>[^"]+)" on record, which '
                  r'(?:ended in "(?P<state>[^"]+)"|has not ended)(?P<held>, and holds it there)?'
                  r'(?:, as first asked for by (?P<asked>\d+))?(?:, and ends holds up to (?P<ends>\d+))?$'))
def on_record(world, unit, sha, state, held, asked, ends):
    world.github.setdefault("records", []).append(
        (f"deploy:{unit}", world.github["head"] if world.github["head"].startswith(sha) else sha + "0" * 33,
         state, {**({"hold": True} if held else {}), **({"asked": int(asked)} if asked else {}),
                 **({"ends": int(ends)} if ends else {})}))


@given("the deploy workflow never ran")
def never_ran(world):
    world.github["runs"] = {"push": [], "workflow_run": []}


# --- HTTP ---------------------------------------------------------------------------------


@given(parsers.parse('"{url}" answers {status:d}'))
def answers(world, url, status):
    world.http[url] = status


@given(parsers.parse('"{url}" does not answer in time'))
def times_out(world, url):
    world.http[url] = "timeout"


@given(parsers.parse('"{url}" refuses the connection'))
def refuses(world, url):
    world.http.pop(url)


@given("nothing answers on the network")
def no_network(world):
    world.http.clear()


# --- Bitwarden, through ./with-secrets ----------------------------------------------------------


def env_name(name: str) -> str:
    return pubbase.env_name(name)


VALUES = {"20 bytes": (CANARY + "k" * 9),
          "another value": f"{CANARY}-other",
          "64 hex digits": "5e" * 32,
          "base64 of 32 bytes": base64.b64encode(b"\x5e" * 32).decode(),
          "base64 of 16 bytes": base64.b64encode(b"\x5e" * 16).decode()}


@given(parsers.parse('Bitwarden\'s "{name}" is {what}'))
def bitwarden_is(world, name, what):
    world.env[env_name(name)] = VALUES[what]
    if CANARY not in VALUES[what]:
        world.values.append(VALUES[what])


@given(parsers.parse('Bitwarden has no "{name}"'))
def bitwarden_lacks(world, name):
    del world.env[env_name(name)]


@given("the environment is not ./with-secrets'")
def outside(world):
    del world.env[world.secrets_project]


@given(parsers.parse('the need "{need_id}" has the shape "{shape}"'))
def has_shape(world, need_id, shape):
    entry(world, need_id)["shape"] = shape


# --- budgets ----------------------------------------------------------------------------------


def builtin(kind: str):
    """The type the walk loads: pubrules's own, or pubsec's."""
    from pubdeploy.registry import types  # noqa: PLC0415
    return types()[kind]


@given(parsers.parse('the "{kind}" check\'s budget is {seconds:g} seconds'))
def budget(monkeypatch, kind, seconds):
    monkeypatch.setattr(builtin(kind), "budget", seconds)


@given(parsers.parse('the need "{need_id}" allows its check {seconds:g} seconds'))
def allows_check(world, need_id, seconds):
    entry(world, need_id)["check_seconds"] = seconds


@given(parsers.parse('the "{kind}" check takes {seconds:g} seconds'))
def slow_check_alone(monkeypatch, kind, seconds):
    t = builtin(kind)
    check = t.check

    def slow(need, ctx):
        time.sleep(seconds)
        return check(need, ctx)
    monkeypatch.setattr(t, "check", slow)


@given(parsers.parse('the "{kind}" check takes {seconds:g} seconds, and the walk waits for it'))
def slow_check(monkeypatch, kind, seconds):
    t = builtin(kind)
    check = t.check

    def slow(need, ctx):
        time.sleep(seconds)
        return check(need, ctx)
    monkeypatch.setattr(t, "check", slow)
    join = threading.Thread.join
    monkeypatch.setattr(threading.Thread, "join", lambda self, timeout=None: join(self))


# --- fulfilling ---------------------------------------------------------------------------------


@given(parsers.parse('"{answer}" is typed at the prompt'))
def typed(world, answer):
    world.answers.append(answer)


@given("the walk has no terminal")
def no_terminal(world):
    world.terminal = False


@given("the walk runs in GitHub Actions")
def in_actions(world):
    world.env["GITHUB_ACTIONS"] = "true"


@given("kubectl may write nothing")
def no_writes(world):
    world.cluster["refuse_writes"] = True


@given("the walk reads the cluster over the deploy channel")
def deploy_channel(world):
    world.channel = "deploy"


@given("the server has no secret-keys verb")
def no_secret_keys(world):
    world.cluster["secret_keys_verb"] = False


@given("no command runs on the server")
def no_admin(world):
    world.admin = False


@given(parsers.parse('a deploy run by hand ends "{conclusion}"'))
def dispatch_ends(world, conclusion):
    world.github["dispatch_ends"] = conclusion


@given("Bitwarden refuses every write")
def bitwarden_refuses(world):
    world.bitwarden_refuses = True


WRITES = ("apply", "rollout", "create", "wait")


@then("kubectl was given nothing to write")
def nothing_written(world):
    assert not world.cluster.get("stdin"), "kubectl was given a manifest"
    assert not [c for c in world.calls["kubectl"] if any(w in c for w in WRITES)], world.calls["kubectl"]


@then(parsers.parse('the cluster\'s Secret "{secret}" holds Bitwarden\'s "{name}" as "{key}"'))
def holds_bitwarden(world, secret, name, key):
    assert namespace(world)["secrets"][secret] == {key: world.env[env_name(name)].encode()}
    value = base64.b64encode(world.env[env_name(name)].encode())
    assert any(value in given for given in world.cluster["stdin"]), "the value did not come on standard input"


@then(parsers.parse('the cluster\'s Secret "{secret}" holds what Bitwarden was given for "{name}" as "{key}"'))
def holds_written(world, secret, name, key):
    assert namespace(world)["secrets"][secret][key] == world.written[name].encode()


@then("the write token was asked for once")
def token_once(world):
    assert sum("Bitwarden access token" in o for o in world.outputs) == 1, world.outputs


@then("the write token was never asked for")
def token_never(world):
    assert not any("Bitwarden access token" in o for o in world.outputs)


@then(parsers.parse('Bitwarden was given "{name}", {size:d} bytes'))
def bitwarden_given(world, name, size):
    assert len(world.written[name]) == size, world.written.keys()


@then(parsers.parse('Bitwarden was given nothing'))
def bitwarden_nothing(world):
    assert world.written == {}


@then(parsers.parse('the server ran "{command}"'))
def server_ran(world, command):
    assert command.split() in [argv for argv, _ in world.calls.get("server", [])], world.calls.get("server")


@then(parsers.parse('deploy.yml was run on "{branch}" once'))
def dispatched_once(world, branch):
    assert world.github.get("dispatches") == [("deploy.yml", branch)], world.github.get("dispatches")


@then(parsers.parse('the variable "{name}" is still "{value}"'))
def variable_still(world, name, value):
    assert world.github["variables"][(None, name)] == value


@then(parsers.parse('gh set "{kind}" "{name}"'))
def gh_set(world, kind, name):
    assert any(s[0] == kind and s[1] == name for s in world.calls["sent"]), world.calls["sent"]


@then(parsers.parse('a Job was made from the CronJob "{name}"'))
def job_made(world, name):
    assert any(j.startswith(f"{name}-pubrules-") for j in world.cluster.get("jobs", [])), world.cluster.get("jobs")


# --- the phase 2 types ------------------------------------------------------------------------------


@given("the service signs in with a client of example.eu")
def signs_in(world):
    (world.root.parent / "auth").mkdir(exist_ok=True)
    (world.root.parent / "auth" / "register-app.py").write_text("print('the registration')\n")
    (world.root.parent / "infra").mkdir(exist_ok=True)
    (world.root.parent / "infra" / "approvals.json").write_text("{}\n")
    world.block["needs"].append({"type": "auth.sign-in-client", "realm": "team", "roles": [{"name": "example"}],
                                 "auth": "https://auth.example.eu/realms/team", "domain": "example.eu",
                                 "state": "/root/.config/example-auth/team",
                                 "approvals": "../infra/approvals.json", "secret": {"name": "example-oidc"}})


@given(parsers.parse("the sign-in client's roles are {roles}"))
def client_roles(world, roles):
    entry(world, "auth.sign-in-client:example")["roles"] = value_of(roles)


@given(parsers.parse('the sign-in client\'s role "{name}" has a description of {count:d} characters'))
def role_described(world, name, count):
    need = next(n for n in world.block["needs"] if n.get("type") == "auth.sign-in-client")
    next(r for r in need["roles"] if r["name"] == name)["description"] = "d" * count


@given(parsers.parse('the sign-in client names its one role as version 1 did, "{name}"'))
def client_role_v1(world, name):
    need = entry(world, "auth.sign-in-client:example")
    del need["roles"]
    need["role"] = name


@then(parsers.parse('register-app.py was given the roles {names}'))
def given_roles(world, names):
    wanted = [n.strip().strip('"') for n in names.replace(" and ", ", ").split(",")]
    runs = [argv for argv, _ in world.calls["server"] if argv[:3] == ["python3", "-I", "-"] and argv[3] == "--state-dir"]
    assert runs, world.calls["server"]
    for argv in runs:
        assert [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == "--role"] == wanted, argv


@given(parsers.re(r'the client is "(?P<status>[a-z]+)"$'))
def client_is(world, status):
    world.auth = {"status": status}


@given(parsers.re(r'the client lacks this site.s (?P<what>redirect|role)$'))
def client_lacks(world, what):
    world.site = {"redirect", "logout", "role"} - {what} - ({"logout"} if what == "redirect" else set())


@given("the client cannot be read for this site")
def client_unreadable(world):
    world.site = None


@given(parsers.parse('the client is "waiting", with the record "{name}" "{value}"'))
def client_waits(world, name, value):
    world.auth = {"status": "waiting", "record": {"name": name, "value": value}}


@given(parsers.parse('the Secret "{secret}" holds the client'))
def holds_client(world, secret):
    namespace(world)["secrets"][secret] = {"client-id": f"{CANARY}-id".encode(),
                                           "client-secret": f"{CANARY}-secret".encode()}


@then(parsers.parse('register-app.py came on the server\'s standard input, with "{flag}"'))
def script_on_stdin(world, flag):
    runs = [(argv, given) for argv, given in world.calls["server"] if argv[:3] == ["python3", "-I", "-"]
            and argv[3] == "--state-dir"]
    assert runs and all(given == b"print('the registration')\n" for _, given in runs), runs
    assert any(flag in argv for argv, _ in runs), runs


@then(parsers.parse('the approvals file holds "{value}"'))
def approvals_hold(world, value):
    assert json.loads((world.root.parent / "infra" / "approvals.json").read_text()) == {"@": value}


TENANTS_PATH = "repos/example-org/storage/contents/tenants.json"


def tenants(world, given):
    world.github.setdefault("others", {})[TENANTS_PATH] = {
        "content": base64.b64encode(json.dumps(given).encode()).decode(), "encoding": "base64"}


@given("the service is a private tenant of the storage")
def tenant(world):
    world.block["needs"].append({"type": "storage.tenant", "name": "example", "storage": "example-org/storage",
                                 "url": "https://files.example.eu", "read": ["k8s:example/app"], "private": True})
    world.tenants = {"example": {"private": True, "read": ["k8s:example/app"], "write": ["k8s:example/app"]}}
    tenants(world, world.tenants)
    world.http["https://files.example.eu/example/list?prefix=f/"] = 401


@given("the service is a public tenant of the storage")
def public_tenant(world):
    world.block["needs"].append({"type": "storage.tenant", "name": "example", "storage": "example-org/storage",
                                 "url": "https://files.example.eu", "write": ["k8s:example/app"], "private": False})
    world.tenants = {"example": {"private": False, "write": ["k8s:example/app"]}}
    tenants(world, world.tenants)
    # Storage never lists a public tenant, and says so with 405 (404: no such tenant).
    world.http["https://files.example.eu/example/list?prefix=f/"] = 405


@given(parsers.parse('the storage\'s tenants.json has no "{name}"'))
def no_tenant(world, name):
    del world.tenants[name]
    tenants(world, world.tenants)


@given(parsers.parse('the storage\'s tenant "{name}" says it is public'))
def says_public(world, name):
    world.tenants[name]["private"] = False
    tenants(world, world.tenants)


@given(parsers.parse('the storage\'s tenant "{name}" does not say whether it is private'))
def says_nothing(world, name):
    del world.tenants[name]["private"]
    tenants(world, world.tenants)


@given(parsers.parse('the storage\'s tenant "{name}" lets nothing read'))
def no_readers(world, name):
    world.tenants[name]["read"] = []
    tenants(world, world.tenants)


ENTRY_PATH = "repos/example-org/releases/actions/variables/RELEASE_STATE"


def release_state(world, state):
    world.github.setdefault("others", {})[ENTRY_PATH] = {"name": "RELEASE_STATE", "value": json.dumps(state)}


@given("another repository's variable holds the entry")
def entry_held(world):
    world.block["needs"].append({"type": "github.variable-entry", "repository": "example-org/releases",
                                 "variable": "RELEASE_STATE", "path": "/evaluator", "value": {"version": "1.2.0"}})
    world.state = {"evaluator": {"version": "1.2.0"}, "other": {"token": CANARY}}
    release_state(world, world.state)


@given("the variable's entry is not there")
def entry_gone(world):
    del world.state["evaluator"]
    release_state(world, world.state)


@given("the variable's entry is another value")
def entry_other(world):
    world.state["evaluator"] = {"version": CANARY}
    release_state(world, world.state)


@given(parsers.parse('the CronJob "{name}" is suspended'))
def cronjob_suspended(world, name):
    namespace(world)["cronjob"][name]["spec"]["suspend"] = True


@given(parsers.parse('the CronJob "{name}" runs on "{schedule}"'))
def cronjob_schedule(world, name, schedule):
    namespace(world)["cronjob"][name]["spec"]["schedule"] = schedule


# --- units ---------------------------------------------------------------------------------------


@given(parsers.parse('the deploy block has the unit "{unit}", in "{ns}", from "{overlay}", gated by "{gate}"'))
def has_unit(world, unit, ns, overlay, gate):
    world.block.setdefault("units", {})[unit] = {"namespace": ns, "overlay": overlay, "gate": gate}
    (world.root / overlay).mkdir(exist_ok=True)
    (world.root / overlay / "kustomization.yaml").write_text("resources: []\n")


@when(parsers.parse('I load the plan for the unit "{unit}"'))
def load_unit(world, unit):
    world.plan = load(world.root, world.config, world.context(unit=unit), unit=unit)
    assert not world.plan.problems, world.plan.problems


@then(parsers.parse('the journals are of the units "{units}"'))
def journals_of(world, units):
    documents = world.journal if isinstance(world.journal, list) else [world.journal]
    assert [d["service"]["unit"] for d in documents] == units.split(", ")
    for d in documents:
        assert validate(d, journal_schema()) == []


@then(parsers.parse('the journal of "{unit}" says "{need_id}" is {state}'))
def journal_of_says(world, unit, need_id, state):
    document = next(d for d in world.journal if d["service"]["unit"] == unit)
    assert next(n for n in document["needs"] if n["id"] == need_id)["state"] == state


def caller(version: str, deploys: str, push: bool, dispatch: bool = True) -> str:
    lines = "".join(f"        {line.strip()}\n" for line in deploys.split(";"))
    on = "on:\n  push: { branches: [main] }\n" if push else (
        "on:\n  workflow_run: { workflows: [main], types: [completed], branches: [main] }\n"
        + ("  workflow_dispatch: {}\n" if dispatch else ""))
    permissions = "permissions: { contents: read, packages: write }\n" if push else (
        "permissions: { actions: read, contents: read, deployments: write, packages: write }\n")
    return (f"name: deploy\n{on}{permissions}jobs:\n  deploy:\n"
            f"    uses: example-org/pubdeploy/.github/workflows/k8s-deploy.yml@{version}\n"
            f"    with:\n      image: ghcr.io/example-org/example\n      deploys: |\n{lines}    secrets: inherit\n")


@given(parsers.re(r'the deploy workflow calls k8s-deploy.yml "(?P<version>[^"]+)" deploying "(?P<deploys>[^"]+)"'
                  r'(?P<push>, on push)?(?P<only>, on workflow_run alone)?$'))
def calls_k8s_deploy(world, version, deploys, push, only):
    (world.root / ".github" / "workflows" / "deploy.yml").write_text(caller(version, deploys, bool(push), not only))


@given(parsers.re(r'image.yml calls k8s-image.yml for the image "(?P<image>[^"]+)", on push to (?P<branch>\w+)'
                  r'(?:, after one for "(?P<first>[^"]+)")?(?:, checked by "(?P<check>[^"]+)")?$'))
def calls_k8s_image(world, image, branch, first, check):
    call = ("    uses: example-org/pubdeploy/.github/workflows/k8s-image.yml@v0.1.0\n"
            "    with:\n      image: {}\n")
    (world.root / ".github" / "workflows" / "image.yml").write_text(
        f"name: image\non:\n  push: {{ branches: [{branch}] }}\njobs:\n"
        + (f"  first:\n{call.format(first)}" if first else "")
        + f"  image:\n{call.format(image)}" + (f"      check: {check}\n" if check else ""))


@given(parsers.parse('"{file}" calls k8s-patch.yml for the image "{image}" deploying "{deploys}", on "{on}"'))
def calls_k8s_patch(world, file, image, deploys, on):
    lines = "".join(f"        {line.strip()}\n" for line in deploys.split(";"))
    (world.root / ".github" / "workflows" / file).write_text(
        f"name: patch\non: {on}\njobs:\n  patch:\n"
        "    uses: example-org/pubdeploy/.github/workflows/k8s-patch.yml@v0.1.0\n"
        f"    with:\n      image: {image}\n      deploys: |\n{lines}")


@given(parsers.parse('it takes "{takes}" by hand and passes on "{passes}"'))
def takes_by_hand(world, takes, passes):
    path = world.root / ".github" / "workflows" / "deploy.yml"
    found = yaml.safe_load(path.read_text())
    found["on"] = {**(found.pop("on", None) or found.pop(True)),
                   "workflow_dispatch": {"inputs": {name: {"default": ""} for name in takes.split(", ")}}}
    for job in found["jobs"].values():
        job["with"] |= {name: f"${{{{ inputs.{name} || '' }}}}" for name in passes.split(", ")}
    path.write_text(yaml.safe_dump(found))


@given("it calls k8s-deploy.yml for another image too")
def deploys_another(world):
    path = world.root / ".github" / "workflows" / "deploy.yml"
    found = yaml.safe_load(path.read_text())
    [job] = found["jobs"].values()
    found["jobs"]["another"] = {**job, "with": {name: given for name, given in job["with"].items() if name != "deploys"}}
    path.write_text(yaml.safe_dump(found))


@given(parsers.parse('it deploys with "{workflow}"'))
def patch_deploys_with(world, workflow):
    with (world.root / ".github" / "workflows" / "patch.yml").open("a") as f:
        f.write(f"      workflow: {workflow}\n")


@given(parsers.parse('the unit "{unit}" is from "{source}"'))
def unit_from(world, unit, source):
    world.block["units"][unit]["from"] = source


@given(parsers.parse('the deploy block\'s release_workflow is "{name}"'))
def release_workflow_named(world, name):
    world.block["release_workflow"] = name


@given(parsers.re(r'the release workflow(?: "(?P<name>[^"]+)")? calls k8s-deploy-release.yml "(?P<version>[^"]+)" '
                  r'deploying "(?P<deploys>[^"]+)"(?P<push>, on push)?$'))
def calls_k8s_deploy_release(world, name, version, deploys, push):
    (world.root / ".github" / "workflows" / (name or "deploy-live.yml")).write_text(
        release_caller(version, deploys, bool(push)))


def release_caller(version: str, deploys: str, push: bool) -> str:
    lines = "".join(f"        {line.strip()}\n" for line in deploys.split(";"))
    on = "on:\n  push: { branches: [main] }\n" if push else (
        "on:\n  workflow_dispatch:\n    inputs:\n"
        "      version: { description: The version, type: string, required: true }\n")
    return (f"name: deploy-live\n{on}permissions: {{ actions: write, contents: read, deployments: write, packages: write }}\n"
            f"jobs:\n  deploy:\n"
            f"    uses: example-org/pubdeploy/.github/workflows/k8s-deploy-release.yml@{version}\n"
            f"    with:\n      version: ${{{{ inputs.version }}}}\n      package: example\n"
            f"      image: ghcr.io/example-org/example\n      deploys: |\n{lines}    secrets: inherit\n")


@when("I check the workflow against the units")
def check_units(world):
    from pubdeploy.units import problems as unit_problems  # noqa: PLC0415
    world.problems = unit_problems(world.root, world.block)


@then(parsers.parse('the problem names "{first}", "{second}" and "{third}"'))
def problem_names(world, first, second, third):
    assert all(line in world.problems[0] for line in (first, second, third)), world.problems


# --- the journal in storage -------------------------------------------------------------------------


@given(parsers.parse('storage holds the head "{path}" at "{etag}"'))
def head_at(world, path, etag):
    world.storage["heads"][path] = etag


@given("another walk moves the head first, once")
def race(world):
    world.storage["race"] = True


@given("storage refuses every write")
def storage_refuses(world):
    world.storage["refuse"] = True


@given("there is no storage token")
def no_storage_token(world):
    del world.env["PUBRULES_STORAGE_TOKEN"]


@then(parsers.parse('storage was given a deploy-journal/2 document as a file of "{tenant}"'))
def storage_given(world, tenant):
    (given_tenant, document), = world.storage["files"]
    assert given_tenant == tenant and validate(document, journal_schema()) == []


@then(parsers.parse('the head "{path}" was moved If-Match "{etag}"'))
def moved(world, path, etag):
    assert world.storage["moves"] == [(path, "file-1", etag)], world.storage["moves"]


@then(parsers.parse('the head was moved twice, the second time If-Match "{etag}"'))
def moved_twice(world, etag):
    assert len(world.storage["moves"]) == 2 and world.storage["moves"][1][2] == etag, world.storage["moves"]


@then(parsers.parse('the journal\'s service is the unit "{unit}"'))
def journal_unit(world, unit):
    assert world.journal["service"]["unit"] == unit


@then(parsers.parse('the journal\'s walk is a "{mode}"'))
def journal_mode(world, mode):
    assert world.journal["walk"]["mode"] == mode


@then(parsers.parse('the journal grades "{first}" "{grade}" and "{second}" "{other}"'))
def journal_grades(world, first, grade, second, other):
    grades = {n["id"]: n["grade"] for n in world.journal["needs"]}
    assert (grades[first], grades[second]) == (grade, other), grades


@then("the journal fulfilled nothing")
def fulfilled_nothing(world):
    assert not any(n["fulfilled"] for n in world.journal["needs"])


@then(parsers.parse('the journal fulfilled "{need_id}" only'))
def fulfilled_only(world, need_id):
    assert [n["id"] for n in world.journal["needs"] if n["fulfilled"]] == [need_id]


@given(parsers.parse('the Job "{job}", made from it by hand, completed {hours:d} hours ago'))
def job_completed(world, job, hours):
    namespace(world).setdefault("job", []).append({"metadata": {"name": job}, "status": {
        "succeeded": 1, "completionTime": (NOW - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")}})


@given(parsers.parse('the admin manifests also hold a ServiceAccount "{account}" in "{ns}" and a ClusterRole "{role}"'))
def manifests_hold_more(world, account, ns, role):
    path = world.root / "k8s/admin/network-policy.yaml"
    path.write_text(path.read_text() + f"""---
apiVersion: v1
kind: ServiceAccount
metadata: {{name: {account}, namespace: {ns}}}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: {{name: {role}}}
rules: []
""")


@then(parsers.parse('kubectl was asked once in "{ns}" about the manifests\' {count:d} objects'))
def asked_once(world, ns, count):
    gets = [c for c in world.calls["kubectl"] if c[:3] == ["-n", ns, "get"] and "--ignore-not-found" in c]
    assert len(gets) == 1, gets
    assert len([a for a in gets[0] if "/" in a]) == count, gets[0]


@given("the cluster's objects differ from the manifests")
def objects_differ(world):
    world.cluster["diff_code"] = 1
    # kubectl diff names its live and merged copies under its own temporary
    # directory; the paths are only text here, and nothing reads them.
    world.cluster["diff_out"] = ("diff -u -N LIVE-1/networking.k8s.io.v1.NetworkPolicy.example.page-only "
                                 "MERGED-1/networking.k8s.io.v1.NetworkPolicy.example.page-only\n-  a\n+  b\n")


@given("the cluster refuses a server-side dry run")
def dry_run_refused(world):
    world.cluster["diff_code"] = 2
    world.cluster["diff_err"] = 'Error from server (Forbidden): cannot patch resource "networkpolicies"'


@given("the cluster's objects were applied client-side")
def client_side(world):
    world.cluster["client_side_owned"] = True


@given(parsers.parse('the "{kind}" fulfil is blocked, "{summary}"'))
def fulfil_blocked(monkeypatch, kind, summary):
    from pubdeploy.model import Result  # noqa: PLC0415
    monkeypatch.setattr(builtin(kind), "fulfil", lambda need, ctx: Result("blocked", summary, fix="grant the role"))
