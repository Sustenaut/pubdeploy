"""GitHub, as pubdeploy calls it. The walk's ctx.gh and ctx.send, with
which the github.* types (pubsec's among them) read and set what GitHub holds,
are integrations.clients.gh's gh_api and gh_set on a Caller (see context())."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

from integrations.calls import Caller
from integrations.clients.gh import gh_api, gh_set


def github_caller(root: Path | None = None) -> Caller:
    """The Caller pubdeploy makes its GitHub calls through, as the repository at `root`
    (or here): live, or under pubtest replaying or recording them."""
    from . import slug  # noqa: PLC0415
    return Caller(slug(root or Path.cwd()), "pubdeploy")


def api(caller: Caller | None = None, operation: str | None = None) -> Any:
    """ctx.gh's shape, `gh(method, path, body)`, on integrations.clients.gh: a read
    recorded as `operation` when given, else by its method."""
    extra = {"operation": operation} if operation else {}
    return partial(gh_api, caller or github_caller(), **extra)


def setter(caller: Caller | None = None) -> Any:
    """ctx.send's shape, `send(kind, name, repo, value, environment)`, on integrations.clients.gh."""
    return partial(gh_set, caller or github_caller())

