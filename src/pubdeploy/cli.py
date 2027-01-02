"""pubdeploy: what a service needs before it deploys, whether it has it,
and making it; and the checks a deploy to Kubernetes runs.

    pubdeploy walk [--fulfil] [--yes] [--unit NAME] [--kubectl CMD] [--server HOST]
                   [--zones PATH]... [--journal URL] [--json] [--offline] [--namespace NS]
                   [--tolerate-unknown]
    pubdeploy walk ... --need ID [--need ID]... [--budget-seconds S]
                                         only those needs: what a live run walks
    pubdeploy check ...                  walk without --fulfil
    pubdeploy machine [--unit U] [--mode check|fulfil] [--modes ID=MODE,...]
                                         the unit's needs as a state machine (XState JSON)
    pubdeploy executor --engine URL --run ID [--journal URL]
                                         walk a live run's needs, reporting each move to the
                                         convergence engine (the run's token: PUBDEPLOY_RUN_TOKEN)
    pubdeploy types                      every need type, and its keys
    pubdeploy k8s preflight|diagnose     before an apply, and after a failed rollout
    pubdeploy patch plan|scanner|call|base|judge|compare|left|deploy
                                         which images to build again for security
    pubdeploy unplug check|render|follow
                                         an unplug experiment on a staging service
    pubdeploy sync-check [--check]       what `pubrules sync` runs of pubdeploy's
    pubdeploy bump                       what `pubrules bump` runs of pubdeploy's
    pubdeploy access-check [FILE]        the access block of a release-state's state.json
                                         (FILE, default state.json): who may use what
    pubdeploy access-remove EMAIL [--by EMAIL] [--need ID] [--server HOST]
                                         Remove person through the auth.access need: out of
                                         every set and role, signed out, switched off, stamped
    pubdeploy access-restore EMAIL [...] Put back: switched on, unstamped, invited, in no set
    pubdeploy access-resend EMAIL [...]  Resend invitation: the invitation again
    pubdeploy operate NAME ADDRESS --need ID [--read-only] [--server HOST]
                                         an operation the need's type offers (pg.database's
                                         upgrade-check of a candidate image, say)

A repository runs its pinned pubdeploy as ./pubdeploy, which `pubrules sync`
writes beside ./pubrules where pubrules.json has a deploy block, with each
deploy.providers wheel, so the need types other packages offer (pubsec's,
pg-backup's) load. It runs in the repository's root.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__

# One person's actions through the auth.access need, as `pubdeploy access-<action>`.
PERSON = {
    "remove": "Remove person: out of every set and role, signed out, switched off and stamped removed,",
    "restore": "Put back a person Remove person took out: switched on, unstamped, invited, in no set,",
    "resend": "Resend invitation: the invitation again, to an account switched on and not stamped,",
}


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else argv
    if given[:1] == ["k8s"]:
        # Its own parser, in a file a server can run without the rest.
        from .k8s import main as k8s  # noqa: PLC0415
        return k8s(given[1:])
    if given[:1] == ["unplug"]:
        from .unplug_jobs import main as unplug  # noqa: PLC0415
        return unplug(given[1:])
    if given[:1] == ["patch"]:
        from .patch import main as patch  # noqa: PLC0415
        return patch(given[1:])
    parser = argparse.ArgumentParser(prog="pubdeploy", description=__doc__.split("\n")[0])
    parser.add_argument("--version", action="version", version=f"pubdeploy {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    for verb, said in (("walk", "check every need, in order, print each one's state, and with --fulfil make "
                                "what is missing; exit 1 when one is not ready"),
                       ("check", "walk without --fulfil: check every need, changing nothing")):
        p = commands.add_parser(verb, help=said)
        if verb == "walk":
            p.add_argument("--fulfil", action="store_true",
                           help="after the checks, make each auto need that is missing, once the plan is confirmed")
            p.add_argument("--yes", action="store_true", help="confirm the plan without asking (no write token "
                                                              "is asked for without a terminal)")
        p.add_argument("--tolerate-unknown", action="store_true",
                       help="exit 0 unless a need is missing, drift or blocked: an unknown one fails nothing")
        p.add_argument("--unit", metavar="NAME", help="walk one unit of the deploy block; every unit by default")
        p.add_argument("--offline", action="store_true",
                       help="check only what needs no network: the manifests against the needs, and the files")
        p.add_argument("--json", action="store_true", help="print the walk as a deploy-journal/2 document")
        p.add_argument("--kubectl", metavar="CMD",
                       help="the kubectl command, such as 'k3s kubectl --kubeconfig FILE', or the server's "
                            "read-only verb, 'ssh -i KEY deploy@HOST {unit} kubectl-read'")
        p.add_argument("--server", metavar="HOST", help="the admin channel: kubectl and commands over ssh root@HOST "
                                                         "(default SUSTENAUT_SERVER, without --kubectl)")
        p.add_argument("--zones", type=Path, metavar="PATH", action="append",
                       help="a pubrules.json, here or in a checkout beside this one, whose hosting block "
                            "keeps the zone of a unit's host; one per owner whose zones the hosts are in")
        p.add_argument("--journal", metavar="URL", help="also write the journal to storage (or PUBRULES_JOURNAL_URL)")
        p.add_argument("--namespace", metavar="NS", help="another namespace than the unit's")
        p.add_argument("--need", metavar="ID", action="append", dest="needs",
                       help="walk only this need (repeat it): the needs it waits for are checked, never "
                            "fulfilled, and when one of those it waits for directly is not ready nothing is "
                            "done (exit 2)")
        p.add_argument("--budget-seconds", type=float, metavar="S",
                       help="the most a check or a fulfil may take, below its type's budget")
    commands.add_parser("types", help="every need type pubdeploy and the installed packages offer, and its keys")
    commands.add_parser("k8s", help="check the Secrets rendered manifests read before a deploy, or show "
                                    "why a rollout failed (pubdeploy k8s --help)")
    commands.add_parser("patch", help="which images to build again for security, and whether the new ones may take "
                                      "their place (pubdeploy patch --help)")
    commands.add_parser("unplug", help="take one thing away from a staging service for a few minutes, on "
                                       "purpose, and see what happens (pubdeploy unplug --help)")
    p = commands.add_parser("machine", help="the unit's needs as a state machine (XState JSON), which the "
                                            "convergence engine runs live")
    p.add_argument("--unit", metavar="NAME", help="the unit; needed when the block has several")
    p.add_argument("--mode", choices=("check", "fulfil"), help="every need in this mode")
    p.add_argument("--modes", metavar="ID=MODE,...", default="", help="a need's own mode, over --mode")
    p = commands.add_parser("executor", help="walk a live run's needs outside the convergence engine, reporting "
                                             "each move to it: what a run's Job runs")
    p.add_argument("--engine", metavar="URL", required=True, help="the convergence engine's address, as the "
                                                                  "run's Job reaches it")
    p.add_argument("--run", metavar="ID", required=True, help="the run's id")
    p.add_argument("--journal", metavar="URL", default="", help="also write each walk's journal to storage")
    p = commands.add_parser("sync-check", help="the deploy block's offline check: what pubrules sync runs")
    p.add_argument("--check", action="store_true", help="fail when the deploy block is wrong")
    commands.add_parser("bump", help="move deploy.providers and the uses of pubdeploy's workflows to the "
                                     "latest releases: what pubrules bump runs")
    p = commands.add_parser("access-check", help="check the access block of a release-state's state.json: "
                                                 "who may use what; exit 1 when it is wrong")
    p.add_argument("file", nargs="?", type=Path, default=Path("state.json"), help="the state.json (default: here)")
    for action, said in PERSON.items():
        p = commands.add_parser(f"access-{action}", help=f"{said} through the deploy block's auth.access need; "
                                                         "exit 1 when it was not done")
        p.add_argument("address", metavar="EMAIL", help="the person")
        p.add_argument("--by", metavar="EMAIL", help="who asked (default PUBRULES_WALK_BY, as the engine sets it)")
        p.add_argument("--need", metavar="ID", help="the auth.access need, when the block has several")
        p.add_argument("--server", metavar="HOST", help="the admin channel (default SUSTENAUT_SERVER)")
    p = commands.add_parser("operate", help="an operation the need's type offers, on the deploy block's need; "
                                            "exit 1 when it found something wrong, 2 when it could not run")
    p.add_argument("name", metavar="NAME", help="the operation, as the need type names it")
    p.add_argument("address", metavar="ADDRESS", help="what it acts on (a candidate image, say)")
    p.add_argument("--need", metavar="ID", help="the need, when several offer the operation")
    p.add_argument("--read-only", action="store_true",
                   help="refuse (exit 2) unless the need type marks the operation read (an automatic run's)")
    p.add_argument("--server", metavar="HOST", help="the admin channel (default SUSTENAUT_SERVER)")
    args = parser.parse_args(given)
    root = Path.cwd()
    if args.command == "types":
        from . import run_types  # noqa: PLC0415
        return run_types()
    if args.command == "sync-check":
        from .config import read_config  # noqa: PLC0415
        from .hooks import check  # noqa: PLC0415
        lines, failed = check(root, read_config(root), args.check)
        for line in lines:
            print(line, file=sys.stderr if line.startswith("pubdeploy:") else sys.stdout)
        return 1 if failed else 0
    if args.command == "machine":
        from . import run_machine  # noqa: PLC0415
        modes = dict(pair.split("=", 1) for pair in args.modes.split(",") if "=" in pair)
        return run_machine(root, args.unit, args.mode, modes)
    if args.command == "executor":
        from .executor import main as executor  # noqa: PLC0415
        return executor(args.engine, args.run, args.journal, root)
    if args.command == "access-check":
        from .access import check_file  # noqa: PLC0415
        lines, failed = check_file(args.file)
        for line in lines:
            print(line, file=sys.stderr if failed else sys.stdout)
        return 1 if failed else 0
    if args.command.startswith("access-") and args.command[len("access-"):] in PERSON:
        from . import run_access_person  # noqa: PLC0415
        return run_access_person(root, args.command[len("access-"):], args.address, args.by, args.need, args.server)
    if args.command == "operate":
        from . import run_operate  # noqa: PLC0415
        return run_operate(root, args.name, args.address, args.need, args.server, read_only=args.read_only)
    if args.command == "bump":
        from .hooks import bump  # noqa: PLC0415
        for line in bump(root):
            print(line)
        return 0
    from . import run_walk  # noqa: PLC0415
    from .config import confined  # noqa: PLC0415
    # --zones is another repository's pubrules.json, so it may be in a
    # checkout beside this one: a pubrules.json in the parent directory's tree.
    zones = [confined(z, "the --zones file", also=(root.parent,)) for z in args.zones or []] or None
    for z, given in zip(zones or [], args.zones or []):
        if z.name != "pubrules.json":
            sys.exit(f"pubdeploy: the --zones file ({given}) must be a repository's pubrules.json")
    return run_walk(root, args.offline, args.json, args.kubectl, zones, args.namespace,
                    fulfil=getattr(args, "fulfil", False), unit=args.unit, server=args.server,
                    yes=getattr(args, "yes", False), journal_url=args.journal,
                    tolerate_unknown=args.tolerate_unknown, only=args.needs, budget_seconds=args.budget_seconds)


if __name__ == "__main__":
    sys.exit(main())
