"""Steps for k8s-deploy.yml and the kustomize component k8s/components/app: the
sample service in tests/fixtures/k8s-app rendered with kustomize, and the
workflow parsed as GitHub reads it."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from pubtest.steps.programs import run_command
from pytest_bdd import given, parsers, scenarios, then, when

from pubdeploy import records

scenarios("k8s.feature")

SOURCE = Path(__file__).resolve().parents[2]
SAMPLE = SOURCE / "tests" / "fixtures" / "k8s-app"
WORKFLOW = SOURCE / ".github" / "workflows"


@when(parsers.parse('I parse the workflow "{name}"'), target_fixture="workflow")
def parse(name):
    return {"data": yaml.safe_load((WORKFLOW / name).read_text())}


def kustomize() -> list[str]:
    """kustomize, or kubectl's own where it is not installed."""
    if shutil.which("kustomize"):
        return ["kustomize", "build"]
    return ["kubectl", "kustomize"]


@when("I render the sample service with kustomize", target_fixture="rendered")
def render():
    out = subprocess.run([*kustomize(), str(SAMPLE)], check=True, capture_output=True, text=True).stdout
    return {doc["metadata"]["name"]: doc for doc in yaml.safe_load_all(out) if doc["kind"] == "Deployment"}


def pod(rendered, name):
    return rendered[name]["spec"]["template"]["spec"]


def container(rendered, name):
    return next(c for c in pod(rendered, "app")["containers"] if c["name"] == name)


@then(parsers.parse('the Deployment "{name}" runs as user 1000, not root, under the runtime\'s seccomp profile'))
def pod_hardened(rendered, name):
    context = pod(rendered, name)["securityContext"]
    assert context["runAsNonRoot"] is True and context["runAsUser"] == 1000
    assert context["seccompProfile"] == {"type": "RuntimeDefault"}


