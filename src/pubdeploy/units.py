"""A deploy block's units, and what `pubrules sync --check` asks of its workflow.

The top level of the deploy block is the unit its `namespace` names; `units`
adds more, each with its own namespace, overlay, gate and host:

    "deploy": {"namespace": "example", "overlay": "k8s", "gate": "DEPLOY_EXAMPLE",
               "units": {"other": {"namespace": "example-other", "overlay": "k8s-other",
                                   "gate": "DEPLOY_OTHER", "host": "other.example.eu"}},
               "needs": [...]}

They share the workflow, and every need with no `unit`; `"unit": "other"`
scopes a need to one. A unit takes nothing of the top level's namespace,
overlay, gate, host or from.

A unit's `from` says what it runs. `main` (the default): each commit that
passed CI on main, deployed by the workflow. `release`: a released version
only, deployed by the release workflow (`release_workflow`, default
deploy-live.yml), which calls k8s-deploy-release.yml with the version to
deploy. So one repository runs a staging unit from main beside a live unit
from its releases, and the units of each workflow's deploys lines are the
units of that `from`. The release workflow starts on `workflow_dispatch`
alone, with a required input `version`: the engine dispatches it once a
release is published, and a person rolls back by dispatching an older one.

When the workflow calls pubdeploy's k8s-deploy.yml, its `deploys` lines and
the units must agree: each unit's overlay and namespace (the unit the
server's program deploys, and the namespace it deploys into) a line, and
each line a unit. k8s-deploy.yml deploys what a run of the CI workflow
tested, so the workflow must start on `workflow_run` of it, with `actions:
read`, and on `workflow_dispatch`, by which the gate's and the rollout's
fulfils run it. It records each deploy, so the workflow must give it
`deployments: write`: a called workflow that asks for more than its caller
gives does not start at all. The bump that moves the pin rewrites a caller
that lacks one of these (`retrigger`).

Where the repository also has an image.yml calling k8s-image.yml, a deploy
takes the image that built only when both calls gave it the same image, check
and build-args, and image.yml must start on each push to main: otherwise
every deploy builds its image again.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, NamedTuple

import yaml

from .schema import DEFAULT_OVERLAY, DEFAULT_WORKFLOW, WORKFLOWS

OWN = ("namespace", "overlay", "gate", "host", "from")
K8S_DEPLOY = re.compile(r"(?P<owner>[A-Za-z0-9][A-Za-z0-9-]*)/pubdeploy/\.github/workflows/k8s-deploy\.ya?ml@"
                        r"(?:v|[0-9a-f]{40}[ \t]+#[ \t]*v)(?P<version>[0-9][^\s'\"]*)")
K8S_DEPLOY_RELEASE = re.compile(r"(?P<owner>[A-Za-z0-9][A-Za-z0-9-]*)/pubdeploy/\.github/workflows/"
                                r"k8s-deploy-release\.ya?ml@"
                                r"(?:v|[0-9a-f]{40}[ \t]+#[ \t]*v)(?P<version>[0-9][^\s'\"]*)")
# A job's `uses:` as YAML reads it: a commit pin's "# vX.Y.Z" is a comment, gone by then.
CALLS = re.compile(r"/pubdeploy/\.github/workflows/k8s-deploy\.ya?ml@")
CALLS_IMAGE = re.compile(r"/pubdeploy/\.github/workflows/k8s-image\.ya?ml@")
IMAGE_WORKFLOW = "image.yml"  # the name k8s-deploy.yml looks for
CALLS_PATCH = re.compile(r"/pubdeploy/\.github/workflows/k8s-patch\.ya?ml@")
PATCH_WORKFLOW = "patch.yml"  # the only name a patched image is taken from
CALLS_RELEASE = re.compile(r"/pubdeploy/\.github/workflows/k8s-deploy-release\.ya?ml@")
DEFAULT_RELEASE_WORKFLOW = "deploy-live.yml"
MAIN, RELEASE = "main", "release"
# The CI workflow pubrules sync writes, by name: ci.yml (named ci) from
# pubrules 0.52.0, main.yml (named main) before.
CI_YML = Path(".github/workflows/ci.yml")
SYNC_HEADER = "# Written by `pubrules sync`"


def ci_name(root: Path) -> str:
    """The name of the workflow whose run on main a deploy follows: ci where
    pubrules sync wrote ci.yml, else main."""
    try:
        text = (root / CI_YML).read_text(encoding="utf-8")
    except OSError:
        return "main"
    return "ci" if text.startswith(SYNC_HEADER) else "main"


def trigger(ci: str) -> str:
    return f"  workflow_run: {{ workflows: [{ci}], types: [completed], branches: [main] }}"


DISPATCH = "  workflow_dispatch: {}"
PERMISSIONS = "permissions: { actions: read, contents: read, deployments: write, packages: write }"


# The one unit of an off-cluster block, which has no namespace to name it.
OFF_CLUSTER = ""


def names(block: dict[str, Any]) -> list[str]:
    """The units, by name: the top level's first. An off-cluster block has one, OFF_CLUSTER."""
    if "namespace" not in block:
        return [OFF_CLUSTER]
    return [block["namespace"], *sorted(block.get("units") or {})]


