"""Steps for `pubdeploy patch`: made-up deployments and scans, in the shape GitHub and
OSV-Scanner give them."""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import pytest
import yaml
from pubtest.steps.programs import run_command
from pytest_bdd import given, parsers, scenarios, then, when

from pubdeploy import patch

scenarios("patch.feature")


@pytest.fixture
def github():
    return {"deploys": {}, "ended": {}, "apart": set(), "after": None, "said": []}


@given(parsers.parse('the deploys of "{unit}", newest first'))
def deploys(github, unit, datatable):
    names, *rows = datatable
    given_rows = [dict(zip(names, row, strict=True)) for row in rows]
    for n, row in enumerate(reversed(given_rows), start=100 * len(github["deploys"]) + 1):
        github["ended"][n] = row["ended"]
        github["deploys"].setdefault(unit, []).insert(0, {
            "id": n, "created_at": f"{row['day']}T00:00:{n % 100:02}Z",
            "payload": {"commit": row["commit"], "digest": row.get("digest", "sha256:" + row["commit"])}})
    github["deploys"].setdefault(unit, [])


@given(parsers.parse('"{commit}" is not on the default branch'))
def apart(github, commit):
    github["apart"].add((commit, "main"))


@given(parsers.parse('nobody goes back to before "{after}", which "{commit}" is'))
def limited(github, after, commit):
    github["after"] = after
    github["apart"].add((after, commit))


@when(parsers.parse('I plan the patching of "{units}"'), target_fixture="versions")
def planned(github, units):
    def gh(method, path, body):
        assert method == "GET" and body is None
        if m := re.fullmatch(r"repos/o/r/deployments\?environment=main&task=deploy:(\w+)&per_page=100", path):
            return github["deploys"][m[1]]
        if m := re.fullmatch(r"repos/o/r/deployments/(\d+)/statuses\?per_page=100", path):
            return [{"id": 1, "state": "in_progress"}, {"id": 2, "state": github["ended"][int(m[1])]}]
        m = re.fullmatch(r"repos/o/r/compare/(\w+)\.\.\.(\w+)\?per_page=1", path)
        return {"status": "diverged" if m.groups() in github["apart"] else "ahead"}
    lines = "".join(f"k8s {unit} GATE\n" for unit in units.split(", "))
    return patch.plan(gh, "o/r", lines, "main", "main", github["after"], dt.date(2027, 1, 2), github["said"].append)


def listed(text):
    return [] if text == "none" else text.split(", ")


@then(parsers.parse('the versions are "{commits}"'))
def versions_are(versions, commits):
    assert [v["commit"] for v in versions] == listed(commits)


@then(parsers.parse('those that run are "{commits}"'))
def running_are(versions, commits):
    assert [v["commit"] for v in versions if v["running"]] == listed(commits)


@then(parsers.re(r'"(?P<commit>[^"]+)" is looked at by its digest "(?P<digest>[^"]+)", and runs as "(?P<units>[^"]*)"$'))
def looked_at(versions, commit, digest, units):
    assert [(v["digest"], v["units"]) for v in versions if v["commit"] == commit] == [(digest, units)]


@then(parsers.parse('it says "{text}"'))
def says(github, text):
    assert text in github["said"]


@given(parsers.parse('the system announced that fix on "{day}"'))
def announced(scans, day):
    holes = scans["before"]["results"][0]["packages"][0]["vulnerabilities"]
    holes.append({**holes[0], "id": "DSA-1-1", "published": f"{day}T00:00:00Z", "upstream": [holes[0]["id"]]})


def package(name, version, ecosystem, hole=None):
    found = {"package": {"name": name, "version": version, "ecosystem": ecosystem}}
    if hole:
        found["vulnerabilities"] = [{"id": f"CVE-{name}", "published": "2026-11-01T00:00:00Z", "affected": [
            {"package": {"name": name, "ecosystem": hole}, "ranges": [{"events": [{"introduced": "0"}, {"fixed": "9"}]}]}]}]
    return found


