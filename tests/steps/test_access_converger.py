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
            "server": [], "gh": [], "want": None, "problems": [], "notes": [], "plan": None, "result": None,
            "deployments": [], "status": None, "script": True, "state": None, "apply_fails": False, "env": {}, "plane": False, "extra": {}}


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


@given(parsers.parse('the state file has deploy off for "{repo}"'))
def undeployed(org, repo):
    org.setdefault("undeployed", set()).add(repo)


@given(parsers.parse('the state file lists "{repo}", which has no pubrules.json'))
def bare(org, repo):
    org.setdefault("listed", {})[repo] = True


@given(parsers.parse('the state file lists "{repo}", which GitHub does not show'))
def gone(org, repo):
    org.setdefault("listed", {})[repo] = False


def context(org, root: Path) -> Context:
    def gh(method: str, path: str, body=None):
        org["gh"].append((method, path, body))
        for repo, config in org["repos"].items():
            if path == f"repos/{OWNER}/{repo}/contents/pubrules.json":
                if repo in org["refused"]:
                    raise gh_refused(method, path, "HTTP 403: refused")
                return {"content": base64.b64encode(json.dumps(config).encode()).decode()}
        for repo, exists in org.get("listed", {}).items():
            if path == f"repos/{OWNER}/{repo}/contents/pubrules.json" or (path == f"repos/{OWNER}/{repo}"
                                                                          and not exists):
                raise gh_refused(method, path, "HTTP 404: Not Found (HTTP 404)")
            if path == f"repos/{OWNER}/{repo}":
                return {"name": repo}
        if org["plane"] and path.startswith(f"repos/{OWNER}/auth"):
            if "auth" in org["refused"]:
                raise gh_refused(method, path, "HTTP 403: refused")
            if path == f"repos/{OWNER}/auth":
                return {"default_branch": "main"}
            if path == f"repos/{OWNER}/auth/commits/main":
                return {"sha": "a" * 40}
            if path == f"repos/{OWNER}/auth/contents/access-converge.py?ref={'a' * 40}":
                return {"content": base64.b64encode(b"# the script from GitHub\n").decode()}
        if path.startswith(f"repos/{OWNER}/release-state/deployments"):

            if "deployments" in org["refused"] or (method == "POST" and "record" in org["refused"]):
                raise gh_refused(method, path, "HTTP 403: refused")
            if method == "GET" and "?" in path and "/statuses" not in path:
                return org["deployments"]
            if method == "GET":
                return [{"state": "success"}]
            if path.endswith("/statuses"):
                return {"state": "success"}
            return {"id": 7}
        raise AssertionError(f"unexpected GitHub call {method} {path}")

    def server(args: list[str], stdin: bytes | None) -> Ran:
        org["server"].append((args, stdin))
        if "--status" in args:
            if org["status"] is not None:
                return Ran(org["status"][0], "", org["status"][1])
            return Ran(0, json.dumps(live(org)))
        if "--remove" in args:
            who = args[args.index("--remove") + 1]
            if who == args[args.index("--by") + 1]:
                return Ran(1, "", "refused: nobody removes themselves")
            return Ran(0, f"took {who} out of the set data\nswitched {who} off and stamped it removed\n")
        if "--restore" in args:
            who = args[args.index("--restore") + 1]
            if who == "anna@example.org":
                return Ran(1, "", "refused: anna@example.org was not removed by Remove person")
            return Ran(0, f"switched {who} on again and took the removed stamp away\nsent {who} a new invitation\n")
        if "--resend" in args:
            who = args[args.index("--resend") + 1]
            return Ran(0, f"sent {who} the invitation again\n")
        if org["apply_fails"]:
            return Ran(1, "put anna@example.org in the set data\n", "refused: no")
        plan = json.loads(json.loads(stdin.split(b"\n", 1)[0].decode().split("loads(", 1)[1].rsplit(")", 1)[0]))
        for op in plan["operations"]:  # the stand-in realm takes what it is given
            if op["op"] == "join":
                live(org)["sets"][op["set"]]["members"].append(op["email"])
        return Ran(0, "done\n")

    repos = {r: {"project": "p", "board": True, "protect": True, "govern": False,
                 "deploy": r not in org.get("undeployed", set())} for r in [*org["repos"], *org.get("listed", {})]}
    state = {"owner": OWNER, "repos": repos, "access": block(org)}
    (root / "state.json").write_text(org["state"] if org["state"] is not None else json.dumps(state))
    if org["script"]:
        (root / "converge.py").write_text("# the script\n")
    if org["plane"]:  # the engine's pod or its Job: no admin channel, commands in the walk's process
        return Context.for_tests(root=root, gh=gh, here=server, slug=f"{OWNER}/release-state",
                                 block={"needs": []}, env=org["env"])
    if org["env"].get("PUBRULES_PLANE"):
        return Context.for_tests(root=root, gh=gh, slug=f"{OWNER}/release-state", block={"needs": []}, env=org["env"])
    return Context.for_tests(root=root, gh=gh, server=server, slug=f"{OWNER}/release-state",
                             block={"needs": []}, env=org["env"])


