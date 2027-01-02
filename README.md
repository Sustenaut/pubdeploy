# pubdeploy

The deploy walk, split out of [pubrules](https://github.com/Sustenaut/pubrules):
what a service needs before it deploys (pubrules.json's `deploy` block),
whether it has it, and making what is missing; the checks a deploy to
Kubernetes runs (`pubdeploy k8s preflight` and `diagnose`); and the reusable
`k8s-deploy.yml` and `deploy-check.yml`, the `deploy-ssh` action and the
kustomize component `k8s/components/app`.

pubdeploy depends on PyYAML alone and imports nothing of pubrules's. The few
helpers it shares with pubrules (`gh`, the storage journal client, the
secrets-block reading) are copies, each marked with the pubrules original.

A repository with a deploy block runs its pinned pubdeploy as `./pubdeploy`,
which `pubrules sync` writes beside `./pubrules`, with each `deploy.providers`
wheel, so the need types of other packages (pubsec's, pg-backup's) load. It
runs the release wheel pubrules.json pins, through `uvx`, checking its sha256 on
every run:

```sh
./pubdeploy --version
./pubdeploy types
./with-secrets ./pubdeploy walk --fulfil
```

## What pubrules calls

pubrules imports nothing of pubdeploy. It loads three entry-point groups:

- **`sustenaut.sync`**, `check(root, config, check) -> (lines, failed)`:
  `pubrules sync` calls it after its own work, and `--check` fails when it
  says so. It is the deploy block's offline check (the block and its needs,
  the manifests against them, the units against the deploy workflow), and
  each unit's need for the Secret its live runs' Job reads Bitwarden with,
  which `pubrules sync` adds. It no longer seeds a scheduled walk's caller: the convergence engine walks
  every deploy service. `pubdeploy sync-check [--check]` runs it alone.
- **`sustenaut.bump`**, `bump(root) -> lines`: `pubrules bump` calls it after
  moving pubrules's own pins. It writes the deploy block at the version this
  pubdeploy reads (below), moves each `deploy.providers` wheel to its
  latest release, then this repository's uses of pubdeploy's reusable
  workflows to the pubdeploy that `deploy.providers` names, and rewrites a
  caller of k8s-deploy.yml still started by `push` to `workflow_run`.
  `pubdeploy bump` runs it alone.
- **`sustenaut.jobs`**, `jobs(config, workflows) -> jobs`: the deploys a person can
  start, for `pubrules jobs` and for a console that offers them. `deploy-again` runs the
  workflow that calls k8s-deploy.yml, at the commit main is at; where that workflow passes
  on `commit` and `end_hold`, `go-back` takes the service to a version that ran before and
  `deploy-main` ends that; `deploy-live` runs the
  release workflow with a version released already. `go-back` and `deploy-main` need pubrules'
  kinds of input `ran` and `yes`; an older one leaves the jobs out and says so.
  `pubdeploy.records` reads a unit's deployments: what was deployed, and whether it is held. It reads pubrules.json and the
  workflows' texts alone, so a service can ask it of a repository it has not cloned.

## Deploying a service to k3s

`k8s-deploy.yml` is a service's whole deploy workflow, for a server whose
deploy key runs one program (a forced command) that applies the manifests it
reads in the namespace its command names, and waits. It deploys a commit only
once the repository's CI has passed on it, never beside it:

```yaml
name: deploy
on:
  workflow_run: { workflows: [main], types: [completed], branches: [main] }
  workflow_dispatch:
permissions: { actions: read, contents: read, deployments: write, packages: write }
jobs:
  deploy:
    uses: Sustenaut/pubdeploy/.github/workflows/k8s-deploy.yml@<commit> # vX.Y.Z
    with:
      image: ghcr.io/example/example-app
      deploys: |
        k8s example
        k8s-other example-other DEPLOY_OTHER
      check: docker run --rm "$IMAGE" python -c 'import example.main'
    secrets: inherit
```

- The `ready` job finds the commit and waits until it has passed. Started by
  `workflow_run`, the commit is the one that run tested, and the run deploys
  only when that run passed on a push to the default branch: a pull
  request's or the merge queue's run of the same workflow skips every job.
  However it starts, `ready` then waits, up to `wait` minutes (30), for the
  latest push run on the commit of each workflow `require` names (`ci
  ?integrations`), and fails, naming it, if one did not pass. A name
  starting with `?` is waited for only where the repository has such a
  workflow, so `integrations` counts wherever there is one. `ci` is the
  workflow `pubrules sync` writes (pubrules 0.52.0 and later, in place of
  `main`); a repository whose CI is another workflow names it in `require`, and in `workflow_run`.
- The `build` job checks out that commit and builds `image`, tagged with it,
  with pubhost's `actions/docker-build` (its layer cache scoped to the image's name,
  and `build-args`), runs `check` with the image in `IMAGE`, and only then
  pushes it to GitHub's container registry with the job's token. Where the image was
  built beside the checks (below), it takes that one and builds nothing.
- The `deploy` job runs once for each line of `deploys`: an overlay
  directory, the unit the server's program deploys it as, and optionally a
  variable that must be `on` for that unit to deploy (one whose namespace and
  Secrets are not on the server yet). It sets the image in the overlay with
  `kustomize edit set image`, runs `render` there if given, with the
  caller's variables as JSON in `VARS` (to add a ConfigMap from them with
  `jq -r .NAME <<<"$VARS"`, say), renders it with `kustomize
  build`, and fails if the image is not in what it rendered. Every overlay is
  rendered on every run, so a broken one fails even while it is off.
- A commit the default branch has moved on from is not deployed: the newer
  commit's own run deploys it, so an older one never lands over it. A deploy
  by hand (`workflow_dispatch`) deploys the commit it is given, once that
  has passed.
- It deploys the image by the digest the push gave, beside the commit's tag, which
  can be pushed again. Each deploy is recorded as a GitHub deployment of the
  commit: the environment `record` names (`main`), the task `deploy:<unit>`, and
  `unit`, `commit`, `digest`, `run` and `attempt` in its payload. The last two are the
  workflow run that recorded it, from whose start a deploy's time counts. While a unit's newest
  record is a success, it says what the unit runs. A run's commit doesn't say that:
  a run can end well and deploy nothing. After any other end nobody knows what it
  runs, since the server applies the manifests before it waits, and takes nothing
  back; the newest success is then the last version known to work. This needs `deployments: write` from the caller, or the workflow
  does not start; the bump that moves the pin adds it.
