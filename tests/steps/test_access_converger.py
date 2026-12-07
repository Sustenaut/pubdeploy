"""Steps for the access converger: access.declared/desired/plan, and the auth.access need over
fake GitHub and admin-channel answers."""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path

import pytest
from pubdeploy import access
from pubdeploy.model import Context, Need, Ran
from pubdeploy.testing.world import refused as gh_refused
from pubdeploy.types.auth import Access
from pytest_bdd import given, parsers, scenarios, then, when

# Every scenario runs in the deploy world, under its canary (pubdeploy.testing).
pytestmark = pytest.mark.usefixtures("world")

scenarios("access-converger.feature")

OWNER = "example-org"
CLIENT = "example.eu"
CONTROLLER = "owner@example.eu"
PARAMS = {"realm": "team", "client": CLIENT, "admin": "http://127.0.0.1:30180",
          "admin_secret": {"namespace": "auth", "name": "auth-secrets", "key": "config-client-secret"},
          "converge": "converge.py"}


@pytest.fixture
def org():
    return {"repos": {}, "sets": {}, "people": {}, "live": None, "before": None, "refused": set(),
            "server": [], "gh": [], "want": None, "problems": [], "notes": [], "plan": None, "result": None}


def need_of(repo: str, client: str, roles: list) -> dict:
    if repo == "storage":
        return {"type": "auth.permissions", "realm": "team", "client": client, "roles": roles}
    return {"type": "auth.sign-in-client", "realm": "team", "domain": client, "roles": roles}


@given(parsers.parse('the repository "{repo}" declares on "{client}" the roles {roles}'))
def repo_declares(org, repo, client, roles):
    org["repos"][repo] = {"deploy": {"needs": [need_of(repo, client, json.loads(roles))]}}


@given(parsers.parse("the people are {people}"))
def people_are(org, people):
    org["people"] = json.loads(people)


@given(parsers.parse("the access sets are {sets}"))
def sets_are(org, sets):
    org["sets"] = json.loads(sets)


def block(org) -> dict:
    return {"version": 1, "controllers": [CONTROLLER], "sets": org["sets"], "people": org["people"]}


def work_out(org) -> dict:
    roles, clashes = access.declared(org["repos"], "team", CLIENT)
    want, problems, notes = access.desired(roles, block(org), CLIENT)
    org.update(want=want, problems=clashes + problems, notes=notes)
    return want


@when("the converger works out what the realm should hold")
def works_out(org):
    work_out(org)


@then(parsers.parse('a problem is "{text}"'))
def a_problem(org, text):
    assert text in org["problems"], org["problems"]


@then("there is no problem")
def no_problem(org):
    assert org["problems"] == [], org["problems"]


@then(parsers.parse('it notes "{text}"'))
def notes(org, text):
    assert text in org["notes"], org["notes"]


def names(text: str) -> list[str]:
    return [n.strip() for n in text.split(",") if n.strip()]


@then(parsers.parse('the set "{name}" holds "{roles}" with the members "{members}"'))
def set_holds(org, name, roles, members):
    entry = org["want"]["sets"][name]
    assert entry["permissions"] == names(roles) and entry["members"] == names(members), entry


@then(parsers.parse('the set "{name}" is described "{text}"'))
def set_described(org, name, text):
    assert org["want"]["sets"][name]["description"] == text


def live(org) -> dict:
    if org["live"] is None:
        want = work_out(org)
        people = {a: {"enabled": True, "removed": None, "controller": False, "sets": []}
                  for e in want["sets"].values() for a in e["members"]}
        people[CONTROLLER] = {"enabled": True, "removed": None, "controller": True, "sets": []}
        org["live"] = {"roles": dict(want["roles"]),
                       "sets": {n: {"description": e["description"], "permissions": list(e["permissions"]),
                                    "members": list(e["members"]), "other": False} for n, e in want["sets"].items()},
                       "people": people}
    return org["live"]


@given("the realm holds what the config wants")
def realm_holds(org):
    org["live"] = None
    live(org)


@given("that is what was last applied")
def last_applied(org):
    org["before"] = copy.deepcopy({"sets": {n: {"permissions": e["permissions"], "members": e["members"]}
                                            for n, e in live(org)["sets"].items()}})


@given(parsers.parse('the realm\'s set "{name}" has no members'))
def no_members(org, name):
    live(org)["sets"][name]["members"] = []


@given(parsers.parse('the realm\'s set "{name}" also has the member "{address}"'))
def also_member(org, name, address):
    live(org)["sets"][name]["members"].append(address)
    live(org)["people"][address] = {"enabled": True, "removed": None, "controller": False, "sets": [name]}


@given(parsers.parse('the realm\'s set "{name}" also holds "{role}"'))
def also_holds(org, name, role):
    live(org)["sets"][name]["permissions"].append(role)


@given(parsers.parse('the realm has the account "{address}"'))
def has_account(org, address):
    live(org)["people"][address] = {"enabled": True, "removed": None, "controller": False, "sets": []}


@given(parsers.parse('the realm has the switched-off account "{address}"'))
def switched_off(org, address):
    live(org)["people"][address] = {"enabled": False, "removed": None, "controller": False, "sets": []}


