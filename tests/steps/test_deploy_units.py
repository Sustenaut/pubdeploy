"""Steps for the deploy-units feature, against fakes: the shared ones are pubdeploy.testing's."""

from __future__ import annotations

import json

import pytest
from pytest_bdd import parsers, scenarios, then, when

from pubdeploy import units

# Every scenario runs in the deploy world, under its canary (pubdeploy.testing).
pytestmark = pytest.mark.usefixtures("world")

scenarios("deploy-units.feature")


@when(parsers.parse('I read the deploys lines "{lines}"'), target_fixture="read")
def read_lines(lines):
    call = {"uses": "Sustenaut/pubdeploy/.github/workflows/k8s-deploy.yml@v1", "with": {"deploys": lines.replace("; ", "\n")}}
    return units.deploy_lines(json.dumps({"jobs": {"deploy": call}}))


@then(parsers.parse('the lines are "{first}" and "{second}"'))
def lines_are(read, first, second):
    assert [", ".join(line) for line in read] == [first, second]