- With `commit`, it goes back to a version that ran before. It deploys the image that
  is kept, by its digest, with that commit's overlays and today's variables: nothing
  is built, and no checks are waited for. It refuses a commit that isn't on the
  default branch, that one of the units never ran successfully by the records, whose
  image is gone, or that is from before the deploy block's `go_back` (`after`, a
  commit, and `why`, the sentence a person is shown). All units of `deploys` that
  are on go back together. The data stays, and so do the settings kept outside the
  repository; what the repository itself says of the deploy goes back with the version.
  What the newer version added on the server stays.
- From then on the units are held. A run without `commit` deploys nothing and says
  so, whatever started it: a merge, a person, a changed variable, a heal. A run with
  `end-hold` deploys main again and ends the hold. The hold is written before the
  rollback waits for its turn, and a rollback that fails leaves it. A rollback gives
  way only to a later one, or to a later `end-hold`. The caller offers
  both as inputs of `workflow_dispatch` (the head of k8s-deploy.yml has the lines).
- A caller's `render` that waits for something keeps the unit's turn, and a rollback
  waits behind it. So it asks `"$HELD" stops` at each round, and ends once that
  ends 0: the run then deploys nothing.
- It deploys with `actions/deploy-ssh`: the unit as the command, the rendered
  manifests as `input`, to `deploy@` the variable `SUSTENAUT_SERVER`, with the
  host key in the variable `SUSTENAUT_KNOWN_HOSTS` and the key in the secret
  `SUSTENAUT_DEPLOY_SSH_KEY`, after joining the tailnet as `tag:ci` with the
  secrets `TS_GH_OAUTH_CLIENT_ID` and `TS_GH_OAUTH_SECRET`. Without
  `SUSTENAUT_SERVER` the image is built and pushed, and nothing is deployed.
- The deploy job runs in the environment `environment` names, `server` by
  default, so a public repository can keep the deploy secrets to main. A
  secret or variable set on the repository instead reaches it too, and GitHub
  makes the environment on its first run if it is not there.
- A unit deploys one run at a time (concurrency group `deploy-<unit>`), so the
  caller sets no concurrency group of its own with that name.

**Building the image beside the checks.** A `deploy` run starts once the checks have
passed, so an image built in it is time added to every deploy. With this as
`.github/workflows/image.yml`, by that name, the image is built on the push, while the checks run:

```yaml
name: image
on:
  push: { branches: [main] }
permissions: { contents: read, packages: write }
jobs:
  image:
    uses: Sustenaut/pubdeploy/.github/workflows/k8s-image.yml@<commit> # vX.Y.Z
    with:
      image: ghcr.io/example/example-app
      check: docker run --rm "$IMAGE" python -c 'import example.main'
```

- It gives the same `image`, `check` and `build-args` as the call of k8s-deploy.yml, which
  doesn't check the image again. The run keeps a hash of the three, as they were
  evaluated, and a deploy whose own differ builds the image itself. `pubrules sync
  --check` fails when the two files differ.
- It deploys nothing. A commit whose checks then fail leaves an image nobody uses.
- The `build` job of the deploy waits, without a runner, for a build of the commit that
  has not ended. It takes the image by the digest that run kept (an artifact, for 7
  days), and only from a run of `image.yml` that a push to the default branch started. The commit's tag is
  not enough: a workflow on any branch may push one.
- Without such a run, or when it failed or its image is gone, `build` builds the image
  as before. So does a deploy by hand, since a variable among the build arguments may have changed.

**Images patched every night.** An image keeps the holes it was built with. With a third workflow,
`.github/workflows/patch.yml`, by that name, those a service needs are looked at every night:

```yaml
on:
  workflow_dispatch: {}
  schedule: [{ cron: '10 0 * * *' }]  # not where something else starts it on time
permissions: { actions: write, contents: read, deployments: read, packages: write }
jobs:
  patch:
    uses: Sustenaut/pubdeploy/.github/workflows/k8s-patch.yml@<commit> # vX.Y.Z
    with:
      image: ghcr.io/example/example-app
      deploys: k8s example
      check: docker run --rm "$IMAGE" python -c 'import example.main'
      workflow: deploy.yml
```

- It looks at the version each unit runs, the last 5 that ran, and the last of each of the
  past 7 days, by the deploy records, and at none from before `go_back`.
- OSV-Scanner reads each image. One is built again when a system package has a hole that its
  own release has a fix for, or when today's base has a newer Python or Node.
- It is built from the version's own commit, without the cache, and checked with the `check`
  of that commit's workflow (today's, where an expression is in it).
- The new image is kept only when something was fixed and the service's own Python and npm
  packages are the same. The system's release (Debian 13), Python's minor and Node's major
  version must be too: the next merge moves those, through its checks. A fix the system has
  and today's base doesn't yet has to wait for the base; the run's summary says since when
  it is known.
- The image gets a tag of its own, `patched-<commit>-<run>-<attempt>`, and its digest is in
  the run's artifact `patched-<image>-<commit>`, for 90 days. The next night goes on from
  that image.
- With `workflow`, each unit then gets the patched image of the version it runs: the deploy
  workflow is started with `commit`, `digest` and `patch` (below), for one version after the
  other, and the run waits for it. `pubrules sync --check` fails when that workflow does not
  take all three, or deploys more than one image. Without `workflow` nothing is deployed,
  and the caller grants `actions: write` all the same: GitHub looks at that first.
- The artifact `patch-report-<image>` has a line for each unit that did not get its image, and
  why; for one that is not tried again for a week, since a patched image of its version failed,
  with the day that ends; and for a fix that has waited more than a week for the base. It is
  for the night's message (`patched.py` has its shape), and empty when all is well.
- GitHub may start a `schedule` hours late. Start it well before the night's merges, such
  as an hour and a half: a deploy of a merge builds on the layers it refreshed.
- The run fails when the version that runs could not be patched. For one that is only kept,
  its job says so and the run passes.
- It gives the same `image`, `deploys`, `check` and `build-args` as the call of
  k8s-deploy.yml; `pubrules sync --check` fails when they differ.
- Versions deployed from a release (k8s-deploy-release.yml) are not looked at.

**A version with more than one image.** Once an image is built again, a commit has two. With
two more inputs the deploy workflow can take either:

