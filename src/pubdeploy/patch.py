"""`pubdeploy patch`: which of a service's images need building again for security, and
whether what was built may take their place. k8s-patch.yml runs it every night.

    pubdeploy patch plan --repo OWNER/NAME --deploys LINES [--record main] [--branch main]
    pubdeploy patch scanner
    pubdeploy patch call DIR --image IMAGE
    pubdeploy patch base DOCKERFILE
    pubdeploy patch judge SCAN [--base ENV]
    pubdeploy patch compare BEFORE AFTER
    pubdeploy patch left SCAN
    pubdeploy patch deploy --repo OWNER/NAME --deploys LINES --workflow FILE --versions JSON --looked DIR --report FILE

`plan` prints, as JSON, the versions to look at: what each unit runs, and the versions kept
for going back (the last KEPT that ran, and the last of each of the past DAYS days), none
from before the deploy block's `go_back`. `scanner` prints the scanner's image. `call`
prints what a commit's own workflow gave of `check` and `build-args`. `base` prints the
image a Dockerfile's last stage starts from. `judge` prints why an image should be built
again, one reason a line, and nothing when it is fine; on stderr it says what the scan saw.
`compare` says what building it again changed, and exits 1 when the new image may not take the old one's place, 3 when it
fixed nothing, so the old one stays. `left` prints the packages that still have a fix to take,
each with the day it was announced, as JSON. `deploy` gives the units the patched images of
what they run, and writes what went wrong or waits (patched.py).

SCAN, BEFORE and AFTER are OSV-Scanner's JSON of an image, with --all-packages. ENV is the
environment of the image `base` named, one NAME=value a line.

Only the base image and the system's packages are patched. A fix counts only when the
image's own release of the system has it: an advisory lists every release's. The service's
Python and npm packages must come out as they went in, and the system's release must be the
same, since anything else is a version nobody tested. Python and Node are in the base and no package, so the scanner does not see
them: their version is compared with the one in today's base.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import yaml

from . import patched, records, units
from .config import confined
from .patched import since

KEPT = 5
DAYS = 7
SCANNER: str = yaml.safe_load((Path(__file__).parent / "scanner-image.yaml").read_text(encoding="utf-8"))["image"]
# The service's own packages, as the scanner names where they come from.
OURS = ("PyPI", "npm")
# What the base or the system brings of those: Debian's packages, and the npm in Node's image.
THEIRS = re.compile(r"/?(usr/lib/|usr/share/|usr/local/lib/node_modules/|opt/yarn)")
# What may not move, of an interpreter's version: Python's minor, Node's major.
INTERPRETERS = {"PYTHON": 2, "NODE": 1}
VERSION = re.compile(r"(PYTHON|NODE)_VERSION=v?(\d+(?:\.\d+)*)")


class Wrong(ValueError):
    """Something that can't be read, or is not what it should be."""


# --- which versions ------------------------------------------------------------------------

def kept(worked: Iterable[records.Deploy], today: dt.date) -> list[records.Deploy]:
    """Of the deploys that worked, newest first, each version's newest: the last KEPT
    versions, and the last of each of the past DAYS days."""
    out: dict[str, records.Deploy] = {}
    seen: dict[str, records.Deploy] = {}
    days: set[str] = set()
    for deploy in worked:
        day = deploy.at[:10]
        recent = day >= (today - dt.timedelta(days=DAYS)).isoformat()
        if not recent and len(seen) >= KEPT:
            break
        newest = deploy.commit not in seen and len(seen) < KEPT
        seen.setdefault(deploy.commit, deploy)
        if newest or (recent and day not in days):
            out[deploy.commit] = seen[deploy.commit]
        days.add(day)
    return list(out.values())