@then(parsers.parse('its container "{name}" can\'t gain privileges, has no capabilities and can\'t write its root filesystem'))
def container_hardened(rendered, name):
    assert container(rendered, name)["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }


@then(parsers.parse('its container "{name}" starts on /healthz, lives on /livez and is ready on /healthz, on the port "{port}"'))
def probes(rendered, name, port):
    app = container(rendered, name)
    for probe, path in (("startupProbe", "/healthz"), ("livenessProbe", "/livez"), ("readinessProbe", "/healthz")):
        assert app[probe]["httpGet"] == {"path": path, "port": port}, probe
    # A minute to start, then a minute without /livez before a restart.
    assert app["startupProbe"]["periodSeconds"] * app["startupProbe"]["failureThreshold"] == 60
    assert app["livenessProbe"]["periodSeconds"] * app["livenessProbe"]["failureThreshold"] == 60


@then(parsers.parse('the Deployment "{name}" keeps its own fsGroup'))
def keeps_own(rendered, name):
    assert pod(rendered, name)["securityContext"]["fsGroup"] == 1000


@then(parsers.parse('the Deployment "{name}" has no securityContext and no probes'))
def untouched(rendered, name):
    spec = pod(rendered, name)
    assert "securityContext" not in spec and "automountServiceAccountToken" not in spec
    for c in spec["containers"]:
        assert not {"securityContext", "startupProbe", "livenessProbe", "readinessProbe"} & set(c), c


@then(parsers.parse('the Deployment "{name}" mounts its service account token'))
def token(rendered, name):
    assert pod(rendered, name)["automountServiceAccountToken"] is True


def steps(workflow, job):
    return workflow["data"]["jobs"][job]["steps"]


def step(workflow, job, uses):
    return next(s for s in steps(workflow, job) if s.get("uses", "").startswith(uses))


@then("its build job builds with docker-build, runs the check, then pushes to ghcr.io")
def build_job(workflow):
    names = [s.get("uses", s.get("name", "")) for s in steps(workflow, "build")]
    build = next(i for i, n in enumerate(names) if n.startswith("Sustenaut/pubhost/actions/docker-build@"))
    check, push = names.index("Check the image"), names.index("Push the image")
    assert build < check < push
    check_step = steps(workflow, "build")[check]
    assert check_step["if"] == "steps.built.outputs.digest == '' && inputs.check != ''" and check_step["run"] == "${{ inputs.check }}"
    assert "docker login ghcr.io" in steps(workflow, "build")[push]["run"]
    assert workflow["data"]["jobs"]["build"]["permissions"] == {"actions": "read", "contents": "read", "packages": "write"}


@then("its deploy job runs once per unit, in the environment the caller names, one run at a time per unit")
def deploy_job(workflow):
    job = workflow["data"]["jobs"]["deploy"]
    assert job["needs"] == ["back", "ready", "build"]
    assert job["environment"] == "${{ inputs.environment }}"
    assert job["strategy"]["matrix"]["include"] == "${{ fromJSON(needs.back.outputs.deploys || needs.build.outputs.deploys) }}"
    assert job["concurrency"] == {"group": "deploy-${{ matrix.unit }}", "cancel-in-progress": False, "queue": "max"}
    assert job["permissions"] == {"contents": "read", "deployments": "write"}


@then("it deploys only when SUSTENAUT_SERVER is set and the unit's variable, if any, is on")
def gated(workflow):
    on = next(s for s in steps(workflow, "deploy") if s.get("id") == "gate")
    assert on["env"]["SERVER"] == "${{ vars.SUSTENAUT_SERVER }}"
    assert on["env"]["GATE_VALUE"] == "${{ matrix.gate != '' && vars[matrix.gate] || '' }}"
    assert 'if [[ -z "$SERVER" ]]' in on["run"] and '"$GATE_VALUE" != on' in on["run"]
    deploy = step(workflow, "deploy", "Sustenaut/pubdeploy/actions/deploy-ssh@")
    assert deploy["if"] == "steps.gate.outputs.deploy == 'true'"


@then("it deploys with deploy-ssh, the unit as the command and the rendered manifests as input, over the tailnet")
def deploys(workflow):
    with_ = step(workflow, "deploy", "Sustenaut/pubdeploy/actions/deploy-ssh@")["with"]
    assert with_["command"] == "${{ matrix.unit }}"
    assert with_["input"] == "${{ runner.temp }}/${{ matrix.unit }}.yaml"
    assert with_["target"] == "deploy@${{ vars.SUSTENAUT_SERVER }}"
    assert with_["deploy-key"] == "${{ secrets.SUSTENAUT_DEPLOY_SSH_KEY }}"
    assert with_["known-hosts"] == "${{ vars.SUSTENAUT_KNOWN_HOSTS }}"
    assert with_["tailscale-oauth-client-id"] == "${{ secrets.TS_GH_OAUTH_CLIENT_ID }}"
    assert with_["tailscale-oauth-secret"] == "${{ secrets.TS_GH_OAUTH_SECRET }}"
    prepare = next(s for s in steps(workflow, "deploy") if s.get("name") == "Prepare the overlay")
    assert prepare["env"]["VARS"] == "${{ toJSON(vars) }}" and prepare["run"] == "${{ inputs.render }}"
    render = next(s for s in steps(workflow, "deploy") if s.get("name") == "Render the manifests")
    assert render["env"]["OUT"] == with_["input"]


READY = "${{ needs.ready.outputs.sha }}"
DEPLOYED = "${{ needs.back.outputs.sha || needs.ready.outputs.sha }}"


@then("its ready job runs for a workflow_run only when that run passed on a push to the default branch")
def ready_if(workflow):
    condition = " ".join(workflow["data"]["jobs"]["ready"]["if"].split())
    assert condition == ("inputs.commit == '' && (github.event_name != 'workflow_run' || (github.event.workflow_run.conclusion == 'success'"
                         " && github.event.workflow_run.event == 'push'"
                         " && github.event.workflow_run.head_branch == github.event.repository.default_branch))")


@then("its build and deploy jobs need ready, and check out, tag and deploy the commit ready gives")
def ready_sha(workflow):
    jobs = workflow["data"]["jobs"]
    assert jobs["build"]["needs"] == "ready" and "ready" in jobs["deploy"]["needs"]
    for job in ("build", "deploy"):
        checkout = step(workflow, job, "actions/checkout@")
        assert checkout["with"]["ref"] == (READY if job == "build" else DEPLOYED), job
    build = step(workflow, "build", "Sustenaut/pubhost/actions/docker-build@")
    assert build["with"]["tags"] == "${{ inputs.image }}:" + READY
    for name in ("Check the image", "Push the image"):
        s = next(s for s in steps(workflow, "build") if s.get("name") == name)
        assert s["env"]["IMAGE"] == "${{ inputs.image }}:" + READY, name
    for name in ("Set the image", "Render the manifests", "Is it deployed?"):
        s = next(s for s in steps(workflow, "deploy") if s.get("name") == name)
        assert s["env"]["SHA"] == DEPLOYED, name
    text = (WORKFLOW / "k8s-deploy.yml").read_text()
    assert "GITHUB_SHA" not in text and text.count("github.sha") == 1  # ready's, outside a workflow_run


@then("its ready job may read the repository's runs, and waits for ci and, where there is one, integrations")
def ready_reads(workflow):
    data = workflow["data"]
    assert data["jobs"]["ready"]["permissions"] == {"actions": "read", "contents": "read", "deployments": "read"}
    inputs = data[True]["workflow_call"]["inputs"]  # YAML 1.1 reads "on" as true
    assert inputs["require"]["default"] == "ci ?integrations"
    assert inputs["wait"]["default"] == 30


# The ready job's and the deploy gate's scripts run as GitHub runs them,
# against a fake gh answering from a JSON file: the repository's
# workflows, the runs on the commit at each successive call, and the head
# of its default branch.
SHA = "a" * 40
HEAD = "b" * 40
FAKE_GH = f"""#!{sys.executable}
import json, os, subprocess, sys
state = json.load(open(os.environ["FAKE_GH"]))
args = [a for a in sys.argv[2:] if a != "--paginate"]
if sys.argv[1:3] == ["run", "download"]:
    kept = state["kept"].get(sys.argv[3] + " " + args[args.index("-n") + 1])
    if kept is None:
        sys.exit("no artifact matches any of the names or patterns provided")
    os.makedirs(args[args.index("-D") + 1], exist_ok=True)
    open(os.path.join(args[args.index("-D") + 1], "digest"), "w").write(kept + "\\n")
    sys.exit()
if args[:2] == ["-X", "POST"]:
    tried = os.environ["FAKE_GH"] + ".tried"
    n = int(open(tried).read()) if os.path.exists(tried) else 0
    open(tried, "w").write(str(n + 1))
    if n < state["refuses"] or n >= state.get("takes", n + 1):
        sys.exit("HTTP 502")
    given = json.load(sys.stdin) if "--input" in args else dict(a.split("=", 1) for a in args if "=" in a)
    with open(os.environ["FAKE_GH"] + ".posts", "a") as posts:
        posts.write(json.dumps([args[2], given]) + "\\n")
    if "--input" in args:
        print(7)
    sys.exit()
if args[0] == "-H":
    print(json.dumps(state["pubrules"]))
    sys.exit()
endpoint, jq = args[0], args[args.index("--jq") + 1]
if endpoint.endswith("/actions/workflows"):
    answer = {{"workflows": [{{"name": n}} for n in state["workflows"]]}}
elif "/actions/runs?" in endpoint and "branch=" in endpoint:
    query = dict(p.split("=") for p in endpoint.partition("?")[2].split("&"))
    answer = {{"workflow_runs": [r for r in state["pushes"] if (r["head_sha"], r["event"], r["head_branch"])
                                 == (query["head_sha"], query["event"], query["branch"])]}}
elif "/actions/runs?" in endpoint:
    count = os.environ["FAKE_GH"] + ".count"
    n = int(open(count).read()) if os.path.exists(count) else 0
    open(count, "w").write(str(n + 1))
    answer = {{"workflow_runs": state["runs"][min(n, len(state["runs"]) - 1)]}}
elif "/actions/artifacts?" in endpoint:
    answer = {{"artifacts": [r["artifact"] for r in state["nights"] if r["artifact"]["name"] == endpoint.split("name=")[1].split("&")[0]]}}
elif "/actions/runs/" in endpoint:
    [answer] = [r for r in state["nights"] if str(r["id"]) == endpoint.rsplit("/", 1)[1]]
elif "/compare/" in endpoint:
    answer = {{"status": state["compare"].get(endpoint.rsplit("/", 1)[1], "ahead")}}
elif endpoint.endswith("/statuses?per_page=100"):
    answer = [{{"id": 1, "state": "in_progress"}}, {{"id": 2, "state": state["records"][int(endpoint.split("/")[-2]) - 1]["state"]}}]
elif "/deployments?" in endpoint:
    if state["unreadable"]:
        sys.exit("HTTP 502")
    query = dict(p.split("=") for p in endpoint.partition("?")[2].split("&"))
    answer = [r for r in state["records"] if query.get("task") in (None, r["task"])
              and query.get("sha") in (None, r["payload"]["commit"])]
elif "/deployments/" in endpoint:
    answer = state["records"][int(endpoint.rsplit("/", 1)[1]) - 1]
elif "/branches/" in endpoint:
    answer = {{"commit": {{"sha": state["head"]}}}}
else:
    sys.exit("fake gh: " + endpoint)
sys.stdout.write(subprocess.run(["jq", "-r", jq], input=json.dumps(answer), capture_output=True,
                                text=True, check=True).stdout)
"""


@pytest.fixture
def gh(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    return {"workflows": [], "runs": [], "head": SHA, "refuses": 0, "records": [], "compare": {},
            "pubrules": {"deploy": {}}, "unreadable": False, "pushes": [], "kept": {}, "nights": [], "bin": bin_dir}


def runs(text):
    """'"ci" passed and "integrations" passed' as the runs on the commit."""
    out = []
    for part in text.split(" and "):
        name, said = part.split('" ')
        status, conclusion = {"passed": ("completed", "success"), "failed": ("completed", "failure"),
                              "is running": ("in_progress", None)}[said]
        out.append({"name": name.strip('"'), "status": status, "conclusion": conclusion,
                    "created_at": "2026-11-07T00:00:00Z", "html_url": f"https://example.invalid/{name}"})
    return out


@given(parsers.parse('the repository\'s workflows are "{names}"'))
def workflows(gh, names):
    gh["workflows"] = names.split(", ")


@given(parsers.parse("on the commit {said}"))
def on_commit(gh, said):
    gh["runs"].append(runs(said.removeprefix("only ")))


@given(parsers.parse("then {said}"))
def then_runs(gh, said):
    gh["runs"].append(runs(said))


@given("the default branch has moved on from the commit")
def moved_on(gh):
    gh["head"] = HEAD


def script(job, name, workflow="k8s-deploy.yml"):
    data = yaml.safe_load((WORKFLOW / workflow).read_text())
    return next(s for s in data["jobs"][job]["steps"] if s.get("name") == name)["run"]


def run_script(ctx, tmp_path, monkeypatch, gh, text, env):
    """The step's script, as GitHub runs it, with the fake gh first on PATH:
    what it writes to $GITHUB_OUTPUT is in tmp_path/output."""
    state = tmp_path / "gh.json"
    state.write_text(json.dumps({k: v for k, v in gh.items() if k != "bin"}))
    (tmp_path / "output").write_text("")
    path = tmp_path / "step.sh"
    path.write_text(text)
    for name, value in {"PATH": f"{gh['bin']}:/usr/bin:/bin", "FAKE_GH": str(state),
                        "GITHUB_OUTPUT": str(tmp_path / "output"), "GH_TOKEN": "t", "REPO": "example/service",
                        "GITHUB_RUN_ID": "41", "GITHUB_RUN_ATTEMPT": "2",
                        **env}.items():
        monkeypatch.setenv(name, value)
    return run_command(ctx, f"bash --noprofile --norc -eo pipefail {path}", None)


@when("ready runs for the commit", target_fixture="result")
def ready_runs(ctx, tmp_path, monkeypatch, gh):
    return ready_requiring(ctx, tmp_path, monkeypatch, gh, "ci ?integrations")


@when(parsers.parse('ready runs for the commit, requiring "{require}"'), target_fixture="result")
def ready_requiring(ctx, tmp_path, monkeypatch, gh, require, record="main"):
    (tmp_path / "gh.json.count").unlink(missing_ok=True)
    return run_script(ctx, tmp_path, monkeypatch, gh, script("ready", "Wait for the commit's checks"),
               {"SHA": SHA, "REQUIRE": require, "WAIT": "1", "GRACE": "0", "INTERVAL": "0", "RECORD": record})


@when(parsers.parse('ready runs for the commit, recording in "{record}"'), target_fixture="result")
def ready_recording(ctx, tmp_path, monkeypatch, gh, record):
    return ready_requiring(ctx, tmp_path, monkeypatch, gh, "ci", record)


@given(parsers.parse("GitHub refuses the next {n:d} writes"))
def refuses_writes(gh, n):
    gh["refuses"] = n


@given(parsers.parse("GitHub takes {n:d} write, and refuses the rest"))
def takes_writes(gh, n):
    gh["takes"] = n


@then(parsers.parse("the record handed on is {id_:d}"))
def handed_on(tmp_path, id_):
    assert output(tmp_path) == f"id={id_}\n", output(tmp_path)


def output(tmp_path) -> str:
    return (tmp_path / "output").read_text()


@then("ready gives the commit")
def gives(tmp_path):
    assert output(tmp_path) == f"sha={SHA}\n", output(tmp_path)


@then("ready gives no commit")
def gives_none(tmp_path):
    assert output(tmp_path) == "", output(tmp_path)


@when(parsers.re(r'the deploy gate runs for a "(?P<event>[^"]+)"(?:, (?:asking nothing|going back as (?P<back>\d+)|'
                 r'ending holds up to (?P<ends>\d+)))?$'), target_fixture="result")
def gate_runs(ctx, tmp_path, monkeypatch, gh, event, back, ends):
    return run_gate(ctx, tmp_path, monkeypatch, gh, event, back or "", ends or "", {})


def run_gate(ctx, tmp_path, monkeypatch, gh, event, back, ends, more):
    how_a_hold_is_read(tmp_path)
    return run_script(ctx, tmp_path, monkeypatch, gh, script("deploy", "Is it deployed?"),
               {"HELD": str(tmp_path / "held"), "SERVER": "server.example", "UNIT": "example", "GATE": "", "GATE_VALUE": "",
                "EVENT": event, "BRANCH": "main", "SHA": SHA, "RECORD": "main", "BACK": back, "ENDS": ends, **more})


def how_a_hold_is_read(tmp_path):
    subprocess.run(["bash", "-e", "-c", script("deploy", "Write how a hold is read")], check=True,
                   env={**os.environ, "HELD": str(tmp_path / "held")})


@when(parsers.re(r'a render that waits asks whether its run is stopped, (?:asking nothing|going back as (?P<back>\d+)|'
                 r'ending holds up to (?P<ends>\d+))$'), target_fixture="result")
def render_asks(ctx, tmp_path, monkeypatch, gh, workflow_env, back, ends):
    return ask_held(ctx, tmp_path, monkeypatch, gh, workflow_env, {"BACK": back or "", "ENDS": ends or ""})


def ask_held(ctx, tmp_path, monkeypatch, gh, workflow_env, more):
    how_a_hold_is_read(tmp_path)
    given = {"HELD": str(tmp_path / "held"), "UNIT": "example", "RECORD": "main", "SHA": SHA, "PATCH": "false", **more}
    assert set(given) <= workflow_env
    return run_script(ctx, tmp_path, monkeypatch, gh, '"$HELD" stops', given)


@pytest.fixture
def workflow_env():
    """What the workflow gives a caller's render."""
    data = yaml.safe_load((WORKFLOW / "k8s-deploy.yml").read_text())
    return set(next(s for s in data["jobs"]["deploy"]["steps"] if s.get("name") == "Prepare the overlay")["env"])


@then("the gate deploys")
def deploys_now(tmp_path):
    assert output(tmp_path) == "deploy=true\n", output(tmp_path)


@then("the gate does not deploy")
def does_not_deploy(tmp_path):
    assert output(tmp_path) == "", output(tmp_path)


DIGESTS = {"{a}": "a" * 64, "{b}": "b" * 64}
DIGEST = "sha256:" + "a" * 64
MADE_BY = {"run": 41, "attempt": 2}  # GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT of run_script


def spelled(text):
    for short, digest in DIGESTS.items():
        text = text.replace(short, digest)
    return text


@given(parsers.parse('the pushed image has the digests "{digests}"'))
def pushed_digests(gh, digests):
    (gh["bin"] / "docker").write_text("#!/bin/sh\ncase $1 in inspect) printf '%s\\n' " +
                                      " ".join(spelled(digests).split(", ")) + ";; login) cat >/dev/null;; esac\n")
    (gh["bin"] / "docker").chmod(0o755)


@when(parsers.parse('the image "{image}" is pushed'), target_fixture="result")
def push(ctx, tmp_path, monkeypatch, gh, image):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("build", "Push the image"),
                      {"IMAGE": f"{image}:{SHA}", "TOKEN": "t", "ACTOR": "someone"})


@then(parsers.parse('the push gives the digest "{digest}"'))
def push_gives(tmp_path, digest):
    assert output(tmp_path) == f"digest={spelled(digest)}\n", output(tmp_path)


@then("its deploy job sets the image to the commit's tag and that digest, and looks for both in what it rendered")
def by_digest(workflow):
    assert workflow["data"]["jobs"]["build"]["outputs"]["digest"] == \
        "${{ steps.built.outputs.digest || steps.push.outputs.digest }}"
    named = {s.get("name"): s for s in steps(workflow, "deploy")}
    for name in ("Set the image", "Render the manifests"):
        assert named[name]["env"]["DIGEST"] == "${{ matrix.digest || needs.build.outputs.digest }}", name
        assert "${IMAGE}:${SHA}@${DIGEST}" in named[name]["run"], name


def posts(tmp_path):
    return [json.loads(line) for line in (tmp_path / "gh.json.posts").read_text().splitlines()]


@when(parsers.re(r'the deploy of the unit "(?P<unit>[^"]+)" is recorded in "(?P<record>[^"]+)"'
                 r'(?:, going back as (?P<back>\d+) again|, ending holds up to (?P<ends>\d+)|(?P<patch>, as a patched image))?$'),
      target_fixture="result")
def record(ctx, tmp_path, monkeypatch, gh, unit, record, back, ends, patch):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("deploy", "Record the deployment"),
                      {"RECORD": record, "UNIT": unit, "SHA": SHA, "DIGEST": DIGEST,
                       "BACK": back or "", "AGAIN": "true" if back else "", "ENDS": ends or "",
                       "PATCH": "true" if patch else "false"})