def scanned(hole, fixed):
    def one(path, name, version, ecosystem, kind="artifact"):
        return {"source": {"path": path, "type": kind}, "packages": [package(name, version, ecosystem, fixed if name == hole else None)]}
    site = "usr/local/lib/python3.14/site-packages"
    return {"results": [one("/var/lib/dpkg/status", "openssl", "3.5", "Debian:13", "os"),
                        one(f"/{site}/idna.dist-info/METADATA", "idna", "3.7", "PyPI"),
                        one(f"/{site}/pip.dist-info/METADATA", "pip", "26.3", "PyPI"),
                        one("/usr/lib/python3/dist-packages/six.egg-info", "six", "1.16", "PyPI")],
            "image_metadata": {"layer_metadata": [{"command": "ENV PYTHON_VERSION=3.14.2"}, {"command": "RUN PYTHON_VERSION=1"}]}}


@given(parsers.parse('an image with the hole "{hole}", fixed in "{fixed}"'), target_fixture="scans")
def image(hole, fixed):
    return {"before": scanned(hole, fixed)}


@given("a scan that lists nothing", target_fixture="scans")
def empty():
    return {"before": {"results": []}}


@given(parsers.parse("it built again, where {change}"))
def built_again(scans, change):
    after = copy.deepcopy(scans["before"])
    if change != "the hole is still there":
        del after["results"][0]["packages"][0]["vulnerabilities"]
    if change.startswith("the system is "):
        after["results"][0]["packages"][0]["package"]["ecosystem"] = change.removeprefix("the system is ")
    elif m := re.match(r"(\w+) is ([\d.]+)", change):
        if m[1] == "Python":
            after["image_metadata"]["layer_metadata"][0]["command"] = f"ENV PYTHON_VERSION={m[2]}"
        else:
            [found] = [p["package"] for r in after["results"] for p in r["packages"] if p["package"]["name"] == m[1]]
            found["version"] = m[2]
    scans["after"] = after


def pubdeploy(ctx, *args):
    return run_command(ctx, " ".join(["pubdeploy", "patch", *map(str, args)]), None)


def written(tmp_path, scans):
    for name, scan in scans.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(scan))
        yield tmp_path / f"{name}.json"


@when(parsers.parse('I judge it against a base with "{base}"'), target_fixture="reasons")
def judged(scans, base):
    return patch.reasons(scans["before"], patch.interpreters([base]))


@then(parsers.parse('the reasons are "{text}"'))
def reasons_are(reasons, text):
    assert reasons == listed(text)


@when("I run pubdeploy on it")
def judge_command(ctx, tmp_path, scans):
    pubdeploy(ctx, "judge", *written(tmp_path, scans))


@when("I compare the two")
def compared(ctx, tmp_path, scans):
    pubdeploy(ctx, "compare", *written(tmp_path, scans))


@given(parsers.parse('the Dockerfile "{text}"'))
def dockerfile(tmp_path, text):
    (tmp_path / "Dockerfile").write_text(text.replace("; ", "\n") + "\n")


@when("I ask for its base")
def asked_base(ctx, tmp_path):
    pubdeploy(ctx, "base", tmp_path / "Dockerfile")


@given(parsers.parse('a commit whose deploy workflow checks "{image_name}" with "{check}"'))
def commit_workflow(tmp_path, image_name, check):
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "deploy.yml").write_text(
        "jobs:\n  deploy:\n    uses: example-org/pubdeploy/.github/workflows/k8s-deploy.yml@v0.1.0\n"
        f"    with:\n      image: {image_name}\n      check: {check}\n")


@when(parsers.parse('I ask what it gave for "{image_name}"'))
def asked_call(ctx, tmp_path, image_name):
    pubdeploy(ctx, "call", tmp_path, "--image", image_name)


@when("I ask for the scanner")
def asked_scanner(ctx):
    pubdeploy(ctx, "scanner")


@then(parsers.re(r'it prints only "(?P<text>[^"]*)"'))
def prints_only(ctx, text):
    assert ctx.outcome.stdout.strip() == text


