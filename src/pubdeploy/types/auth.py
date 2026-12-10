"""auth.sign-in-client: the service's sign-in client, registered with an
identity provider's realm by the auth repository's register-app.py, which
runs on the server, where the client is kept, and puts it in a Secret there.

It drives register-app.py as a service's register-client.sh does: the
script goes over the admin channel on python3's standard input, with the
registration's settings as arguments. The check asks `--status`, which
changes nothing and prints {"status": "none" | "waiting" | "registered"}:

    registered, and the Secret has both keys   ready
    registered, and the Secret is not there    missing: the fulfil makes it on the
                                               server, from the client kept there, so
                                               its value never leaves the server
    waiting                                    blocked: the approval record must be
                                               published; the fulfil writes it into
                                               `approvals` when that file is here
    none                                       blocked: a person signs in (human)

Without the admin channel it is unknown. Whether the person has the role on
the access page is not checked: the fix names the page.

`roles` lists the permissions the service declares, each a name, a
description people read on the access page, and the permission set it lands
in by default (`set`, its own name when not given). The names go to
register-app.py as --role, as the client's roles. pubdeploy only checks the
list (`param_problems`): which sets exist and who is in them is the org's
access config, which the access converger applies, never this need.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..model import Context, Need, Result, no_server
from . import Base, failed, restart, schema, secret_of
from .net import HOST, HTTPS

FILE = {"type": "string", "pattern": r"^(?!/)[A-Za-z0-9_./-]+$", "x-phrase": "must be a path from the repository"}
WORD = {"type": "string", "pattern": r"^[a-z0-9][a-z0-9-]*$", "x-phrase": "must be a lower-case name"}
KEYS = ["client-id", "client-secret"]
# The access page's own role: held by whoever controls access, never declared by a service, never in a set.
CONTROLLER = "controller"
DESCRIPTION = 200
ROLE = {"type": "object", "required": ["name"], "additionalProperties": False, "x-name": "a role",
        "x-phrase": "must be an object with the role's name, and maybe its description and set",
        "properties": {
            "name": {**WORD, "description": "The permission's name, as the service checks it."},
            "description": {"type": "string", "minLength": 1, "maxLength": DESCRIPTION,
                            "x-phrase": f"must be a description of 1 to {DESCRIPTION} characters",
                            "description": "What the permission lets a person do, as the access page shows it."},
            "set": {**WORD, "description": "The permission set it lands in by default; its own name when not given."},
        }}
ROLES = {"type": "array", "minItems": 1, "items": ROLE,
         "x-phrase": "must be a list of roles, each an object with a name"}
# Run on the server, on python3's standard input: the client kept there,
# applied as a Secret manifest on kubectl's standard input. argv: the
# client's file, the Secret's name and its namespace, none of them a value.
SECRET_SCRIPT = b'''import base64, json, subprocess, sys
client = json.load(open(sys.argv[1]))
b64 = lambda v: base64.b64encode(v.encode()).decode()
manifest = json.dumps({"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
                       "metadata": {"name": sys.argv[2], "namespace": sys.argv[3]},
                       "data": {"client-id": b64(client["client_id"]), "client-secret": b64(client["client_secret"])}})
sys.exit(subprocess.run(["k3s", "kubectl", "apply", "-f", "-"], input=manifest.encode()).returncode)
'''


def roles_problems(roles: list[dict[str, Any]]) -> list[str]:
    """What the schema cannot say of a list of roles: a name declared twice, and the controller."""
    out, seen = [], set()
    for i, role in enumerate(roles):
        if role["name"] in seen:
            out.append(f"roles[{i}].name {role['name']} is declared twice")
        seen.add(role["name"])
        for key in ("name", "set"):
            if role.get(key) == CONTROLLER:
                out.append(f"roles[{i}].{key} must not be {CONTROLLER}: the controller is the access "
                           f"page's own, and never in a set")
    return out


class Permissions(Base):
    """auth.permissions: the permissions a service declares on a client that already
    exists in a realm, one it does not register: a domain's client, say, whose roles a
    client of the realm's own carries in its tokens for a service off the cluster. The roles are as an auth.sign-in-client's.
    pubdeploy checks the list and applies none of it, as for a sign-in client: the
    access converger does, from the org's access config. It touches no cluster, so an
    off-cluster deploy block may hold it; its check is the list's own, offline."""
    type = "auth.permissions"
    grade = "none"
    offline = True
    cluster = False
    schema = schema({"realm": WORD,
                     "client": {"type": "string", "pattern": r"^[a-z0-9][a-z0-9.-]*$",
                                "x-phrase": "must be a client's id, in lower case, such as example.eu",
                                "description": "The client the roles are on."},
                     "roles": ROLES},
                    ("realm", "client", "roles"))

    def default_name(self, params: dict[str, Any]) -> str | None:
        return params.get("client") if isinstance(params.get("client"), str) else None

    def param_problems(self, params: dict[str, Any]) -> list[str]:
        return roles_problems(params["roles"])

    def check(self, need: Need, ctx: Context) -> Result:
        roles = need.params["roles"]
        return Result("ready", f"{len(roles)} permission{'' if len(roles) == 1 else 's'} declared on the "
                               f"{need.params['client']} client of the realm {need.params['realm']}, "
                               "for the access converger to apply",
                      details=[r["name"] for r in roles])