@then("its payload says that the image is a patched one")
def says_patched(tmp_path):
    assert posts(tmp_path)[0][1]["payload"] == {"unit": "example", "commit": SHA, "digest": DIGEST, **MADE_BY, "patch": True}


@then(parsers.parse('GitHub was given a deployment of the commit to "{record}", with the task "{task}" and the commit '
                    'and digest in its payload'))
def recorded(tmp_path, record, task):
    path, given = posts(tmp_path)[0]
    assert path == "repos/example/service/deployments"
    assert (given["ref"], given["environment"], given["task"]) == (SHA, record, task)
    assert given["payload"] == {"unit": task.partition(":")[2], "commit": SHA, "digest": DIGEST, **MADE_BY}
    assert given["auto_merge"] is False and given["required_contexts"] == []
    assert output(tmp_path) == "id=7\n"


@then(parsers.parse("the record, read back, is of run {run:d}, attempt {attempt:d}"))
def read_back(tmp_path, run, attempt):
    [deploy] = records.read([{"id": 7, "payload": posts(tmp_path)[0][1]["payload"]}]).deploys
    assert (deploy.run, deploy.attempt) == (run, attempt)


@when(parsers.parse('the recorded deploy ends in "{outcome}"'), target_fixture="result")
def recorded_ends(ctx, tmp_path, monkeypatch, gh, outcome):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("deploy", "Mark the deployment"),
                      {"ID": "7", "INTERVAL": "0", "OUTCOME": outcome})


