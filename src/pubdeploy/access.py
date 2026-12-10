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


# The access converger's own reasoning, offline: what the needs declare, what the org
# config wants of the realm, and what to change for Keycloak to hold it. The auth.access
# need (types/auth.py) reads the needs and the realm and runs the plan through auth's
# access-converge.py; everything it decides is here, so every rule is tested without either.

ROLE_TYPES = ("auth.sign-in-client", "auth.permissions")


def needs_of(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Every need of a pubrules.json's deploy block, its units' too."""
    block = config.get("deploy") if isinstance(config, dict) else None
    if not isinstance(block, dict):
        return []
    found = [n for n in block.get("needs") or [] if isinstance(n, dict)]
    for unit in (block.get("units") or {}).values():
        if isinstance(unit, dict):
            found += [n for n in unit.get("needs") or [] if isinstance(n, dict)]
    return found


def declared(configs: dict[str, dict[str, Any]], realm: str, client: str) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The roles the repositories' needs declare on the realm's client, by name, each with its
    description, default set and the repositories declaring it; and the problems: a role two
    repositories declare differently. `configs`: each repository's pubrules.json, by name."""
    roles: dict[str, dict[str, Any]] = {}
    out: list[str] = []
    for repo in sorted(configs):
        for need in needs_of(configs[repo]):
            if need.get("type") not in ROLE_TYPES or need.get("realm") != realm:
                continue
            # A sign-in client's roles are on its domain's client (register-app.py); auth.permissions names its client.
            on = need.get("client") if need.get("type") == "auth.permissions" else need.get("domain")
            if on != client:
                continue
            for role in need.get("roles") or []:
                if not isinstance(role, dict) or not isinstance(role.get("name"), str):
                    continue
                entry = {"description": role.get("description"), "set": role.get("set") or role["name"]}
                held = roles.get(role["name"])
                if held is None:
                    roles[role["name"]] = {**entry, "repos": [repo]}
                elif (held["description"], held["set"]) != (entry["description"], entry["set"]):
                    out.append(f"{role['name']} is declared by {listed(held['repos'])} and by {repo}, differently: "
                               "give it one description and one set")
                elif repo not in held["repos"]:
                    held["repos"].append(repo)
    return roles, out


def desired(roles: dict[str, dict[str, Any]], block: dict[str, Any], client: str) -> tuple[dict[str, Any], list[str], list[str]]:
    """What the realm should hold, from the declared roles and the access block, and the
    problems that stop the converger (a role without a description, a set no permission
    reaches), and notes (an override that repeats what the defaults give)."""
    block = upgrade(block)
    problems_found: list[str] = []
    notes: list[str] = []
    for name, role in sorted(roles.items()):
        if not role.get("description"):
            problems_found.append(f"{name} has no description: give it one in {listed(role['repos'])}'s need")
    sets: dict[str, dict[str, Any]] = {}
    for name, role in sorted(roles.items()):
        sets.setdefault(role["set"], {"permissions": set(), "description": ""})["permissions"].add(name)
    defaults = {name: set(entry["permissions"]) for name, entry in sets.items()}
    for name, entry in sorted((block.get("sets") or {}).items()):
        wanted = set()
        for permission in entry.get("permissions") or []:
            on, role = permission.split("/", 1)
            if on != client:
                notes.append(f"access: sets.{name} holds {permission}, on a client this converger does not apply "
                             f"({client}): left alone")
                continue
            if role not in roles:
                problems_found.append(f"access: sets.{name} holds {permission}, which no need declares")
                continue
            wanted.add(role)
        if name not in sets and not wanted:
            problems_found.append(f"access: sets.{name}: no permission reaches it, so it would be an empty set")
            continue
        target = sets.setdefault(name, {"permissions": set(), "description": ""})
        if wanted and wanted <= defaults.get(name, set()):
            notes.append(f"access: sets.{name}.permissions only repeats what the needs give it")
        target["permissions"] |= wanted
        if entry.get("description"):
            target["description"] = entry["description"]
    for name, entry in sets.items():
        if not entry["description"]:
            own = roles.get(name) or roles[sorted(entry["permissions"])[0]]
            entry["description"] = own.get("description") or ""
    members: dict[str, set[str]] = {name: set() for name in sets}
    for address, person in (block.get("people") or {}).items():
        for name in person.get("sets") or []:
            if name not in members:
                problems_found.append(f"access: people.{address} is in {name}, a set no permission reaches")
                continue
            members[name].add(address)
    return {"roles": {n: r.get("description") or "" for n, r in roles.items()},
            "sets": {n: {"description": e["description"], "permissions": sorted(e["permissions"]),
                         "members": sorted(members[n])} for n, e in sorted(sets.items())},
            "people": sorted(block.get("people") or {}),
            "controllers": sorted(block.get("controllers") or [])}, problems_found, notes


def granted(state: dict[str, Any]) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """(set, permission) and (set, person) pairs a desired or applied state grants."""
    sets = state.get("sets") or {}
    return ({(s, p) for s, e in sets.items() for p in e.get("permissions", [])},
            {(s, m) for s, e in sets.items() for m in e.get("members", [])})


MISSING = "missing in Keycloak"


def plan(want: dict[str, Any], live: dict[str, Any], last_applied: dict[str, Any] | None = None) -> dict[str, list]:
    """What to change for the realm (`live`, access-converge.py --status) to hold `want`
    (desired()): `operations` the fulfil applies under its Approve, each with the line the plan
    shows; `reports`, differences it only reports (controllers, sets and permissions nothing
    declares: deleting those takes an explicit Approve of its own, never this fulfil, and
    off-limits accounts). Taking access away that config does not grant (widening drift) is an
    operation: it narrows. Access config grants and Keycloak lacks is an operation too, shown as
    "missing in Keycloak"; with `last_applied` (the desired state of the last fulfil), a grant
    that was applied before and is gone (narrowing drift) is reported only, and one config added
    since says "added in config"."""
    ops: list[dict[str, Any]] = []
    reports: list[str] = []
    live_sets = live.get("sets") or {}
    live_roles = live.get("roles") or {}
    people = live.get("people") or {}
    before_perms, before_members = granted(last_applied) if last_applied else (set(), set())

    def why(pair: tuple[str, str], before: set[tuple[str, str]]) -> str | None:
        if last_applied is None:
            return MISSING
        return None if pair in before else "added in config"

    for name, description in sorted(want["roles"].items()):
        if name not in live_roles:
            ops.append({"op": "create-role", "role": name, "description": description,
                        "line": f"make the permission {name} ({MISSING})"})
        elif description and live_roles[name] != description:
            ops.append({"op": "role-description", "role": name, "description": description,
                        "line": f"describe the permission {name}: {description}"})
    for name in sorted(set(live_roles) - set(want["roles"]) - {"controller"}):
        reports.append(f"the permission {name} is in Keycloak and no need declares it: deleting it takes "
                       "an explicit Approve of its own")
    for name, entry in want["sets"].items():
        here = live_sets.get(name)
        if here is None:
            ops.append({"op": "create-set", "set": name, "description": entry["description"],
                        "line": f"make the set {name} ({MISSING})"})
            here = {"description": entry["description"], "permissions": [], "members": []}
        elif here.get("description") != entry["description"]:
            ops.append({"op": "set-description", "set": name, "description": entry["description"],
                        "line": f"describe the set {name}: {entry['description']}"})
        if here.get("other"):
            reports.append(f"the set {name} holds more than this client's permissions (a realm role, another "
                           "client's, or a subgroup): the converger leaves that alone")
        for role in entry["permissions"]:
            if role not in here.get("permissions", []):
                reason = why((name, role), before_perms)
                if reason is None:
                    reports.append(f"{role} was taken from the set {name} outside config: put it back with a "
                                   "pull request, or take it out of config")
                else:
                    ops.append({"op": "grant", "set": name, "role": role,
                                "line": f"put {role} in the set {name} ({reason})"})
        for role in here.get("permissions", []):
            if role not in entry["permissions"]:
                ops.append({"op": "revoke", "set": name, "role": role,
                            "line": f"take {role} from the set {name} (not in config)"})
        for address in entry["members"]:
            if address in here.get("members", []):
                continue
            account = people.get(address)
            if account is not None and (not account.get("enabled") or account.get("removed")):
                # The convergence engine reads this line (its access.OFF pattern) to tell who
                # Remove person may undo: change its wording only with the engine's.
                reports.append(f"{address} is in config for {name}, and their account is switched off or removed: "
                               "off-limits, pending removal from config")
                continue
            reason = why((name, address), before_members)
            if reason is None:
                reports.append(f"{address} was taken out of the set {name} outside config: put them back with a "
                               "pull request, or take them out of config")
                continue
            if account is None and not any(o["op"] == "invite" and o["email"] == address for o in ops):
                ops.append({"op": "invite", "email": address,
                            "line": f"make an account for {address} and send the invitation (the only email "
                                    "the converger causes)"})
            ops.append({"op": "join", "set": name, "email": address,
                        "line": f"put {address} in the set {name} ({reason})"})
        for address in here.get("members", []):
            if address not in entry["members"]:
                ops.append({"op": "leave", "set": name, "email": address,
                            "line": f"take {address} out of the set {name} (not in config)"})
    for name in sorted(set(live_sets) - set(want["sets"])):
        reports.append(f"the set {name} is in Keycloak and no permission reaches it in config: deleting it takes "
                       "an explicit Approve of its own")
    controllers = sorted(a for a, p in people.items() if p.get("controller"))
    if controllers != want["controllers"]:
        reports.append(f"controllers in Keycloak are {listed(controllers) if controllers else 'nobody'}, config says "
                       f"{listed(want['controllers']) if want['controllers'] else 'nobody'}: the converger never changes controllers; do it by hand")
    return {"operations": ops, "reports": reports}
