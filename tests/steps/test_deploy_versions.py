"""The deploy block's versions (versions.py): the bump that writes a block at the current one."""

from __future__ import annotations

from pubdeploy import hooks
from pytest_bdd import scenarios, when

scenarios("deploy-versions.feature")


@when("the deploy block is bumped")
def bumped(ctx):
    ctx.attempt(lambda: hooks.bump(ctx.directory, gh=None, find=lambda wheel, gh: None))