def states(tmp_path):
    return [given for path, given in posts(tmp_path) if path == "repos/example/service/deployments/7/statuses"]


@then(parsers.re(r'the deployment\'s states are "(?P<said>[^"]+)"$'))
def states_are(tmp_path, said):
    assert ", ".join(s["state"] for s in states(tmp_path)) == said


@then(parsers.parse('the deployment\'s states are "{said}", none making an earlier one inactive'))
def states_keep(tmp_path, said):
    states_are(tmp_path, said)
    assert all(s["auto_inactive"] == "false" for s in states(tmp_path))


@then("its deploy job records after the gate and before the deploy, and only when the gate deploys")
def records_once(workflow):
    names = [s.get("name") for s in steps(workflow, "deploy")]
    order = [names.index(n) for n in ("Is it deployed?", "Record the deployment", "Deploy to the server", "Mark the deployment")]
    assert order == sorted(order)
    assert steps(workflow, "deploy")[order[1]]["if"] == "steps.gate.outputs.deploy == 'true'"


@then("it marks the record however the deploy ends")
def marks_always(workflow):
    mark = next(s for s in steps(workflow, "deploy") if s.get("name") == "Mark the deployment")
    assert mark["if"] == "always() && (steps.record.outputs.id != '' || matrix.id)"
    assert mark["env"]["OUTCOME"] == "${{ steps.deploy.outcome }}"