@when("the auth.access need is checked")
def need_checked(org, world):
    live(org)
    org["result"] = Access().check(Need("auth.access", "team", {**PARAMS, **org["extra"]}), context(org, world.root))


@when("the auth.access need is fulfilled")
def need_fulfilled(org, world):
    live(org)
    org["result"] = Access().fulfil(Need("auth.access", "team", {**PARAMS, **org["extra"]}), context(org, world.root))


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


@then("it is not the fulfil's to fix")
def not_fixable(org):
    assert org["result"].fixable is False, org["result"]


@given("that is what was last applied, recorded as a deployment")
def applied_deployment(org):
    sets = {n: {"permissions": e["permissions"], "members": e["members"]} for n, e in live(org)["sets"].items()}
    org["deployments"] = [{"id": 3, "sha": "b" * 40, "payload": json.dumps({"sets": sets})}]


@then(parsers.parse('the record of what was applied was amended at its commit, without "{address}" in any set'))
def amended(org, address):
    made = [b for m, p, b in org["gh"] if m == "POST" and p.endswith("/deployments")]
    assert len(made) == 1 and made[0]["ref"] == "b" * 40 and made[0]["environment"] == "access", made
    assert not [n for n, e in made[0]["payload"]["sets"].items() if address in e["members"]], made[0]["payload"]
    assert [b for m, p, b in org["gh"] if m == "POST" and p.endswith("/statuses") and b["state"] == "success"]


@given("GitHub refuses to show the deployments")
def refuses_deployments(org):
    org["refused"].add("deployments")


@given("GitHub refuses to record deployments")
def refuses_record(org):
    org["refused"].add("record")


@given(parsers.parse('the admin channel answers --status with exit {code:d} and "{said}"'))
def status_answer(org, code, said):
    org["status"] = (code, said)


@given("there is no access-converge.py")
def no_script(org):
    org["script"] = False


@given(parsers.parse("the state file is {text}"))
def state_file(org, text):
    org["state"] = text


@given("the realm refuses the plan after one change")
def apply_fails(org):
    org["apply_fails"] = True


@then("no deployment was recorded")
def no_deployment(org):
    assert not [p for m, p, _ in org["gh"] if m == "POST"], org["gh"]


@then(parsers.parse('its details hold a line starting "{text}"'))
def details_start(org, text):
    assert any(d.startswith(text) for d in org["result"].details), org["result"].details


@given(parsers.parse("the checkout's .git is {git}"))
def checkout_git(world, git):
    root = world.root / "checkout"
    root.mkdir()
    org_git = root / ".git"
    sha = git.split()[-1]
    if git.startswith("detached"):
        org_git.mkdir()
        (org_git / "HEAD").write_text(sha + "\n")
    elif "loose" in git:
        (org_git / "refs" / "heads").mkdir(parents=True)
        (org_git / "HEAD").write_text("ref: refs/heads/main\n")
        (org_git / "refs" / "heads" / "main").write_text(sha + "\n")
    elif "packed" in git:
        org_git.mkdir()
        (org_git / "HEAD").write_text("ref: refs/heads/main\n")
        (org_git / "packed-refs").write_text(f"# pack-refs with: peeled\n{sha} refs/heads/main\n")
    world.checkout = root