class SignInClient(Base):
    type = "auth.sign-in-client"
    grade = "auto"
    budget = 6.0
    fulfil_budget = 120.0
    needs_of_context = ("server",)
    schema = schema({"realm": WORD, "roles": ROLES, "auth": HTTPS, "domain": HOST, "host": HOST,
                     "state": {"type": "string", "pattern": r"^/[A-Za-z0-9_./-]+$",
                               "x-phrase": "must be the directory on the server where the client is kept"},
                     "client_name": {"type": "string", "minLength": 1},
                     "register_app": FILE, "approvals": FILE,
                     "access": {"type": "string", "pattern": r"^https://", "x-phrase": "must be an https:// address"},
                     "secret": {"type": "object", "required": ["name"], "additionalProperties": False,
                                "properties": {"name": {"type": "string",
                                                        "pattern": r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$"}},
                                "x-phrase": "must be an object with the Secret's name"}},
                    ("realm", "roles", "auth", "domain", "state", "secret"))

    def default_name(self, params: dict[str, Any]) -> str | None:
        """The first role's name: the need's id, as it was when a client had one role."""
        roles = params.get("roles")
        first = roles[0] if isinstance(roles, list) and roles else None
        return first.get("name") if isinstance(first, dict) and isinstance(first.get("name"), str) else None

    def param_problems(self, params: dict[str, Any]) -> list[str]:
        return roles_problems(params["roles"])

    def secret_keys(self, params: dict[str, Any]) -> list[str]:
        return list(KEYS)

    def script(self, need: Need, ctx: Context) -> Path:
        return Path(ctx.root) / need.params.get("register_app", "../auth/register-app.py")

    def argv(self, need: Need, ctx: Context, *more: str) -> list[str]:
        p = need.params
        host = p.get("host") or ctx.block.get("host") or p["domain"]
        return ["python3", "-I", "-", "--state-dir", p["state"], "--auth", p["auth"], "--domain", p["domain"],
                "--name", p.get("client_name", f"{p['domain']} {p['realm']} sites"),
                "--redirect", f"https://{host}/oauth2/callback", "--logout", f"https://{host}/",
                *[a for r in p["roles"] for a in ("--role", r["name"])], *more]

    def status(self, need: Need, ctx: Context) -> tuple[dict[str, Any] | None, Result | None]:
        script = self.script(need, ctx)
        if not script.is_file():
            return None, Result("unknown", f"no {script.name} at {need.params.get('register_app', '../auth/register-app.py')}",
                                fix="clone the auth repository beside this one, or give the need's register_app")
        ran = ctx.server(self.argv(need, ctx, "--status"), script.read_bytes())
        if ran.returncode == 127:
            return None, Result("unknown", "the sign-in client is judged over the admin channel only",
                                fix="run the walk with --server HOST, the admin channel")
        try:
            found = json.loads(ran.stdout)
        except ValueError:
            found = None
        if not isinstance(found, dict) or found.get("status") not in ("none", "waiting", "registered"):
            return None, Result("unknown", f"{script.name} --status gave no status",
                                fix=(ran.stderr.strip().splitlines() or [f"exit {ran.returncode}"])[-1][:300])
        return found, None

    def check(self, need: Need, ctx: Context) -> Result:
        found, result = self.status(need, ctx)
        if result is not None:
            return result
        secret, domain = (secret_of(need) or {})["name"], need.params["domain"]
        page = need.params.get("access", "the realm's access page")
        if found["status"] == "none":
            command = " ".join(self.argv(need, ctx))
            return Result("blocked", f"the {domain} client is not registered: a person signs in", fixable=False,
                          fix=f"ssh root@<server> \"{command}\" < {self.script(need, ctx).name}: it prints a link and "
                              f"a code; sign in there as the registrant, with the role {need.params['roles'][0]['name']} on {page}")
        if found["status"] == "waiting":
            approvals = need.params.get("approvals")
            record = found.get("record") if isinstance(found.get("record"), dict) else {}
            return Result("blocked", f"the {domain} client waits for its approval record",
                          fix=f"the approval record is waiting: add it to {approvals or 'the approvals file'} and apply",
                          details=[f"record {record.get('name', '?')} TXT"],
                          fixable=bool(approvals) and (Path(ctx.root) / approvals).is_file(), step="record")
        site = self.site(need, ctx)
        if site.state != "ready":
            return site
        # The Secret is read by k8s.secret, pubsec's, which alone reads a Secret's values.
        reader = ctx.types.get("k8s.secret")
        if reader is None:
            return Result("unknown", f"Secret {secret} is not looked at without k8s.secret",
                          fix="list pubsec in deploy.providers, as `pubrules sync` does")
        held = reader.check(Need("k8s.secret", secret, {"keys": KEYS}), ctx)
        if held.state == "ready":
            return Result("ready", f"the {domain} client is registered, and Secret {secret} has its keys")
        if held.state == "missing":
            return Result("missing", f"the {domain} client is registered, and Secret {secret} is not in {ctx.namespace}",
                          fix=f"run the walk with --fulfil, which makes it on the server", step="push")
        return held

    def site(self, need: Need, ctx: Context) -> Result:
        """Whether this site's redirect and logout URIs and role are on the registered
        client (register-app.py --site-status): every site of a domain shares one."""
        ran = ctx.server(self.argv(need, ctx, "--site-status"), self.script(need, ctx).read_bytes())
        lines = [line for line in ran.stdout.splitlines() if line.strip()]
        if ran.returncode == 0:
            return Result("ready", "this site is on the client")
        if ran.returncode == 1:
            gone = [line.rsplit(":", 1)[0] for line in lines if line.endswith(": missing")]
            return Result("missing", f"the {need.params['domain']} client lacks this site's {', '.join(gone)}",
                          fix="run the walk with --fulfil, which adds them to the client on the server", step="site")
        said = (lines or ran.stderr.strip().splitlines() or [f"exit {ran.returncode}"])[-1][:300]
        return Result("unknown", f"whether this site is on the client could not be read: {said}",
                      fix="./with-secrets ./pubdeploy walk --fulfil --server HOST, from a laptop with the auth checkout")

    def action(self, need: Need, ctx: Context) -> str:
        approvals = need.params.get("approvals")
        if ctx.results.get(need.id, Result("ready", "")).step == "record":
            return f"write the approval record into {approvals}, for a pull request there"
        if ctx.results.get(need.id, Result("ready", "")).step == "site":
            return (f"add this site's redirect and role to the {need.params['domain']} client on the server, "
                    f"then make Secret {(secret_of(need) or {}).get('name')}")
        return f"make Secret {(secret_of(need) or {}).get('name')} on the server, from the client kept there"

    def fulfil(self, need: Need, ctx: Context) -> Result:
        found, result = self.status(need, ctx)
        if result is not None:
            return Result("missing", result.summary, fix=result.fix)
        if found["status"] == "waiting":
            return self.record(need, ctx, found)
        if found["status"] != "registered":
            return Result("missing", "the client is not registered", fix="see the check's fix")
        if self.site(need, ctx).state == "missing":
            # The site's step: its URIs and roles added to the client the domain's sites share.
            ran = ctx.server(self.argv(need, ctx), self.script(need, ctx).read_bytes())
            if ran.returncode != 0:
                return failed("this site could not be added to the client on the server", ran)
        secret = (secret_of(need) or {})["name"]
        ran = ctx.server(["python3", "-I", "-", f"{need.params['state']}/client.json", secret, ctx.namespace],
                         SECRET_SCRIPT)
        if ran.returncode != 0:
            return failed(f"Secret {secret} was not made on the server", ran)
        site = self.site(need, ctx)  # read again, so the journal says ready from what the client holds
        if site.state != "ready":
            return Result(site.state, f"made Secret {secret}, but {site.summary}", fix=site.fix)
        return Result("ready", f"made Secret {secret} in {ctx.namespace} on the server, from the client kept there; "
                               "this site is on the client", details=restart(ctx, secret))

    def record(self, need: Need, ctx: Context, found: dict[str, Any]) -> Result:
        """The approval record, written into the approvals file, as register-client.sh does."""
        approvals = Path(ctx.root) / need.params["approvals"]
        value = (found.get("record") or {}).get("value")
        if not isinstance(value, str) or not value:
            return Result("missing", "the status gives no record to write", fix="see register-app.py's --status")
        try:
            held = json.loads(approvals.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return Result("missing", f"{need.params['approvals']} cannot be read as JSON", fix=type(e).__name__)
        if held.get("@") == value:
            return Result("missing", f"{need.params['approvals']} has the record already, and it is not published yet",
                          fix="merge it and apply there; the DNS may take a while (its TTL)")
        held["@"] = value
        approvals.write_text(json.dumps(held, indent=2) + "\n", encoding="utf-8")
        return Result("ready", f"wrote the approval record into {need.params['approvals']}: commit it, merge, apply")


# The admin client's secret is set on the server, from the Secret there, by the shell the
# script runs under: its value never leaves the server, nor is on a command line.
ADMIN_SHELL = ('export AUTH_CONFIG_CLIENT_SECRET="$(k3s kubectl -n "$1" get secret "$2" -o "jsonpath={.data.$3}" '
               '| base64 -d)" KEYCLOAK_ADMIN_URL="$4"; shift 4; exec python3 -I - "$@"')
# On the plane (the engine's pod, or its Job), the script runs in the walk's own process and
# reaches Keycloak at the need's cluster_admin. A check reads as the realm's view-only client,
# its secret in READER_SECRET, given to the walk by whoever runs it; a fulfil, in a Job in the
# Secret's namespace, sets the admin client's secret from that Secret, as ADMIN_SHELL does on
# the server. Neither puts a value on a command line.
READER_SECRET = "AUTH_ACCESS_READER_SECRET"
READER_SHELL = 'export KEYCLOAK_ADMIN_URL="$1"; shift; exec python3 -I - "$@"'
PLANE_SHELL = ('export AUTH_CONFIG_CLIENT_SECRET="$(kubectl -n "$1" get secret "$2" -o "jsonpath={.data.$3}" '
               '| base64 -d)" KEYCLOAK_ADMIN_URL="$4"; shift 4; exec python3 -I - "$@"')
ENVIRONMENT = "access"  # the GitHub deployment environment each applied fulfil is recorded in
SECRET_REF = {"type": "object", "required": ["namespace", "name", "key"], "additionalProperties": False,
              "x-phrase": "must be an object with the namespace, name and key of the Secret on the server",
              "properties": {"namespace": WORD, "name": {"type": "string", "pattern": r"^[a-z0-9][a-z0-9.-]*$"},
                             "key": {"type": "string", "pattern": r"^[A-Za-z0-9_-]+$",
                                     "x-phrase": "must be a key of letters, digits, _ and -"}}}


def head_commit(root: Path) -> str | None:
    """The commit the checkout is at, read from .git without running git: None when it can't be."""
    import re  # noqa: PLC0415
    git = root / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref = head[5:]
            loose = git / ref
            if loose.is_file():
                head = loose.read_text(encoding="utf-8").strip()
            else:
                packed = (git / "packed-refs").read_text(encoding="utf-8")
                head = next((line.split()[0] for line in packed.splitlines() if line.endswith(" " + ref)), "")
    except OSError:
        return None
    return head if re.fullmatch(r"[0-9a-f]{40}", head) else None


def plan_head(operations: dict[str, Any]) -> bytes:
    """The plan, put in front of access-converge.py on its standard input: never on argv."""
    return f"PLAN = __import__('json').loads({json.dumps(json.dumps(operations))})\n".encode()


# One person's actions on auth.access, outside the plan: what access-converge.py is asked,
# its name, what a done one says, what a failed one says, and the hand step.
PERSON = {
    "remove": ("Remove person", "removed {a} from the realm {r}", "{a} could not be removed from the realm {r}",
               "remove them in the Keycloak admin console"),
    "restore": ("Put back",
                ("put {a} back in the realm {r}: switched on, unstamped and invited, in no set "
                 "until config names them"),
                "{a} could not be put back in the realm {r}",
                ("put them back in the Keycloak admin console (switch the account on, delete its "
                 "removed stamp attribute)")),
    "resend": ("Resend invitation", "sent {a} the invitation again", "{a}'s invitation could not be sent again",
               "send it from the Keycloak admin console (the account's Credentials, Reset actions)"),
}


class Access(Base):
    """auth.access: the access converger. It applies the org's access config to a realm's
    client: the permissions every repository's needs declare (auth.sign-in-client,
    auth.permissions), each in its default set, and release-state's access block (the sets
    the org changes, the people and their sets). Declared once, in release-state's own
    deploy block, off the cluster: it needs the admin channel only.

    The check reads, through GitHub, the pubrules.json of every repository the state file
    has deploy on, and the realm through auth's access-converge.py --status over the admin
    channel; what to change is access.plan's, offline. A repository whose needs cannot be read
    makes the check unknown: it is never taken as declaring nothing, which would take every
    permission it declares from its sets. The fulfil runs the plan's operations through
    access-converge.py, the plan on its standard input. What it only reports (controllers,
    sets and permissions nothing declares, switched-off accounts) it never changes."""
    type = "auth.access"
    grade = "auto"
    budget = 10.0
    fulfil_budget = 300.0
    cluster = False
    needs_of_context = ("server",)
    schema = schema({"realm": WORD,
                     "client": {"type": "string", "pattern": r"^[a-z0-9][a-z0-9.-]*$",
                                "x-phrase": "must be a client's id, in lower case, such as example.eu"},
                     "state": FILE, "converge": FILE,
                     "admin": {"type": "string", "pattern": r"^https?://", "x-phrase": "must be the admin API's address",
                               "description": "Keycloak's admin API, as the server reaches it."},
                     "admin_secret": {**SECRET_REF, "description": "The Secret on the server holding the admin "
                                                                     "client's secret."},
                     "cluster_admin": {"type": "string", "pattern": r"^https?://",
                                       "x-phrase": "must be the admin API's address inside the cluster",
                                       "description": "Keycloak's admin API as a walk on the plane reaches it (a "
                                                      "Service's address): with script, the engine reads and "
                                                      "applies the realm without the admin channel."},
                     "script": {"type": "string", "pattern": r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+$",
                                "x-phrase": "must be OWNER/REPO/PATH, such as example/auth/access-converge.py",
                                "description": "Where a walk on the plane reads access-converge.py: the file at "
                                               "the newest commit of the repository's default branch."}},
                    ("realm", "client", "admin", "admin_secret"))

    def default_name(self, params: dict[str, Any]) -> str | None:
        return params.get("realm") if isinstance(params.get("realm"), str) else None

    def requires(self, need: Need) -> tuple[str, ...]:
        """The admin channel, unless the need says how the plane reaches the realm."""
        return () if self.on_plane_params(need) else self.needs_of_context

    @staticmethod
    def on_plane_params(need: Need) -> bool:
        return bool(need.params.get("cluster_admin") and need.params.get("script"))

    def reach(self, need: Need, ctx: Context, writing: bool) -> tuple[Any, Result | None]:
        """How this walk runs access-converge.py: a function of (args, standard input), or the
        result that stops it. Over the admin channel when the walk has it; on the plane with
        the need's cluster_admin, as the view-only reader in a check and, in a fulfil, as the
        admin client whose secret the Secret in admin_secret holds."""
        p = need.params
        if ctx.server is not no_server:
            return (lambda args, data: ctx.server(self.argv(need, *args), data)), None
        if ctx.here is not no_server and self.on_plane_params(need):
            if writing:
                ref = p["admin_secret"]
                return (lambda args, data: ctx.here(["sh", "-c", PLANE_SHELL, "sh", ref["namespace"], ref["name"],
                                                     ref["key"], p["cluster_admin"], *args], data)), None
            if ctx.env.get(READER_SECRET):
                return (lambda args, data: ctx.here(["sh", "-c", READER_SHELL, "sh", p["cluster_admin"], *args,
                                                     "--reader"], data)), None
            return None, Result("unknown", "the realm is read on the plane as its view-only client, and this "
                                           f"walk was given no {READER_SECRET}",
                                fix=f"give the walk {READER_SECRET}, the view-only client's secret")
        fix = ("give the need cluster_admin and script, for the engine to reach the realm in the cluster; or "
               "walk this repository from a laptop with the auth checkout beside it, ./with-secrets ./pubdeploy "
               "walk --server HOST" if ctx.env.get("PUBRULES_PLANE") else "run the walk with --server HOST, the admin channel")
        return None, Result("unknown", "the realm is read over the admin channel only", fix=fix)

    def source(self, need: Need, ctx: Context) -> tuple[bytes | None, str, Result | None]:
        """access-converge.py and where it came from: the checkout beside this one over the admin
        channel, else, on the plane, the need's script at its default branch's newest commit."""
        import base64  # noqa: PLC0415
        from . import GITHUB_FAILED  # noqa: PLC0415
        p = need.params
        if ctx.server is not no_server or not self.on_plane_params(need):
            path = self.script(need, ctx)
            if not path.is_file():
                return None, "", Result("unknown", f"no access-converge.py at {p.get('converge', '../auth/access-converge.py')}",
                                        fix="clone the auth repository beside this one, or give the need's converge")
            return path.read_bytes(), str(path), None
        owner, repo, path = p["script"].split("/", 2)
        try:
            branch = (ctx.gh("GET", f"repos/{owner}/{repo}", None) or {})["default_branch"]
            commit = (ctx.gh("GET", f"repos/{owner}/{repo}/commits/{branch}", None) or {})["sha"]
            found = ctx.gh("GET", f"repos/{owner}/{repo}/contents/{path}?ref={commit}", None) or {}
            body = base64.b64decode(found["content"])
        except (*GITHUB_FAILED, KeyError, TypeError, ValueError) as e:
            return None, "", Result("unknown", f"{p['script']} could not be read through GitHub",
                                    fix=f"see that GitHub answers for {owner}/{repo} ({type(e).__name__})")
        return body, f"{owner}/{repo}@{commit[:12]}:{path}", None

    def script(self, need: Need, ctx: Context) -> Path:
        return Path(ctx.root) / need.params.get("converge", "../auth/access-converge.py")

    def argv(self, need: Need, *more: str) -> list[str]:
        """access-converge.py under the shell that sets the admin client's secret on the server
        (ADMIN_SHELL): the Secret's namespace, name and key and the admin API's address are the
        shell's first four arguments, shifted off, so the script is given its own only."""
        ref = need.params["admin_secret"]
        return ["sh", "-c", ADMIN_SHELL, "sh", ref["namespace"], ref["name"], ref["key"], need.params["admin"], *more]

    def last_applied(self, ctx: Context) -> tuple[dict[str, Any] | None, str | None]:
        """What the last successful fulfil applied, from the payload of the newest deployment in the
        access environment whose newest status is success; and the problem reading it, if any.
        None and no problem when nothing was applied yet."""
        _, payload, problem = self.newest(ctx)
        return payload, problem

    def newest(self, ctx: Context) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
        """The newest deployment in the access environment whose newest status is success, its
        payload, and the problem reading them, if any."""
        from . import GITHUB_FAILED  # noqa: PLC0415
        try:
            deployments = ctx.gh("GET", f"repos/{ctx.slug}/deployments?environment={ENVIRONMENT}&per_page=20", None) or []
            for deployment in deployments:
                statuses = ctx.gh("GET", f"repos/{ctx.slug}/deployments/{deployment['id']}/statuses?per_page=1",
                                  None) or []
                if statuses and statuses[0].get("state") == "success":
                    payload = deployment.get("payload")
                    if isinstance(payload, str):
                        payload = json.loads(payload)
                    return deployment, (payload if isinstance(payload, dict) else None), None
        except GITHUB_FAILED as e:
            return None, None, f"the last applied access could not be read from {ctx.slug}'s deployments ({type(e).__name__})"
        except ValueError:
            return None, None, "the last access deployment's payload is not JSON"
        return None, None, None

    def forget(self, address: str, ctx: Context) -> str | None:
        """After Remove person: the record of what was last applied, without `address` in any
        set, recorded at the same commit. Else a later Fulfil would see them, once in config and
        switched on again (Put back), as applied before and gone from Keycloak: narrowing drift,
        reported only, never joined. The line to show, first (the engine reads "not amended" in a
        run's need result, which the executor cuts at 600 characters); None when it never named them."""
        from . import GITHUB_FAILED  # noqa: PLC0415
        deployment, payload, problem = self.newest(ctx)
        if problem is not None:
            return (f"not amended: {problem}; a later Fulfil reports {address}'s sets as narrowing drift "
                    "rather than putting them back in")
        sets = (payload or {}).get("sets") or {}
        were = sorted(n for n, e in sets.items() if address in (e.get("members") or []))
        if not were:
            return None
        kept = {n: {**e, "members": [m for m in e.get("members") or [] if m != address]} for n, e in sets.items()}
        ref = (deployment or {}).get("sha") or (deployment or {}).get("ref") or "main"
        try:
            made = ctx.gh("POST", f"repos/{ctx.slug}/deployments",
                          {"ref": ref, "environment": ENVIRONMENT, "auto_merge": False, "required_contexts": [],
                           "description": f"Remove person took {address} out of the record of what was applied",
                           "payload": {**payload, "sets": kept}})
            ctx.gh("POST", f"repos/{ctx.slug}/deployments/{made['id']}/statuses",
                   {"state": "success", "description": "amended"})
        except (*GITHUB_FAILED, KeyError, TypeError) as e:
            return (f"not amended ({type(e).__name__}): the record of what was applied still has {address} in "
                    f"{', '.join(were)}, so a later Fulfil reports them as narrowing drift rather than putting them back in")
        return f"the record of what was applied no longer has {address} in {', '.join(were)}"

    def record(self, want: dict[str, Any], ctx: Context, applied: int) -> str:
        """The deployment that says this fulfil applied `want` at the checkout's commit."""
        from . import GITHUB_FAILED  # noqa: PLC0415
        ref = head_commit(Path(ctx.root)) or "main"
        try:
            made = ctx.gh("POST", f"repos/{ctx.slug}/deployments",
                          {"ref": ref, "environment": ENVIRONMENT, "auto_merge": False, "required_contexts": [],
                           "description": f"the access converger applied {applied} change(s)",
                           "payload": {"sets": want["sets"]}})
            ctx.gh("POST", f"repos/{ctx.slug}/deployments/{made['id']}/statuses",
                   {"state": "success", "description": "applied"})
        except (*GITHUB_FAILED, KeyError, TypeError) as e:
            return f"not recorded as applied ({type(e).__name__}): the next check reads the last record before this one"
        return f"recorded as applied at {ref[:12]} (deployment environment {ENVIRONMENT})"

    def configs(self, owner: str, names: list[str], ctx: Context) -> tuple[dict[str, Any], Result | None]:
        """Each repository's pubrules.json at its default branch, through GitHub; the one this
        walk runs in from its own checkout. A repository GitHub shows without a pubrules.json
        declares nothing; one GitHub doesn't show at all makes what it declares unknown."""
        import base64  # noqa: PLC0415
        from . import GITHUB_FAILED, at_once, status  # noqa: PLC0415
        out: dict[str, Any] = {}
        own = [n for n in names if f"{owner}/{n}".lower() == ctx.slug.lower() and (Path(ctx.root) / "pubrules.json").is_file()]
        for name in own:
            out[name] = json.loads((Path(ctx.root) / "pubrules.json").read_text(encoding="utf-8"))
        rest = [n for n in names if n not in own]
        answers = at_once(ctx.gh, [("GET", f"repos/{owner}/{n}/contents/pubrules.json", None) for n in rest],
                          keep_errors=True)
        bare = [n for n, found in zip(rest, answers, strict=True)
                if isinstance(found, GITHUB_FAILED) and status(found) == 404]
        there = dict(zip(bare, at_once(ctx.gh, [("GET", f"repos/{owner}/{n}", None) for n in bare],
                                       keep_errors=True), strict=True))
        for name, found in zip(rest, answers, strict=True):
            if name in there and not isinstance(there[name], GITHUB_FAILED):
                out[name] = {}  # no pubrules.json: no needs, so it declares nothing
                continue
            if isinstance(found, GITHUB_FAILED):
                return out, Result("unknown", f"the needs of {owner}/{name} could not be read, so what it declares "
                                              "is unknown", fix=f"see that GitHub answers for {owner}/{name} "
                                                                f"({type(found).__name__})")
            try:
                out[name] = json.loads(base64.b64decode((found or {}).get("content") or ""))
            except ValueError:
                return out, Result("unknown", f"{owner}/{name}'s pubrules.json is not JSON",
                                   fix=f"fix pubrules.json in {owner}/{name}")
        return out, None

    def reckon(self, need: Need, ctx: Context, writing: bool = False,
               reached: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, Result | None, list[str]]:
        """The plan, or the result that stops it, and notes. `writing`: for a fulfil, which reads
        and applies as the admin client; a check reads as whatever reads. `reached`, if given,
        gets how the realm was reached (run) and the script's bytes (script), for the fulfil to
        apply with the same."""
        from .. import access  # noqa: PLC0415
        p = need.params
        path = Path(ctx.root) / p.get("state", access.FILE)
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return None, Result("blocked", f"{path.name} cannot be read ({type(e).__name__})", fixable=False), []
        block = state.get(access.BLOCK) if isinstance(state, dict) else None
        if block is None:
            return None, Result("blocked", f"{path.name} has no access block", fixable=False), []
        found = access.problems(block)
        if found:
            return None, Result("blocked", "the access block is not sound", fixable=False, details=found), []
        # Every repository the state lists, walked by the engine or not: a site off the cluster
        # (a Pages site, a Cloud Run app) declares its permissions as much as a service does.
        names = sorted(n for n, roles in (state.get("repos") or {}).items() if isinstance(roles, dict))
        configs, failed_read = self.configs(state.get("owner", ""), names, ctx)
        if failed_read is not None:
            return None, failed_read, []
        roles, clashes = access.declared(configs, p["realm"], p["client"])
        want, problems_found, notes = access.desired(roles, block, p["client"])
        if clashes or problems_found:
            return None, Result("blocked", "the access config cannot be applied as it stands", fixable=False,
                                details=clashes + problems_found), notes
        run, stopped = self.reach(need, ctx, writing)
        if stopped is not None:
            return None, stopped, notes
        body, where, stopped = self.source(need, ctx)
        if stopped is not None:
            return None, stopped, notes
        notes = [*notes, f"access-converge.py from {where}"]
        ran = run(["--status", "--realm", p["realm"], "--client", p["client"]], body)
        if ran.returncode == 127:  # the channel ran nothing
            return None, Result("unknown", "the realm is read over the admin channel only, or on the plane with "
                                           "cluster_admin and script", fix=ran.stderr.strip()[-300:] or "see the walk's channels"), notes
        try:
            live = json.loads(ran.stdout)
        except ValueError:
            live = None
        if ran.returncode != 0 or not isinstance(live, dict):
            said = (ran.stderr.strip().splitlines() or [f"exit {ran.returncode}"])[-1][:300]
            return None, Result("unknown", "access-converge.py --status gave no status", fix=said), notes
        before, unread = self.last_applied(ctx)
        if unread:
            return None, Result("unknown", unread, fix=f"see that GitHub answers for {ctx.slug}"), notes
        found = access.plan(want, live, before)
        found["want"] = want
        if reached is not None:  # beside the plan, never in it: the plan stays JSON
            reached.update(run=run, script=body)
        return found, None, notes

    def check(self, need: Need, ctx: Context, writing: bool = False) -> Result:
        found, stopped, notes = self.reckon(need, ctx, writing)
        if stopped is not None:
            return stopped
        ops, reports = found["operations"], found["reports"]
        if ops:
            return Result("drift", f"{len(ops)} change{'' if len(ops) == 1 else 's'} to the realm {need.params['realm']}"
                                   f"{f', and {len(reports)} to report' if reports else ''}",
                          fix="run the walk with --fulfil: the Approve applies the lines listed",
                          details=[o["line"] for o in ops] + reports + notes)
        if reports:
            return Result("drift", f"{len(reports)} difference{'' if len(reports) == 1 else 's'} the converger only "
                                   "reports", fix="see each line: a pull request, a hand step, or an explicit Approve",
                          details=reports + notes, fixable=False)
        return Result("ready", f"the realm {need.params['realm']} holds the access config", details=notes)

    def action(self, need: Need, ctx: Context) -> str:
        return f"apply the access config to the realm {need.params['realm']}: the plan's lines"

    def person(self, need: Need, ctx: Context, action: str, address: str, by: str) -> Result:
        """One person's action, outside the plan, as the admin client, reached as a fulfil is:
        access-converge.py --remove (Remove person: out of every set and role, signed out,
        switched off and stamped removed, which keeps the converger off it from then on),
        --restore (Put back: switched on, the stamp gone, a new invitation, in no set) or
        --resend (the invitation again). `by` is who asked; the script refuses anyone but an
        enabled controller, and them acting on themselves. None changes config: the page's pull
        request does. A done Remove person also takes them out of the record of what was last
        applied (forget). The engine's Job gives `by` as PUBRULES_WALK_BY, the run's approver, or
        "engine" when no person approved, which is no email address: these never run as the
        engine itself."""
        from ..access import EMAIL  # noqa: PLC0415
        name, done_said, failed_said, by_hand = PERSON[action]
        address, by = address.strip().lower(), by.strip().lower()
        if not EMAIL.fullmatch(address) or not EMAIL.fullmatch(by):
            return Result("blocked", f"{name} needs the address and who asked, as email addresses", fixable=False)
        run, stopped = self.reach(need, ctx, writing=True)
        if stopped is not None:
            return Result("missing", stopped.summary, fix=stopped.fix, details=stopped.details)
        body, where, stopped = self.source(need, ctx)
        if stopped is not None:
            return Result("missing", stopped.summary, fix=stopped.fix, details=stopped.details)
        realm = need.params["realm"]
        client = [] if action == "remove" else ["--client", need.params["client"]]
        ran = run([f"--{action}", address, "--by", by, "--realm", realm, *client], body)
        done = [line for line in ran.stdout.splitlines() if line.strip()]
        if ran.returncode != 0:
            result = failed(failed_said.format(a=address, r=realm), ran)
            result.fix = f"{result.fix}; or {by_hand}"
            result.details = [*done, f"access-converge.py from {where}"]
            return result
        forgot = self.forget(address, ctx) if action == "remove" else None
        return Result("ready", done_said.format(a=address, r=realm),
                      details=[*([forgot] if forgot else []), *done, f"access-converge.py from {where}"])

    def fulfil(self, need: Need, ctx: Context) -> Result:
        reached: dict[str, Any] = {}
        found, stopped, _ = self.reckon(need, ctx, writing=True, reached=reached)
        if stopped is not None:
            return Result("missing", stopped.summary, fix=stopped.fix, details=stopped.details)
        ops = found["operations"]
        if ops:
            p = need.params
            body = {"realm": p["realm"], "client": p["client"],
                    "operations": [{k: v for k, v in o.items() if k != "line"} for o in ops]}
            ran = reached["run"]([], plan_head(body) + reached["script"])
            if ran.returncode != 0:
                done = [line for line in ran.stdout.splitlines() if line.strip()]
                result = failed(f"the realm took {len(done)} of {len(ops)} changes", ran)
                result.details = done
                return result
        after = self.check(need, ctx, writing=True)
        if after.state == "ready" or not after.fixable:
            recorded = self.record(found["want"], ctx, len(ops))
            return Result("ready", f"applied {len(ops)} change{'' if len(ops) == 1 else 's'} to the realm "
                                   f"{need.params['realm']}", details=[o["line"] for o in ops] + [recorded] + after.details)
        return Result(after.state, f"applied {len(ops)} changes, and the realm still differs: {after.summary}",
                      fix=after.fix, details=after.details)