def unit_block(block: dict[str, Any], unit: str) -> dict[str, Any]:
    """The block as one unit sees it: its own namespace, overlay, gate and host."""
    shared = {k: v for k, v in block.items() if k not in ("units", *OWN)}
    if unit == block.get("namespace", OFF_CLUSTER):
        own = {k: block[k] for k in OWN if k in block}
    else:
        own = dict((block.get("units") or {})[unit])
    return {**shared, **own, "unit": unit}


def source(block: dict[str, Any], unit: str) -> str:
    """What the unit runs: main or release."""
    return unit_block(block, unit).get("from", MAIN)


class Line(NamedTuple):
    """A line of `deploys`: DIR UNIT [VARIABLE]."""
    overlay: str
    unit: str
    variable: str  # the unit deploys only while this variable is "on"; "" for always


def deploy_lines(text: str, pattern: re.Pattern[str] = CALLS) -> list[Line] | None:
    """Each line of `deploys` of a workflow calling k8s-deploy.yml (or, given its pattern,
    k8s-deploy-release.yml), or None when it calls none. A line that names no unit is left out."""
    try:
        found = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    jobs = found.get("jobs") if isinstance(found, dict) else None
    out: list[Line] | None = None
    for job in (jobs or {}).values():
        if isinstance(job, dict) and pattern.search(str(job.get("uses", ""))):
            given = str((job.get("with") or {}).get("deploys", ""))
            words = [line.split() for line in given.splitlines()]
            out = (out or []) + [Line(w[0], w[1], w[2] if len(w) > 2 else "") for w in words if len(w) >= 2]
    return out


def deploys(text: str, pattern: re.Pattern[str] = CALLS) -> list[tuple[str, str]] | None:
    """The (overlay, unit) of each of its `deploy_lines`, or None when it calls none."""
    lines = deploy_lines(text, pattern)
    return None if lines is None else [(line.overlay, line.unit) for line in lines]


def problems(root: Path, block: dict[str, Any]) -> list[str]:
    """What is wrong with the workflow for the units: none when it calls no k8s-deploy.yml,
    or the block is off-cluster."""
    if "namespace" not in block:
        return []
    out = []
    workflow = block.get("workflow", DEFAULT_WORKFLOW)
    try:
        text = (root / WORKFLOWS / workflow).read_text(encoding="utf-8")
    except OSError:
        text = None
    if text is not None:
        out += trigger_problems(text, workflow, ci_name(root))
        out += line_problems(block, deploys(text), workflow, MAIN)
        out += image_problems(root, text, workflow)
        out += patch_problems(root, text, workflow)
    released = [u for u in names(block) if source(block, u) == RELEASE]
    release_workflow = block.get("release_workflow", DEFAULT_RELEASE_WORKFLOW)
    try:
        text = (root / WORKFLOWS / release_workflow).read_text(encoding="utf-8")
    except OSError:
        if released:
            out.append(f"deploy: unit {listed_units(released)} {'is' if len(released) == 1 else 'are'} from "
                       f"release, and {release_workflow} is not in {WORKFLOWS}: add it, calling "
                       f"k8s-deploy-release.yml")
        return out
    lines = deploys(text, CALLS_RELEASE)
    if lines is None:
        if released:
            out.append(f"deploy: {release_workflow} deploys the units from release, and calls no "
                       f"k8s-deploy-release.yml")
        return out
    out += release_trigger_problems(text, release_workflow)
    out += line_problems(block, lines, release_workflow, RELEASE)
    return out