def add_record(gh, unit, **given):
    gh["records"].append({"id": len(gh["records"]) + 1, "task": f"deploy:{unit}", "state": "success", **given})


@given(parsers.parse('the commit was deployed to "{unit}" with the digest "{digest}", which ended in "{state}"'))
def was_deployed(gh, unit, digest, state):
    add_record(gh, unit, state=state, payload={"unit": unit, "commit": SHA, "digest": spelled(digest)})
    (gh["bin"] / "docker").write_text("#!/bin/sh\ncase $1 in login) cat >/dev/null;; esac\n")
    (gh["bin"] / "docker").chmod(0o755)


@given("nothing else")
def nothing_else():
    """The examples' row that changes nothing."""


@given("the commit is on another branch")
def elsewhere(gh):
    gh["compare"][f"{SHA}...main"] = "diverged"


@given(parsers.parse('nobody goes back that far: "{why}"'))
def limit(gh, why):
    gh["pubrules"]["deploy"]["go_back"] = {"after": HEAD, "why": why}
    gh["compare"][f"{HEAD}...{SHA}"] = "behind"


@given("the registry no longer has it")
def gone(gh):
    (gh["bin"] / "docker").write_text("#!/bin/sh\ncase $1 in login) cat >/dev/null;; *) exit 1;; esac\n")