def plan(gh: Callable[..., Any], repo: str, lines: str, record: str, branch: str, after: str | None,
         today: dt.date, say: Callable[[str], None]) -> list[dict[str, Any]]:
    """The versions to look at, those that run first."""
    found: dict[str, dict[str, Any]] = {}
    for unit in [line.split()[1] for line in lines.splitlines() if len(line.split()) > 1]:
        deploys = records.read(gh("GET", f"repos/{repo}/deployments?environment={record}&task=deploy:{unit}&per_page=100",
                                  None)).deploys
        ends: dict[int, str] = {}

        def ended(deploy: records.Deploy, ends: dict[int, str] = ends) -> str:
            if deploy.id not in ends:
                ends[deploy.id] = records.ended(gh("GET", f"repos/{repo}/deployments/{deploy.id}/statuses?per_page=100", None))
            return ends[deploy.id]

        if not deploys:
            say(f"{unit} has no deploy on record: nothing of it is looked at")
            continue
        # One that never reached the server changed nothing there.
        newest = next((d for d in deploys if ended(d) != records.NOT_REACHED), None)
        runs = newest if newest and ended(newest) == "success" else None
        if newest and runs is None:
            say(f"{unit}'s newest deploy is {ended(newest)}, so what it runs is not known")
        for deploy in kept((d for d in deploys if d.digest and ended(d) == "success"), today):
            one = found.setdefault(deploy.commit, {"commit": deploy.commit, "digest": "", "at": "", "units": []})
            if deploy.at > one["at"]:
                one.update(digest=deploy.digest, at=deploy.at)
            if runs and deploy.commit == runs.commit:
                one["units"].append(unit)
    out = []
    for one in found.values():
        if not since(gh, repo, one["commit"], branch):
            say(f"{one['commit']} is not a commit of {branch}: it is left out")
        elif after and not since(gh, repo, after, one["commit"]):
            say(f"{one['commit']} is from before {after}, and nobody goes back to it: it is left out")
        else:
            out.append({**one, "units": " ".join(one["units"]), "running": bool(one["units"])})
    return sorted(out, key=lambda v: (v["running"], v["at"]), reverse=True)


def own_call(root: Path, image: str) -> dict[str, str] | None:
    """What the commit's workflow gave k8s-deploy.yml for the image, if that can be told from
    the file alone: an expression can't."""
    for path in sorted((root / units.WORKFLOWS).glob("*.y*ml")):
        for given in units.calls(path.read_text(encoding="utf-8"), units.CALLS):
            if given["image"] == image:
                return None if any("${{" in v for v in given.values()) else given
    return None


def base_image(dockerfile: str) -> str | None:
    """What the last stage starts from, through the stages it is built on. None when that is
    nothing, or an argument names it."""
    stages: dict[str, str] = {}
    last = None
    for line in dockerfile.splitlines():
        m = re.match(r"\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*$", line, re.IGNORECASE)
        if m:
            last = stages.get(m[1].lower(), m[1])
            if m[2]:
                stages[m[2].lower()] = last
    return None if last is None or last == "scratch" or "$" in last else last


# --- what a scan says ----------------------------------------------------------------------