```yaml
on:
  workflow_dispatch:
    inputs:
      digest: { description: 'With commit: the image, as sha256:...', type: string, default: '' }
      patch: { description: The digest is a patched image of what runs now, type: boolean, default: false }
...
      digest: ${{ inputs.digest || '' }}
      patch: ${{ inputs.patch || false }}
```

- `commit` with `digest` goes back to that very image, such as the one a patched image was
  built from. It must have run there before, or be one that `patch.yml` built on the default
  branch. The hold says that the image was chosen, and then no patched image takes its place.
- `patch` with both deploys the patched image of what a unit runs now. Its record has `patch`. It
  holds nothing, and a hold of that version stays. A unit that has moved on, was deployed since the image was
  built, or saw a patched image of the commit fail in the past week keeps what it has, and the run says why.
- When the patched image's deploy fails, the image that ran is deployed again in the same run.
  Both are on record, the second with the first's id in `undoes`, and the run fails. A run
  someone cancels tries that too, but GitHub may end it first: then look at what the unit runs.

`push: { branches: [main] }` still works in place of `workflow_run`: `ready`
then holds a runner while it waits for CI. Either way the caller grants
`actions: read`, with which `ready` reads the commit's runs.

**Moving to it from 0.30.** In the deploy workflow, move the pin; replace
`push` with the `workflow_run` above (on the CI workflow's name, `main` where
`pubrules sync` writes it); and add `actions: read` to `permissions`. A
repository without a `main` workflow also gives `require`. Nothing else
changes: inputs, secrets and variables are as they were.