def calls(text: str, pattern: re.Pattern[str]) -> list[dict[str, str]]:
    """What each job calling the reusable workflow gives it of what makes an image."""
    try:
        found = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    jobs = found.get("jobs") if isinstance(found, dict) else None
    out = []
    for job in (jobs if isinstance(jobs, dict) else {}).values():
        if isinstance(job, dict) and pattern.search(str(job.get("uses", ""))):
            inputs = job.get("with")
            inputs = inputs if isinstance(inputs, dict) else {}
            out.append({name: str(inputs.get(name, "")).strip() for name in ("image", "check", "build-args")})
    return out


def image_problems(root: Path, text: str, workflow: str) -> list[str]:
    """An image.yml calling k8s-image.yml builds on each push to main what the deploy
    workflow would build: each of its images, with the same check and build-args."""
    try:
        image_text = (root / WORKFLOWS / IMAGE_WORKFLOW).read_text(encoding="utf-8")
    except OSError:
        return []
    built = calls(image_text, CALLS_IMAGE)
    if not built or not calls(text, CALLS):
        return []
    out = differences(built, IMAGE_WORKFLOW, text, workflow, "so the deploy builds it again")
    found = yaml.safe_load(image_text)
    on = found.get("on", found.get(True))  # YAML 1.1 reads `on` as true
    push = on.get("push") if isinstance(on, dict) else None
    if not (isinstance(push, dict) and "main" in (push.get("branches") or []) and not {"paths", "paths-ignore"} & set(push)):
        out.append(f"deploy: {IMAGE_WORKFLOW} builds the image of each commit on main: under on, have\n"
                   "  push: { branches: [main] }")
    return out


def differences(built: list[dict[str, str]], file: str, text: str, workflow: str, then: str) -> list[str]:
    """Where the calls in `file` give what makes an image otherwise than the deploy workflow's."""
    out = []
    for one in built:
        same = [d for d in calls(text, CALLS) if d["image"] == one["image"]]
        if not same:
            out.append(f"deploy: {file} builds the image '{one['image']}', and {workflow} deploys no such "
                       "image: give both the same")
        out += [f"deploy: {file} and {workflow} give {one['image']} a different {name}, {then}: give both the same"
                for name in ("check", "build-args") if any(d[name] != one[name] for d in same)]
    return out


def patch_problems(root: Path, text: str, workflow: str) -> list[str]:
    """A workflow calling k8s-patch.yml is patch.yml, can be started, and gives what the
    deploy workflow gives: its images, units, checks and build-args. One that deploys names a
    workflow that takes what it gives."""
    if not calls(text, CALLS):
        return []
    out = []
    for path in sorted((root / WORKFLOWS).glob("*.y*ml")):
        patch_text = path.read_text(encoding="utf-8")
        built = calls(patch_text, CALLS_PATCH)
        if not built:
            continue
        if path.name != PATCH_WORKFLOW:
            out.append(f"deploy: {path.name} calls k8s-patch.yml, and no image is taken from it: name it {PATCH_WORKFLOW}")
            continue
        out += differences(built, PATCH_WORKFLOW, text, workflow, "so a patched image is not what was deployed")
        if sorted(deploys(patch_text, CALLS_PATCH) or []) != sorted(deploys(text) or []):
            out.append(f"deploy: {PATCH_WORKFLOW} and {workflow} give different deploys lines: give both the same")
        found = yaml.safe_load(patch_text)
        on = found.get("on", found.get(True))  # YAML 1.1 reads `on` as true
        if not (isinstance(on, dict) and "workflow_dispatch" in on):
            out.append(f"deploy: {PATCH_WORKFLOW} is started by hand, or by what starts the night's runs: under on, have workflow_dispatch")
        for name in {str((job.get("with") or {}).get("workflow") or "") for job in found["jobs"].values() if isinstance(job, dict)} - {""}:
            if name != workflow:
                out.append(f"deploy: {PATCH_WORKFLOW} deploys with {name}, and {workflow} is what deploys: name that")
            elif len(calls(text, CALLS)) > 1:
                out.append(f"deploy: {PATCH_WORKFLOW} deploys with {workflow}, which calls k8s-deploy.yml more than once: "
                           "one digest can't be every image's, so leave workflow out")
            elif not takes_patches(text):
                out.append(f"deploy: {PATCH_WORKFLOW} deploys with {workflow}, which must take commit, digest and patch by hand "
                           "and pass all three on to k8s-deploy.yml")
    return out