# --- the workflow -------------------------------------------------------------------------

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "k8s-patch.yml"
DIGESTS = {"sha256:old": "sha256:" + "a" * 64, "sha256:new": "sha256:" + "b" * 64, "deployed": "sha256:" + "c" * 64}
# The runs are in runs.json. What the registry has lost is its digest.
FAKES = {"gh": f"""#!{sys.executable}
import json, os, subprocess, sys
runs, args = json.load(open(os.environ["RUNS"])), sys.argv[1:]
if args[:2] == ["run", "download"]:
    [run] = [r for r in runs if str(r["id"]) == args[2]]
    folder = args[args.index("-D") + 1]
    os.makedirs(folder)
    open(folder + "/digest", "w").write(run["digest"] + "\\nsha256:before\\n")
    sys.exit()
path, jq = args[1], args[args.index("--jq") + 1]
if "/actions/artifacts?" in path:
    assert "name=patched-app-" + "a" * 40 + "&" in path
    answer = {{"artifacts": [r["artifact"] for r in runs]}}
else:
    [answer] = [r for r in runs if path.endswith("/actions/runs/" + str(r["id"]))]
sys.stdout.write(subprocess.run(["jq", "-r", jq], input=json.dumps(answer), capture_output=True, text=True, check=True).stdout)
""", "docker": """#!/bin/sh
case $1 in login) cat >/dev/null;; manifest) ! grep -q "${3#*@}" "$LOST";; esac
"""}


def patch_steps():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["patch"]["steps"]


def run_step(ctx, tmp_path, monkeypatch, step, **env):
    (tmp_path / "output").write_text("")
    (tmp_path / "step.sh").write_text(step["run"])
    for name, value in {"GITHUB_OUTPUT": tmp_path / "output", "RUNNER_TEMP": tmp_path, **env}.items():
        monkeypatch.setenv(name, str(value))
    run_command(ctx, f"bash --noprofile --norc -e {tmp_path / 'step.sh'}", None)


@when(parsers.parse('"{file}" on "{branch}" calls k8s-patch.yml on "{event}"'))
def called(ctx, tmp_path, monkeypatch, file, branch, event):
    step = yaml.safe_load(WORKFLOW.read_text())["jobs"]["plan"]["steps"][0]
    run_step(ctx, tmp_path, monkeypatch, step, EVENT=event, REPO="o/r", BRANCH="main", IMAGE="ghcr.io/o/app",
             FILE=f"o/r/.github/workflows/{file}@refs/heads/{branch}")


@pytest.fixture
def nights():
    return {"runs": [], "lost": ""}


@given(parsers.re(r'run (?P<run>\d+) of "(?P<file>[^"]+)" on "(?P<branch>[^"]+)", by "(?P<event>[^"]+)", kept '
                  r'"(?P<digest>[^"]+)" on "(?P<day>[^"]+)"(?:, (?P<but>.+))?$'))
def night(nights, run, file, branch, event, digest, day, but):
    nights["runs"].append({
        "id": int(run), "path": f".github/workflows/{file}", "event": event, "digest": DIGESTS[digest],
        "artifact": {"expired": but == "which expired", "created_at": f"{day}T05:00:00Z", "workflow_run": {
            "id": int(run), "head_branch": branch, "repository_id": 1, "head_repository_id": 2 if but == "in a fork" else 1}}})
    if but == "which the registry has lost":
        nights["lost"] = DIGESTS[digest]


@when("k8s-patch.yml asks which image of the commit to look at")
def asks_which(ctx, tmp_path, monkeypatch, nights):
    (tmp_path / "bin").mkdir()
    for name, text in FAKES.items():
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)
    (tmp_path / "runs.json").write_text(json.dumps(nights["runs"]))
    (tmp_path / "lost").write_text(nights["lost"] + "\n")
    [step] = [s for s in patch_steps() if s.get("name") == "Which image of it"]
    run_step(ctx, tmp_path, monkeypatch, step, PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}", RUNS=tmp_path / "runs.json",
             LOST=tmp_path / "lost", GH_TOKEN="t", ACTOR="someone", REPO="o/r", BRANCH="main", NAME="ghcr.io/o/app",
             COMMIT="a" * 40, DIGEST=DIGESTS["deployed"], AT="2026-12-31T00:00:00Z")


