"""Steps for the deploys a person can start (pubdeploy.jobs), answered from texts alone."""

from __future__ import annotations

import json

import pytest
from pubdeploy import jobs
from pytest_bdd import given, parsers, scenarios, then, when

scenarios("deploy-jobs.feature")


@pytest.fixture
def repository():
    return {"config": {"kind": "service"}, "workflows": {}}


@given(parsers.re(r"the deploy block (?P<block>\{.*\})$"))
def block(repository, block):
    repository["config"]["deploy"] = json.loads(block)


@given("a repository without a deploy block")
def without(repository):
    assert "deploy" not in repository["config"]


@given(parsers.re(r'"(?P<name>[^"]+)" calls (?P<workflow>\S+) for "(?P<units>[^"]+)"$'))
def calls(repository, name, workflow, units):
    lines = "".join(f"        {line.strip()}\n" for line in units.split(","))
    repository["workflows"][f".github/workflows/{name}"] = (
        "on: { workflow_dispatch: {} }\njobs:\n  deploy:\n"
        f"    uses: example-org/pubdeploy/.github/workflows/{workflow}@{'0' * 40} # v1.0.0\n"
        f"    with:\n      deploys: |\n{lines}")


TAKES = "commit: { type: string }, end_hold: { type: boolean }"
HANDS = "      commit: ${{ inputs.commit }}\n      end-hold: ${{ inputs.end_hold }}\n"
BUT = {None: (TAKES, HANDS),
       "end_hold is not taken": ("commit: { type: string }", HANDS),
       "end_hold is taken as text": (TAKES.replace("boolean", "string"), HANDS),
       "the version is taken as a number": (TAKES.replace("string", "number"), HANDS),
       "end_hold is not handed on": (TAKES, HANDS.splitlines(keepends=True)[0])}


@given(parsers.re(r'"(?P<name>[^"]+)" calls (?P<workflow>\S+) for "(?P<units>[^"]+)", taking a version and the end of '
                  r'the hold(?:, but (?P<what>.+))?$'))
def goes_back(repository, name, workflow, units, what):
    calls(repository, name, workflow, units)
    taken, handed = BUT[what]
    path = f".github/workflows/{name}"
    repository["workflows"][path] = repository["workflows"][path].replace(
        "workflow_dispatch: {}", f"workflow_dispatch: {{ inputs: {{ {taken} }} }}") + handed


@then(parsers.parse('"{job_id}" may start beside a running deploy'))
def beside(answer, job_id):
    assert [j["id"] for j in answer if j.get("beside")] == [job_id]


@given(parsers.parse('"{name}" calls no workflow of pubdeploy\'s'))
def calls_none(repository, name):
    repository["workflows"][f".github/workflows/{name}"] = "on: { workflow_dispatch: {} }\njobs: { a: { steps: [] } }\n"


@when("a console asks for the deploys", target_fixture="answer")
def asked(repository):
    try:
        return jobs.jobs(repository["config"], repository["workflows"])
    except ValueError as error:
        return error


@then(parsers.parse('"{job_id}" is of "{about}", by "{workflow}", and asks for "{asks}"'))
def is_of(answer, job_id, about, workflow, asks):
    job = next(j for j in answer if j["id"] == job_id)
    assert (job["about"], job["workflow"]) == (about, workflow)
    assert ", ".join(f"{name} of {given['values']}" for name, given in job["inputs"].items()) == asks


@then(parsers.parse("there are {count:d} deploys"))
def there_are(answer, count):
    assert len(answer) == count


@then(parsers.parse('it fails with "{words}"'))
def fails(answer, words):
    assert isinstance(answer, ValueError) and words in str(answer)