def load(path: Path) -> dict[str, Any]:
    try:
        scan = json.loads(confined(path, "the scan").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Wrong(f"{path} can't be read: {e}") from e
    # A scan that lists no system package says nothing about one, so it can't say all is well.
    if not isinstance(scan, dict) or not any(_system(r) and r.get("packages") for r in scan.get("results") or []):
        raise Wrong(f"{path} lists no package of the system: that is no scan of an image, with --all-packages")
    return scan


def _system(result: dict[str, Any]) -> bool:
    return bool(result["source"].get("type") == "os")


def fixable(scan: dict[str, Any]) -> dict[tuple[str, str], str]:
    """(package, advisory) to the version that fixes it, of the system's packages."""
    out = {}
    for result in filter(_system, scan["results"]):
        for found in result["packages"]:
            package = found["package"]
            for hole in found.get("vulnerabilities") or []:
                fixes = [event["fixed"] for affected in hole.get("affected") or []
                         if (affected.get("package") or {}).get("ecosystem") == package["ecosystem"]
                         and affected["package"]["name"] == package["name"]
                         for span in affected.get("ranges") or [] for event in span.get("events") or [] if "fixed" in event]
                if fixes:
                    out[package["name"], hole["id"]] = fixes[-1]
    return out


def seen(scan: dict[str, Any]) -> str:
    """What the scan saw of the system, so that a night with nothing to fix can be checked."""
    packages = [found for result in filter(_system, scan["results"]) for found in result["packages"]]
    holes = {(found["package"]["name"], hole["id"]) for found in packages for hole in found.get("vulnerabilities") or []}
    fixed = len(fixable(scan))
    return f"system packages: {len(packages)}, holes with a fix: {fixed}, without one: {len(holes) - fixed}"


def known_since(scan: dict[str, Any], left: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Each package with a fix to take, to the day the oldest of them was announced: that of
    the system's own advisory where it has one, else the hole's."""
    days: dict[tuple[str, str], str] = {}
    for result in filter(_system, scan["results"]):
        for found in result["packages"]:
            holes = found.get("vulnerabilities") or []
            for hole in holes:
                own = [h for h in holes if hole["id"] in (h.get("upstream") or []) and not h["id"].startswith("DEBIAN-CVE")]
                days[found["package"]["name"], hole["id"]] = min(str(h.get("published") or "")[:10] for h in own or [hole])
    out: dict[str, str] = {}
    for name, hole in left:
        out[name] = min(out.get(name, "9"), days[name, hole])
    return out


def systems(scan: dict[str, Any]) -> set[str]:
    """The system's release, as its packages name it: Debian:13."""
    return {p["package"]["ecosystem"] for r in filter(_system, scan["results"]) for p in r["packages"]}


def own_packages(scan: dict[str, Any]) -> Counter[tuple[str, str, str]]:
    """The service's own packages, each as often as it is installed. pip is the base's."""
    return Counter((p["package"]["ecosystem"], p["package"]["name"], p["package"]["version"])
                   for r in scan["results"] if not _system(r) and not THEIRS.match(r["source"]["path"])
                   for p in r["packages"] if p["package"]["ecosystem"] in OURS and p["package"]["name"] != "pip")


def interpreters(lines: Iterable[str]) -> dict[str, tuple[int, ...]]:
    return {m[1]: tuple(int(n) for n in m[2].split(".")) for m in map(VERSION.fullmatch, lines) if m}


def scanned_interpreters(scan: dict[str, Any]) -> dict[str, tuple[int, ...]]:
    """The last of each that the image's history sets."""
    layers = (scan.get("image_metadata") or {}).get("layer_metadata") or []
    return interpreters(layer["command"].removeprefix("ENV ") for layer in layers
                        if str(layer.get("command", "")).startswith("ENV "))


def dotted(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


def reasons(scan: dict[str, Any], base: dict[str, tuple[int, ...]]) -> list[str]:
    """Why the image should be built again."""
    holes: dict[str, int] = Counter(name for name, _ in fixable(scan))
    out = [f"{name}: {n} {'hole' if n == 1 else 'holes'} with a fix" for name, n in sorted(holes.items())]
    for name, has in scanned_interpreters(scan).items():
        if base.get(name, has) > has:
            out.append(f"{name.capitalize()} {dotted(has)}: {dotted(base[name])} is in the base")
    return out


def compare(before: dict[str, Any], after: dict[str, Any]) -> tuple[list[str], list[str], bool]:
    """(why the new image may not take the old one's place, what it changed, whether that fixed anything)."""
    wrong, said = [], []
    had, has = own_packages(before), own_packages(after)
    for word, some in (("no longer has", had - has), ("now has", has - had)):
        if some:
            wrong.append(f"the new image {word} {', '.join(f'{name} {version}' for _, name, version in sorted(some))}: "
                         "nobody tested this version so")
    # Under another release no hole of the old one is left, which is no fix.
    if systems(before) != systems(after):
        wrong.append(f"the system went from {', '.join(sorted(systems(before)))} to {', '.join(sorted(systems(after)))}: "
                     "nobody tested this version so")
    old, new = scanned_interpreters(before), scanned_interpreters(after)
    moved = False
    for name in sorted(old.keys() | new.keys()):
        a, b = old.get(name, ()), new.get(name, ())
        if a[:INTERPRETERS[name]] != b[:INTERPRETERS[name]] or b < a:
            wrong.append(f"{name.capitalize()} went from {dotted(a) or 'none'} to {dotted(b) or 'none'}: nobody tested this version so")
        elif a != b:
            moved = True
            said.append(f"{name.capitalize()} {dotted(a)} to {dotted(b)}")
    was, left = fixable(before), fixable(after)
    gone = was.keys() - left.keys()
    said.append(f"{len(gone)} of {len(was)} holes fixed")
    if left:
        said.append("still with a fix: " + ", ".join(
            f"{name} (since {day or 'an unknown day'})" for name, day in sorted(known_since(after, left).items())))
    return wrong, said, bool(gone) or moved


def went_back_after() -> str | None:
    """The commit nobody goes back to before, by the deploy block here."""
    config = json.loads(Path("pubrules.json").read_text(encoding="utf-8"))
    return ((config.get("deploy") or {}).get("go_back") or {}).get("after")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pubdeploy patch", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("plan", help="the versions to look at, as JSON")
    p.add_argument("--repo", required=True, metavar="OWNER/NAME")
    p.add_argument("--deploys", required=True, metavar="LINES", help="k8s-deploy.yml's input: DIR UNIT [VARIABLE] a line")
    p.add_argument("--record", default="main", help="the environment the deploys are recorded in")
    p.add_argument("--branch", default="main", help="the default branch")
    commands.add_parser("scanner", help="the scanner's image")
    p = commands.add_parser("call", help="what a commit's own workflow gave of check and build-args, as JSON, or null")
    p.add_argument("root", type=Path, metavar="DIR")
    p.add_argument("--image", required=True)
    p = commands.add_parser("base", help="the image a Dockerfile's last stage starts from")
    p.add_argument("dockerfile", type=Path, metavar="DOCKERFILE")
    p = commands.add_parser("judge", help="why an image should be built again")
    p.add_argument("scan", type=Path, metavar="SCAN")
    p.add_argument("--base", type=Path, metavar="ENV", help="today's base's environment")
    p = commands.add_parser("compare", help="whether the image built again may take the old one's place")
    p.add_argument("before", type=Path, metavar="BEFORE")
    p.add_argument("after", type=Path, metavar="AFTER")
    p = commands.add_parser("left", help="the packages that still have a fix to take, each with its day, as JSON")
    p.add_argument("scan", type=Path, metavar="SCAN")
    p = commands.add_parser("deploy", help="give the units the patched images of what they run")
    p.add_argument("--repo", required=True, metavar="OWNER/NAME")
    p.add_argument("--deploys", required=True, metavar="LINES", help="as for plan; the variables are in VARS, as JSON")
    p.add_argument("--record", default="main")
    p.add_argument("--branch", default="main")
    p.add_argument("--workflow", required=True, metavar="FILE", help="the workflow that deploys, such as deploy.yml")
    p.add_argument("--versions", required=True, metavar="JSON", help="what plan printed")
    p.add_argument("--looked", type=Path, required=True, metavar="DIR", help="what was found of each version, a JSON file each")
    p.add_argument("--report", type=Path, required=True, metavar="FILE")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Wrong as e:
        print(f"pubdeploy: {e}", file=sys.stderr)
        return 2


def run(args: argparse.Namespace) -> int:
    if args.command == "plan":
        from integrations.calls import Caller  # noqa: PLC0415

        from .github import api  # noqa: PLC0415
        after = went_back_after()
        print(json.dumps(plan(api(Caller(args.repo, "pubdeploy")), args.repo, args.deploys, args.record, args.branch, after,
                              dt.datetime.now(dt.timezone.utc).date(), lambda said: print(said, file=sys.stderr))))
    elif args.command == "scanner":
        print(SCANNER)
    elif args.command == "call":
        print(json.dumps(own_call(confined(args.root, "the commit's folder"), args.image)))
    elif args.command == "base":
        print(base_image(confined(args.dockerfile, "the Dockerfile").read_text(encoding="utf-8")) or "")
    elif args.command == "judge":
        base = interpreters(confined(args.base, "the base's environment").read_text(encoding="utf-8").splitlines()) if args.base else {}
        scan = load(args.scan)
        print(seen(scan), file=sys.stderr)  # the workflow reads the reasons from stdout
        print("\n".join(reasons(scan, base)))
    elif args.command == "left":
        scan = load(args.scan)
        print(json.dumps(known_since(scan, fixable(scan))))
    elif args.command == "deploy":
        from .github import api, github_caller  # noqa: PLC0415
        night = patched.Night(api(github_caller()), args.repo, args.record, args.branch, args.workflow, went_back_after(),
                              dt.datetime.now(dt.timezone.utc), time.sleep, print)
        report = confined(args.report, "the report")
        lines = patched.units(night, patched.on(args.deploys, json.loads(os.environ.get("VARS") or "{}")),
                              json.loads(args.versions), patched.looked(args.looked),
                              lambda lines: report.write_text(patched.report(lines), encoding="utf-8"))
        for one in lines:
            print(f"::{'error' if one['state'] == 'failed' else 'warning'}::{one['unit']}: {one['text']} {one['url']}".rstrip())
        return 1 if any(one["state"] == "failed" for one in lines) else 0
    else:
        wrong, said, fixed = compare(load(args.before), load(args.after))
        print("\n".join(said))
        for each in wrong:
            print(f"pubdeploy: {each}", file=sys.stderr)
        return 1 if wrong else 0 if fixed else 3
    return 0
