"""Steps for the access block (access.py); the shared ones are pubdeploy.testing's."""

from __future__ import annotations

import json

import pytest
from pubdeploy import access
from pytest_bdd import given, parsers, scenarios, when

# Every scenario runs in the deploy world, under its canary (pubdeploy.testing).
pytestmark = pytest.mark.usefixtures("world")

scenarios("access-block.feature")


@given(parsers.parse("the access block is {block}"))
def access_block(world, block):
    world.access = json.loads(block)


@when("I check the access block")
def check_access(world):
    world.problems = access.problems(world.access)


@given(parsers.parse("the state.json holds the access block {block}"))
def state_with_access(world, block):
    (world.root / "state.json").write_text(json.dumps({"owner": "example-org", "access": json.loads(block)}))


@given(parsers.parse("the state.json is {text}"))
def state_holds(world, text):
    (world.root / "state.json").write_text(text)