**Checking the Secrets before anything is applied.** The runner sees no
cluster, only the forced command, so the check runs there, on the manifests
it reads, before it applies them: `pubdeploy k8s preflight` reads every Secret
the pods use (env `secretKeyRef`, `envFrom`, secret and projected volumes,
`imagePullSecrets`, of containers and init containers), each must be there
with every key a reference names, unless it is `optional: true`, and a
value of a known shape must have it. oauth2-proxy's cookie secret
(`OAUTH2_PROXY_COOKIE_SECRET`, or `--cookie-secret` on oauth2-proxy's image)
must be 16, 24 or 32 bytes as it is or after URL-safe base64 decoding, as
oauth2-proxy itself requires; standard base64, with `+` or `/`, is named as
the likely mistake. It fails in the seconds kubectl takes, naming the
Secret, the key and what reads it, and never prints a value. `pubdeploy k8s
diagnose` shows, for each pod that is not ready or restarted, its
containers' state and last exit, its warning events and its last log
lines (the crashed container's too).

`src/pubdeploy/k8s.py` needs nothing else of pubdeploy's, and PyYAML (which
cloud-init brings) only for YAML, so a server installs that one file, pinned
by the commit of a release and its sha256, and its deploy program calls it:

```bash
check() { python3 /usr/local/lib/pubrules/k8s.py "$@" --namespace "$app" \
  --kubectl "/usr/local/bin/k3s kubectl --kubeconfig $cfg"; }
check preflight < "$manifests" || exit 1
k apply -f "$manifests"
for d in $(k get deployment -o name); do
  k rollout status "$d" --timeout=3m || { check diagnose; exit 1; }
done
```

The deploy identity needs `get` on `secrets` in its namespace for the
preflight. It reads no more than it could before: it already makes pods
that mount any Secret there, and reads their logs. Three minutes is enough
for a rollout whose pods start within the app component's minute; a
longer wait only delays the failure.

Pin it like pubrules's workflows, to the commit of a pubdeploy release: the one
`deploy.providers` names, to which `pubrules bump` moves it.

**The app component.** `k8s/components/app` is a kustomize Component with the
hardening and probes every service's app shares. It patches the Deployment
named `app` and its container named `app`, which serves `/healthz` and
`/livez` on the port named `http`, and leaves every other Deployment (a
sign-in proxy, a database) alone:

```yaml
components:
  - https://github.com/Sustenaut/pubdeploy//k8s/components/app?ref=<commit> # vX.Y.Z
```

- The pod runs as user 1000, not root (`runAsNonRoot`), under the runtime's
  seccomp profile, with no API token (`automountServiceAccountToken: false`);
  a token projected for another audience is a volume of its own and is kept.
- The container can't gain privileges, drops every capability and can't
  write its root filesystem, so whatever it writes goes to a volume it mounts
  (an `emptyDir` at `/tmp`, say).
- `startupProbe` waits up to a minute for `/healthz`; `livenessProbe`
  restarts the container after a minute without `/livez`; `readinessProbe`
  sends it requests only while `/healthz` answers. `/livez` should only say
  the process is up; `/healthz` checks what the app can't serve without.

A kustomization's own patches come after its components', so a service that
needs something else (its API token, a longer start) patches it back in its
own `patches`. Pin the component by commit, as above: every service takes it,
so a change to it reaches each one only when that service moves its pin.

## Unplugging things in staging

A test shows what the code does when a service it needs is away. An unplug
experiment shows what the running service does: it takes one thing away from a
staging unit for a few minutes, on purpose, and holds what happens against what
the experiment's file says should happen.

```json
{
  "version": 1,
  "title": "Ingest can't reach BigQuery",
  "unplug": {"deployment": "ingest", "what": "host", "host": "bigquery.googleapis.com",
             "answer": "silent", "where": "deployment"},
  "seconds": 300,
  "live": "https://example.example.eu/healthz",
  "staging": "https://example-staging.example.eu/healthz",
  "expect": {"back_within": 60, "restarts": 0, "stays_ready": true}
}
```

| Key | What it says |
|---|---|
| `unplug.what` | `pod`: the Deployment's pods are deleted, once. `host`: one name leads nowhere |
| `unplug.answer` | with `host`: `refused` at once, or `silent`, which never answers |
| `unplug.where` | with `host`: `deployment`, whose pod starts again with the cut; or `copy`, a second pod like the running one, which no Service sends to, so staging itself stays whole |
| `seconds` | with `host`: how long the cut lasts, 10 to 300 |
| `expect` | `back_within` seconds after the cut ends, or the pod was deleted; with `host`, at most `restarts` (0), and `stays_ready` (true) |
| `requests` | with a `copy`, what it is sent: `path`, `times` (1 to 5), `every` and `within` seconds, the `status` codes that are right, and what each answer `says`. The token sent is made up |

`./pubdeploy unplug check experiments/*.json` says whether files can be run.
A workflow in the service's repository that calls `k8s-unplug.yml`, started by
hand, runs one. Each run waits for a person's approval, in an environment with
required reviewers, and a re-run is refused: start it anew. Then it takes the unit's deploy lock and applies two Jobs:

- **The timer** undoes the cut 10 minutes after the start, whatever happened to
  the rest, and goes on until it has read back that the cut is gone.
- **The experiment** cuts only when the timer runs, live and staging are
  healthy, no other experiment is under way and enough time is left. It stops
  as soon as live isn't healthy.

Both remove only what the experiment added. Kubernetes removes the Jobs, with
their logs, a day later.

**To end one at once**, with an admin's kubectl, for the Deployment that was cut:

```sh
ns=example-staging deployment=ingest
kubectl -n $ns delete job -l 'pubdeploy/unplug-part in (run,copy)' --ignore-not-found
if kubectl -n $ns get deployment $deployment -o jsonpath='{.spec.template.spec.hostAliases}' | grep -q .; then
  kubectl -n $ns patch deployment $deployment --type=json -p '[{"op":"remove","path":"/spec/template/spec/hostAliases"}]'
fi
```

The experiment goes first, or it could still cut afterwards. Leave the timer.

When the workflow is cancelled or its runner is lost, the cut is still undone at
its time. But the lock is gone: a waiting deploy starts, and its new pod has the
cut until then.

The deploy command that applies the Jobs also deletes and starts again the
unit's Jobs labelled `sustenaut.eu/run-on-deploy`.

The Jobs run as the ServiceAccount `unplug`, which a person applies once, with
the unit's other admin manifests:

```yaml
apiVersion: v1
kind: ServiceAccount
metadata: { name: unplug, namespace: example-staging }
automountServiceAccountToken: false
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata: { name: unplug, namespace: example-staging }
rules:
  - { apiGroups: [apps], resources: [deployments], resourceNames: [app, ingest], verbs: [get, patch] }
  - { apiGroups: [""], resources: [pods], verbs: [get, list, delete] }
  - { apiGroups: [batch], resources: [jobs], verbs: [get, list, create, delete] }
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata: { name: unplug, namespace: example-staging }
roleRef: { apiGroup: rbac.authorization.k8s.io, kind: Role, name: unplug }
subjects: [{ kind: ServiceAccount, name: unplug, namespace: example-staging }]
```

This keeps mistakes small; it is no wall. Whoever may create Jobs in a namespace
can mount its Secrets, so nothing but this program may run as `unplug`.

## Declaring what a service needs

A service needs more than its manifests before it runs: a namespace, the
Secrets its pods read and what fills them, GitHub secrets and variables for
its deploy, the services it calls, its host in the DNS. pubrules.json's
`deploy` block says so, and `pubdeploy check` checks each, changing
nothing:

```json
"deploy": {
  "version": 2,
  "namespace": "example",
  "host": "example.example.eu",
  "workflow": "deploy.yml",
  "gate": "DEPLOY_EXAMPLE",
  "overlay": "k8s",
  "needs": [
    {"type": "bitwarden.generated", "name": "example-cookie-secret", "shape": "oauth2-proxy-cookie",
     "secret": {"name": "example-page-secrets", "key": "cookie-secret"}},
    {"type": "k8s.manifests", "path": "k8s/admin/network-policy.yaml"},
    {"type": "upstream", "name": "storage", "health": "https://storage.example.eu/healthz"},
    {"type": "service.health", "path": "/healthz", "job": "cronjob/worker", "after": ["upstream:storage"]}
  ]
}
```

`namespace` is the only key it must have. `version` is the block's shape, 2;
a block without one is version 1, which pubdeploy reads as 2 and `pubdeploy
bump` (the nightly, through `pubrules bump`) writes back as 2, through each
version's step in turn (`versions.py`). Version 2 lists a sign-in client's
`roles`, where version 1 named one `role`: the step makes `role: NAME`
`roles: [{"name": NAME}]`.

An `auth.sign-in-client` need's `roles` are the permissions the service
declares: each a `name` (lower case, never `controller`, once in the list), a
`description` the access page shows (at most 200 characters) and the
permission `set` it lands in by default (its own name when left out; a set
that already exists, made by hand, is fine). The names go to register-app.py
as the client's roles; the need's id is its first role's. pubdeploy checks
the list and applies none of it: which sets there are and who is in them is
the org's access config, which the access converger applies.

`auth.permissions` declares roles the same way on a client that already
exists and that the service does not register (`realm`, `client`, `roles`):
a domain's client, say, whose roles another client of the realm carries in its
tokens. Its check is the list's own, offline.

A service off the cluster (a Cloudflare Pages site, say) has a block without
a namespace. It takes only `version`, `providers` and `needs`, and its needs
must be ones that touch no cluster (a type's `cluster` false: today
`auth.permissions`). Nothing is implied and no workflow, overlay or units are
looked at, and `pubrules sync` writes no service-needs workflow for it:

```json
"deploy": {"version": 2, "needs": [
  {"type": "auth.permissions", "realm": "team", "client": "example.eu",
   "roles": [{"name": "example-review", "description": "Read drafts under review", "set": "docs-reviewers"}]}]}
```

```json
{"type": "auth.sign-in-client", "realm": "team",
 "roles": [{"name": "convergence", "description": "Run and approve fulfils on the convergence page"},
           {"name": "docs-reviewers", "description": "Sign off documents under review", "set": "docs-reviewers"}],
 "auth": "https://auth.example.eu/realms/team", "domain": "example.eu", "state": "/root/.config/example-auth/team",
 "secret": {"name": "convergence-oidc"}}
```

`workflow` (default `deploy.yml`)
must be in `.github/workflows`, and `overlay` (default `k8s`) must hold a
`kustomization.yaml`. Each need has a `type`, maybe a `name` (each type has a
default; a need's id is `TYPE:NAME`), maybe `after`, the ids it waits for,
maybe `check_seconds`, how long its check may take when that is expected to
be longer than its type's budget (1 to 60), and its type's keys; `pubdeploy types` lists them. A need with a `secret`
(`{"name", "key"?, "decode"?: "base64"}`) says it fills that Kubernetes
Secret.

The block and the other blocks imply the rest, so they are not written
twice: the namespace a `k8s.namespace`, a `deploy.rollout` and a
`k8s.secrets-declared`, the host a `dns.site` and a `service.health`, the gate
a `github.gate`; each entry of the `bitwarden` block's `to_github` and
`github_app` (pubsec owns that block; pubdeploy reads version 1 only) a
`github.secret` or `github.variable`, and the server's settings a
`github.deploy-settings`; each
of `variables.names` a `github.variable` that must be set, unless
`variables.defaults` (version 2 of the block) gives it a default, which the need
carries as `default`, so pubsec finds it ready unset; each need's
`secret`, and each Secret the rendered overlay reads, a `k8s.secret`.
`k8s.secrets-declared` holds the manifests and the needs to each other, and,
when the walk reads the cluster (not offline, not over the deploy channel), says
which Opaque Secret in the namespace nothing reads or declares, with its delete:
one left behind when a need went, such as a key's once the service reaches Google
without one.

`pubdeploy check` walks them in order: the namespace before what is in
it, what fills a Secret before the Secret, the gate after everything but the
rollout and the service's health. Each is `ready`, `missing`, `drift`,
`blocked` (missing while something it waits for is not ready) or `unknown`
(not checked, refused, or over its time), with what to do about it. It exits
0 when every need is ready, 1 when one is not, and 2 for a bad block.

```
./with-secrets ./pubdeploy check                 # everything, Bitwarden included
./pubdeploy check --offline                      # the manifests and the files only
./pubdeploy check --zones ../infra/pubrules.json   # the hosting block that keeps the zone
./pubdeploy check --json                         # the walk as a deploy-journal/2 document
```

It reads the cluster through `kubectl` (`--kubectl CMD` for another, such as
`k3s kubectl --kubeconfig FILE`), GitHub through `gh`, health addresses over
HTTPS, the DNS through `dig`, and Bitwarden only as `./with-secrets` gives
it: a Bitwarden need is looked for by name in the environment, and is
`unknown` outside with-secrets. It never prints a value: a secret is named,
with its length and kind. `--zones` reads only a file named `pubrules.json`, in
this repository or a checkout beside it, and may be given once per owner whose
zones the units' hosts are in. A host in a zone none of them holds is `unknown`,
not `missing`: its owner's zones were not given.

`pubrules sync --check` checks the block too, and runs the offline walk: every
Secret the manifests read must be one a need fills, with the keys they read,
and every Secret a need fills must be read, so a manifest that reads a new
Secret fails CI until the block says where it comes from. What it cannot
check (no kustomize, a zone kept in another repository) it says, and fails
nothing for.

A package may offer more need types under the entry-point group
`sustenaut.needs`, each `module:object` naming an instance (not a class)
with a `type`, a JSON `schema` of its keys that takes no other, a `grade`, a
`budget` in seconds (at most 10), `offline`, and `default_name`,
`depends_on`, `check` and `fulfil`; and optionally a `fulfil_budget` (at
most 900 seconds, default 60). It need import nothing of pubdeploy's: any
result with `state`, `summary`, `fix` and `details` serves. The walk takes
`type`, `name`, `after`, `unit` and `check_seconds` out of a need's params, and a `secret` on
any need implies the `k8s.secret` it fills. One pubdeploy cannot use is left
out with a warning. `deploy.providers` names the packages a repository's
needs use, and the managed `./pubdeploy` runs with each:

```json
"providers": [{"distribution": "example-needs", "sha256": "…",
               "wheel": "https://github.com/example-org/example-needs/releases/download/v1.0.0/example_needs-1.0.0-py3-none-any.whl"}]
```

uv does not check a `--with` address's `#sha256`, so `./pubdeploy` fetches each
wheel once into the user's cache and checks it against its sha256 on every
run before uv sees it. `pubrules bump` moves each to its latest release
(pubdeploy's sustenaut.bump hook). A need whose type no installed package offers
names the providers that would.

### Making what a service needs

`pubdeploy walk` is the check (`pubdeploy check` is it without `--fulfil`);
with `--fulfil` it then makes what is missing:

```
./with-secrets ./pubdeploy walk --fulfil --server server.example.eu
./pubdeploy walk --unit other --json
```

It checks every need first, then prints the plan, a line per need it will
act on, and waits for a typed `yes` (`--yes` skips that, for a scheduled
run). It visits the needs in order again: each missing one whose grade is
auto, whose dependencies are ready, is fulfilled and checked again, and
that check is its result, `fulfilled`. A fulfil that fails leaves the need
as it was, with why, and the walk goes on with what does not wait for it.
A Secret that is ready by its keys is made again, and what reads it
restarted, when the walk makes a new value of a need it is made from, such
as a generated secret that was misshapen: otherwise Bitwarden and the
cluster would differ. A propose need is never acted on: its fix is the change to make, such as
the JSON entry and the file it goes in; a human one's is the step. What auto
does, type by type:

| type | its fulfil | it needs |
| --- | --- | --- |
| k8s.namespace | `sustenaut-app NS` on the server | the admin channel |
| k8s.manifests | `kubectl apply --server-side --force-conflicts -f -` of the file, each object in the namespace it names (fields applied client-side before move to server-side ownership); its check also runs `kubectl diff --server-side --force-conflicts`, so an object there but changed is drift, and a dry run the channel may not make is unknown | kubectl that writes |
| k8s.cronjob, service.health | a Job from the CronJob, waited for; a Job made by hand, NAME-pubrules-... or NAME-now, counts as the CronJob's success, as kubectl does not make it the CronJob's | kubectl that writes |
| k8s.job-once | a one-off Job named as the need (a backfill, a migration), made with `kubectl create -f -` from a CronJob's template (`cronjob`) or a manifest holding one Job (`manifest`), `args` added to its first container's, `timeout` its active deadline, its time-to-live dropped so it stays as the record; the fulfil returns once it is made. Its check: ready when the Job completed, unknown while it runs, missing when it is not there, drift when it failed. A failed Job is made again only with `rerun: if-failed`, and the plan names the one Job that deletes ("no data is deleted") | kubectl that writes (and deletes Jobs, for a rerun) |
| github.gate | the gate set on, once every need before it is ready, and the workflow run | gh |
| deploy.rollout | the workflow run on the default branch, and waited for; checked by the unit's newest deployment record, where there is one | gh |
| auth.sign-in-client | its Secret made on the server, from the client kept there; or the approval record written into `approvals` | the admin channel |

The eight types that hold a secret's value are
[pubsec](https://github.com/Sustenaut/pubsec)'s: `k8s.secret` (a Secret made
from the values of the needs that fill it, on kubectl's standard input),
`github.secret`, `github.variable` and `github.deploy-settings` (set from
Bitwarden through gh), `bitwarden.secret`, `bitwarden.generated`,
`bitwarden.adopt` (a value a cluster Secret already holds, copied into Bitwarden) and
`gcp.service-account-key`. pubsec's README, "Making what a service needs",
says what each checks and does. A repository with a deploy block pins its
own pubsec in `deploy.providers`, and `pubrules bump` moves it to pubsec's
latest release, as it does every provider. pubrules keeps a floor, the oldest
pubsec it works with (`PUBSEC_FLOOR`, which its suite tests): `pubrules sync`
lists the floor where none is listed and moves one below it up, and `sync
--check` fails without one or below it, so `./pubdeploy` always walks with
them. The floor moves only when pubrules needs a newer pubsec, such as for a
change to the provider contract. Where pubsec is not installed, a need of
one of its types says so.

`dns.site`, `storage.tenant` and `github.variable-entry` propose; `upstream`
and `k8s.secrets-declared` have no fulfil, nor has `k8s.jwks`, a person's step:
it compares a file that pins the cluster's service-account signing keys (for
Google's Workload Identity providers and storage's principals) with the
cluster's own, read over the admin channel or from the plane, as the deploy
channel cannot; with `keys` (2), the cluster must publish that many, one signing and
one its fallback. Before it fulfils a need that
wants the Bitwarden write token, at a terminal, the walk calls each
`sustenaut.walk` hook, `prepare(ctx, plan, terminal)`: pubsec's asks for the
token once, at a hidden prompt, and gives the walk its writer, kept only by
the process. pubdeploy itself holds no write token. A walk from GitHub Actions,
or with `--yes` and no terminal, asks for none, and those needs are unknown,
saying so.

### A live run: the needs as a state machine

The convergence engine can run a unit's needs live, each on its own, in parallel where
they allow it. `pubdeploy machine` gives it the unit's needs as a state machine, and
`walk --need` walks one need at a time; both are here so every need stays runnable from a
laptop as well.

```
./pubdeploy machine --unit example                          # the machine, as XState v5 JSON
./pubdeploy machine --unit example --mode check --modes upstream:storage=fulfil
# --mode check: every need a check; --mode fulfil: only the default, so a need the run
# section keeps to a check stays one; --modes, a need's own, is over both
./with-secrets ./pubdeploy walk --fulfil --yes --need k8s.secret:example-files
./pubdeploy check --need upstream:storage --budget-seconds 30
```

**The machine** (`machine.py`) is a documented subset of XState v5 config, so Stately's
editor and inspector draw it and XState runs it as python-statemachine (`machine.load`)
does: `id`, `initial`, `states`, `type` (parallel, final), `on` (event to `{target,
guard?}` or a list), `entry`, `exit`, `meta`; guards and actions are names alone. The
root's state `running` is parallel, a region per need, keyed by the need's id as a name
may hold it, with the need in its `meta` (id, type, grade, mode, the keys it is after, its
seconds, and how a Stop treats it). A region goes waiting, checking, then ready, found
(missing or drift), unknown (what the walk could not judge), blocked or failed; in mode fulfil a found need
of grade auto (the one grade a walk acts on) goes on `approved` to fulfilling, which ends in a re-check;
`predecessor_failed` blocks a waiting need, and `stop` stops any need not final. A runner
blocks the needs after one that ends blocked, failed or stopped, starts one after a need
that ends unknown (its walk finds it ready, or blocked when it is missing), and fails a run
only on a need failed or blocked: a run whose only needs not ready are unknown ends done,
with a note. Events
carry what the guards read: `checked.KEY` a `state`, `fulfilled.KEY` an `ok`.

**The run section** of the deploy block says how a live run runs the needs, and may only
narrow what is generated:

```json
"run": {"schema": 1, "default_mode": "fulfil", "parallel": 4,
        "needs": {"pg.database:auth": {"mode": "fulfil", "after": ["k8s.namespace:auth"]}}}
```

Without it, every need is in `default_mode` (fulfil), after the needs the walk's order
already has it wait for, 4 at a time; the needs of a serial kind are chained, and so are
needs touching one resource (one Secret, Terraform state or database). A section may
change a need's mode, add after-edges and lower `parallel`; naming an unknown need, an
edge that makes needs wait for each other, or a higher `parallel` fails `pubrules sync
--check`. `schema` is its version: a newer one says to move to a newer pubdeploy, and an
older one is brought up by `machine.TRANSFORMERS`, one per change of shape.

**A need type's run metadata**: `serial` (chain a kind's needs) and `stop`, what a Stop does
while the need is fulfilled: `signal` (the walk is ended; the default), `shorten` (it ends
when the time left is up: k8s.cronjob, service.health) or `continue` (it runs on, with a
`stop_warning` saying why: deploy.rollout, k8s.job-once).

**`walk --need ID`** (repeat it) walks only those needs: the needs they wait for, by the
walk's order and the run's after-edges, are checked, never fulfilled; when one they wait
for directly is missing, drifted or blocked, nothing is done (exit 2, naming it). One that
is unknown, as a Bitwarden value is where nothing read Bitwarden, does not refuse the
check: the named need is ready when it is there, blocked when it is missing, and not
fulfilled when it drifted, as nothing is made while what it waits for is unknown. Only the named needs are
said, journaled and, with `--fulfil`, fulfilled. `--budget-seconds S` caps every check and
fulfil at S seconds: what is left of a run's time. A live run's Stop for a need that shortens sends the walk
`SIGUSR1`: what is running ends at once as unknown ("a Stop shortened it"), and the walk
prints and journals what it has.

**`pubdeploy executor --engine URL --run ID`** walks a live run's needs outside the
convergence engine: what a run's Job runs, with the run's token in `PUBDEPLOY_RUN_TOKEN`
(never passed on to a walk). It reads the run (`GET URL/runs/ID/executor`), walks each need as the
engine's own executor does (`walk --need`, its fulfil when it is found and fulfils, as many
at once as the run's `parallel`, a need after one failed, blocked or stopped blocked) and posts each move to
`URL/runs/ID/events`, numbered by the need's own sequence, so a re-post after a lost answer
(a 5xx or none, tried again after a longer wait) is the same event. Every 5 s it reads the
run again for a Stop and for needs cancelled by name, and acts on each walking need as its
stop class says. Each walk is a process of its own, so a Stop reaches one need's walk
(terminate, or `SIGUSR1` to shorten it). It exits 0 once every need has ended, 3 when the
engine refuses it and 1 when the engine cannot be reached, after posting its exit
(`{"executor_exit": CODE}`). A run may carry one **operation** (`operation: {kind, need,
...}`), a step of the need's type that is not a fulfil: today auth.access's Remove person,
Put back and Resend invitation (`access-remove`, `access-restore`, `access-resend`: `address`;
who asked is `PUBRULES_WALK_BY`, the run's approver). Its need moves checking, found, fulfilling, and the
operation's command (`pubdeploy access-remove ADDRESS --need NEED`, and so on) runs in place
of the fulfil walk: exit 0 ready, 1 failed, 2 blocked, with what it printed. An operation
this pubdeploy does not know, or one naming a need the run does not have, walks nothing and
exits 3.

**The Job's credentials** are the unit's namespace's Secret `pubdeploy-executor`, where
there is one, each key a variable of the Job's environment (a private repository's
`GITHUB_TOKEN`). A Job needs no Bitwarden token and reads no Bitwarden value: its
`bitwarden.*` needs end unknown, a Secret that is there with its keys is ready, and one
that is missing is blocked, made by a walk from a laptop (`./with-secrets ./pubdeploy walk
--fulfil`). `k8s.secrets-declared` asks no manifest to read that Secret, and takes no
Secret another object owns (a run's token, which its Job owns) for a leftover.

### Provider contract

A package that offers need types under `sustenaut.needs`, such as pubsec or
pg-backup, or hooks under `sustenaut.walk`, imports nothing of pubdeploy in
its code. Its tests may import two modules of pubdeploy, and no other:
`pubdeploy.contract`, the contract below as code (its name sets, `Need`,
`Result` and `Ran`, and `problems(kind)` and `hook_problems(hook)`, the checks
the walk makes of a type or a hook as it loads one, in the words it prints),
and `pubdeploy.testing`, the deploy walk's test harness. The names are the
contract: a provider checks what it relies on by their inclusion, not by a
version, and a change that drops or renames one is a breaking change, said
in pubdeploy's changelog, with a follow-up in each provider. A scenario keeps
these lists and the module's equal.

Context: a check or a fulfil uses the walk's Context by these names: `root`,
`config`, `block`, `namespace`, `unit`, `channel` (admin, deploy, plain or
plane), `kubectl(args, input=None)`, `server(args, input)`, `gh(method, path,
body)`, `send(kind, name, repo, value, environment)`, `bitwarden_writer`
(None, or an object whose write(name, value, note) writes), `http_get(url,
timeout)`, `env`, `now()`, `rendered()`, `offline`, `slug`, `zones`,
`resolve(host, type)`, `values` (by Bitwarden name, bytes), `types`, `needs`,
`results`, `sleep(seconds)` and `dispatched`.

Result: a result is any object with `state`, `summary`, `fix` and `details`,
and optionally `fixable` and `step`.

Need: a need has `id`, `type`, `name`, `params`, `implied_by`, `after` and `check_seconds` (None unless the block gave one).

Type: a type has `type`, `schema`, `grade`, `budget`, `offline`,
`default_name`, `depends_on`, `check` and `fulfil`, and optionally
`fulfil_budget`, `singleton`, `grade_for`, `requires`, `action`, `value`,
`secret_keys`, `secret_shape`, `made_from`, `serial`, `stop` and
`stop_warning`. Each entry point names an instance, not a class.

Hook: a hook under `sustenaut.walk` is a function, prepare(ctx, plan,
terminal), returning a line to print or None.

The channels: with `--server HOST` (or `SUSTENAUT_SERVER`) and no
`--kubectl`, kubectl is `ssh root@HOST k3s kubectl`, and a command can run
on the server: the admin channel, everything a fulfil does. Every command
goes over one SSH connection the walk opens before its first check and
closes at its end (ssh's `ControlMaster`, its socket in a directory only
the user may enter): a new connection over a tailnet takes about a second,
longer than a check's budget. `--kubectl 'ssh
-i KEY deploy@HOST {unit} kubectl-read'` is the server's read-only verb, a
JSON line a call over one connection, in the unit's namespace (`{unit}`):
every write is unknown there, the namespace is judged on the admin channel
only, and a Secret is read by its key names (`secret-keys`) or, on a server
without that verb, by name alone. Any other `--kubectl`, or `kubectl`, is
what its kubeconfig may do. An off-cluster block (no namespace) reaches no cluster; given
`--server HOST` itself, with no `--kubectl` and off the plane, it runs commands on the server
(auth.access reads and applies a realm that way), while `SUSTENAUT_SERVER` alone opens nothing
for it. Its one unit has no name (its journal says `""`), and `--unit ""` names it, as the
engine's Fulfil and a live run's Job pass it. A value moves only on a standard input: never
in an argv, a file, a log or the journal.

`deploy.units` adds units beside the top level's, each with its own
`namespace`, `overlay`, `gate` and `host`; they share the workflow and every
need with no `unit` (`"unit": "other"` scopes one). Each is walked and
journaled on its own; `--unit` walks one. When the workflow calls
k8s-deploy.yml, `pubrules sync --check` fails unless its `deploys` lines and
the units agree, and, from k8s-deploy.yml 0.31.0, unless the workflow
starts on `workflow_run` of main with `actions: read` and `deployments: write`,
and on `workflow_dispatch`, by which the gate's and the rollout's fulfils run
it; `pubrules bump` rewrites a caller that lacks one of these as it moves the pin.

A unit's `from` says what it runs: `main` (the default), each commit that
passed CI on main, deployed by the workflow above; or `release`, a released
version only, deployed by the release workflow (`release_workflow`, default
`deploy-live.yml`), which calls `k8s-deploy-release.yml`. So a repository can
run a staging unit from main beside a live unit from its releases, the same
code at different times, with staging always running as a fall-back. The
units of each workflow's `deploys` lines are the units of that `from`, and
`pubrules sync --check` names a line in the wrong workflow. The release
workflow starts on `workflow_dispatch` alone, with a required `version`: the
convergence engine dispatches it once a release is done, and a person rolls
back by dispatching an older one. `k8s-deploy-release.yml` refuses a version
without its tag, builds from the tag's commit (overlays and Dockerfile, never
main's head) with the package installed from PyPI by its sha256 (the build
arguments `PACKAGE` and `PACKAGE_SHA256`; where the GitHub release carries the
same wheel, its digest must match), tags the image `v<version>` (an image the
registry already keeps under that tag is deployed as it is, so going back to a
version that ran before builds nothing), and records
each unit's deploy as a GitHub deployment in the environment `live` (task
`deploy:<unit>`, the version in its payload), so the latest successful one is
the version a unit runs. A failed deploy or `smoke` check marks it failed and
dispatches the caller once more with the unit's last successful version.

`--json` prints a deploy-journal/2 document per unit (a list for more than
one): each need with its grade and whether it was fulfilled, and a need
that gave `check_seconds` with it, so a page can say why its check may take
longer. `--journal URL`
(or `PUBRULES_JOURNAL_URL`) also writes it to storage, as a file of the tenant
`plane`, and moves the head `OWNER.REPO.UNIT` (lower case, as storage's head names are) to it, If-Match its
ETag, trying once more when another walk moved it first. The token is
`PUBRULES_STORAGE_TOKEN`, or in GitHub Actions the job's OIDC token for
`PUBRULES_STORAGE_AUDIENCE` (default the address's host). A journal that
could not be written is said, and fails nothing.

pubdeploy's `deploy-check.yml` walks it every 30 minutes, read-only, over the
deploy channel, with the deploy key, host and tailnet secrets k8s-deploy.yml
takes and the environment's read-only `BWS_ACCESS_TOKEN`, with
`--tolerate-unknown`: it fails when a need is missing, drift or blocked, and
a need the job cannot judge, such as a secret its token may not list, stays
unknown in the journal and fails nothing. `pubrules sync` no longer seeds its
caller, `.github/workflows/deploy-check.yml`: the convergence engine walks every
deploy service, and a repository removes its caller once the engine shows it.
And every repository with a `with-secrets.json` gets the managed
`with-secrets`: an older copied script is why `bitwarden.*` needs were
unknown, and `pubrules sync --check` says so.

## Who may use what: the access block

Services declare their permissions in their needs' `roles` (`auth.sign-in-client`,
`auth.permissions`), each landing in a default set. What the org does beyond that is the
`access` block of its private release-state's `state.json`, which pubdeploy owns too, so
one package versions both shapes; the access converger applies them to the realm.

```json
"access": {"version": 1,
           "controllers": ["owner@example.eu"],
           "sets": {"docs-reviewers": {"description": "Sign off docs",
                                       "permissions": ["example.eu/docs-reviewers", "example.eu/example-review"]}},
           "people": {"someone@example.org": {"sets": ["data", "docs-reviewers"]}}}
```

`controllers` lists at least one address; a controller is in no set. `sets` changes a set's
description and adds permissions (`CLIENT/ROLE`) to it, never taking any from its defaults.
`people` lists each person by their address in lower case, with their sets. `pubdeploy
access-check [FILE]` checks a `state.json`'s block (`access.py`): names, addresses, and the
rules that hold within the block. What needs the needs (a set no permission reaches, a set
nobody declares) is the converger's to say.

### The access converger: auth.access

Declared once, in release-state's own deploy block (off the cluster):

```json
{"type": "auth.access", "realm": "team", "client": "example.eu",
 "admin": "http://127.0.0.1:30180",
 "admin_secret": {"namespace": "auth", "name": "auth-secrets", "key": "config-client-secret"}}
```

Its check reads the `pubrules.json` of every repository the state file lists, walked by the
engine or not (a site off the cluster declares its permissions too), through GitHub: one GitHub
shows without a `pubrules.json` declares nothing, and one it cannot read makes the check
unknown, never "declares nothing". It also reads the
realm through auth's `access-converge.py --status` over the admin channel, under a shell that
sets the admin client's secret from the Secret on the server. On the plane (the convergence engine) a need that
names `cluster_admin` (Keycloak's admin API inside the cluster) and `script` (`OWNER/REPO/PATH`)
reads `access-converge.py` through GitHub at its default branch's newest commit, named in the
check's details, and runs it in the walk's own process: a check as the realm's view-only client,
its secret in `AUTH_ACCESS_READER_SECRET`, which whoever runs the walk gives it; a fulfil as the
admin client, its secret read from `admin_secret`'s Secret with the walk's own kubectl, so the
fulfil runs where that Secret is: an off-cluster block's `executor.namespace` tells the engine to
run its fulfils as a Job there. `access.plan` says what to
change, each a line the Approve shows:

- grants config gives and Keycloak lacks: "missing in Keycloak", or "added in config" when a
  last apply is recorded; one applied before and gone since was taken away outside config,
  and is reported, never put back;
- access Keycloak gives beyond config (a member, a permission in a set): taken away;
- a new person: an account and the invitation, the only email the converger causes;
- sets and permissions nothing declares, and controllers: reported only (deleting takes an
  explicit Approve of its own; controllers are changed by hand); switched-off or removed
  accounts are off-limits.

The fulfil puts the plan in front of `access-converge.py` on its standard input, and records
what it applied as a GitHub deployment in the environment `access` (its payload the sets it
applied), which the next check reads as the last apply.

`pubdeploy access-remove EMAIL [--by EMAIL] [--need ID] [--server HOST]` is Remove person, the
access page's security action, outside the plan: it reaches the realm as the fulfil does and
runs `access-converge.py --remove EMAIL --by EMAIL`, which switches the account off and stamps
it removed, signs it out and takes it out of every set and role. `--by` (default
`PUBRULES_WALK_BY`, which the engine sets) must be an enabled controller; the script refuses
anyone else, and the one asking as the one removed. It changes no config: the access page's
pull request takes the person out of the access block. Once done, it also records the last
apply again, at the same commit, without the person in any set: a later fulfil then sees them,
if config names them and Put back has switched them on, as added in config and puts them back
in, rather than reporting their sets as narrowing drift. A record GitHub refuses leaves Remove
person done, with a detail line starting "not amended". Exit 1 when it was not done.

`pubdeploy access-restore EMAIL` (Put back) and `pubdeploy access-resend EMAIL` (Resend
invitation) take the same options and reach the realm the same way, running
`access-converge.py --restore` or `--resend` for the need's client: Put back switches on an
account Remove person switched off and stamped, takes the stamp away and sends a new
invitation, in no set until config names the person again; Resend sends the invitation again
to an account switched on and not stamped. Neither changes config.

## Developing

```sh
make venv        # a hash-locked environment, this checkout installed editable
make functional  # the Gherkin suite, with its coverage
make check       # what CI runs
```

The suite walks pubsec's seven need types (a test dependency), so the canary
and the fulfil scenarios cover the whole walk.

## Licence

Apache-2.0.
