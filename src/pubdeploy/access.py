"""The `access` block of an org's release-state (state.json): who may use what, as the
org's own config, which the access converger applies to the realm. pubdeploy owns it,
as it owns the needs: services declare their permissions in their need's `roles`
(auth.sign-in-client, auth.permissions), each landing in a default set, and this block
says what the org does beyond that. One package reads both, so one owner versions both.

Version 1:

    "access": {"version": 1,
               "controllers": ["owner@example.eu"],
               "sets": {"docs-reviewers": {"description": "Sign off docs",
                                           "permissions": ["example.eu/docs-reviewers",
                                                           "example.eu/example-review"]}},
               "people": {"someone@example.org": {"sets": ["data", "docs-reviewers"]}}}

- `controllers`: who controls access (the realm role controller), at least one. A
  controller is in no set: they hold every permission as controller.
- `sets`: what the org changes of the sets: a set's description, and permissions
  (CLIENT/ROLE) it holds besides those whose need names it as their default set. A set
  listed here adds to the defaults and never takes from them; a set no permission reaches
  is the converger's to refuse, as it knows the needs.
- `people`: each person, by their address in lower case, and the sets they are in. A
  changed address is a removal and an addition.

`problems` says what is wrong with a block as written, in phrases as `pubrules sync`
prints, without the needs: names, addresses, and the rules that hold within the block.
`pubdeploy access-check [FILE]` runs it on a state.json. A block of a version there is a
step from is read through `upgrade` first (TRANSFORMS, one step a version; none yet).
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .schema import listed, phrase, validate
from .types.auth import CONTROLLER, DESCRIPTION, WORD

BLOCK = "access"
VERSION = 1
FILE = "state.json"
EMAIL = re.compile(r"[a-z0-9][a-z0-9._%+-]*@[a-z0-9-]+(\.[a-z0-9-]+)+")
NAME = re.compile(WORD["pattern"].strip("^$"))
ADDRESS = {"type": "string", "pattern": f"^{EMAIL.pattern}$",
           "x-phrase": "must be an email address, in lower case"}
PERMISSION = {"type": "string", "pattern": r"^[a-z0-9][a-z0-9.-]*/[a-z0-9][a-z0-9-]*$",
              "x-phrase": "must be a permission, CLIENT/ROLE, such as example.eu/docs-reviewers"}
SET = {"type": "object", "additionalProperties": False, "x-name": "a set",
       "x-phrase": "must be an object with the set's description, permissions or both",
       "properties": {
           "description": {"type": "string", "minLength": 1, "maxLength": DESCRIPTION,
                           "x-phrase": f"must be a description of 1 to {DESCRIPTION} characters"},
           "permissions": {"type": "array", "minItems": 1, "items": PERMISSION,
                           "x-phrase": "must be a list of permissions, each CLIENT/ROLE"}}}
PERSON = {"type": "object", "required": ["sets"], "additionalProperties": False, "x-name": "a person",
          "x-phrase": "must be an object with the person's sets",
          "properties": {"sets": {"type": "array", "items": {**WORD, "x-phrase": "must be a set's name, in lower case"},
                                  "x-phrase": "must be a list of sets' names"}}}
SCHEMA: dict[str, Any] = {
    "type": "object", "required": ["controllers"], "additionalProperties": False,
    "x-phrase": "must be an object, with controllers and maybe version, sets and people",
    "properties": {
        "version": {"const": VERSION, "x-phrase": f"must be {VERSION}, or left out"},
        "controllers": {"type": "array", "minItems": 1, "items": ADDRESS,
                        "description": "Who controls access: at least one address.",
                        "x-phrase": "must be a list of at least one address"},
        "sets": {"type": "object", "additionalProperties": SET, "x-phrase": "must be an object of sets, by name"},
        "people": {"type": "object", "additionalProperties": PERSON,
                   "x-phrase": "must be an object of people, by address"},
    },
}
# Each version's step to the next; a block chains them up to VERSION.
TRANSFORMS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def version_of(block: dict[str, Any]) -> Any:
    return block.get("version", 1)


def upgrade(block: Any) -> Any:
    """The block at VERSION, through each version's step in turn; as it is otherwise."""
    if not isinstance(block, dict):
        return block
    block = copy.deepcopy(block)
    while isinstance(version_of(block), int) and not isinstance(version_of(block), bool) \
            and version_of(block) in TRANSFORMS:
        block = TRANSFORMS[version_of(block)](block)
    return block


def twice(items: list[Any]) -> list[Any]:
    """Each item listed more than once, once, in the order it first came."""
    seen: set[Any] = set()
    out: list[Any] = []
    for item in items:
        if item in seen and item not in out:
            out.append(item)
        seen.add(item)
    return out


def problems(block: Any) -> list[str]:
    """What is wrong with an access block: phrases, none when it is sound."""
    block = upgrade(block)
    out = [phrase(BLOCK, *found) for found in validate(block, SCHEMA)]
    if not isinstance(block, dict):
        return out
    for name in block.get("sets") or {}:
        if not NAME.fullmatch(name):
            out.append(f"access: sets: {name} must be a set's name, in lower case")
        elif name == CONTROLLER:
            out.append(f"access: sets: {CONTROLLER} is no set: the controller holds every permission as controller")
    for name, entry in (block.get("sets") or {}).items():
        if entry == {}:
            out.append(f"access: sets.{name} changes nothing: give its description, permissions or both")
        if isinstance(entry, dict) and isinstance(entry.get("permissions"), list):
            out += [f"access: sets.{name}.permissions lists {p} twice" for p in twice(entry["permissions"])]
    controllers = block.get("controllers") if isinstance(block.get("controllers"), list) else []
    out += [f"access: controllers lists {c} twice" for c in twice(controllers)]
    for address, person in (block.get("people") or {}).items():
        if not EMAIL.fullmatch(address):
            out.append(f"access: people: {address} must be an email address, in lower case")
        sets = person.get("sets") if isinstance(person, dict) and isinstance(person.get("sets"), list) else []
        out += [f"access: people.{address}.sets lists {s} twice" for s in twice(sets)]
        if CONTROLLER in sets:
            out.append(f"access: people.{address}.sets: {CONTROLLER} is no set; controllers are listed in controllers")
        if address in controllers and sets:
            out.append(f"access: people.{address} is a controller, and a controller is in no set: "
                       f"take {listed(sets)} from their sets")
    return out


def check_file(path: Path) -> tuple[list[str], bool]:
    """`pubdeploy access-check`: the access block of a state.json, as lines, and whether it fails.
    The file must be in the working directory (or a temporary one): pubdeploy stops otherwise."""
    from .config import confined  # noqa: PLC0415
    path = confined(path, "the state.json")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"access: {path.name} cannot be read as JSON ({type(e).__name__})"], True
    if not isinstance(state, dict) or BLOCK not in state:
        return [f"access: {path.name} has no access block"], False
    found = problems(state[BLOCK])
    if found:
        return found, True
    block = upgrade(state[BLOCK])
    return [f"access: sound: {len(block['controllers'])} controller(s), {len(block.get('sets') or {})} set(s) "
            f"changed, {len(block.get('people') or {})} people"], False