@when(parsers.re(r'the units "(?P<units>[^"]+)" (?:go back to the commit|(?P<patch>get the patched image of the commit))'
                 r'(?:,? with the digest "(?P<digest>[^"]*)")?$'), target_fixture="result")
def go_back(ctx, tmp_path, monkeypatch, gh, units, patch, digest):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("back", "Find the images, and hold the units"),
                      {"ACTOR": "someone", "BRANCH": "main", "SHA": SHA, "END_HOLD": "false", "SERVER": "server.example",
                       "DIGEST": spelled(digest or ""), "PATCH": "true" if patch else "false", "RUNNER_TEMP": str(tmp_path),
                       "IMAGE": "ghcr.io/example/app", "DEPLOYS": units.replace("; ", "\n") + "\n", "RECORD": "main", "VARS": "{}"})


@then(parsers.parse('GitHub was given a hold of "{unit}" at the commit, with the digest "{digest}"'))
def given_hold(tmp_path, unit, digest):
    [[path, given]] = posts(tmp_path)
    assert path == "repos/example/service/deployments" and given["ref"] == SHA
    assert (given["environment"], given["task"]) == ("main", f"deploy:{unit}")
    assert given["payload"] == {"unit": unit, "commit": SHA, "digest": spelled(digest), **MADE_BY, "hold": True}


@then("GitHub was given nothing")
def given_nothing(tmp_path):
    assert not (tmp_path / "gh.json.posts").exists() and output(tmp_path) == ""


@then(parsers.parse('the units to deploy are "{unit} with {digest} as {id_:d}"'))
def to_deploy(tmp_path, unit, digest, id_):
    given = dict(line.split("=", 1) for line in output(tmp_path).splitlines())
    assert given["sha"] == SHA
    assert json.loads(given["deploys"]) == [{"dir": "k8s", "unit": unit, "gate": "", "digest": spelled(digest), "id": id_}]


@given(parsers.parse('the records of "{unit}" are "{records}"'))
def records_are(gh, unit, records):
    for said in records.split(", "):
        word, last = said.split()[0], said.split()[-1]
        given = {"plain": {}, "hold": {"hold": True}, "ends": {"ends": int(last) if last.isdigit() else 0}}[word]
        asked = {"asked": int(last)} if word == "hold" and last.isdigit() else {}
        add_record(gh, unit, payload={"commit": HEAD, **given, **asked})


@given(parsers.parse('the newest record of "{unit}" is {n:d}, which holds it'))
def newest_record(gh, unit, n):
    while len(gh["records"]) < n - 1:
        add_record(gh, unit, payload={"commit": HEAD, "hold": True})
    add_record(gh, unit, payload={"commit": HEAD, "hold": True})


@then("the gate holds it again")
def holds_again(tmp_path):
    assert output(tmp_path) == "deploy=true\nagain=true\n", output(tmp_path)


@then(parsers.parse('GitHub was given a hold of "{unit}" at the commit, asked for as {asked:d}'))
def hold_again(tmp_path, unit, asked):
    assert posts(tmp_path)[0][1]["payload"] == {"unit": unit, "commit": SHA, "digest": DIGEST, **MADE_BY, "hold": True, "asked": asked}


@then(parsers.parse("the deployment {id_:d} is inactive"))
def inactive(tmp_path, id_):
    assert [f"repos/example/service/deployments/{id_}/statuses", {"state": "inactive"}] in posts(tmp_path)


@then(parsers.parse('GitHub was given a record of "{unit}" that ends holds up to {ends:d}'))
def ends_up_to(tmp_path, unit, ends):
    assert posts(tmp_path)[0][1]["payload"] == {"unit": unit, "commit": SHA, "digest": DIGEST, **MADE_BY, "ends": ends}


@when(parsers.parse("the holds to end are read, on attempt {n:d}"), target_fixture="result")
def ends_read(ctx, tmp_path, monkeypatch, gh, n):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("ready", "Which holds it ends"), {"RECORD": "main", "ATTEMPT": str(n)})


@given("GitHub refuses to say what is on record")
def unreadable(gh):
    gh["unreadable"] = True


@then("a run with a commit skips ready and build, and deploys what back found")
def skips(workflow):
    jobs = workflow["data"]["jobs"]
    assert jobs["back"]["if"] == "inputs.commit != ''" and jobs["ready"]["if"].startswith("inputs.commit == ''")
    assert jobs["build"]["needs"] == "ready" and "if" not in jobs["build"]
    assert jobs["deploy"]["if"] == ("${{ !cancelled() && (needs.back.result == 'success' "
                                    "|| needs.build.result == 'success') }}")


@then("no waiting run of a unit takes another's place")
def keeps_turn(workflow):
    assert workflow["data"]["jobs"]["deploy"]["concurrency"]["queue"] == "max"


@given(parsers.parse("the registry {keeps} the image"))
def registry(gh, keeps):
    code = 0 if keeps == "keeps" else 1
    (gh["bin"] / "docker").write_text(f"#!/bin/sh\ncase $1 in login) cat >/dev/null;; manifest) exit {code};; esac\n")
    (gh["bin"] / "docker").chmod(0o755)


