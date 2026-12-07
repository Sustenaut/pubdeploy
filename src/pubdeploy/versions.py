"""The deploy block's versions, and the step from each to the next.

A block names its version; one that names none is version 1. Every reader
takes a block through `upgrade` first (`upgraded` does it for a whole
pubrules.json), so pubdeploy reads a block of any version it has a step from
as the current one, and `pubrules sync --check` judges that. `pubdeploy
bump`, which the nightly runs through `pubrules bump`, writes the upgraded
block back (`rewrite`), so a repository's block moves on with the pubdeploy
it pins, with no one editing it.

    1 -> 2  the block gains `"version": 2`; an auth.sign-in-client need's single
            `role: NAME` becomes `roles: [{"name": NAME}]`, the list of
            permissions the service declares (each with a description and the
            default set it lands in, which a person adds)

Each step is a function of the block alone, which changes nothing it was
given. A step that needs a person's word is not a step: the check says what
to write instead.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

BLOCK = "deploy"
VERSION = 2
CONFIG = "pubrules.json"


def _v1_to_v2(block: dict[str, Any]) -> dict[str, Any]:
    """Version 1 to 2: the version, first, and each sign-in client's role as a list of one."""
    out: dict[str, Any] = {"version": 2, **{k: v for k, v in block.items() if k != "version"}}
    needs = out.get("needs")
    if isinstance(needs, list):
        out["needs"] = [_roles(need) for need in needs]
    return out


def _roles(need: Any) -> Any:
    """A sign-in client's `role: NAME` as `roles: [{"name": NAME}]`, where the role stood."""
    if not isinstance(need, dict) or need.get("type") != "auth.sign-in-client" or "roles" in need \
            or not isinstance(need.get("role"), str):
        return need
    return {("roles" if k == "role" else k): ([{"name": v}] if k == "role" else v) for k, v in need.items()}


# Each version's step to the next; a block chains them up to VERSION.
TRANSFORMS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {1: _v1_to_v2}


def version_of(block: dict[str, Any]) -> Any:
    """A block's version: 1 when it names none."""
    return block.get("version", 1)


def upgrade(block: Any) -> Any:
    """The block at VERSION, through each version's step in turn. A block of a version
    there is no step from (or no object) comes back as it is, for the check to say."""
    if not isinstance(block, dict):
        return block
    block = copy.deepcopy(block)
    while True:
        version = version_of(block)
        if isinstance(version, bool) or not isinstance(version, int) or version not in TRANSFORMS:
            return block
        block = TRANSFORMS[version](block)


def upgraded(config: Any) -> Any:
    """pubrules.json with its deploy block upgraded; the rest as it was."""
    if not isinstance(config, dict) or not isinstance(config.get(BLOCK), dict):
        return config
    return {**config, BLOCK: upgrade(config[BLOCK])}


def rewrite(root: Path) -> list[str]:
    """Write pubrules.json's deploy block back at VERSION, for `pubdeploy bump`: a line when
    it moved. The text is edited where the version and each role stand, and kept only when
    it then reads as the upgraded JSON; otherwise the file is written whole."""
    path = root / CONFIG
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    config = json.loads(text)
    if not isinstance(config, dict) or not isinstance(config.get(BLOCK), dict):
        return []
    was = version_of(config[BLOCK])
    expected = upgraded(config)
    if expected == config:
        return []
    path.write_text(_edited(text, config, expected), encoding="utf-8")
    return [f"updated  {CONFIG} (deploy block version {was} -> {version_of(expected[BLOCK])})"]


def _edited(text: str, config: dict[str, Any], expected: dict[str, Any]) -> str:
    """The text with version 2 and the roles written into it, the rest as it was; or the
    whole file anew when that does not read as `expected`."""
    if "version" not in config[BLOCK]:
        deploy = re.search(r'"deploy"\s*:\s*\{(?P<space>\s*)', text)
        if deploy:
            space = deploy["space"] if "\n" in deploy["space"] else " "
            text = text[:deploy.end()] + f'"version": 2,{space}' + text[deploy.end():]
    for need in config[BLOCK].get("needs") or []:
        if _roles(need) is not need:
            role = json.dumps(need["role"])
            text = re.sub(r'"role"(\s*):(\s*)' + re.escape(role),
                          lambda m: f'"roles"{m[1]}:{m[2]}[{{"name": {role}}}]', text, count=1)
    try:
        if json.loads(text) == expected:
            return text
    except ValueError:
        pass
    return json.dumps(expected, indent=2, ensure_ascii=False) + "\n"