@given(parsers.parse('the realm also has the set "{name}" and the permission "{role}"'))
def also_set_and_role(org, name, role):
    live(org)["sets"][name] = {"description": "", "permissions": [], "members": [], "other": False}
    live(org)["roles"][role] = ""


@given(parsers.parse('the realm\'s controller is "{address}"'))
def controller_is(org, address):
    for person in live(org)["people"].values():
        person["controller"] = False
    live(org)["people"][address] = {"enabled": True, "removed": None, "controller": True, "sets": []}


@when("the converger plans")
def plans(org):
    work_out(org)
    org["plan"] = access.plan(org["want"], live(org), org["before"])


@then("it plans no operation")
def no_operation(org):
    assert org["plan"]["operations"] == [], org["plan"]["operations"]


@then("it reports nothing")
def reports_nothing(org):
    assert org["plan"]["reports"] == [], org["plan"]["reports"]


@then(parsers.parse('it plans "{line}"'))
def plans_line(org, line):
    assert line in [o["line"] for o in org["plan"]["operations"]], org["plan"]["operations"]


@then(parsers.parse('it reports "{line}"'))
def reports_line(org, line):
    assert line in org["plan"]["reports"], org["plan"]["reports"]


@then(parsers.parse('it plans nothing for "{address}"'))
def nothing_for(org, address):
    assert not [o for o in org["plan"]["operations"] if o.get("email") == address], org["plan"]["operations"]


# The need, over fakes: GitHub answers each repository's pubrules.json and the deployments; the
# admin channel answers --status with the realm, and takes a plan.

@given(parsers.parse('GitHub refuses to show the repository "{repo}"'))
def refuses(org, repo):
    org["refused"].add(repo)


def context(org, root: Path) -> Context:
    def gh(method: str, path: str, body=None):
        org["gh"].append((method, path, body))
        for repo, config in org["repos"].items():
            if path == f"repos/{OWNER}/{repo}/contents/pubrules.json":
                if repo in org["refused"]:
                    raise gh_refused(method, path, "HTTP 403: refused")
                return {"content": base64.b64encode(json.dumps(config).encode()).decode()}
        if path.startswith(f"repos/{OWNER}/release-state/deployments?"):
            return []
        if method == "POST" and path == f"repos/{OWNER}/release-state/deployments":
            return {"id": 7}
        if method == "POST" and path.endswith("/statuses"):
            return {"state": "success"}
        raise AssertionError(f"unexpected GitHub call {method} {path}")

    def server(args: list[str], stdin: bytes | None) -> Ran:
        org["server"].append((args, stdin))
        if "--status" in args:
            return Ran(0, json.dumps(live(org)))
        plan = json.loads(json.loads(stdin.split(b"\n", 1)[0].decode().split("loads(", 1)[1].rsplit(")", 1)[0]))
        for op in plan["operations"]:  # the stand-in realm takes what it is given
            if op["op"] == "join":
                live(org)["sets"][op["set"]]["members"].append(op["email"])
        return Ran(0, "done\n")

    state = {"owner": OWNER, "repos": {r: {"project": "p", "board": True, "protect": True, "govern": False,
                                           "deploy": True} for r in org["repos"]}, "access": block(org)}
    (root / "state.json").write_text(json.dumps(state))
    (root / "converge.py").write_text("# the script\n")
    return Context.for_tests(root=root, gh=gh, server=server, slug=f"{OWNER}/release-state",
                             block={"needs": []})


@when("the auth.access need is checked")
def need_checked(org, world):
    live(org)
    org["result"] = Access().check(Need("auth.access", "team", dict(PARAMS)), context(org, world.root))


@when("the auth.access need is fulfilled")
def need_fulfilled(org, world):
    live(org)
    org["result"] = Access().fulfil(Need("auth.access", "team", dict(PARAMS)), context(org, world.root))


@then(parsers.parse('its state is "{state}"'))
def its_state(org, state):
    assert org["result"].state == state, org["result"]


@then(parsers.parse('its details hold "{line}"'))
def details_hold(org, line):
    assert line in org["result"].details, org["result"].details


@then(parsers.parse('its summary says "{text}"'))
def summary_says(org, text):
    assert text in org["result"].summary, org["result"]


@then("the admin channel ran access-converge.py --status, its secret set on the server and named on no command line")
def ran_status(org):
    args, stdin = org["server"][0]
    assert args[:2] == ["sh", "-c"] and "--status" in args and stdin == b"# the script\n", args
    assert '"$(k3s kubectl' in args[2] and "auth-secrets" in args, args


@then("the admin channel was given the plan on standard input, not on the command line")
def plan_on_stdin(org):
    applied = [(a, s) for a, s in org["server"] if "--status" not in a]
    assert len(applied) == 1, org["server"]
    args, stdin = applied[0]
    assert stdin.startswith(b"PLAN = ") and b"anna@example.org" in stdin, stdin[:200]
    assert not any("anna@example.org" in a for a in args), args


@then(parsers.parse('a deployment in the environment "{environment}" was recorded with a success status'))
def deployment_recorded(org, environment):
    made = [b for m, p, b in org["gh"] if m == "POST" and p.endswith("/deployments")]
    assert made and made[0]["environment"] == environment, org["gh"]
    assert [b for m, p, b in org["gh"] if m == "POST" and p.endswith("/statuses") and b["state"] == "success"]