@when("the release workflow asks whether the image is kept")
def kept(ctx, tmp_path, monkeypatch, gh):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("build", "Is the image kept?", "k8s-deploy-release.yml"),
                      {"IMAGE": "ghcr.io/example/app:v1.2.3", "TOKEN": "t", "ACTOR": "someone"})


@then(parsers.parse('its output kept is "{kept}"'))
def kept_output(tmp_path, kept):
    assert output(tmp_path) == ("kept=true\n" if kept == "true" else ""), output(tmp_path)


@then("its build job builds, checks and pushes only an image that is not kept")
def builds_unkept(workflow):
    found = {s.get("name"): s for s in steps(workflow, "build")}
    assert [s.get("name") for s in steps(workflow, "build")][:3] == [None, "Check the overlays", "Is the image kept?"]
    for name in ("The build arguments", "Build the image", "Push the image"):
        assert found[name]["if"] == "steps.kept.outputs.kept != 'true'", name
    assert found["Check the image"]["if"] == "steps.kept.outputs.kept != 'true' && inputs.check != ''"


# --- the image built beside the checks --------------------------------------------------------------


@given(parsers.re(r'"(?P<path>[^"]+)" ran on the commit, by a (?P<event>\S+) to "(?P<branch>[^"]+)"'
                  r'(?:, and kept "(?P<kept>[^"]*)"(?:, checked by "(?P<check>[^"]*)")?)?$'))
def ran_image(gh, path, event, branch, kept, check):
    run = 50 + len(gh["pushes"])
    gh["pushes"].append({"id": run, "path": f".github/workflows/{path}", "event": event, "head_branch": branch,
                         "head_sha": SHA})
    if kept is not None:
        gh["kept"][f"{run} image-app"] = f"{spelled(kept)}\n{asked(check or CHECK)}"


CHECK = "docker run app"


def asked(check, args="A=1"):
    """The hash of what a call gives, as both workflows write it."""
    return hashlib.sha256((json.dumps(["ghcr.io/example/app", check, args], separators=(",", ":")) + "\n").encode()).hexdigest()


@when("the deploy asks whether the image is built", target_fixture="result")
def asks_built(ctx, tmp_path, monkeypatch, gh):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("build", "Is the image built?"),
                      {"ACTOR": "someone", "BRANCH": "main", "SHA": SHA, "IMAGE": "ghcr.io/example/app", "SCOPE": "app",
                       "NAME": "ghcr.io/example/app", "CHECK": CHECK + "\n", "BUILD_ARGS": "A=1\n",
                       "RUNNER_TEMP": str(tmp_path)})


@then(parsers.parse('the digest it takes is "{digest}"'))
def takes(tmp_path, digest):
    assert output(tmp_path) == ("" if digest == "none" else f"digest={spelled(digest)}\n"), output(tmp_path)


@then("its build job asks that only after a merge, and builds, checks and pushes only without such an image")
def builds_unbuilt(workflow):
    found = {s.get("name"): s for s in steps(workflow, "build")}
    assert found["Is the image built?"]["if"] == "github.event_name == 'workflow_run'"
    for name in ("Build the image", "Push the image"):
        assert found[name]["if"] == "steps.built.outputs.digest == ''", name


@then("both builds of a commit's image are one at a time")
def one_build():
    group = {name: yaml.safe_load((WORKFLOW / f"{name}.yml").read_text())["jobs"][job]["concurrency"]
             for name, job in (("k8s-deploy", "build"), ("k8s-image", "image"))}
    assert group["k8s-deploy"].pop("group") == "image-${{ inputs.image }}-" + READY
    assert group["k8s-image"].pop("group") == "image-${{ inputs.image }}-${{ github.sha }}"
    assert group["k8s-deploy"] == group["k8s-image"] == {"cancel-in-progress": False, "queue": "max"}


@then("it builds only a push to the default branch, checks the image before it pushes it, and keeps its digest last")
def image_job(workflow):
    job = workflow["data"]["jobs"]["image"]
    assert job["if"] == "github.event_name == 'push' && github.ref_name == github.event.repository.default_branch"
    assert job["permissions"] == {"contents": "read", "packages": "write"}
    assert job["timeout-minutes"] == 15
    assert [s.get("name") for s in job["steps"]] == [None, "Read the image's name", "Build the image", "Check the image",
                                                     "Push the image", "Keep the digest"]
    assert job["steps"][3]["run"] == "${{ inputs.check }}"
    assert job["steps"][5]["with"]["name"] == "image-${{ steps.name.outputs.scope }}"


@when(parsers.parse('image.yml pushes the image "{image}"'), target_fixture="result")
def image_pushed(ctx, tmp_path, monkeypatch, gh, image):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("image", "Push the image", "k8s-image.yml"),
                      {"IMAGE": f"{image}:{SHA}", "TOKEN": "t", "ACTOR": "someone", "RUNNER_TEMP": str(tmp_path),
                       "NAME": image, "CHECK": CHECK + "\n", "BUILD_ARGS": "A=1\n"})


@then(parsers.parse('the digest it keeps is "{digest}"'))
def keeps_digest(tmp_path, digest):
    assert (tmp_path / "digest").read_text() == f"{spelled(digest)}\n{asked(CHECK)}\n"


# --- a digest beside the commit, and patched images -------------------------------------------------

BUILT = f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