@then(parsers.re(r'it looks at (?:"(?P<digest>[^"]+)"|the one that was deployed)$'))
def looks_at(tmp_path, digest):
    assert (tmp_path / "output").read_text() == f"digest={DIGESTS[digest or 'deployed']}\nscope=app\n"


@when("I read k8s-patch.yml", target_fixture="job")
def read_workflow():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["patch"]


@then("it builds without the cache, checks, compares, pushes under a tag of its own and keeps the digest, in that order")
def in_order(job):
    assert [s["name"] for s in job["steps"][3:]] == ["Which image of it", "Scan it", "Build it again", "Check it",
                                                     "Compare the two", "Push it", "Keep the digest", "Say what was found",
                                                     "Keep what was found"]
    build, push = job["steps"][5], job["steps"][8]
    assert build["with"]["no-cache"] == "true" and build["with"]["tags"] == "patched:new"
    assert push["env"]["IMAGE"].startswith("${{ inputs.image }}:patched-")
    assert not any("docker push" in s.get("run", "") for s in job["steps"] if s is not push)


@then("only the two steps that push have anything to do after the comparison kept it")
def kept_only(job):
    conditions = [s.get("if") for s in job["steps"][3:]]
    built, keeps = "steps.judge.outputs.patch == 'true'", "steps.compare.outputs.keep == 'true'"
    assert conditions == [None, None, built, built, built, keeps, keeps, "matrix.running", "matrix.running"]


@then("a version that runs nowhere does not fail the run")
def not_red(job):
    assert job["continue-on-error"] == "${{ !matrix.running }}" and job["strategy"]["fail-fast"] is False


@then("it may write nothing but packages")
def writes_packages(job):
    assert job["permissions"] == {"actions": "read", "contents": "read", "packages": "write"}
    assert all(s["with"]["persist-credentials"] is False for s in job["steps"] if "checkout@" in s.get("uses", ""))


@then("only its last job may start a workflow, after every version and also when one failed")
def starts_last():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    assert [name for name, job in jobs.items() if job["permissions"].get("actions") == "write"] == ["deploy"]
    assert jobs["deploy"]["permissions"] == {"actions": "write", "contents": "read", "deployments": "read"}
    [download] = [s for s in jobs["deploy"]["steps"] if "download-artifact@" in s.get("uses", "")]
    [upload] = [s for s in jobs["patch"]["steps"] if s.get("name") == "Keep what was found"]
    assert download["with"]["pattern"] == "looked-${{ steps.image.outputs.scope }}@*"
    assert upload["with"]["name"] == "looked-${{ steps.old.outputs.scope }}@${{ matrix.commit }}"
    assert jobs["deploy"]["needs"] == ["plan", "patch"]
    assert jobs["deploy"]["if"] == "!cancelled() && needs.plan.result == 'success' && inputs.workflow != ''"


@given(parsers.parse("the comparison {kept} the new image"), target_fixture="keep")
def comparison(tmp_path, kept):
    (tmp_path / "digest").write_text(f"{DIGESTS['sha256:new']}\n{DIGESTS['sha256:old']}\n")
    return "true" if kept == "kept" else ""


@when("k8s-patch.yml says what was found of the commit")
def says_found(ctx, tmp_path, monkeypatch, keep):
    (tmp_path / "pubdeploy").write_text('#!/bin/sh\nprintf \'{"%s": "2027-01-01"}\' "$(basename "$3" .json)"\n')
    (tmp_path / "pubdeploy").chmod(0o755)
    monkeypatch.chdir(tmp_path)
    [step] = [s for s in patch_steps() if s.get("name") == "Say what was found"]
    step = {"run": f"cd {tmp_path}\n{step['run']}"}
    run_step(ctx, tmp_path, monkeypatch, step, SCANS=tmp_path, COMMIT="a" * 40, OLD=DIGESTS["sha256:old"], KEPT=keep)


@then(parsers.parse('it says the image "{digest}", with "{left}" left'))
def found_is(tmp_path, digest, left):
    assert json.loads((tmp_path / ("a" * 40 + ".json")).read_text()) == {
        "commit": "a" * 40, "digest": DIGESTS[digest], "left": {left: "2027-01-01"}}