@when("the converger reads the checkout's commit")
def reads_commit(org, world):
    from pubdeploy.types.auth import head_commit
    org["commit"] = head_commit(world.checkout)


@then(parsers.parse('the checkout\'s commit is "{commit}"'))
def checkout_commit(org, commit):
    assert org["commit"] == (None if commit == "none" else commit)


@given("the walk runs in the engine, on the plane")
def on_plane(org):
    org["env"] = {"PUBRULES_PLANE": "1"}


@then(parsers.parse('its fix says "{text}"'))
def fix_says(org, text):
    assert text in (org["result"].fix or ""), org["result"]


@given(parsers.parse("the need reaches the realm on the plane at {url}, the script from {script}"))
def on_plane(org, url, script):
    org["plane"] = True
    org["env"] = {"PUBRULES_PLANE": "1"}
    org["extra"] = {"cluster_admin": url, "script": script.replace("OWNER", OWNER)}


@given("the walk was given the reader's secret")
def reader_secret(org):
    org["env"]["AUTH_ACCESS_READER_SECRET"] = "r"


@given("GitHub refuses to show the auth repository")
def auth_refused(org):
    org["refused"].add("auth")


@then(parsers.parse('every command ran in the walk\'s process as "{who}", with the script from GitHub'))
def ran_here(org, who):
    assert org["server"], "nothing ran"
    for args, stdin in org["server"]:
        assert args[:2] == ["sh", "-c"], args
        shell = args[2]
        if who == "the reader":
            assert "KEYCLOAK_ADMIN_URL" in shell and "kubectl" not in shell and args[-1] == "--reader", args
        else:
            assert "kubectl -n" in shell and "--reader" not in args, args
            assert args[4:7] == ["auth", "auth-secrets", "config-client-secret"], args
        assert stdin.endswith(b"# the script from GitHub\n"), stdin[-60:]


@then("no secret is on any command line")
def no_secret_argv(org):
    for args, _ in org["server"]:
        joined = " ".join(args[3:])
        assert "AUTH_ACCESS_READER_SECRET=" not in joined and "CLIENT_SECRET=" not in joined, args


@when(parsers.parse('"{by}" removes "{address}" through the auth.access need'))
def removes(org, world, by, address):
    org["result"] = Access().person(Need("auth.access", "team", {**PARAMS, **org["extra"]}), context(org, world.root),
                                    "remove", address, by)


@when(parsers.parse('"{by}" puts back "{address}" through the auth.access need'))
def puts_back(org, world, by, address):
    org["result"] = Access().person(Need("auth.access", "team", {**PARAMS, **org["extra"]}), context(org, world.root),
                                    "restore", address, by)


@when(parsers.parse('"{by}" resends "{address}"\'s invitation through the auth.access need'))
def resends(org, world, by, address):
    org["result"] = Access().person(Need("auth.access", "team", {**PARAMS, **org["extra"]}), context(org, world.root),
                                    "resend", address, by)


@then(parsers.parse('the script ran with "{args}", nothing on its standard input but the script'))
def ran_remove(org, args):
    (ran, stdin), = org["server"]
    assert " ".join(ran).endswith(args), ran
    assert stdin.endswith((b"# the script\n", b"# the script from GitHub\n")), stdin[-60:]
    assert not stdin.startswith(b"PLAN"), stdin[:60]


@then("nothing ran")
def nothing_ran(org):
    assert org["server"] == [], org["server"]


@then(parsers.parse('a detail line says "{first}" and "{second}"'))
def details_hold_both(org, first, second):
    assert any(first in d and second in d for d in org["result"].details), org["result"].details