@given(parsers.re(r'"(?P<path>[^"]+)", run on "(?P<branch>[^"]+)" by "(?P<event>[^"]+)", built "(?P<digest>[^"]+)" of the commit$'))
def night(gh, path, branch, event, digest):
    run, name = 70 + len(gh["nights"]), f"patched-app-{SHA}"
    gh["nights"].append({"id": run, "path": f".github/workflows/{path}", "event": event, "artifact": {
        "name": name, "expired": False, "created_at": BUILT,
        "workflow_run": {"id": run, "head_branch": branch, "repository_id": 1, "head_repository_id": 1}}})
    gh["kept"][f"{run} {name}"] = spelled(digest)


@given("what patch.yml's runs kept can't be downloaded")
def undownloadable(gh):
    gh["kept"].clear()


@then(parsers.re(r'the hold says its image was (?P<chosen>chosen|not chosen)$'))
def hold_chosen(tmp_path, chosen):
    assert ("chosen" in posts(tmp_path)[0][1]["payload"]) == (chosen == "chosen")


@then(parsers.parse('the units to patch are "{unit}" with "{digest}", and nothing is recorded yet'))
def to_patch(tmp_path, unit, digest):
    given = dict(line.split("=", 1) for line in output(tmp_path).splitlines())
    assert given["sha"] == SHA and not (tmp_path / "gh.json.posts").exists()
    assert json.loads(given["deploys"]) == [{"dir": "k8s", "unit": unit, "gate": "", "digest": spelled(digest), "built": BUILT}]


@given(parsers.parse('"{unit}" was deployed so, oldest first'))
def was_deployed_so(gh, unit, datatable):
    names, *rows = datatable
    for row in rows:
        given = dict(zip(names, row, strict=True))
        more = {} if given["as"] == "a deploy" else \
            {"a hold": {"hold": True}, "a chosen hold": {"hold": True, "chosen": True}, "a put back": {"undoes": 1}}[given["as"]]
        add_record(gh, unit, state=given["ended"],
                   created_at=f"{dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=float(given['days ago'])):%Y-%m-%dT%H:%M:%SZ}",
                   payload={"commit": {"it": SHA, "another": HEAD}[given["commit"]], "digest": spelled(given["digest"]), **more})


def patch_env():
    return {"SHA": SHA, "PATCH": "true", "DIGEST": spelled("sha256:{b}"), "BUILT": BUILT}


@when(parsers.parse('ready runs for the commit, given the digest "{digest}"'), target_fixture="result")
def ready_with_digest(ctx, tmp_path, monkeypatch, gh, digest):
    return run_script(ctx, tmp_path, monkeypatch, gh, script("ready", "Wait for the commit's checks"),
                      {"SHA": SHA, "REQUIRE": "", "WAIT": "1", "RECORD": "main", "DIGEST": spelled(digest), "PATCH": "false"})


@when("the deploy gate runs for the patched image", target_fixture="result")
def gate_for_patch(ctx, tmp_path, monkeypatch, gh):
    return run_gate(ctx, tmp_path, monkeypatch, gh, "workflow_dispatch", "", "", patch_env())


@when("a render of the patched image asks whether its run is stopped", target_fixture="result")
def render_for_patch(ctx, tmp_path, monkeypatch, gh, workflow_env):
    return ask_held(ctx, tmp_path, monkeypatch, gh, workflow_env, {"BACK": "", "ENDS": "", "PATCH": "true"})


@then(parsers.parse('the gate deploys, to put "{digest}" back if that fails'))
def deploys_and_was(tmp_path, digest):
    assert output(tmp_path) == f"deploy=true\nwas={spelled(digest)}\n"


@when("the patched image's deploy failed and the earlier one is put back", target_fixture="result")
def put_back(ctx, tmp_path, monkeypatch, gh):
    image = "ghcr.io/example/app"
    (tmp_path / "example.yaml").write_text(f"image: {image}:{SHA}@{spelled('sha256:{b}')}\n")
    return run_script(ctx, tmp_path, monkeypatch, gh, script("deploy", "Put the earlier image back"),
                      {"RECORD": "main", "UNIT": "example", "IMAGE": image, "SHA": SHA, "DIGEST": spelled("sha256:{b}"),
                       "WAS": DIGEST, "FAILED": "6", "OUT": str(tmp_path / "example.yaml")})


@then("the manifests have the earlier image, and GitHub was given a record of it that undoes 6 and holds nothing")
def put_back_record(tmp_path):
    assert (tmp_path / "example.yaml").read_text() == f"image: ghcr.io/example/app:{SHA}@{DIGEST}\n"
    assert posts(tmp_path)[0][1]["payload"] == {"unit": "example", "commit": SHA, "digest": DIGEST, **MADE_BY, "undoes": 6}
    assert output(tmp_path) == "id=7\n"


@then("a patched image that failed is marked before the earlier one is recorded, deployed and marked, and only then")
def undo_order(workflow):
    named = {s.get("name"): s for s in steps(workflow, "deploy")}
    assert [s.get("name") for s in steps(workflow, "deploy")][-5:] == [
        "Deploy to the server", "Mark the deployment", "Put the earlier image back", "Deploy the earlier image", "Mark that deployment"]
    assert named["Put the earlier image back"]["if"] == (
        "always() && inputs.patch && (steps.deploy.outcome == 'failure' || steps.deploy.outcome == 'cancelled')")
    assert named["Deploy the earlier image"]["if"] == "always() && steps.undo.outcome == 'success'"
    assert named["Mark that deployment"]["run"] == named["Mark the deployment"]["run"]
