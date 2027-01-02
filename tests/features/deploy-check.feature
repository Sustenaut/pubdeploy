Feature: pubrules deploy check walks every need, and changes nothing
  Each need is checked in order, through kubectl, the GitHub API, HTTP,
  the DNS, and the environment ./with-secrets gives: ready, missing,
  drift, blocked or unknown. A need still checked while one it waits for
  is not ready is blocked when its own check finds it missing. A check that
  overruns its budget, or is refused, is unknown, and says what access is
  missing. No value is ever printed: every fake value here holds a canary,
  and no output may.

  Background:
    Given the example service

  Scenario: Every need is ready
    When I run pubdeploy "check"
    Then it succeeds
    And it prints "ready   k8s.secret:example-page-secrets  Secret example-page-secrets in example has keys cookie-secret"
    And it prints "ready   github.gate:example  DEPLOY_EXAMPLE is on, and the 15 needs before it are ready"
    And it prints "ready   deploy.rollout:example  main's abc1234 is deployed, and 2 Deployments are ready"
    And it prints "ready   upstream:storage  storage answers 200 at /healthz in"
    And it prints "deploy: 18 needs, 18 ready, 0 missing, 0 drift, 0 blocked, 0 unknown"

  Scenario: Manifests applied but changed since are drift, from a server-side dry run
    Given the cluster's objects differ from the manifests
    When I run pubdeploy "check"
    Then "k8s.manifests:k8s/admin/network-policy.yaml" is drift, "differs from what is in the cluster (1 object)"
    And it prints "kubectl apply --server-side --force-conflicts -f k8s/admin/network-policy.yaml, as an admin"

  Scenario: A manifest file's objects are asked about once per namespace, and the absent ones are missing
    Given the admin manifests also hold a ServiceAccount "runner" in "example" and a ClusterRole "runner-read"
    When I run pubdeploy "check"
    Then "k8s.manifests:k8s/admin/network-policy.yaml" is missing, "from k8s/admin/network-policy.yaml: ServiceAccount/runner, ClusterRole/runner-read are not in example"
    And kubectl was asked once in "example" about the manifests' 3 objects

  Scenario: An absent object is named with the namespace its file gives it, not the block's
    Given the admin manifests also hold a ServiceAccount "runner" in "auth" and a ClusterRole "runner-read"
    When I run pubdeploy "check"
    Then "k8s.manifests:k8s/admin/network-policy.yaml" is missing, "from k8s/admin/network-policy.yaml: ClusterRole/runner-read is not in example; ServiceAccount/runner is not in auth"
    And kubectl was asked once in "auth" about the manifests' 1 objects
    And kubectl was asked once in "example" about the manifests' 2 objects

  Scenario: Objects applied client-side are compared, their fields' owner taken over in the dry run alone
    Given the cluster's objects were applied client-side
    When I run pubdeploy "check"
    Then "k8s.manifests:k8s/admin/network-policy.yaml" is ready, "as the file says"

  Scenario: A dry run the channel may not make leaves the manifests unknown, never ready
    Given the cluster refuses a server-side dry run
    When I run pubdeploy "check"
    Then "k8s.manifests:k8s/admin/network-policy.yaml" is unknown, "whether they match it could not be compared"

  Scenario: Without the namespace every k8s need waits for it, and the GitHub needs stay ready
    Given the namespace "example" is not in the cluster
    When I run pubdeploy "check"
    Then the exit code is 1
    And "k8s.namespace:example" is missing
    And it prints "ssh root@server.example.eu sustenaut-app example"
    And every "k8s.secret" need is blocked, "waits for k8s.namespace:example"
    And every "k8s.manifests" need is blocked, "waits for k8s.namespace:example"
    And every "github.secret" need is ready
    And every "github.variable" need is ready
    And "github.gate:example" is drift

  Scenario: The namespace without the deploy service account is missing
    Given the namespace "example" has no "rolebinding" "deploy"
    When I run pubdeploy "check"
    Then "k8s.namespace:example" is missing
    And it prints "namespace example has no rolebinding deploy"

  Scenario: A Secret without a key the manifests read is drift
    Given the Secret "example-files" has no key "token"
    When I run pubdeploy "check"
    Then "k8s.secret:example-files" is drift
    And it prints "Secret example-files has no key token, which need k8s.secret:example-files reads"

  Scenario: A Secret that is not there is missing, and the gate open too early is drift
    Given the Secret "example-files" is not in the cluster
    When I run pubdeploy "check"
    Then "k8s.secret:example-files" is missing
    And "github.gate:example" is drift
    And it prints "DEPLOY_EXAMPLE is on while 1 need is missing"
    And it prints "gh variable set DEPLOY_EXAMPLE -R example-org/example --body off, until they are ready"

  Scenario: The gate off with everything before it ready is missing, and says how to open it
    Given the variable "DEPLOY_EXAMPLE" is "off"
    When I run pubdeploy "check"
    Then the exit code is 1
    And "github.gate:example" is missing
    And it prints "DEPLOY_EXAMPLE is not on, and every need before it is ready"
    And it prints "gh variable set DEPLOY_EXAMPLE -R example-org/example --body on"

  Scenario: The gate unset while a need is not ready is blocked
    Given the variable "DEPLOY_EXAMPLE" is not set
    And the Secret "example-files" is not in the cluster
    When I run pubdeploy "check"
    Then "github.gate:example" is blocked
    And it prints "DEPLOY_EXAMPLE is unset, and waits for 1 need"

  Scenario: The gate on while a need could not be checked is unknown
    Given the environment is not ./with-secrets'
    When I run pubdeploy "check"
    Then "github.gate:example" is unknown
    And "bitwarden.secret:example-files-token" is unknown
    And it prints "run this through ./with-secrets, which reads the Bitwarden project"

  Scenario: An upstream that answers 503 is missing, and the service's health waits for it
    Given "https://storage.example.eu/healthz" answers 503
    And "https://example.example.eu/healthz" answers 503
    When I run pubdeploy "check"
    Then the exit code is 1
    And "upstream:storage" is missing
    And it prints "storage answers 503 at /healthz"
    And "service.health:example" is blocked, "waits for upstream:storage"

  Scenario: An upstream that does not answer in time is unknown
    Given "https://storage.example.eu/healthz" does not answer in time
    When I run pubdeploy "check"
    Then "upstream:storage" is unknown
    And it prints "storage did not answer at /healthz in 5 s"

  Scenario: An upstream that cannot be reached is missing
    Given "https://storage.example.eu/healthz" refuses the connection
    When I run pubdeploy "check"
    Then "upstream:storage" is missing
    And it prints "storage cannot be reached at /healthz (ConnectionRefusedError)"

  Scenario: A check that overruns its budget is unknown, and left behind
    Given the "k8s.namespace" check's budget is 0.2 seconds
    And kubectl takes 1 second to show a namespace
    When I run pubdeploy "check"
    Then "k8s.namespace:example" is unknown
    And it prints "the check took longer than 0.2 s, and was left"

  Scenario: A need whose check is expected to take longer says so, and is given that long
    Given the "bitwarden.secret" check's budget is 0.2 seconds
    And the "bitwarden.secret" check takes 0.4 seconds
    And the need "bitwarden.secret:example-files-token" allows its check 2 seconds
    When I run pubdeploy "check"
    Then "bitwarden.secret:example-files-token" is ready
    And it prints no line matching "over its budget"

  Scenario: A check that finishes over its budget keeps its state, and says so
    Given the "bitwarden.secret" check's budget is 0.2 seconds
    And the "bitwarden.secret" check takes 0.3 seconds, and the walk waits for it
    When I run pubdeploy "check"
    Then "bitwarden.secret:example-files-token" is ready
    And it prints "over its budget of 0.2 s"

  Scenario: kubectl that may not read is unknown, and says what access is missing
    Given kubectl may not read anything
    When I run pubdeploy "check"
    Then the exit code is 1
    And "k8s.namespace:example" is unknown
    And it prints "kubectl may not read namespaces in example"
    And it prints "use a kubeconfig that may get namespaces in example"
    And "k8s.secret:example-files" is unknown

  Scenario: kubectl that is not installed is unknown
    Given kubectl is not installed
    When I run pubdeploy "check"
    Then "k8s.namespace:example" is unknown
    And it prints "install kubectl, or give --kubectl CMD"

  Scenario: GitHub that refuses is unknown, and says how to sign in
    Given GitHub refuses every request
    When I run pubdeploy "check"
    Then "github.secret:EXAMPLE_TOKEN" is unknown
    And it prints "sign gh in as someone who administers the repository (gh auth login)"

  Scenario: Outside a GitHub repository the GitHub needs are unknown
    Given origin is not a GitHub repository
    When I run pubdeploy "check"
    Then "github.secret:EXAMPLE_TOKEN" is unknown
    And "deploy.rollout:example" is unknown
    And it prints "origin is not a GitHub repository"

  Scenario: The rollout is drift when main has moved on from the last deploy
    Given main is at "def5678"
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "main is at def5678, the last passed deploy is of abc1234"

  Scenario: The rollout is drift when the last deploy failed
    Given the last deploy run ended "failure"
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "the last deploy, of abc1234, is failure"

  Scenario: A unit runs what its newest record says, not what the last run was of
    A run that deployed nothing passes too: main had moved on, or the unit is held.
    Given the unit "example" has a deploy of "0ld0ld0" on record, which ended in "success"
    And the unit "other" has a deploy of "abc1234" on record, which ended in "success"
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "main is at abc1234, the last passed deploy is of 0ld0ld0"

  Scenario: A record of main's head is what is deployed
    Given the unit "example" has a deploy of "0ld0ld0" on record, which ended in "failure"
    And the unit "example" has a deploy of "abc1234" on record, which ended in "success"
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is ready

  Scenario: After a failed deploy, an earlier success doesn't say what the unit runs
    Given the unit "example" has a deploy of "abc1234" on record, which ended in "success"
    And the unit "example" has a deploy of "0ld0ld0" on record, which ended in "failure"
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "the last deploy, of 0ld0ld0, ended in failure: what example runs is not known"

  Scenario: A last deploy that never reached the server changed nothing, and is said so
    Given the unit "example" has a deploy of "abc1234" on record, which ended in "success"
    And the unit "example" has a deploy of "0ld0ld0" on record, which ended in "inactive"
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "the last deploy, of 0ld0ld0, never reached the server: example runs what it ran before"

  Scenario: A unit that went back is held, and no heal deploys main over it
    Given the unit "example" has a deploy of "0ld0ld0" on record, which ended in "success", and holds it there
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "example runs an older version, 0ld0ld0, and is held there"
    And it prints "-f end_hold=true"

  Scenario: A merge recorded just after the hold doesn't end it
    Given the unit "example" has a deploy of "0ld0ld0" on record, which ended in "success", and holds it there
    And the unit "example" has a deploy of "abc1234" on record, which ended in "success"
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "example is held at 0ld0ld0, and a deploy of abc1234 came after the hold"
    And it prints "-f end_hold=true"

  Scenario: The hold that counts is the last one asked for, not the last one written
    Given the unit "example" has a deploy of "0ld0ld0" on record, which ended in "inactive", and holds it there
    And the unit "example" has a deploy of "01de401" on record, which ended in "success", and holds it there
    And the unit "example" has a deploy of "0ld0ld0" on record, which ended in "success", and holds it there, as first asked for by 1
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "example is held at 01de401, and a deploy of 0ld0ld0 came after the hold"

  Scenario Outline: A hold is over once a record says it ended it: <ends>
    Given the unit "example" has a deploy of "0ld0ld0" on record, which ended in "inactive", and holds it there
    And the unit "example" has a deploy of "0ld0ld0" on record, which ended in "success", and holds it there
    And the unit "example" has a deploy of "abc1234" on record, which ended in "success", and ends holds up to <ends>
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is <state>

    Examples:
      | ends | state |
      | 2    | ready |
      | 1    | drift |

  Scenario: A deploy whose end is not recorded is unknown
    Given the unit "example" has a deploy of "abc1234" on record, which has not ended
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is unknown

  Scenario: The rollout is missing when the deploy never ran
    Given the deploy workflow never ran
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is missing
    And it prints "deploy.yml has not run on main"

  Scenario: The rollout is drift while a Deployment's replicas are not ready
    Given the Deployment "proxy" has 0 of 1 replicas ready
    When I run pubdeploy "check"
    Then "deploy.rollout:example" is drift
    And it prints "Deployment/proxy has 0 of 1 ready"

  Scenario: A CronJob that last succeeded over a day ago is drift
    Given the CronJob "worker" last succeeded 30 hours ago
    When I run pubdeploy "check"
    Then "service.health:example" is drift
    And it prints "CronJob worker last succeeded at"

  Scenario: A CronJob that never succeeded is missing
    Given the CronJob "worker" never succeeded
    When I run pubdeploy "check"
    Then "service.health:example" is missing

  Scenario: A variable that differs from Bitwarden's is drift, and neither value is shown
    Given Bitwarden's "example-user" is another value
    When I run pubdeploy "check"
    Then "github.variable:EXAMPLE_USER" is drift
    And it prints "variable EXAMPLE_USER in example-org/example is not Bitwarden's example-user"

  Scenario: A declared variable that is empty is missing
    Given the variable "EXAMPLE_SETTING" is ""
    When I run pubdeploy "check"
    Then "github.variable:EXAMPLE_SETTING" is missing
    And it prints "variable EXAMPLE_SETTING is empty in example-org/example"

  Scenario Outline: A generated secret of each shape is ready when it has it
    Given the need "bitwarden.generated:example-cookie-secret" has the shape "<shape>"
    And Bitwarden's "example-cookie-secret" is <value>
    When I run pubdeploy "check"
    Then "bitwarden.generated:example-cookie-secret" is <state>

    Examples:
      | shape     | value                  | state |
      | hex-32    | 64 hex digits          | ready |
      | hex-32    | 20 bytes               | drift |
      | base64-32 | base64 of 32 bytes     | ready |
      | base64-32 | base64 of 16 bytes     | drift |
      | base64-32 | 20 bytes               | drift |

  Scenario: The host without an address is missing
    Given the host has no address
    When I run pubdeploy "check"
    Then "dns.site:example.example.eu" is missing

  Scenario: --namespace checks another namespace
    When I run pubdeploy "check" "--namespace" "example-two"
    Then the exit code is 1
    And "k8s.namespace:example-two" is missing

  Scenario: No value is printed, whatever the checks find
    Given the Secret "example-page-secrets" holds "cookie-secret" as 20 bytes
    And Bitwarden's "example-cookie-secret" is 20 bytes
    And Bitwarden's "example-user" is another value
    When I run pubdeploy "check" "--json"
    Then the exit code is 1
    And no output holds a value

  Scenario: A Secret left in the cluster, which nothing reads or declares, is drift with its delete as the fix
    Given the cluster still holds the Secret "example-old-key", which nothing reads or declares
    When I run pubdeploy "check"
    Then "k8s.secrets-declared:example" is drift, "disagree about 1 Secret"
    And it prints "Secret example-old-key is in the cluster, and nothing reads or declares it: kubectl -n example delete secret example-old-key"
    And "github.gate:example" is unknown, "could not be shown ready"
    And no output holds a value

  Scenario: The Secret a live run's Job reads is declared, and no manifest needs to read it
    Given the deploy block also needs {"type": "bitwarden.secret", "name": "example-executor-bws-token", "secret": {"name": "pubdeploy-executor", "key": "BWS_ACCESS_TOKEN"}}
    When I run pubdeploy "check" "--offline"
    Then it does not print "Secret pubdeploy-executor is declared"
    And it does not print "k8s.secrets-declared:example  the check failed"

  Scenario: A Secret another object owns goes with it, so it is no leftover
    Given the cluster holds the Secret "run-r1", which a Job owns
    When I run pubdeploy "check"
    Then it does not print "run-r1"
    And no output holds a value

  Scenario: Offline, the cluster's Secrets are not looked at
    Given the cluster still holds the Secret "example-old-key", which nothing reads or declares
    When I run pubdeploy "check" "--offline"
    Then it does not print "example-old-key"