def takes_patches(text: str) -> bool:
    """Whether the deploy workflow takes what `pubdeploy patch deploy` gives it, and passes it on."""
    found = yaml.safe_load(text)
    on = found.get("on", found.get(True))
    by_hand = (on.get("workflow_dispatch") or {}) if isinstance(on, dict) else {}
    given = [job.get("with") or {} for job in found["jobs"].values() if isinstance(job, dict) and CALLS.search(str(job.get("uses", "")))]
    return all(name in (by_hand.get("inputs") or {}) and all(f"inputs.{name}" in str(one.get(name, "")) for one in given)
               for name in ("commit", "digest", "patch"))


def listed_units(units: list[str]) -> str:
    return units[0] if len(units) == 1 else f"{', '.join(units[:-1])} and {units[-1]}"


def line_problems(block: dict[str, Any], lines: list[tuple[str, str]] | None, workflow: str,
                  wanted: str) -> list[str]:
    """The units from `wanted` and the deploys lines of its workflow must agree: a unit
    from the other source is no line of this one."""
    if lines is None:
        return []
    out = []
    every = {(unit_block(block, u).get("overlay", DEFAULT_OVERLAY), unit_block(block, u)["namespace"]): u
             for u in names(block)}
    units = {key: u for key, u in every.items() if source(block, u) == wanted}
    for (overlay, ns), unit in units.items():
        if (overlay, ns) not in lines:
            out.append(f"deploy: unit {unit} ({overlay}, namespace {ns}) is no deploys line of {workflow}: "
                       f"add \"{overlay} {ns}\" to its deploys")
    for overlay, ns in lines:
        if (overlay, ns) in units:
            continue
        if (overlay, ns) in every:
            unit = every[(overlay, ns)]
            out.append(f"deploy: {workflow}'s deploys line \"{overlay} {ns}\" is unit {unit}, which is from "
                       f"{source(block, unit)}, not {wanted}: drop the line, or set the unit's from to {wanted}")
        else:
            out.append(f"deploy: {workflow}'s deploys line \"{overlay} {ns}\" is no unit of the deploy block: "
                       f"add it to deploy.units, or drop the line")
    return out


RELEASE_TRIGGER = ("  workflow_dispatch:\n    inputs:\n      version: { description: The released version to deploy, "
                   "type: string, required: true }")


def release_trigger_problems(text: str, workflow: str) -> list[str]:
    """A caller of k8s-deploy-release.yml starts on workflow_dispatch alone, with a
    required input version: never on a push or a CI run, which would deploy main."""
    try:
        found = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return []
    on = found.get("on", found.get(True)) if isinstance(found, dict) else None  # YAML 1.1 reads `on` as true
    dispatch = on.get("workflow_dispatch") if isinstance(on, dict) else None
    inputs = (dispatch or {}).get("inputs") if isinstance(dispatch, dict) else None
    version = (inputs or {}).get("version") if isinstance(inputs, dict) else None
    alone = isinstance(on, dict) and list(on) == ["workflow_dispatch"]
    if alone and isinstance(version, dict) and version.get("required") is True:
        return []
    return [f"deploy: {workflow} calls k8s-deploy-release.yml, which deploys a released version given "
            f"by hand or by the engine: under on, have only\n{RELEASE_TRIGGER}"]


