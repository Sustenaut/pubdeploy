"""Steps for an off-cluster deploy block and auth.permissions: the shared ones are pubdeploy.testing's."""

from __future__ import annotations

import json

import pytest
from pytest_bdd import parsers, scenarios, then, when

# Every scenario runs in the deploy world, under its canary (pubdeploy.testing).
pytestmark = pytest.mark.usefixtures("world")

scenarios("deploy-off-cluster.feature")


@when(parsers.parse('the walk\'s channels are chosen for the block, with --server "{host}" and --kubectl "{command}"'))
def chosen(world, host, command):
    from pubdeploy.channels import for_block  # noqa: PLC0415
    from pubdeploy.units import unit_block  # noqa: PLC0415
    world.made = for_block(unit_block(world.config["deploy"], ""), command, host, {})


@then(parsers.parse('the channel is "{name}", and kubectl and the server answer "{text}"'))
def its_channel(world, name, text):
    assert world.made.name == name and world.made.connection is None, world.made
    for ran in (world.made.kubectl(["get", "ns"]), world.made.server(["true"])):
        assert ran.returncode == 127 and text in ran.stderr, ran


@when(parsers.parse('the walk\'s channels are chosen for the block, with --server "{host}" and no --kubectl'))
def chosen_server(world, host):
    from pubdeploy.channels import for_block  # noqa: PLC0415
    from pubdeploy.units import unit_block  # noqa: PLC0415
    world.made = for_block(unit_block(world.config["deploy"], ""), None, host, {})


@when(parsers.parse("the walk's channels are chosen for the block, with {server} and the environment {env}"))
def chosen_env(world, server, env):
    from pubdeploy.channels import for_block  # noqa: PLC0415
    from pubdeploy.units import unit_block  # noqa: PLC0415
    host = None if server == "no --server" else server.removeprefix("--server ").strip('"')
    world.made = for_block(unit_block(world.config["deploy"], ""), None, host, json.loads(env))


@then(parsers.parse('the channel is "{name}", with a connection to "{host}", and kubectl answers "{text}"'))
def its_server(world, name, host, text):
    made = world.made
    assert made.name == name and made.connection is not None and made.connection.host == host, made
    ran = made.kubectl(["get", "ns"])
    assert ran.returncode == 127 and text in ran.stderr, ran
    assert made.server is not None and made.server.__name__ == "server", made