def trigger_problems(text: str, workflow: str, ci: str) -> list[str]:
    """A caller of k8s-deploy.yml starts on workflow_run of the CI workflow
    named `ci` (ci_name) and on workflow_dispatch, with actions: read and deployments: write."""
    m = K8S_DEPLOY.search(text)
    if not m:
        return []
    try:
        found = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return []
    on = found.get("on", found.get(True)) if isinstance(found, dict) else None  # YAML 1.1 reads `on` as true
    run = on.get("workflow_run") if isinstance(on, dict) else None
    runs = isinstance(run, dict) and ci in (run.get("workflows") or [])
    dispatched = isinstance(on, dict) and "workflow_dispatch" in on
    permissions = found.get("permissions") if isinstance(found, dict) else None
    given = permissions if isinstance(permissions, dict) else {}
    allowed = given.get("actions") in ("read", "write") and given.get("deployments") == "write"
    if runs and allowed and dispatched:
        return []
    return [f"deploy: {workflow} calls k8s-deploy.yml, which deploys what a run of {ci} "
            f"tested and records each deploy, and a walk runs it by hand: under on, have\n{trigger(ci)}\n{DISPATCH}\nand\n{PERMISSIONS}"]


def permitted(given: list[str]) -> list[str]:
    """The permissions, `name: access` each, with what k8s-deploy.yml asks for besides."""
    out = [p for p in given if not re.match(r"deployments:\s*(read|none)\b", p)]
    if not any(p.startswith("actions:") for p in out):
        out.insert(0, "actions: read")
    if not any(p.startswith("deployments:") for p in out):
        at = next((i for i, p in enumerate(out) if p.startswith("packages:")), len(out))
        out.insert(at, "deployments: write")
    return out


def retrigger(text: str, ci: str) -> str:
    """A caller of k8s-deploy.yml started by `push`, or by `workflow_run` of
    a workflow other than `ci`, started by `workflow_run` of `ci` instead,
    with `actions: read` and `deployments: write`: what trigger_problems names. Text it
    cannot read as one of those shapes is left as it is."""
    text = re.sub(r"(\bworkflows:[ \t]*\[[ \t]*)(['\"]?)main\2([ \t]*\])",
                  lambda m: f"{m[1]}{m[2]}{ci}{m[2]}{m[3]}", text) if ci != "main" else text
    lines = text.splitlines(keepends=True)
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"^on:\s*(#.*)?$", line):
            out.append(line)
            i += 1
            body = []
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                body.append(lines[i])
                i += 1
            kept, in_push = [], False
            for b in body:
                if re.match(r"^\s{1,3}\S", b):
                    in_push = bool(re.match(r"^\s+push:", b))
                if not in_push:
                    kept.append(b)
            if not any(re.match(r"^\s+workflow_dispatch:", b) for b in kept):
                at = next((k for k in range(len(kept), 0, -1) if kept[k - 1].strip()), 0)
                kept.insert(at, DISPATCH + "\n")
            if not any(re.match(r"^\s+workflow_run:", b) for b in body):
                kept.insert(0, trigger(ci) + "\n")
            out += kept
            continue
        m = re.match(r"^on:\s*(\[[^\]]*\]|[A-Za-z_]+|\{.*\})\s*$", line)
        if m:
            words = [w.strip() for w in re.split(r"[\[\],{}:]", m[1]) if w.strip() and w.strip() not in ("push", "{}")]
            words = [w for w in words if w not in ("workflow_run", "workflow_dispatch")] + ["workflow_dispatch"]
            out += ["on:\n", trigger(ci) + "\n", *[f"  {w}: {{}}\n" for w in words]]
            i += 1
            continue
        flow = re.match(r"^permissions:\s*\{(.*)\}\s*$", line)
        if flow:
            given = [p.strip() for p in flow[1].split(",") if p.strip()]
            out.append(f"permissions: {{ {', '.join(permitted(given))} }}\n")
            i += 1
            continue
        if re.match(r"^permissions:\s*$", line):
            out.append(line)
            i += 1
            block = []
            while i < len(lines) and lines[i].startswith((" ", "\t")):
                block.append(lines[i])
                i += 1
            indent = next((re.match(r"\s+", b)[0] for b in block if b.strip()), "  ")
            given = [b.strip() for b in block if b.strip()]
            wanted = permitted(given)
            out += block if wanted == given else [f"{indent}{w}\n" for w in wanted] + [b for b in block if not b.strip()]
            continue
        out.append(line)
        i += 1
    text = "".join(out)
    if not re.search(r"^permissions:", text, re.M):
        text = re.sub(r"^(jobs:)", PERMISSIONS + "\n\\1", text, count=1, flags=re.M)
    return text
